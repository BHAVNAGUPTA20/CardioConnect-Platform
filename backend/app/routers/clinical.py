"""INR plans and results, prescriptions, medicines, adherence, symptoms, documents."""

from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from .. import serialize as ser
from ..common import audit, audit_read, count, create_alert, today, utcnow
from ..config import get_settings
from ..db import get_db
from ..deps import (
    Actor,
    authorize_patient,
    current_actor,
    idem_lookup,
    idem_store,
    idempotency_key,
    page_params,
    require_roles,
)
from ..engines import inr as inr_engine
from ..engines import symptoms as sym_engine
from ..models import (
    AnticoagPrescription,
    Document,
    DoseLog,
    InrPlan,
    InrResult,
    Medication,
    Patient,
    SymptomReport,
)
from ..storage import load_document, save_document, sniff_mime

router = APIRouter(tags=["clinical"])

SOURCE_FOR_ROLE = {"patient": "patient_manual", "caregiver": "caregiver_manual", "clinician": "clinic"}


async def lock_patient(db: AsyncSession, patient_id: int) -> None:
    """Serialise plan/prescription changes for one patient (row lock)."""
    await db.execute(select(Patient.id).where(Patient.id == patient_id).with_for_update())


# ---------------------------------------------------------------------------
# INR plans
# ---------------------------------------------------------------------------


class PlanIn(BaseModel):
    anticoagulant: str = Field(min_length=1, max_length=80)
    target_inr: float
    lower_limit: float
    upper_limit: float
    critical_low: float | None = None
    critical_high: float | None = None
    repeat_instructions: str = Field(min_length=1, max_length=2000)
    next_test_date: date | None = None
    guideline_ref: str = Field(min_length=1, max_length=2000)
    protocol_version: str = Field(min_length=1, max_length=60)
    approved_by: str = Field(min_length=1, max_length=200)
    approval_date: date
    effective_from: date
    patient_instructions: str = Field("", max_length=4000)
    attested: bool = Field(description="Clinician attests the values come from the cited protocol")


def plan_view(p: InrPlan | None) -> inr_engine.PlanView | None:
    if p is None:
        return None
    return inr_engine.PlanView(
        target=p.target_inr,
        lower=p.lower_limit,
        upper=p.upper_limit,
        critical_low=p.critical_low,
        critical_high=p.critical_high,
        approved_by=p.approved_by,
        approval_date=p.approval_date,
        guideline_ref=p.guideline_ref,
        protocol_version=p.protocol_version,
        repeat_instructions=p.repeat_instructions,
        anticoagulant=p.anticoagulant,
        is_active=p.is_active,
        plan_id=p.id,
    )


async def active_plan(db: AsyncSession, patient_id: int) -> InrPlan | None:
    return await db.scalar(select(InrPlan).where(InrPlan.patient_id == patient_id, InrPlan.is_active.is_(True)))


