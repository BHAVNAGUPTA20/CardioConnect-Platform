"""Module: postoperative dietary guidance.

* Templates are DRAFTS until approved by a clinician other than the author (four-eyes).
* A patient sees only a diet plan approved for them, built from approved templates
  plus clinician-entered restrictions. There are no default numeric limits.
* The template content is snapshotted into the plan, so later template edits never
  silently change what a patient was told.
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .. import serialize as ser
from ..common import audit, audit_read, utcnow
from ..db import get_db
from ..deps import Actor, authorize_patient, current_actor, require_roles
from ..models import DietPlan, DietTemplate, SurgicalProfile
from .clinical import lock_patient
from .patients import LANGS, PROCEDURES

router = APIRouter(tags=["diet"])

PHASES = {"early", "recovery", "long_term", "any"}
CONDITIONS = {"general", "anticoagulation", "diabetes", "renal", "salt_restriction", "fluid_restriction"}


class Section(BaseModel):
    heading: str = Field(min_length=1, max_length=200)
    points: list[str] = Field(min_length=1, max_length=30)


class TemplateIn(BaseModel):
    key: str = Field(min_length=3, max_length=60, pattern=r"^[a-z0-9_]+$")
    title: str = Field(min_length=3, max_length=200)
    procedures: list[str] = Field(default_factory=list)
    phase: str
    condition: str = "general"
    content: dict[str, list[Section]]
    source_note: str = Field("", max_length=2000)

    @field_validator("procedures")
    @classmethod
    def _p(cls, v):
        if set(v) - PROCEDURES:
            raise ValueError("unknown procedure")
        return v

    @field_validator("phase")
    @classmethod
    def _ph(cls, v):
        if v not in PHASES:
            raise ValueError("unknown phase")
        return v

    @field_validator("condition")
    @classmethod
    def _c(cls, v):
        if v not in CONDITIONS:
            raise ValueError("unknown condition")
        return v

    @field_validator("content")
    @classmethod
    def _content(cls, v):
        if "en" not in v:
            raise ValueError("English content is required")
        if set(v) - LANGS:
            raise ValueError("unsupported language")
        return v


@router.get("/diet/templates")
async def list_templates(
    status: str | None = None,
    actor: Actor = Depends(require_roles("clinician", "admin")),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(DietTemplate)
    if status:
        stmt = stmt.where(DietTemplate.status == status)
    rows = (await db.execute(stmt.order_by(DietTemplate.key, DietTemplate.version.desc()))).scalars()
    return [ser.diet_template(t) for t in rows]


@router.post("/diet/templates", status_code=201)
async def create_template(
    body: TemplateIn, actor: Actor = Depends(require_roles("clinician")), db: AsyncSession = Depends(get_db)
):
    version = (await db.scalar(select(func.max(DietTemplate.version)).where(DietTemplate.key == body.key)) or 0) + 1
    t = DietTemplate(
        key=body.key,
        version=version,
        title=body.title,
        procedures=body.procedures,
        phase=body.phase,
        condition=body.condition,
        content={k: [s.model_dump() for s in v] for k, v in body.content.items()},
        status="draft",
        authored_by=actor.name,
        authored_by_id=actor.id,
        source_note=body.source_note,
    )
    db.add(t)
    await db.flush()
    await audit(db, actor, "create_diet_template", "diet_template", entity_id=t.id, details=f"{t.key} v{version}")
    await db.commit()
    return ser.diet_template(t)


@router.post("/diet/templates/{template_id}/approve")
async def approve_template(
    template_id: int, actor: Actor = Depends(require_roles("clinician")), db: AsyncSession = Depends(get_db)
):
    t = await db.get(DietTemplate, template_id)
    if t is None:
        raise HTTPException(404, "Not found")
    if t.status != "draft":
        raise HTTPException(409, "Only drafts can be approved")
    if t.authored_by_id == actor.id:
        raise HTTPException(403, {"code": "four_eyes", "message": "A different clinician must approve this template"})
    # Retire older approved versions of the same key.
    await db.execute(
        update(DietTemplate)
        .where(DietTemplate.key == t.key, DietTemplate.status == "approved")
        .values(status="retired")
    )
    t.status, t.approved_by, t.approved_by_id, t.approved_at = "approved", actor.name, actor.id, utcnow()
    await audit(db, actor, "approve_diet_template", "diet_template", entity_id=t.id, details=f"{t.key} v{t.version}")
    await db.commit()
    return ser.diet_template(t)


@router.post("/diet/templates/{template_id}/retire")
async def retire_template(
    template_id: int, actor: Actor = Depends(require_roles("clinician")), db: AsyncSession = Depends(get_db)
):
    t = await db.get(DietTemplate, template_id)
    if t is None:
        raise HTTPException(404, "Not found")
    t.status = "retired"
    await audit(db, actor, "retire_diet_template", "diet_template", entity_id=t.id)
    await db.commit()
    return ser.diet_template(t)


@router.get("/patients/{patient_id}/diet-suggestions")
async def suggestions(
    patient_id: int,
    phase: str = "early",
    actor: Actor = Depends(require_roles("clinician")),
    db: AsyncSession = Depends(get_db),
):
    """Approved templates matching the patient's procedure, phase and recorded conditions.
    Suggestions only: the clinician chooses what goes into the plan."""
    await authorize_patient(db, actor, patient_id)
    sp = await db.get(SurgicalProfile, patient_id)
    rows = (await db.execute(select(DietTemplate).where(DietTemplate.status == "approved"))).scalars().all()
    conditions = {"general"}
    if sp is not None:
        if sp.anticoag_decision == "indicated":
            conditions.add("anticoagulation")
        if sp.diabetes:
            conditions.add("diabetes")
        if sp.renal_disease:
            conditions.add("renal")
    out = []
    for t in rows:
        proc_ok = not t.procedures or (sp is not None and sp.procedure in t.procedures)
        phase_ok = t.phase in ("any", phase)
        cond_ok = t.condition in conditions or t.condition in ("salt_restriction", "fluid_restriction")
        if proc_ok and phase_ok and cond_ok:
            out.append(ser.diet_template(t))
    return out


class DietPlanIn(BaseModel):
    template_ids: list[int] = Field(min_length=1, max_length=20)
    phase: str
    sodium_restriction: str = Field("", max_length=1000)
    fluid_limit_ml_per_day: int | None = Field(None, ge=200, le=5000)
    diabetic_notes: str = Field("", max_length=2000)
    renal_notes: str = Field("", max_length=2000)
    anticoagulation_notes: str = Field("", max_length=2000)
    other_restrictions: str = Field("", max_length=2000)
    patient_instructions: str = Field("", max_length=4000)
    valid_from: date
    review_date: date | None = None
    approved_by: str = Field(min_length=1, max_length=200)
    approval_date: date
    attested: bool

    @field_validator("phase")
    @classmethod
    def _ph(cls, v):
        if v not in PHASES:
            raise ValueError("unknown phase")
        return v


@router.post("/patients/{patient_id}/diet-plans", status_code=201)
async def save_diet_plan(
    patient_id: int,
    body: DietPlanIn,
    actor: Actor = Depends(require_roles("clinician")),
    db: AsyncSession = Depends(get_db),
):
    await authorize_patient(db, actor, patient_id)
    if not body.attested:
        raise HTTPException(422, {"code": "attestation_required"})
    templates = (await db.execute(select(DietTemplate).where(DietTemplate.id.in_(body.template_ids)))).scalars().all()
    if len(templates) != len(set(body.template_ids)):
        raise HTTPException(422, "Unknown template id")
    if any(t.status != "approved" for t in templates):
        raise HTTPException(
            422, {"code": "template_not_approved", "message": "Only approved templates can be given to patients"}
        )
    snapshot = {
        "templates": [
            {
                "id": t.id,
                "key": t.key,
                "version": t.version,
                "title": t.title,
                "condition": t.condition,
                "content": t.content,
            }
            for t in templates
        ]
    }
    await lock_patient(db, patient_id)
    await db.execute(
        update(DietPlan).where(DietPlan.patient_id == patient_id, DietPlan.is_active.is_(True)).values(is_active=False)
    )
    data = body.model_dump(exclude={"attested"})
    p = DietPlan(patient_id=patient_id, content_snapshot=snapshot, created_by=actor.id, is_active=True, **data)
    db.add(p)
    await db.flush()
    await audit(
        db,
        actor,
        "save_diet_plan",
        "diet_plan",
        entity_id=p.id,
        patient_id=patient_id,
        details=f"templates={body.template_ids} fluid={body.fluid_limit_ml_per_day}",
    )
    await db.commit()
    return ser.diet_plan(p)


@router.get("/patients/{patient_id}/diet-plan")
async def get_diet_plan(
    patient_id: int, lang: str | None = None, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)
):
    """Active approved plan. With ?lang=, sections are resolved to that language
    (falling back to Hindi, then English) and marked with the language actually used."""
    p = await authorize_patient(db, actor, patient_id)
    plan = await db.scalar(select(DietPlan).where(DietPlan.patient_id == patient_id, DietPlan.is_active.is_(True)))
    if plan is None:
        return None
    out = ser.diet_plan(plan)
    want = lang or p.language
    resolved = []
    for t in plan.content_snapshot.get("templates", []):
        content = t["content"]
        used = want if want in content else ("hi" if want in ("gbm", "kfy") and "hi" in content else "en")
        resolved.append({"title": t["title"], "condition": t["condition"], "language": used, "sections": content[used]})
    out["resolved"] = resolved
    await audit_read(db, actor, patient_id, "diet_plan")
    await db.commit()
    return out
