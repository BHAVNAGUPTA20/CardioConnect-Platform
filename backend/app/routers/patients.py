"""Patients: registration, profile, care team, caregivers, consent, privacy rights,
notes, appointments, messages and the summary used by the patient home screen."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .. import serialize as ser
from ..common import audit, audit_read, count, today, utcnow
from ..db import get_db
from ..deps import (
    Actor,
    authorize_patient,
    current_actor,
    idem_lookup,
    idem_store,
    idempotency_key,
    latest_consent,
    page_params,
    require_roles,
)
from ..models import (
    AnticoagPrescription,
    Appointment,
    CaregiverLink,
    CareTeam,
    ClinicalNote,
    Consent,
    DietPlan,
    Document,
    InrPlan,
    InrResult,
    Message,
    MonitoringPlan,
    Patient,
    PrivacyRequest,
    RefreshToken,
    SurgicalProfile,
    SymptomReport,
    User,
    VitalReading,
)
from ..security import new_patient_code
from .auth import issue_activation_code

router = APIRouter(tags=["patients"])

NOTICE_VERSION = "PN-2.0-draft"
CONSENT_PURPOSES = {"coreCare", "reminders", "caregiverAccess", "deidentifiedQuality"}
LANGS = {"en", "hi", "gbm", "kfy"}
PROCEDURES = {
    "mechanicalValveReplacement",
    "biologicalValveReplacement",
    "mitralValveRepair",
    "aorticValveRepair",
    "tricuspidValveSurgery",
    "cabg",
    "combinedValveCabg",
    "aorticSurgery",
    "otherCardiacSurgery",
}


class ProfileIn(BaseModel):
    surgery_date: date
    discharge_date: date | None = None
    primary_diagnosis: str = Field("", max_length=2000)
    procedure: str
    procedure_details: str = Field("", max_length=2000)
    valve_position: str = Field("notApplicable", pattern="^(aortic|mitral|tricuspid|pulmonary|multiple|notApplicable)$")
    prosthesis_kind: str = Field("none", pattern="^(mechanical|biological|repairRing|none)$")
    prosthesis_model: str = Field("", max_length=200)
    risk_factors: str = Field("", max_length=2000)
    af_status: str = Field("unknown", pattern="^(none|paroxysmal|persistent|permanent|unknown)$")
    previous_te: bool = False
    other_anticoag_indication: str = Field("", max_length=2000)
    anticoag_decision: str = Field("undecided", pattern="^(indicated|notIndicated|undecided)$")
    treating_clinician: str = Field("", max_length=200)
    diabetes: bool = False
    renal_disease: bool = False

    @field_validator("procedure")
    @classmethod
    def _proc(cls, v: str) -> str:
        if v not in PROCEDURES:
            raise ValueError("unknown procedure")
        return v


class CaregiverIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    phone: str = Field(pattern=r"^[6-9]\d{9}$")
    relationship: str = Field("", max_length=60)


class RegisterIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    dob: date
    sex: str = Field(pattern="^(female|male|other)$")
    mobile: str = Field(pattern=r"^[6-9]\d{9}$")
    district: str = Field("", max_length=100)
    pin_code: str = Field("", pattern=r"^(\d{6})?$")
    language: str = "hi"
    emergency_contact_name: str = Field("", max_length=200)
    emergency_contact_phone: str = Field("", pattern=r"^([6-9]\d{9})?$")
    hospital_ref: str = Field("", max_length=50)
    profile: ProfileIn
    consents: dict[str, bool]
    caregiver: CaregiverIn | None = None
    is_synthetic: bool = False

    @field_validator("language")
    @classmethod
    def _lang(cls, v: str) -> str:
        if v not in LANGS:
            raise ValueError("unsupported language")
        return v

    @field_validator("consents")
    @classmethod
    def _consents(cls, v: dict[str, bool]) -> dict[str, bool]:
        if set(v) - CONSENT_PURPOSES:
            raise ValueError("unknown consent purpose")
        if not v.get("coreCare"):
            raise ValueError("core-care consent is required to register")
        return v


async def _new_code(db: AsyncSession, prefix: str = "CC") -> str:
    for _ in range(10):
        code = new_patient_code() if prefix == "CC" else "CG" + new_patient_code()[2:]
        exists_ = await db.scalar(select(User.id).where(User.login_id == code))
        exists_p = await db.scalar(select(Patient.id).where(Patient.patient_code == code)) if prefix == "CC" else None
        if not exists_ and not exists_p:
            return code
    raise HTTPException(500, "could not allocate identifier")


@router.post("/patients", status_code=201)
async def register_patient(
    body: RegisterIn, actor: Actor = Depends(require_roles("clinician")), db: AsyncSession = Depends(get_db)
):
    if body.profile.discharge_date and body.profile.discharge_date < body.profile.surgery_date:
        raise HTTPException(422, "Discharge date cannot be before surgery date.")
    if body.dob > today():
        raise HTTPException(422, "Date of birth is in the future.")
    code = await _new_code(db)
    p = Patient(
        patient_code=code,
        name=body.name.strip(),
        dob=body.dob,
        sex=body.sex,
        mobile=body.mobile,
        district=body.district,
        pin_code=body.pin_code,
        language=body.language,
        emergency_contact_name=body.emergency_contact_name,
        emergency_contact_phone=body.emergency_contact_phone,
        caregiver_name=body.caregiver.name if body.caregiver else "",
        caregiver_phone=body.caregiver.phone if body.caregiver else "",
        hospital_ref=body.hospital_ref,
        is_synthetic=body.is_synthetic,
        created_by=actor.id,
    )
    db.add(p)
    await db.flush()
    db.add(SurgicalProfile(patient_id=p.id, updated_by=actor.id, **body.profile.model_dump()))
    user = User(role="patient", login_id=code, display_name=p.name, patient_id=p.id, is_activated=False)
    db.add(user)
    db.add(CareTeam(patient_id=p.id, user_id=actor.id, team_role="registering clinician", added_by=actor.id))
    for purpose, granted in body.consents.items():
        db.add(
            Consent(
                patient_id=p.id,
                purpose=purpose,
                granted=granted,
                notice_version=NOTICE_VERSION,
                recorded_by=actor.id,
                recorded_role=actor.role,
            )
        )
    await db.flush()
    activation = await issue_activation_code(db, user, actor.id)
    cg_out = None
    if body.caregiver:
        cg_code = await _new_code(db, "CG")
        cg = User(
            role="caregiver",
            login_id=cg_code,
            display_name=body.caregiver.name,
            phone=body.caregiver.phone,
            is_activated=False,
        )
        db.add(cg)
        await db.flush()
        db.add(
            CaregiverLink(
                patient_id=p.id,
                caregiver_user_id=cg.id,
                relationship=body.caregiver.relationship,
                authorised_by_patient=bool(body.consents.get("caregiverAccess")),
            )
        )
        cg_out = {"login_id": cg_code, "activation_code": await issue_activation_code(db, cg, actor.id)}
    await audit(
        db,
        actor,
        "register_patient",
        "patient",
        entity_id=p.id,
        patient_id=p.id,
        details=f"procedure={body.profile.procedure} consents="
        + ";".join(f"{k}:{v}" for k, v in sorted(body.consents.items())),
    )
    await db.commit()
    return {
        "patient": ser.patient(p, bool(body.consents.get("caregiverAccess"))),
        "patient_code": code,
        "activation_code": activation,
        "caregiver": cg_out,
    }


async def _cg_authorised(db: AsyncSession, patient_id: int) -> bool:
    link = await db.scalar(
        select(CaregiverLink.authorised_by_patient)
        .where(CaregiverLink.patient_id == patient_id, CaregiverLink.revoked_at.is_(None))
        .limit(1)
    )
    return bool(link) and await latest_consent(db, patient_id, "caregiverAccess")


@router.get("/patients")
async def list_patients(
    q: str = Query("", max_length=60),
    paging=Depends(page_params),
    actor: Actor = Depends(require_roles("clinician")),
    db: AsyncSession = Depends(get_db),
):
    limit, offset = paging
    stmt = (
        select(Patient)
        .join(CareTeam, CareTeam.patient_id == Patient.id)
        .where(CareTeam.user_id == actor.id, CareTeam.active.is_(True), Patient.erased_at.is_(None))
    )
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                Patient.name.ilike(like),
                Patient.mobile.like(like),
                Patient.patient_code.ilike(like),
                Patient.hospital_ref.ilike(like),
            )
        )
    total = await count(db, stmt)
    rows = (await db.execute(stmt.order_by(Patient.name).limit(limit).offset(offset))).scalars().all()
    await audit(db, actor, "list_patients", "patient", details=f"n={len(rows)}")
    await db.commit()
    return ser.page([ser.patient(p) for p in rows], total, limit, offset)


@router.get("/patients/{patient_id}")
async def get_patient(patient_id: int, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    p = await authorize_patient(db, actor, patient_id)
    await audit_read(db, actor, patient_id, "patient")
    out = ser.patient(p, await _cg_authorised(db, patient_id))
    await db.commit()
    return out


class LanguageIn(BaseModel):
    language: str

    @field_validator("language")
    @classmethod
    def _l(cls, v: str) -> str:
        if v not in LANGS:
            raise ValueError("unsupported language")
        return v


@router.put("/patients/{patient_id}/language", status_code=204)
async def set_language(
    patient_id: int, body: LanguageIn, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)
):
    p = await authorize_patient(db, actor, patient_id)
    p.language = body.language
    await audit(db, actor, "set_language", "patient", entity_id=p.id, patient_id=p.id, details=body.language)
    await db.commit()


@router.get("/patients/{patient_id}/profile")
async def get_profile(patient_id: int, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    await authorize_patient(db, actor, patient_id)
    sp = await db.get(SurgicalProfile, patient_id)
    await audit_read(db, actor, patient_id, "surgical_profile")
    await db.commit()
    return ser.profile(sp) if sp else None


@router.put("/patients/{patient_id}/profile")
async def put_profile(
    patient_id: int,
    body: ProfileIn,
    actor: Actor = Depends(require_roles("clinician")),
    db: AsyncSession = Depends(get_db),
):
    await authorize_patient(db, actor, patient_id)
    sp = await db.get(SurgicalProfile, patient_id)
    if sp is None:
        sp = SurgicalProfile(patient_id=patient_id, **body.model_dump())
        db.add(sp)
    else:
        for k, v in body.model_dump().items():
            setattr(sp, k, v)
    sp.updated_by = actor.id
    sp.updated_at = utcnow()
    await audit(
        db,
        actor,
        "update_surgical_profile",
        "surgical_profile",
        patient_id=patient_id,
        details=f"procedure={body.procedure} decision={body.anticoag_decision}",
    )
    await db.commit()
    return ser.profile(sp)


@router.get("/patients/{patient_id}/summary")
async def summary(patient_id: int, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    p = await authorize_patient(db, actor, patient_id)
    sp = await db.get(SurgicalProfile, patient_id)
    plan = await db.scalar(select(InrPlan).where(InrPlan.patient_id == patient_id, InrPlan.is_active.is_(True)))
    latest = await db.scalar(
        select(InrResult)
        .where(InrResult.patient_id == patient_id, InrResult.review_status != "rejected")
        .order_by(InrResult.sample_date.desc(), InrResult.id.desc())
        .limit(1)
    )
    rx = await db.scalar(
        select(AnticoagPrescription).where(
            AnticoagPrescription.patient_id == patient_id, AnticoagPrescription.is_active.is_(True)
        )
    )
    appt = await db.scalar(
        select(Appointment)
        .where(Appointment.patient_id == patient_id, Appointment.date_time >= utcnow() - timedelta(hours=12))
        .order_by(Appointment.date_time)
        .limit(1)
    )
    has_mon = await db.scalar(
        select(MonitoringPlan.id).where(MonitoringPlan.patient_id == patient_id, MonitoringPlan.is_active.is_(True))
    )
    has_diet = await db.scalar(
        select(DietPlan.id).where(DietPlan.patient_id == patient_id, DietPlan.is_active.is_(True))
    )
    await audit_read(db, actor, patient_id, "summary")
    out = {
        "patient": ser.patient(p, await _cg_authorised(db, patient_id)),
        "profile": ser.profile(sp) if sp else None,
        "plan": ser.inr_plan(plan) if plan else None,
        "latest_inr": ser.inr_result(latest) if latest else None,
        "prescription": ser.prescription(rx) if rx else None,
        "next_appointment": ser.appointment(appt) if appt else None,
        "has_monitoring_plan": bool(has_mon),
        "has_diet_plan": bool(has_diet),
    }
    await db.commit()
    return out


# ---------------------------------------------------------------------------
# Care team and caregivers
# ---------------------------------------------------------------------------


@router.post("/patients/{patient_id}/reset-credentials", status_code=201)
async def reset_patient_credentials(
    patient_id: int, actor: Actor = Depends(require_roles("clinician")), db: AsyncSession = Depends(get_db)
):
    """Forgotten PIN / lost phone: issue a new activation code for the patient's own
    account. All sessions end; the patient re-activates with the new code."""
    await authorize_patient(db, actor, patient_id)
    u = await db.scalar(select(User).where(User.patient_id == patient_id, User.role == "patient"))
    if u is None:
        raise HTTPException(404, "Account not found")
    u.is_activated = False
    u.password_hash = None
    u.locked_until = None
    await db.execute(update(RefreshToken).where(RefreshToken.user_id == u.id).values(revoked_at=utcnow()))
    code = await issue_activation_code(db, u, actor.id)
    await audit(db, actor, "reset_credentials", "user", entity_id=u.id, patient_id=patient_id)
    await db.commit()
    return {"user_id": u.id, "login_id": u.login_id, "activation_code": code}


@router.get("/patients/{patient_id}/care-team")
async def care_team(
    patient_id: int, actor: Actor = Depends(require_roles("clinician")), db: AsyncSession = Depends(get_db)
):
    await authorize_patient(db, actor, patient_id)
    rows = (
        await db.execute(
            select(CareTeam, User)
            .join(User, User.id == CareTeam.user_id)
            .where(CareTeam.patient_id == patient_id, CareTeam.active.is_(True))
        )
    ).all()
    return [{"user_id": u.id, "display_name": u.display_name, "team_role": ct.team_role} for ct, u in rows]


class TeamIn(BaseModel):
    user_id: int
    team_role: str = Field("clinician", max_length=40)


@router.post("/patients/{patient_id}/care-team", status_code=201)
async def add_team_member(
    patient_id: int,
    body: TeamIn,
    actor: Actor = Depends(require_roles("clinician")),
    db: AsyncSession = Depends(get_db),
):
    await authorize_patient(db, actor, patient_id)
    u = await db.get(User, body.user_id)
    if u is None or u.role != "clinician" or not u.is_active:
        raise HTTPException(404, "Clinician not found")
    ct = await db.get(CareTeam, (patient_id, u.id))
    if ct:
        ct.active = True
        ct.team_role = body.team_role
    else:
        db.add(CareTeam(patient_id=patient_id, user_id=u.id, team_role=body.team_role, added_by=actor.id))
    await audit(db, actor, "care_team_add", "care_team", entity_id=u.id, patient_id=patient_id)
    await db.commit()
    return {"ok": True}


@router.post("/patients/{patient_id}/caregivers", status_code=201)
async def create_caregiver(
    patient_id: int,
    body: CaregiverIn,
    actor: Actor = Depends(require_roles("clinician")),
    db: AsyncSession = Depends(get_db),
):
    p = await authorize_patient(db, actor, patient_id)
    code = await _new_code(db, "CG")
    cg = User(role="caregiver", login_id=code, display_name=body.name, phone=body.phone, is_activated=False)
    db.add(cg)
    await db.flush()
    authorised = await latest_consent(db, patient_id, "caregiverAccess")
    db.add(
        CaregiverLink(
            patient_id=patient_id,
            caregiver_user_id=cg.id,
            relationship=body.relationship,
            authorised_by_patient=authorised,
        )
    )
    p.caregiver_name, p.caregiver_phone = body.name, body.phone
    activation = await issue_activation_code(db, cg, actor.id)
    await audit(db, actor, "create_caregiver_account", "user", entity_id=cg.id, patient_id=patient_id)
    await db.commit()
    return {"user_id": cg.id, "login_id": code, "activation_code": activation, "authorised": authorised}


class AuthoriseIn(BaseModel):
    allow: bool


@router.put("/patients/{patient_id}/caregiver-authorisation", status_code=204)
async def caregiver_authorisation(
    patient_id: int, body: AuthoriseIn, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)
):
    """Only the patient can grant or revoke caregiver access."""
    if actor.role != "patient":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the patient can authorise a caregiver")
    await authorize_patient(db, actor, patient_id)
    await db.execute(
        update(CaregiverLink)
        .where(CaregiverLink.patient_id == patient_id, CaregiverLink.revoked_at.is_(None))
        .values(authorised_by_patient=body.allow)
    )
    db.add(
        Consent(
            patient_id=patient_id,
            purpose="caregiverAccess",
            granted=body.allow,
            notice_version=NOTICE_VERSION,
            recorded_by=actor.id,
            recorded_role=actor.role,
        )
    )
    if not body.allow:
        # End live caregiver sessions immediately.
        cg_ids = (
            (await db.execute(select(CaregiverLink.caregiver_user_id).where(CaregiverLink.patient_id == patient_id)))
            .scalars()
            .all()
        )
        if cg_ids:
            await db.execute(update(RefreshToken).where(RefreshToken.user_id.in_(cg_ids)).values(revoked_at=utcnow()))
    await audit(
        db,
        actor,
        "caregiver_authorised" if body.allow else "caregiver_revoked",
        "patient",
        entity_id=patient_id,
        patient_id=patient_id,
    )
    await db.commit()


# ---------------------------------------------------------------------------
# Consent and privacy rights (DPDP)
# ---------------------------------------------------------------------------


@router.get("/patients/{patient_id}/consents")
async def get_consents(patient_id: int, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    await authorize_patient(db, actor, patient_id)
    out = {}
    for purpose in sorted(CONSENT_PURPOSES):
        c = await db.scalar(
            select(Consent)
            .where(Consent.patient_id == patient_id, Consent.purpose == purpose)
            .order_by(Consent.id.desc())
            .limit(1)
        )
        out[purpose] = ser.consent(c) if c else None
    return out


class ConsentIn(BaseModel):
    purpose: str
    granted: bool

    @field_validator("purpose")
    @classmethod
    def _p(cls, v: str) -> str:
        if v not in CONSENT_PURPOSES:
            raise ValueError("unknown purpose")
        return v


@router.post("/patients/{patient_id}/consents", status_code=201)
async def set_consent(
    patient_id: int, body: ConsentIn, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)
):
    if actor.role == "caregiver":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "A caregiver cannot change consent")
    if body.purpose == "caregiverAccess":
        return await caregiver_authorisation(patient_id, AuthoriseIn(allow=body.granted), actor, db)
    await authorize_patient(db, actor, patient_id)
    c = Consent(
        patient_id=patient_id,
        purpose=body.purpose,
        granted=body.granted,
        notice_version=NOTICE_VERSION,
        recorded_by=actor.id,
        recorded_role=actor.role,
    )
    db.add(c)
    await db.flush()
    await audit(
        db,
        actor,
        "consent_granted" if body.granted else "consent_withdrawn",
        "consent",
        entity_id=c.id,
        patient_id=patient_id,
        details=f"{body.purpose} by={actor.role}",
    )
    await db.commit()
    return ser.consent(c)


class PrivacyIn(BaseModel):
    type: str = Field(pattern="^(access|correction|erasure|grievance|nomination)$")
    details: str = Field("", max_length=4000)


@router.post("/patients/{patient_id}/privacy-requests", status_code=201)
async def create_privacy_request(
    patient_id: int, body: PrivacyIn, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)
):
    await authorize_patient(db, actor, patient_id)
    if actor.role == "caregiver" and body.type != "grievance":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Privacy rights requests must come from the patient")
    r = PrivacyRequest(patient_id=patient_id, req_type=body.type, details=body.details)
    db.add(r)
    await db.flush()
    await audit(
        db, actor, "privacy_request", "privacy_request", entity_id=r.id, patient_id=patient_id, details=body.type
    )
    await db.commit()
    return ser.privacy_request(r)


@router.get("/patients/{patient_id}/privacy-requests")
async def patient_privacy_requests(
    patient_id: int, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)
):
    await authorize_patient(db, actor, patient_id)
    rows = (
        (
            await db.execute(
                select(PrivacyRequest)
                .where(PrivacyRequest.patient_id == patient_id)
                .order_by(PrivacyRequest.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [ser.privacy_request(r) for r in rows]


@router.get("/privacy-requests")
async def all_privacy_requests(
    paging=Depends(page_params), actor: Actor = Depends(require_roles("admin")), db: AsyncSession = Depends(get_db)
):
    limit, offset = paging
    stmt = select(PrivacyRequest)
    total = await count(db, stmt)
    rows = (await db.execute(stmt.order_by(PrivacyRequest.created_at.desc()).limit(limit).offset(offset))).scalars()
    return ser.page([ser.privacy_request(r) for r in rows], total, limit, offset)


class ResolveIn(BaseModel):
    status: str = Field(pattern="^(inProgress|completed|declined)$")
    resolution: str = Field("", max_length=4000)


@router.post("/privacy-requests/{request_id}/resolve")
async def resolve_privacy_request(
    request_id: int, body: ResolveIn, actor: Actor = Depends(require_roles("admin")), db: AsyncSession = Depends(get_db)
):
    r = await db.get(PrivacyRequest, request_id)
    if r is None:
        raise HTTPException(404, "Not found")
    r.status, r.resolution, r.resolved_at, r.resolved_by = body.status, body.resolution, utcnow(), actor.id
    await audit(
        db,
        actor,
        "resolve_privacy_request",
        "privacy_request",
        entity_id=r.id,
        patient_id=r.patient_id,
        details=body.status,
    )
    await db.commit()
    return ser.privacy_request(r)


EXPORT_TABLES = [
    ("surgical_profiles", SurgicalProfile, ser.profile),
    ("inr_plans", InrPlan, ser.inr_plan),
    ("inr_results", InrResult, ser.inr_result),
    ("anticoag_prescriptions", AnticoagPrescription, ser.prescription),
    ("documents", Document, ser.document),
    ("symptom_reports", SymptomReport, ser.symptom),
    ("messages", Message, ser.message),
    ("appointments", Appointment, ser.appointment),
    ("consents", Consent, ser.consent),
    ("privacy_requests", PrivacyRequest, ser.privacy_request),
    ("vital_readings", VitalReading, ser.vital),
]


@router.get("/patients/{patient_id}/export")
async def export_patient(patient_id: int, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    """Right of access: the patient's own data in machine-readable form (no credentials)."""
    p = await authorize_patient(db, actor, patient_id)
    if actor.role == "caregiver":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the patient or their clinicians may export")
    out: dict = {"export_type": "patient_data", "exported_at": utcnow().isoformat(), "patient": ser.patient(p)}
    for name, model, fn in EXPORT_TABLES:
        rows = (await db.execute(select(model).where(model.patient_id == patient_id))).scalars().all()
        out[name] = [fn(r) for r in rows]
    if actor.role == "clinician":
        notes = (await db.execute(select(ClinicalNote).where(ClinicalNote.patient_id == patient_id))).scalars()
        out["clinical_notes"] = [ser.note(n) for n in notes]
    await audit(db, actor, "export_patient_data", "patient", entity_id=patient_id, patient_id=patient_id)
    await db.commit()
    return out


