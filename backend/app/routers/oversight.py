"""Clinician oversight: escalation alerts, dashboard. Governance: audit, incidents,
protocol notes."""

from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import serialize as ser
from ..audit import verify_all, verify_stream
from ..common import audit, count, today, utcnow
from ..config import get_settings
from ..db import get_db
from ..deps import Actor, authorize_patient, page_params, require_roles
from ..models import (
    Alert,
    AuditLog,
    CareTeam,
    Document,
    InrPlan,
    InrResult,
    Message,
    Patient,
    ProtocolNote,
    SecurityIncident,
    SurgicalProfile,
    SymptomReport,
    VitalReading,
)

router = APIRouter(tags=["oversight"])


def team_ids(actor: Actor):
    return select(CareTeam.patient_id).where(CareTeam.user_id == actor.id, CareTeam.active.is_(True))


# ---------------------------------------------------------------------------
# Alerts (escalation workflow)
# ---------------------------------------------------------------------------


@router.get("/alerts")
async def list_alerts(
    status: str = Query("open", pattern="^(open|acknowledged|resolved|active)$"),
    paging=Depends(page_params),
    actor: Actor = Depends(require_roles("clinician")),
    db: AsyncSession = Depends(get_db),
):
    limit, offset = paging
    stmt = (
        select(Alert, Patient.name)
        .join(Patient, Patient.id == Alert.patient_id)
        .where(Alert.patient_id.in_(team_ids(actor)))
    )
    stmt = stmt.where(Alert.status.in_(["open", "acknowledged"]) if status == "active" else Alert.status == status)
    total = await count(db, stmt)
    sla = timedelta(minutes=get_settings().alert_ack_sla_minutes)
    rows = (await db.execute(stmt.order_by(Alert.severity.desc(), Alert.created_at).limit(limit).offset(offset))).all()
    items = []
    for a, name in rows:
        d = ser.alert(a, overdue=a.status == "open" and utcnow() - a.created_at > sla)
        d["patient_name"] = name
        items.append(d)
    return ser.page(items, total, limit, offset)


class AlertActionIn(BaseModel):
    note: str = Field("", max_length=2000)


async def _alert(db: AsyncSession, actor: Actor, alert_id: int) -> Alert:
    a = await db.get(Alert, alert_id, with_for_update=True)
    if a is None:
        raise HTTPException(404, "Not found")
    await authorize_patient(db, actor, a.patient_id)
    return a


@router.post("/alerts/{alert_id}/acknowledge")
async def acknowledge(
    alert_id: int,
    body: AlertActionIn,
    actor: Actor = Depends(require_roles("clinician")),
    db: AsyncSession = Depends(get_db),
):
    a = await _alert(db, actor, alert_id)
    if a.status != "open":
        raise HTTPException(409, f"Alert already {a.status}")
    a.status, a.acknowledged_by, a.acknowledged_at = "acknowledged", actor.name, utcnow()
    if body.note:
        a.resolution_note = body.note
    await audit(db, actor, "alert_acknowledged", "alert", entity_id=a.id, patient_id=a.patient_id)
    await db.commit()
    return ser.alert(a)


@router.post("/alerts/{alert_id}/resolve")
async def resolve(
    alert_id: int,
    body: AlertActionIn,
    actor: Actor = Depends(require_roles("clinician")),
    db: AsyncSession = Depends(get_db),
):
    a = await _alert(db, actor, alert_id)
    if a.status == "resolved":
        raise HTTPException(409, "Alert already resolved")
    if not body.note.strip():
        raise HTTPException(422, "A resolution note is required (what was done)")
    now = utcnow()
    if a.acknowledged_at is None:
        a.acknowledged_by, a.acknowledged_at = actor.name, now
    a.status, a.resolved_by, a.resolved_at, a.resolution_note = "resolved", actor.name, now, body.note
    await audit(db, actor, "alert_resolved", "alert", entity_id=a.id, patient_id=a.patient_id)
    await db.commit()
    return ser.alert(a)


# ---------------------------------------------------------------------------
# Dashboard (care-team scoped)
# ---------------------------------------------------------------------------


def _flag(item: dict, pid: int, name: str) -> dict:
    return {"item": item, "patient_id": pid, "patient_name": name}