@router.get("/patients/{patient_id}/inr-plan")
async def get_active_plan(patient_id: int, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    await authorize_patient(db, actor, patient_id)
    p = await active_plan(db, patient_id)
    return ser.inr_plan(p) if p else None


@router.get("/patients/{patient_id}/inr-plans")
async def list_plans(
    patient_id: int, actor: Actor = Depends(require_roles("clinician")), db: AsyncSession = Depends(get_db)
):
    await authorize_patient(db, actor, patient_id)
    rows = (
        await db.execute(select(InrPlan).where(InrPlan.patient_id == patient_id).order_by(InrPlan.id.desc()))
    ).scalars()
    return [ser.inr_plan(p) for p in rows]


@router.post("/patients/{patient_id}/inr-plans", status_code=201)
async def save_plan(
    patient_id: int,
    body: PlanIn,
    actor: Actor = Depends(require_roles("clinician")),
    db: AsyncSession = Depends(get_db),
):
    await authorize_patient(db, actor, patient_id)
    if not body.attested:
        raise HTTPException(422, {"code": "attestation_required", "problems": ["Attestation is required."]})
    view = inr_engine.PlanView(
        target=body.target_inr,
        lower=body.lower_limit,
        upper=body.upper_limit,
        critical_low=body.critical_low,
        critical_high=body.critical_high,
        approved_by=body.approved_by,
        approval_date=body.approval_date,
        guideline_ref=body.guideline_ref,
        protocol_version=body.protocol_version,
        repeat_instructions=body.repeat_instructions,
        anticoagulant=body.anticoagulant,
    )
    problems = view.problems()
    if problems:
        raise HTTPException(422, {"code": "invalid_plan", "problems": problems})
    await lock_patient(db, patient_id)
    await db.execute(
        update(InrPlan).where(InrPlan.patient_id == patient_id, InrPlan.is_active.is_(True)).values(is_active=False)
    )
    data = body.model_dump(exclude={"attested"})
    p = InrPlan(patient_id=patient_id, is_active=True, created_by=actor.id, **data)
    db.add(p)
    await db.flush()
    await audit(
        db,
        actor,
        "save_inr_plan",
        "inr_plan",
        entity_id=p.id,
        patient_id=patient_id,
        details=f"target={p.target_inr} range={p.lower_limit}-{p.upper_limit} critLow={p.critical_low} "
        f"critHigh={p.critical_high} protocol={p.protocol_version}",
    )
    await db.commit()
    return ser.inr_plan(p)


class ReasonIn(BaseModel):
    reason: str = Field(min_length=1, max_length=1000)


@router.post("/patients/{patient_id}/inr-plans/deactivate", status_code=204)
async def deactivate_plan(
    patient_id: int,
    body: ReasonIn,
    actor: Actor = Depends(require_roles("clinician")),
    db: AsyncSession = Depends(get_db),
):
    await authorize_patient(db, actor, patient_id)
    await db.execute(
        update(InrPlan).where(InrPlan.patient_id == patient_id, InrPlan.is_active.is_(True)).values(is_active=False)
    )
    await audit(db, actor, "deactivate_inr_plan", "inr_plan", patient_id=patient_id, details=body.reason[:200])
    await db.commit()


class NextDateIn(BaseModel):
    next_test_date: date


@router.put("/patients/{patient_id}/next-inr-date", status_code=204)
async def set_next_inr_date(
    patient_id: int,
    body: NextDateIn,
    actor: Actor = Depends(require_roles("clinician")),
    db: AsyncSession = Depends(get_db),
):
    await authorize_patient(db, actor, patient_id)
    await db.execute(
        update(InrPlan)
        .where(InrPlan.patient_id == patient_id, InrPlan.is_active.is_(True))
        .values(next_test_date=body.next_test_date)
    )
    await db.execute(
        update(AnticoagPrescription)
        .where(AnticoagPrescription.patient_id == patient_id, AnticoagPrescription.is_active.is_(True))
        .values(next_inr_date=body.next_test_date)
    )
    await audit(
        db, actor, "set_next_inr_date", "inr_plan", patient_id=patient_id, details=body.next_test_date.isoformat()
    )
    await db.commit()


# ---------------------------------------------------------------------------
# INR results
# ---------------------------------------------------------------------------


class InrIn(BaseModel):
    value: str = Field(min_length=1, max_length=16, description="As typed; Devanagari digits allowed")
    sample_date: date
    lab_name: str = Field("", max_length=200)
    document_id: int | None = None
    confirmed: bool = False


@router.get("/patients/{patient_id}/inr-results")
async def list_inr(
    patient_id: int,
    paging=Depends(page_params),
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
):
    limit, offset = paging
    await authorize_patient(db, actor, patient_id)
    stmt = select(InrResult).where(InrResult.patient_id == patient_id, InrResult.review_status != "rejected")
    total = await count(db, stmt)
    rows = (
        await db.execute(stmt.order_by(InrResult.sample_date.desc(), InrResult.id.desc()).limit(limit).offset(offset))
    ).scalars()
    await audit_read(db, actor, patient_id, "inr_result")
    await db.commit()
    return ser.page([ser.inr_result(r) for r in rows], total, limit, offset)


@router.post("/patients/{patient_id}/inr-results")
async def submit_inr(
    patient_id: int,
    body: InrIn,
    response: Response,
    idem: str | None = Depends(idempotency_key),
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
):
    """Returns 201 with the saved result and its evaluation, or 200 with
    {check: {error | needs_confirmation}} when nothing was saved."""
    ep = f"inr:{patient_id}"
    if (prev := await idem_lookup(db, actor, idem, ep)) is not None:
        response.status_code = 201
        return prev
    await authorize_patient(db, actor, patient_id, write=True)
    existing = (
        await db.execute(
            select(InrResult.sample_date, InrResult.value).where(
                InrResult.patient_id == patient_id,
                InrResult.review_status != "rejected",
                InrResult.sample_date == body.sample_date,
            )
        )
    ).all()
    value, error, needs_confirm = inr_engine.check_entry(
        body.value, body.sample_date, today(), [(d, v) for d, v in existing]
    )
    if error:
        return {"check": {"value": value, "error": error, "needs_confirmation": False}}
    if needs_confirm and not body.confirmed:
        return {"check": {"value": value, "error": None, "needs_confirmation": True}}
    if body.document_id is not None:
        doc = await db.get(Document, body.document_id)
        if doc is None or doc.patient_id != patient_id:
            raise HTTPException(422, "document_id does not belong to this patient")
    plan = await active_plan(db, patient_id)
    ev = inr_engine.evaluate(value, plan_view(plan))
    r = InrResult(
        patient_id=patient_id,
        value=value,
        sample_date=body.sample_date,
        lab_name=body.lab_name.strip(),
        source=SOURCE_FOR_ROLE[actor.role],
        entered_by=actor.id,
        document_id=body.document_id,
        classification=ev.classification,
        plan_id=ev.plan_id,
        plan_lower=ev.lower,
        plan_upper=ev.upper,
        ruleset=inr_engine.RULESET,
        review_status=inr_engine.initial_review_status(actor.role),
        reviewed_by=actor.name if actor.role == "clinician" else None,
        reviewed_at=utcnow() if actor.role == "clinician" else None,
    )
    db.add(r)
    await db.flush()
    if ev.alert in ("urgent", "contactToday") and actor.role != "clinician":
        await create_alert(
            db,
            actor,
            patient_id=patient_id,
            source_type="inr",
            source_id=r.id,
            severity="urgent" if ev.alert == "urgent" else "attention",
            summary=f"INR {value:.1f} {ev.classification} (range {ev.lower}-{ev.upper})",
        )
    out = {
        "check": {"value": value, "error": None, "needs_confirmation": False},
        "result": ser.inr_result(r),
        "evaluation": {
            "classification": ev.classification,
            "alert": ev.alert,
            "message_keys": ev.message_keys,
            "lower": ev.lower,
            "upper": ev.upper,
            "plan_id": ev.plan_id,
        },
    }
    await idem_store(db, actor, idem, ep, out)
    await audit(
        db,
        actor,
        "submit_inr",
        "inr_result",
        entity_id=r.id,
        patient_id=patient_id,
        details=f"value={value} class={ev.classification} plan={ev.plan_id} ruleset={inr_engine.RULESET}",
    )
    await db.commit()
    response.status_code = 201
    return out


class ReviewIn(BaseModel):
    status: str = Field(pattern="^(verified|rejected)$")
    note: str = Field("", max_length=2000)


@router.post("/inr-results/{result_id}/review")
async def review_inr(
    result_id: int,
    body: ReviewIn,
    actor: Actor = Depends(require_roles("clinician")),
    db: AsyncSession = Depends(get_db),
):
    r = await db.get(InrResult, result_id)
    if r is None:
        raise HTTPException(404, "Not found")
    await authorize_patient(db, actor, r.patient_id)
    r.review_status, r.reviewed_by, r.reviewed_at, r.review_note = body.status, actor.name, utcnow(), body.note
    await audit(db, actor, "review_inr", "inr_result", entity_id=r.id, patient_id=r.patient_id, details=body.status)
    await db.commit()
    return ser.inr_result(r)


# ---------------------------------------------------------------------------
# Anticoagulant prescription (clinician only; patients read-only)
# ---------------------------------------------------------------------------


class RxIn(BaseModel):
    drug: str = Field(min_length=1, max_length=80)
    tablet_strength: str = Field("", max_length=80)
    weekly_dose_mg: list[float] = Field(min_length=7, max_length=7)
    effective_from: date
    next_inr_date: date | None = None
    instructions: str = Field("", max_length=4000)
    prescribed_by: str = Field(min_length=1, max_length=200)
    attested: bool

    @field_validator("weekly_dose_mg")
    @classmethod
    def _doses(cls, v: list[float]) -> list[float]:
        if any(d < 0 or d > 30 for d in v):
            raise ValueError("each daily dose must be between 0 and 30 mg")
        return v


@router.get("/patients/{patient_id}/prescriptions")
async def list_rx(patient_id: int, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    await authorize_patient(db, actor, patient_id)
    rows = (
        await db.execute(
            select(AnticoagPrescription)
            .where(AnticoagPrescription.patient_id == patient_id)
            .order_by(AnticoagPrescription.id.desc())
            .limit(100)
        )
    ).scalars()
    return [ser.prescription(r) for r in rows]


@router.post("/patients/{patient_id}/prescriptions", status_code=201)
async def save_rx(
    patient_id: int, body: RxIn, actor: Actor = Depends(require_roles("clinician")), db: AsyncSession = Depends(get_db)
):
    await authorize_patient(db, actor, patient_id)
    if not body.attested:
        raise HTTPException(422, {"code": "attestation_required"})
    await lock_patient(db, patient_id)
    await db.execute(
        update(AnticoagPrescription)
        .where(AnticoagPrescription.patient_id == patient_id, AnticoagPrescription.is_active.is_(True))
        .values(is_active=False)
    )
    r = AnticoagPrescription(
        patient_id=patient_id, is_active=True, created_by=actor.id, **body.model_dump(exclude={"attested"})
    )
    db.add(r)
    if body.next_inr_date:
        await db.execute(
            update(InrPlan)
            .where(InrPlan.patient_id == patient_id, InrPlan.is_active.is_(True))
            .values(next_test_date=body.next_inr_date)
        )
    await db.flush()
    await audit(
        db,
        actor,
        "save_prescription",
        "anticoag_prescription",
        entity_id=r.id,
        patient_id=patient_id,
        details=f"{r.drug} weekly={'/'.join(str(d) for d in r.weekly_dose_mg)} by={r.prescribed_by}",
    )
    await db.commit()
    return ser.prescription(r)


# ---------------------------------------------------------------------------
# Medicines and adherence
# ---------------------------------------------------------------------------


class MedIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    dose: str = Field("", max_length=80)
    frequency: str = Field("", max_length=80)
    timing: str = Field("", max_length=80)
    instructions: str = Field("", max_length=2000)
    is_anticoagulant: bool = False
    is_active: bool = True
    reminder_times: list[str] = Field(default_factory=list, max_length=8)

    @field_validator("reminder_times")
    @classmethod
    def _times(cls, v: list[str]) -> list[str]:
        import re

        for t in v:
            if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
                raise ValueError(f"reminder time {t} must be HH:mm")
        return v


@router.get("/patients/{patient_id}/medications")
async def list_meds(
    patient_id: int, active_only: bool = True, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)
):
    await authorize_patient(db, actor, patient_id)
    stmt = select(Medication).where(Medication.patient_id == patient_id)
    if active_only:
        stmt = stmt.where(Medication.is_active.is_(True))
    rows = (await db.execute(stmt.order_by(Medication.is_anticoagulant.desc(), Medication.name))).scalars()
    return [ser.medication(m) for m in rows]


@router.post("/patients/{patient_id}/medications", status_code=201)
async def add_med(
    patient_id: int, body: MedIn, actor: Actor = Depends(require_roles("clinician")), db: AsyncSession = Depends(get_db)
):
    await authorize_patient(db, actor, patient_id)
    m = Medication(patient_id=patient_id, prescribed_by=actor.name, **body.model_dump())
    db.add(m)
    await db.flush()
    await audit(
        db, actor, "add_medication", "medication", entity_id=m.id, patient_id=patient_id, details=f"{m.name} {m.dose}"
    )
    await db.commit()
    return ser.medication(m)


@router.put("/medications/{med_id}")
async def update_med(
    med_id: int, body: MedIn, actor: Actor = Depends(require_roles("clinician")), db: AsyncSession = Depends(get_db)
):
    m = await db.get(Medication, med_id)
    if m is None:
        raise HTTPException(404, "Not found")
    await authorize_patient(db, actor, m.patient_id)
    for k, v in body.model_dump().items():
        setattr(m, k, v)
    m.prescribed_by, m.updated_at = actor.name, utcnow()
    await audit(
        db,
        actor,
        "update_medication",
        "medication",
        entity_id=m.id,
        patient_id=m.patient_id,
        details=f"{m.name} {m.dose} active={m.is_active}",
    )
    await db.commit()
    return ser.medication(m)


class DoseIn(BaseModel):
    medication_id: int
    day: date
    taken: bool
    note: str = Field("", max_length=500)


@router.post("/patients/{patient_id}/dose-logs", status_code=201)
async def log_dose(
    patient_id: int, body: DoseIn, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)
):
    if actor.role not in ("patient", "caregiver"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Adherence is patient-reported")
    await authorize_patient(db, actor, patient_id, write=True)
    m = await db.get(Medication, body.medication_id)
    if m is None or m.patient_id != patient_id:
        raise HTTPException(404, "Medication not found")
    if body.day > today() or body.day < today() - timedelta(days=14):
        raise HTTPException(422, "Dose day must be within the last 14 days")
    stmt = pg_insert(DoseLog).values(
        patient_id=patient_id, medication_id=m.id, day=body.day, taken=body.taken, note=body.note, recorded_by=actor.id
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=["medication_id", "day"],
        set_={"taken": body.taken, "note": body.note, "recorded_by": actor.id, "recorded_at": utcnow()},
    )
    await db.execute(stmt)
    await audit(
        db,
        actor,
        "log_dose",
        "dose_log",
        entity_id=m.id,
        patient_id=patient_id,
        details=f"{body.day.isoformat()} taken={body.taken}",
    )
    await db.commit()
    return {"ok": True}


@router.get("/patients/{patient_id}/dose-logs")
async def list_dose_logs(
    patient_id: int,
    since: date | None = None,
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
):
    await authorize_patient(db, actor, patient_id)
    stmt = select(DoseLog).where(DoseLog.patient_id == patient_id)
    if since:
        stmt = stmt.where(DoseLog.day >= since)
    rows = (await db.execute(stmt.order_by(DoseLog.day.desc()).limit(500))).scalars()
    return [ser.dose_log(r) for r in rows]


# ---------------------------------------------------------------------------
# Symptoms
# ---------------------------------------------------------------------------


class SymptomIn(BaseModel):
    answers: dict[str, dict[str, bool]]
    free_text: str = Field("", max_length=4000)
    free_text_language: str = Field("", pattern="^(en|hi|gbm|kfy|)$")

    @field_validator("answers")
    @classmethod
    def _answers(cls, v: dict) -> dict:
        unknown = set(v) - set(sym_engine.SYMPTOMS)
        if unknown:
            raise ValueError(f"unknown symptoms {sorted(unknown)}")
        return v


@router.post("/patients/{patient_id}/symptoms", status_code=201)
async def submit_symptoms(
    patient_id: int,
    body: SymptomIn,
    idem: str | None = Depends(idempotency_key),
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
):
    ep = f"symptoms:{patient_id}"
    if (prev := await idem_lookup(db, actor, idem, ep)) is not None:
        return prev
    await authorize_patient(db, actor, patient_id, write=True)
    a = sym_engine.assess(body.answers)
    r = SymptomReport(
        patient_id=patient_id,
        answers=body.answers,
        level=a.level,
        triggered_rules=[x[0] for x in a.rules],
        ruleset_version=sym_engine.RULESET,
        free_text=body.free_text,
        free_text_language=body.free_text_language,
        submitted_by=actor.id,
        review_status="verified" if a.level == "none" else "pending",
    )
    db.add(r)
    await db.flush()
    if a.level in ("emergency", "sameDay"):
        await create_alert(
            db,
            actor,
            patient_id=patient_id,
            source_type="symptom",
            source_id=r.id,
            severity="urgent" if a.level == "emergency" else "attention",
            summary=f"Symptoms {a.level}: rules {','.join(r.triggered_rules)}",
        )
    out = {
        "report": ser.symptom(r),
        "assessment": {"level": a.level, "rules": [x[0] for x in a.rules], "message_keys": a.message_keys},
    }
    await idem_store(db, actor, idem, ep, out)
    await audit(
        db,
        actor,
        "submit_symptoms",
        "symptom_report",
        entity_id=r.id,
        patient_id=patient_id,
        details=f"level={a.level} rules={','.join(r.triggered_rules)} ruleset={sym_engine.RULESET}",
    )
    await db.commit()
    return out


@router.get("/patients/{patient_id}/symptoms")
async def list_symptoms(
    patient_id: int,
    paging=Depends(page_params),
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
):
    limit, offset = paging
    await authorize_patient(db, actor, patient_id)
    stmt = select(SymptomReport).where(SymptomReport.patient_id == patient_id)
    total = await count(db, stmt)
    rows = (await db.execute(stmt.order_by(SymptomReport.submitted_at.desc()).limit(limit).offset(offset))).scalars()
    await audit_read(db, actor, patient_id, "symptom_report")
    await db.commit()
    return ser.page([ser.symptom(r) for r in rows], total, limit, offset)


class NoteReviewIn(BaseModel):
    note: str = Field("", max_length=2000)


@router.post("/symptoms/{report_id}/review")
async def review_symptoms(
    report_id: int,
    body: NoteReviewIn,
    actor: Actor = Depends(require_roles("clinician")),
    db: AsyncSession = Depends(get_db),
):
    r = await db.get(SymptomReport, report_id)
    if r is None:
        raise HTTPException(404, "Not found")
    await authorize_patient(db, actor, r.patient_id)
    r.review_status, r.clinician_note, r.reviewed_by = "verified", body.note, actor.name
    await audit(db, actor, "review_symptoms", "symptom_report", entity_id=r.id, patient_id=r.patient_id)
    await db.commit()
    return ser.symptom(r)


# ---------------------------------------------------------------------------
# Documents (encrypted at rest)
# ---------------------------------------------------------------------------

DOC_TYPES = {
    "ecgImage",
    "ecgPdf",
    "echo",
    "cbc",
    "haemoglobin",
    "platelets",
    "creatinine",
    "electrolytes",
    "lft",
    "inrReport",
    "otherLab",
    "otherDocument",
}


@router.post("/patients/{patient_id}/documents", status_code=201)
async def upload_document(
    patient_id: int,
    file: UploadFile = File(...),
    doc_type: str = Form(...),
    investigation_date: date = Form(...),
    notes: str = Form(""),
    idem: str | None = Depends(idempotency_key),
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
):
    ep = f"documents:{patient_id}"
    if (prev := await idem_lookup(db, actor, idem, ep)) is not None:
        return prev
    await authorize_patient(db, actor, patient_id, write=True)
    if doc_type not in DOC_TYPES:
        raise HTTPException(422, "Unknown document type")
    if investigation_date > today():
        raise HTTPException(422, "Investigation date cannot be in the future")
    limit = get_settings().max_upload_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) == 0:
        raise HTTPException(422, {"code": "upload.err.empty"})
    if len(data) > limit:
        raise HTTPException(413, {"code": "upload.err.size"})
    mime = sniff_mime(data)
    if mime is None:
        raise HTTPException(415, {"code": "upload.err.type"})
    key, kid, wrapped, digest = save_document(data, patient_id)
    d = Document(
        patient_id=patient_id,
        doc_type=doc_type,
        investigation_date=investigation_date,
        uploaded_by=actor.id,
        storage_key=key,
        mime_type=mime,
        size_bytes=len(data),
        sha256=digest,
        key_id=kid,
        wrapped_key=wrapped,
        notes=notes[:2000],
    )
    db.add(d)
    await db.flush()
    out = ser.document(d)
    await idem_store(db, actor, idem, ep, out)
    await audit(
        db,
        actor,
        "upload_document",
        "document",
        entity_id=d.id,
        patient_id=patient_id,
        details=f"{doc_type} {mime} {len(data)}B",
    )
    await db.commit()
    return out