class EraseIn(BaseModel):
    retain_clinical_record: bool
    reason: str = Field(min_length=3, max_length=500)


@router.post("/patients/{patient_id}/erase")
async def erase_patient(
    patient_id: int, body: EraseIn, actor: Actor = Depends(require_roles("admin")), db: AsyncSession = Depends(get_db)
):
    """Erasure. Retention mode removes identifiers and free text but keeps clinical values
    where a legal retention obligation applies. The audit trail is always kept."""
    from ..storage import delete_document

    p = await db.get(Patient, patient_id)
    if p is None or p.erased_at is not None:
        raise HTTPException(404, "Not found")
    docs = (await db.execute(select(Document).where(Document.patient_id == patient_id))).scalars().all()
    for d in docs:
        delete_document(d.storage_key)
    user_ids = (await db.execute(select(User.id).where(User.patient_id == patient_id))).scalars().all()
    cg_ids = (
        (await db.execute(select(CaregiverLink.caregiver_user_id).where(CaregiverLink.patient_id == patient_id)))
        .scalars()
        .all()
    )
    if body.retain_clinical_record:
        p.name = f"Erased record #{p.id}"
        p.mobile = p.district = p.pin_code = p.emergency_contact_name = p.emergency_contact_phone = ""
        p.caregiver_name = p.caregiver_phone = p.hospital_ref = ""
        p.erased_at = utcnow()
        await db.execute(delete(Message).where(Message.patient_id == patient_id))
        await db.execute(update(SymptomReport).where(SymptomReport.patient_id == patient_id).values(free_text=""))
        await db.execute(update(InrResult).where(InrResult.patient_id == patient_id).values(document_id=None))
        await db.execute(delete(Document).where(Document.patient_id == patient_id))
        await db.execute(delete(CaregiverLink).where(CaregiverLink.patient_id == patient_id))
    else:
        await db.execute(delete(Patient).where(Patient.id == patient_id))
    if user_ids or cg_ids:
        await db.execute(
            delete(User).where(User.id.in_(list(user_ids) + list(cg_ids)), User.role.in_(["patient", "caregiver"]))
        )
    await audit(
        db,
        actor,
        "erase_patient",
        "patient",
        entity_id=patient_id,
        patient_id=patient_id,
        details=f"retain={body.retain_clinical_record} files={len(docs)}",
    )
    await db.commit()
    return {"erased": True, "files_deleted": len(docs)}