@router.get("/dashboard")
async def dashboard(actor: Actor = Depends(require_roles("clinician")), db: AsyncSession = Depends(get_db)):
    team = team_ids(actor)
    patients = {
        p.id: p
        for p in (await db.execute(select(Patient).where(Patient.id.in_(team), Patient.erased_at.is_(None)))).scalars()
    }
    name = {pid: p.name for pid, p in patients.items()}
    profiles = {
        sp.patient_id: sp
        for sp in (await db.execute(select(SurgicalProfile).where(SurgicalProfile.patient_id.in_(team)))).scalars()
    }
    plans = {
        pl.patient_id: pl
        for pl in (
            await db.execute(select(InrPlan).where(InrPlan.patient_id.in_(team), InrPlan.is_active.is_(True)))
        ).scalars()
    }

    by_proc: dict[str, int] = {}
    for sp in profiles.values():
        by_proc[sp.procedure] = by_proc.get(sp.procedure, 0) + 1

    pending_inr = (
        (
            await db.execute(
                select(InrResult)
                .where(InrResult.patient_id.in_(team), InrResult.review_status == "pending")
                .order_by(InrResult.sample_date.desc())
                .limit(500)
            )
        )
        .scalars()
        .all()
    )

    def inr_where(*classes):
        return [
            _flag(ser.inr_result(r), r.patient_id, name.get(r.patient_id, ""))
            for r in pending_inr
            if not classes or r.classification in classes
        ]

    missing = [
        _flag(ser.profile(profiles[pid]) if pid in profiles else None, pid, name[pid])
        for pid in patients
        if (profiles[pid].anticoag_decision if pid in profiles else "undecided") != "notIndicated" and pid not in plans
    ]

    overdue = []
    t = today()
    for pid, pl in plans.items():
        if pl.next_test_date and t > pl.next_test_date:
            after = await db.scalar(
                select(func.count())
                .select_from(InrResult)
                .where(InrResult.patient_id == pid, InrResult.sample_date >= pl.next_test_date)
            )
            if not after:
                overdue.append(_flag({"due": pl.next_test_date.isoformat()}, pid, name.get(pid, "")))

    sym = (
        await db.execute(
            select(SymptomReport)
            .where(
                SymptomReport.patient_id.in_(team),
                SymptomReport.review_status == "pending",
                SymptomReport.level != "none",
            )
            .order_by(SymptomReport.submitted_at.desc())
            .limit(200)
        )
    ).scalars()
    docs = (
        await db.execute(
            select(Document)
            .where(Document.patient_id.in_(team), Document.review_status == "pending")
            .order_by(Document.uploaded_at.desc())
            .limit(200)
        )
    ).scalars()
    msgs = (
        await db.execute(
            select(Message)
            .where(Message.patient_id.in_(team), Message.reply == "")
            .order_by(Message.created_at.desc())
            .limit(200)
        )
    ).scalars()
    vitals_pending = (
        await db.execute(
            select(VitalReading)
            .where(
                VitalReading.patient_id.in_(team),
                VitalReading.review_status == "pending",
                VitalReading.classification.in_(["urgent", "attention", "noPlan", "notMonitored"]),
            )
            .order_by(VitalReading.measured_at.desc())
            .limit(200)
        )
    ).scalars()
    sla = timedelta(minutes=get_settings().alert_ack_sla_minutes)
    alerts = (
        (
            await db.execute(
                select(Alert)
                .where(Alert.patient_id.in_(team), Alert.status.in_(["open", "acknowledged"]))
                .order_by(Alert.created_at)
                .limit(500)
            )
        )
        .scalars()
        .all()
    )
    from ..models import Appointment

    upcoming = (
        await db.execute(
            select(Appointment)
            .where(
                Appointment.patient_id.in_(team),
                Appointment.date_time >= utcnow(),
                Appointment.date_time < utcnow() + timedelta(days=15),
            )
            .order_by(Appointment.date_time)
        )
    ).scalars()

    await audit(db, actor, "view_dashboard", "dashboard", details=f"patients={len(patients)}")
    await db.commit()
    return {
        "total_patients": len(patients),
        "by_procedure": by_proc,
        "mechanical_valve": [
            _flag(ser.profile(sp), sp.patient_id, name.get(sp.patient_id, ""))
            for sp in profiles.values()
            if sp.prosthesis_kind == "mechanical"
        ],
        "missing_plan": missing,
        "below_range": inr_where("belowRange"),
        "above_range": inr_where("aboveRange"),
        "critical": inr_where("criticalHigh", "criticalLow"),
        "awaiting_verification": inr_where(),
        "pending_reports": [_flag(ser.document(d), d.patient_id, name.get(d.patient_id, "")) for d in docs],
        "symptoms_attention": [_flag(ser.symptom(s), s.patient_id, name.get(s.patient_id, "")) for s in sym],
        "overdue_inr": overdue,
        "upcoming": [_flag(ser.appointment(a), a.patient_id, name.get(a.patient_id, "")) for a in upcoming],
        "open_messages": [_flag(ser.message(m), m.patient_id, name.get(m.patient_id, "")) for m in msgs],
        "vitals_attention": [_flag(ser.vital(v), v.patient_id, name.get(v.patient_id, "")) for v in vitals_pending],
        "alerts": [
            dict(
                _flag(
                    ser.alert(a, a.status == "open" and utcnow() - a.created_at > sla),
                    a.patient_id,
                    name.get(a.patient_id, ""),
                )
            )
            for a in alerts
        ],
        "open_privacy_requests": [],
    }


