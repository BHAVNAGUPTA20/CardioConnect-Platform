"""Module: home monitoring (BP, heart rate, SpO2, temperature, weight, respiratory rate,
blood glucose). Readings are classified only against a clinician-approved plan."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .. import serialize as ser
from ..common import audit, audit_read, count, create_alert, utcnow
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
from ..engines import vitals as ve
from ..models import MonitoringPlan, MonitoringThreshold, VitalReading
from .clinical import lock_patient

router = APIRouter(tags=["monitoring"])


class ThresholdIn(BaseModel):
    parameter: str
    alert_low: float | None = None
    alert_high: float | None = None
    urgent_low: float | None = None
    urgent_high: float | None = None
    window_days: int | None = None


class MonitoringPlanIn(BaseModel):
    frequency_instructions: str = Field("", max_length=4000)
    escalation_instructions: str = Field("", max_length=4000)
    guideline_ref: str = Field(min_length=1, max_length=2000)
    protocol_version: str = Field(min_length=1, max_length=60)
    approved_by: str = Field(min_length=1, max_length=200)
    approval_date: date
    thresholds: list[ThresholdIn] = Field(default_factory=list, max_length=20)
    attested: bool


async def active_monitoring(db: AsyncSession, patient_id: int):
    plan = await db.scalar(
        select(MonitoringPlan).where(MonitoringPlan.patient_id == patient_id, MonitoringPlan.is_active.is_(True))
    )
    if plan is None:
        return None, []
    th = (await db.execute(select(MonitoringThreshold).where(MonitoringThreshold.plan_id == plan.id))).scalars().all()
    return plan, list(th)


@router.get("/patients/{patient_id}/monitoring-plan")
async def get_monitoring_plan(
    patient_id: int, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)
):
    await authorize_patient(db, actor, patient_id)
    plan, th = await active_monitoring(db, patient_id)
    return ser.monitoring_plan(plan, th) if plan else None


@router.post("/patients/{patient_id}/monitoring-plans", status_code=201)
async def save_monitoring_plan(
    patient_id: int,
    body: MonitoringPlanIn,
    actor: Actor = Depends(require_roles("clinician")),
    db: AsyncSession = Depends(get_db),
):
    await authorize_patient(db, actor, patient_id)
    if not body.attested:
        raise HTTPException(422, {"code": "attestation_required"})
    problems = []
    seen = set()
    for t in body.thresholds:
        if t.parameter in seen:
            problems.append(f"{t.parameter}: listed twice.")
        seen.add(t.parameter)
        problems += ve.Threshold(**t.model_dump()).problems()
    if problems:
        raise HTTPException(422, {"code": "invalid_plan", "problems": problems})
    await lock_patient(db, patient_id)
    await db.execute(
        update(MonitoringPlan)
        .where(MonitoringPlan.patient_id == patient_id, MonitoringPlan.is_active.is_(True))
        .values(is_active=False)
    )
    plan = MonitoringPlan(
        patient_id=patient_id,
        created_by=actor.id,
        is_active=True,
        **body.model_dump(exclude={"thresholds", "attested"}),
    )
    db.add(plan)
    await db.flush()
    rows = [MonitoringThreshold(plan_id=plan.id, **t.model_dump()) for t in body.thresholds]
    db.add_all(rows)
    await db.flush()
    await audit(
        db,
        actor,
        "save_monitoring_plan",
        "monitoring_plan",
        entity_id=plan.id,
        patient_id=patient_id,
        details="; ".join(
            f"{t.parameter}[{t.alert_low},{t.alert_high},{t.urgent_low},{t.urgent_high}]" for t in body.thresholds
        )[:1800],
    )
    await db.commit()
    return ser.monitoring_plan(plan, rows)


class ReadingIn(BaseModel):
    parameter: str
    value: float
    value2: float | None = None
    unit: str | None = Field(None, max_length=12, description="Optional input unit (°F, lb, mmol/L are converted)")
    measured_at: datetime
    source: str | None = Field(None, description="Defaults from role; 'device' for device-generated values")
    device_model: str = Field("", max_length=120)
    device_id: str = Field("", max_length=120)
    context: str = Field("", max_length=40)


@router.post("/patients/{patient_id}/vitals", status_code=201)
async def submit_reading(
    patient_id: int,
    body: ReadingIn,
    idem: str | None = Depends(idempotency_key),
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
):
    ep = f"vitals:{patient_id}"
    if (prev := await idem_lookup(db, actor, idem, ep)) is not None:
        return prev
    await authorize_patient(db, actor, patient_id, write=True)
    if body.measured_at.tzinfo is None:
        raise HTTPException(422, "measured_at must include a time zone offset")
    if body.parameter not in ve.PARAMETERS:
        raise HTTPException(422, {"code": "invalid_reading", "problems": ["Unknown parameter."]})
    default_source = (
        {"patient": "patient_manual", "caregiver": "caregiver_manual", "clinician": "clinic"}[actor.role]
        if actor.role in ("patient", "caregiver", "clinician")
        else "clinic"
    )
    source = body.source or default_source
    if source == "device" and not body.device_model:
        raise HTTPException(
            422, {"code": "invalid_reading", "problems": ["device_model is required for device readings."]}
        )
    if source not in ("device", default_source):
        raise HTTPException(
            422, {"code": "invalid_reading", "problems": ["Source does not match the person entering it."]}
        )
    value = ve.to_canonical(body.parameter, body.value, body.unit)
    value2 = body.value2
    problems = ve.entry_problems(body.parameter, value, value2, source, body.measured_at, utcnow(), body.context)
    if problems:
        raise HTTPException(422, {"code": "invalid_reading", "problems": problems})
    plan, th = await active_monitoring(db, patient_id)
    thresholds = (
        None
        if plan is None
        else {
            t.parameter: ve.Threshold(
                parameter=t.parameter,
                alert_low=t.alert_low,
                alert_high=t.alert_high,
                urgent_low=t.urgent_low,
                urgent_high=t.urgent_high,
                window_days=t.window_days,
            )
            for t in th
        }
    )
    previous: list[tuple[datetime, float]] = []
    if body.parameter == "weight" and thresholds and "weight_gain" in thresholds:
        wd = thresholds["weight_gain"].window_days or 1
        rows = (
            await db.execute(
                select(VitalReading.measured_at, VitalReading.value).where(
                    VitalReading.patient_id == patient_id,
                    VitalReading.parameter == "weight",
                    VitalReading.measured_at >= body.measured_at - timedelta(days=wd),
                    VitalReading.measured_at < body.measured_at,
                )
            )
        ).all()
        previous = [(m, v) for m, v in rows]
    ev = ve.evaluate(body.parameter, value, value2, thresholds, body.measured_at, previous)
    r = VitalReading(
        patient_id=patient_id,
        parameter=body.parameter,
        value=value,
        value2=value2,
        unit=ve.PARAMETERS[body.parameter][0],
        measured_at=body.measured_at,
        source=source,
        device_model=body.device_model,
        device_id=body.device_id,
        context=body.context,
        entered_by=actor.id,
        classification=ev.classification,
        flags=ev.flags,
        plan_id=plan.id if plan else None,
        review_status="verified" if actor.role == "clinician" else "pending",
        reviewed_by=actor.name if actor.role == "clinician" else None,
        reviewed_at=utcnow() if actor.role == "clinician" else None,
    )
    db.add(r)
    await db.flush()
    if ev.classification in ("urgent", "attention") and actor.role != "clinician":
        await create_alert(
            db,
            actor,
            patient_id=patient_id,
            source_type="vital",
            source_id=r.id,
            severity="urgent" if ev.classification == "urgent" else "attention",
            summary=f"{body.parameter} {value}{'/' + str(value2) if value2 is not None else ''} "
            f"{ev.classification} [{','.join(ev.flags)}] source={source}",
        )
    out = {
        "reading": ser.vital(r),
        "evaluation": {
            "classification": ev.classification,
            "alert": ev.alert,
            "flags": ev.flags,
            "message_keys": ev.message_keys,
            "escalation_instructions": plan.escalation_instructions if plan else "",
        },
    }
    await idem_store(db, actor, idem, ep, out)
    await audit(
        db,
        actor,
        "submit_vital",
        "vital_reading",
        entity_id=r.id,
        patient_id=patient_id,
        details=f"{body.parameter} class={ev.classification} source={source} ruleset={ve.RULESET}",
    )
    await db.commit()
    return out


@router.get("/patients/{patient_id}/vitals")
async def list_readings(
    patient_id: int,
    parameter: str | None = Query(None),
    paging=Depends(page_params),
    since: datetime | None = None,
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
):
    limit, offset = paging
    await authorize_patient(db, actor, patient_id)
    stmt = select(VitalReading).where(VitalReading.patient_id == patient_id)
    if parameter:
        if parameter not in ve.PARAMETERS:
            raise HTTPException(422, "Unknown parameter")
        stmt = stmt.where(VitalReading.parameter == parameter)
    if since:
        stmt = stmt.where(VitalReading.measured_at >= since)
    total = await count(db, stmt)
    rows = (await db.execute(stmt.order_by(VitalReading.measured_at.desc()).limit(limit).offset(offset))).scalars()
    await audit_read(db, actor, patient_id, "vital_reading")
    await db.commit()
    return ser.page([ser.vital(r) for r in rows], total, limit, offset)


class VitalReviewIn(BaseModel):
    note: str = Field("", max_length=2000)


@router.post("/vitals/{reading_id}/review")
async def review_reading(
    reading_id: int,
    body: VitalReviewIn,
    actor: Actor = Depends(require_roles("clinician")),
    db: AsyncSession = Depends(get_db),
):
    r = await db.get(VitalReading, reading_id)
    if r is None:
        raise HTTPException(404, "Not found")
    await authorize_patient(db, actor, r.patient_id)
    r.review_status, r.reviewed_by, r.reviewed_at, r.review_note = "verified", actor.name, utcnow(), body.note
    await audit(db, actor, "review_vital", "vital_reading", entity_id=r.id, patient_id=r.patient_id)
    await db.commit()
    return ser.vital(r)


@router.get("/monitoring/parameters")
async def parameters():
    """Parameter catalogue for the app (units and entry plausibility ranges only)."""
    return {
        "parameters": {k: {"unit": u, "components": c} for k, (u, c) in ve.PARAMETERS.items()},
        "plausible": ve.PLAUSIBLE,
        "threshold_parameters": ve.THRESHOLD_PARAMETERS,
        "glucose_contexts": sorted(ve.GLUCOSE_CONTEXTS - {""}),
        "ruleset": ve.RULESET,
    }