# ---------------------------------------------------------------------------
# Notes, appointments, messages
# ---------------------------------------------------------------------------


class NoteIn(BaseModel):
    text: str = Field(min_length=1, max_length=10000)


@router.get("/patients/{patient_id}/notes")
async def list_notes(
    patient_id: int,
    paging=Depends(page_params),
    actor: Actor = Depends(require_roles("clinician")),
    db: AsyncSession = Depends(get_db),
):
    limit, offset = paging
    await authorize_patient(db, actor, patient_id, staff_only=True)
    stmt = select(ClinicalNote).where(ClinicalNote.patient_id == patient_id)
    total = await count(db, stmt)
    rows = (await db.execute(stmt.order_by(ClinicalNote.created_at.desc()).limit(limit).offset(offset))).scalars()
    await audit_read(db, actor, patient_id, "clinical_note")
    await db.commit()
    return ser.page([ser.note(n) for n in rows], total, limit, offset)


@router.post("/patients/{patient_id}/notes", status_code=201)
async def add_note(
    patient_id: int,
    body: NoteIn,
    actor: Actor = Depends(require_roles("clinician")),
    db: AsyncSession = Depends(get_db),
):
    await authorize_patient(db, actor, patient_id, staff_only=True)
    n = ClinicalNote(patient_id=patient_id, author=actor.name, author_id=actor.id, text=body.text)
    db.add(n)
    await db.flush()
    await audit(db, actor, "add_clinical_note", "clinical_note", entity_id=n.id, patient_id=patient_id)
    await db.commit()
    return ser.note(n)