# ---------------------------------------------------------------------------
# Audit, incidents, protocol notes
# ---------------------------------------------------------------------------


@router.get("/audit")
async def list_audit(
    patient_id: int | None = None,
    paging=Depends(page_params),
    actor: Actor = Depends(require_roles("admin", "clinician")),
    db: AsyncSession = Depends(get_db),
):
    limit, offset = paging
    stmt = select(AuditLog)
    if actor.role == "clinician":
        if patient_id is None:
            raise HTTPException(403, "Clinicians may view the audit trail of their own patients only")
        await authorize_patient(db, actor, patient_id)
    if patient_id is not None:
        stmt = stmt.where(AuditLog.patient_id == patient_id)
    total = await count(db, stmt)
    rows = (await db.execute(stmt.order_by(AuditLog.id.desc()).limit(limit).offset(offset))).scalars()
    return ser.page([ser.audit(r) for r in rows], total, limit, offset)


@router.get("/audit/verify")
async def verify(
    stream: str | None = None, actor: Actor = Depends(require_roles("admin")), db: AsyncSession = Depends(get_db)
):
    if stream:
        bad = await verify_stream(db, stream)
        broken = {stream: bad} if bad is not None else {}
    else:
        broken = await verify_all(db)
    await audit(db, actor, "verify_audit", "audit", details=f"broken={len(broken)}")
    await db.commit()
    return {"intact": not broken, "broken": broken}


class IncidentIn(BaseModel):
    detected_at: datetime
    description: str = Field(min_length=3, max_length=8000)
    severity: str = Field(pattern="^(low|medium|high)$")
    actions_taken: str = Field("", max_length=8000)


@router.post("/incidents", status_code=201)
async def record_incident(
    body: IncidentIn, actor: Actor = Depends(require_roles("admin", "clinician")), db: AsyncSession = Depends(get_db)
):
    i = SecurityIncident(reported_by=actor.name, **body.model_dump())
    db.add(i)
    await db.flush()
    await audit(db, actor, "record_incident", "security_incident", entity_id=i.id, details=body.severity)
    await db.commit()
    return ser.incident(i)


@router.get("/incidents")
async def list_incidents(actor: Actor = Depends(require_roles("admin")), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(SecurityIncident).order_by(SecurityIncident.detected_at.desc()))).scalars()
    return [ser.incident(i) for i in rows]


class ProtocolNoteIn(BaseModel):
    note: str = Field(min_length=1, max_length=10000)
    version: str = Field(min_length=1, max_length=30)


@router.get("/protocol-notes/{category}")
async def get_protocol_note(
    category: str, actor: Actor = Depends(require_roles("clinician", "admin")), db: AsyncSession = Depends(get_db)
):
    n = await db.scalar(
        select(ProtocolNote).where(ProtocolNote.category == category).order_by(ProtocolNote.id.desc()).limit(1)
    )
    return ser.protocol_note(n) if n else None


@router.put("/protocol-notes/{category}")
async def put_protocol_note(
    category: str,
    body: ProtocolNoteIn,
    actor: Actor = Depends(require_roles("clinician")),
    db: AsyncSession = Depends(get_db),
):
    n = ProtocolNote(category=category[:40], note=body.note, version=body.version, edited_by=actor.name)
    db.add(n)
    await db.flush()
    await audit(db, actor, "save_protocol_note", "protocol_note", entity_id=n.id, details=f"{category} v{body.version}")
    await db.commit()
    return ser.protocol_note(n)