@router.get("/patients/{patient_id}/documents")
async def list_documents(
    patient_id: int,
    paging=Depends(page_params),
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
):
    limit, offset = paging
    await authorize_patient(db, actor, patient_id)
    stmt = select(Document).where(Document.patient_id == patient_id)
    total = await count(db, stmt)
    rows = (
        await db.execute(
            stmt.order_by(Document.investigation_date.desc(), Document.id.desc()).limit(limit).offset(offset)
        )
    ).scalars()
    return ser.page([ser.document(d) for d in rows], total, limit, offset)


@router.get("/documents/{doc_id}/content")
async def document_content(doc_id: int, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    d = await db.get(Document, doc_id)
    if d is None:
        raise HTTPException(404, "Not found")
    await authorize_patient(db, actor, d.patient_id)
    data = load_document(d.storage_key, d.key_id, d.wrapped_key, d.patient_id)
    await audit(db, actor, "open_document", "document", entity_id=d.id, patient_id=d.patient_id)
    await db.commit()
    return Response(
        content=data,
        media_type=d.mime_type,
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": f'inline; filename="doc-{d.id}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


class DocReviewIn(BaseModel):
    comment: str = Field("", max_length=2000)


@router.post("/documents/{doc_id}/review")
async def review_document(
    doc_id: int,
    body: DocReviewIn,
    actor: Actor = Depends(require_roles("clinician")),
    db: AsyncSession = Depends(get_db),
):
    d = await db.get(Document, doc_id)
    if d is None:
        raise HTTPException(404, "Not found")
    await authorize_patient(db, actor, d.patient_id)
    d.review_status, d.clinician_comment, d.reviewed_by, d.reviewed_at = "verified", body.comment, actor.name, utcnow()
    await audit(db, actor, "review_document", "document", entity_id=d.id, patient_id=d.patient_id)
    await db.commit()
    return ser.document(d)