class AppointmentIn(BaseModel):
    date_time: datetime
    place: str = Field("", max_length=200)
    purpose: str = Field("", max_length=200)


@router.get("/patients/{patient_id}/appointments")
async def list_appointments(
    patient_id: int, upcoming: bool = False, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)
):
    await authorize_patient(db, actor, patient_id)
    stmt = select(Appointment).where(Appointment.patient_id == patient_id)
    if upcoming:
        stmt = stmt.where(Appointment.date_time >= utcnow() - timedelta(hours=12))
    rows = (await db.execute(stmt.order_by(Appointment.date_time).limit(200))).scalars()
    return [ser.appointment(a) for a in rows]


@router.post("/patients/{patient_id}/appointments", status_code=201)
async def add_appointment(
    patient_id: int,
    body: AppointmentIn,
    actor: Actor = Depends(require_roles("clinician")),
    db: AsyncSession = Depends(get_db),
):
    await authorize_patient(db, actor, patient_id)
    if body.date_time.tzinfo is None:
        raise HTTPException(422, "date_time must include a time zone offset")
    a = Appointment(
        patient_id=patient_id, date_time=body.date_time, place=body.place, purpose=body.purpose, created_by=actor.name
    )
    db.add(a)
    await db.flush()
    await audit(db, actor, "schedule_appointment", "appointment", entity_id=a.id, patient_id=patient_id)
    await db.commit()
    return ser.appointment(a)


@router.delete("/appointments/{appointment_id}", status_code=204)
async def delete_appointment(
    appointment_id: int, actor: Actor = Depends(require_roles("clinician")), db: AsyncSession = Depends(get_db)
):
    a = await db.get(Appointment, appointment_id)
    if a is None:
        raise HTTPException(404, "Not found")
    await authorize_patient(db, actor, a.patient_id)
    await db.delete(a)
    await audit(db, actor, "cancel_appointment", "appointment", entity_id=appointment_id, patient_id=a.patient_id)
    await db.commit()


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    language: str

    @field_validator("language")
    @classmethod
    def _l(cls, v: str) -> str:
        if v not in LANGS:
            raise ValueError("unsupported language")
        return v


@router.get("/patients/{patient_id}/messages")
async def list_messages(
    patient_id: int,
    paging=Depends(page_params),
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
):
    limit, offset = paging
    await authorize_patient(db, actor, patient_id)
    stmt = select(Message).where(Message.patient_id == patient_id)
    total = await count(db, stmt)
    rows = (await db.execute(stmt.order_by(Message.created_at.desc()).limit(limit).offset(offset))).scalars()
    return ser.page([ser.message(m) for m in rows], total, limit, offset)


@router.post("/patients/{patient_id}/messages", status_code=201)
async def send_message(
    patient_id: int,
    body: MessageIn,
    idem: str | None = Depends(idempotency_key),
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
):
    if actor.role not in ("patient", "caregiver"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Clinicians reply to messages instead")
    ep = f"messages:{patient_id}"
    if (prev := await idem_lookup(db, actor, idem, ep)) is not None:
        return prev
    await authorize_patient(db, actor, patient_id, write=True)
    m = Message(patient_id=patient_id, text=body.text, language=body.language, sent_by=actor.id)
    db.add(m)
    await db.flush()
    out = ser.message(m)
    await idem_store(db, actor, idem, ep, out)
    await audit(
        db, actor, "send_message", "message", entity_id=m.id, patient_id=patient_id, details=f"lang={body.language}"
    )
    await db.commit()
    return out


class ReplyIn(BaseModel):
    reply: str = Field(min_length=1, max_length=4000)


@router.post("/messages/{message_id}/reply")
async def reply_message(
    message_id: int,
    body: ReplyIn,
    actor: Actor = Depends(require_roles("clinician")),
    db: AsyncSession = Depends(get_db),
):
    m = await db.get(Message, message_id)
    if m is None:
        raise HTTPException(404, "Not found")
    await authorize_patient(db, actor, m.patient_id)
    m.reply, m.replied_by, m.replied_at = body.reply, actor.name, utcnow()
    await audit(db, actor, "reply_message", "message", entity_id=m.id, patient_id=m.patient_id)
    await db.commit()
    return ser.message(m)
