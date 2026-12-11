"""SQLAlchemy models. Integer primary keys keep the Flutter models unchanged; the
human-facing patient identifier is the non-guessable `patient_code`."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base

TS = DateTime(timezone=True)


def now_col():
    return mapped_column(TS, server_default=func.now(), nullable=False)


# ---------------------------------------------------------------------------
# Identity and sessions
# ---------------------------------------------------------------------------


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False)  # patient|caregiver|clinician|admin
    login_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    phone: Mapped[str | None] = mapped_column(String(15), index=True)
    password_hash: Mapped[str | None] = mapped_column(String(255))
    totp_secret_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    totp_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    locked_until: Mapped[datetime | None] = mapped_column(TS)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_activated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    patient_id: Mapped[int | None] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = now_col()
    last_login_at: Mapped[datetime | None] = mapped_column(TS)


class ActivationCode(Base):
    __tablename__ = "activation_codes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    code_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(TS, nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(TS)
    created_by: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = now_col()


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    family_id: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    issued_at: Mapped[datetime] = now_col()
    last_used_at: Mapped[datetime] = now_col()
    expires_at: Mapped[datetime] = mapped_column(TS, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(TS)
    rotated_at: Mapped[datetime | None] = mapped_column(TS)


class IdempotencyKey(Base):
    __tablename__ = "idempotency_keys"
    user_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    endpoint: Mapped[str] = mapped_column(String(120), nullable=False)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    response: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = now_col()


# ---------------------------------------------------------------------------
# Patients, care teams, caregivers
# ---------------------------------------------------------------------------


class Patient(Base):
    __tablename__ = "patients"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    patient_code: Mapped[str] = mapped_column(String(16), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    dob: Mapped[date] = mapped_column(Date, nullable=False)
    sex: Mapped[str] = mapped_column(String(10), nullable=False)
    mobile: Mapped[str] = mapped_column(String(15), nullable=False, index=True)
    district: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    pin_code: Mapped[str] = mapped_column(String(6), default="", nullable=False)
    language: Mapped[str] = mapped_column(String(4), default="hi", nullable=False)
    emergency_contact_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    emergency_contact_phone: Mapped[str] = mapped_column(String(15), default="", nullable=False)
    caregiver_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    caregiver_phone: Mapped[str] = mapped_column(String(15), default="", nullable=False)
    hospital_ref: Mapped[str] = mapped_column(String(50), default="", nullable=False)
    site_id: Mapped[str] = mapped_column(String(32), default="main", nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    erased_at: Mapped[datetime | None] = mapped_column(TS)
    created_by: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = now_col()


class CareTeam(Base):
    __tablename__ = "care_team"
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    team_role: Mapped[str] = mapped_column(String(40), default="clinician", nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    added_by: Mapped[int | None] = mapped_column(Integer)
    added_at: Mapped[datetime] = now_col()
    __table_args__ = (Index("ix_care_team_user", "user_id", "active"),)


class CaregiverLink(Base):
    __tablename__ = "caregiver_links"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), index=True)
    caregiver_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    relationship: Mapped[str] = mapped_column(String(60), default="", nullable=False)
    authorised_by_patient: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = now_col()
    revoked_at: Mapped[datetime | None] = mapped_column(TS)
    __table_args__ = (UniqueConstraint("patient_id", "caregiver_user_id"),)


class SurgicalProfile(Base):
    __tablename__ = "surgical_profiles"
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), primary_key=True)
    surgery_date: Mapped[date] = mapped_column(Date, nullable=False)
    discharge_date: Mapped[date | None] = mapped_column(Date)
    primary_diagnosis: Mapped[str] = mapped_column(Text, default="", nullable=False)
    procedure: Mapped[str] = mapped_column(String(40), nullable=False)
    procedure_details: Mapped[str] = mapped_column(Text, default="", nullable=False)
    valve_position: Mapped[str] = mapped_column(String(20), default="notApplicable", nullable=False)
    prosthesis_kind: Mapped[str] = mapped_column(String(20), default="none", nullable=False)
    prosthesis_model: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    risk_factors: Mapped[str] = mapped_column(Text, default="", nullable=False)
    af_status: Mapped[str] = mapped_column(String(20), default="unknown", nullable=False)
    previous_te: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    other_anticoag_indication: Mapped[str] = mapped_column(Text, default="", nullable=False)
    anticoag_decision: Mapped[str] = mapped_column(String(20), default="undecided", nullable=False)
    treating_clinician: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    diabetes: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    renal_disease: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    updated_by: Mapped[int | None] = mapped_column(Integer)
    updated_at: Mapped[datetime] = now_col()


# ---------------------------------------------------------------------------
# INR
# ---------------------------------------------------------------------------


class InrPlan(Base):
    __tablename__ = "inr_plans"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), nullable=False)
    anticoagulant: Mapped[str] = mapped_column(String(80), nullable=False)
    target_inr: Mapped[float] = mapped_column(Float, nullable=False)
    lower_limit: Mapped[float] = mapped_column(Float, nullable=False)
    upper_limit: Mapped[float] = mapped_column(Float, nullable=False)
    critical_low: Mapped[float | None] = mapped_column(Float)
    critical_high: Mapped[float | None] = mapped_column(Float)
    repeat_instructions: Mapped[str] = mapped_column(Text, nullable=False)
    next_test_date: Mapped[date | None] = mapped_column(Date)
    guideline_ref: Mapped[str] = mapped_column(Text, nullable=False)
    protocol_version: Mapped[str] = mapped_column(String(60), nullable=False)
    approved_by: Mapped[str] = mapped_column(String(200), nullable=False)
    approval_date: Mapped[date] = mapped_column(Date, nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    patient_instructions: Mapped[str] = mapped_column(Text, default="", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_by: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = now_col()
    __table_args__ = (Index("uq_inr_plan_active", "patient_id", unique=True, postgresql_where=text("is_active")),)


class InrResult(Base):
    __tablename__ = "inr_results"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), nullable=False)
    value: Mapped[float] = mapped_column(Float, nullable=False)
    sample_date: Mapped[date] = mapped_column(Date, nullable=False)
    lab_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    source: Mapped[str] = mapped_column(String(24), nullable=False)  # patient_manual|caregiver_manual|clinic|lab_import
    entered_by: Mapped[int] = mapped_column(Integer, nullable=False)
    entered_at: Mapped[datetime] = now_col()
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    classification: Mapped[str] = mapped_column(String(24), nullable=False)
    plan_id: Mapped[int | None] = mapped_column(Integer)
    plan_lower: Mapped[float | None] = mapped_column(Float)
    plan_upper: Mapped[float | None] = mapped_column(Float)
    ruleset: Mapped[str] = mapped_column(String(40), nullable=False)
    review_status: Mapped[str] = mapped_column(String(12), default="pending", nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(String(200))
    reviewed_at: Mapped[datetime | None] = mapped_column(TS)
    review_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    __table_args__ = (
        Index("ix_inr_patient_date", "patient_id", "sample_date"),
        Index("ix_inr_review", "review_status"),
    )


class AnticoagPrescription(Base):
    __tablename__ = "anticoag_prescriptions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), nullable=False)
    drug: Mapped[str] = mapped_column(String(80), nullable=False)
    tablet_strength: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    weekly_dose_mg: Mapped[list] = mapped_column(JSONB, nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    next_inr_date: Mapped[date | None] = mapped_column(Date)
    instructions: Mapped[str] = mapped_column(Text, default="", nullable=False)
    prescribed_by: Mapped[str] = mapped_column(String(200), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_by: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = now_col()
    __table_args__ = (Index("uq_rx_active", "patient_id", unique=True, postgresql_where=text("is_active")),)


class Medication(Base):
    __tablename__ = "medications"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    dose: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    frequency: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    timing: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    instructions: Mapped[str] = mapped_column(Text, default="", nullable=False)
    is_anticoagulant: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    prescribed_by: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    reminder_times: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    updated_at: Mapped[datetime] = now_col()


class DoseLog(Base):
    __tablename__ = "dose_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), index=True)
    medication_id: Mapped[int] = mapped_column(ForeignKey("medications.id", ondelete="CASCADE"))
    day: Mapped[date] = mapped_column(Date, nullable=False)
    taken: Mapped[bool] = mapped_column(Boolean, nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    recorded_by: Mapped[int] = mapped_column(Integer, nullable=False)
    recorded_at: Mapped[datetime] = now_col()
    __table_args__ = (UniqueConstraint("medication_id", "day"),)


# ---------------------------------------------------------------------------
# Documents, symptoms, messages, appointments, notes
# ---------------------------------------------------------------------------


class Document(Base):
    __tablename__ = "documents"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), nullable=False)
    doc_type: Mapped[str] = mapped_column(String(30), nullable=False)
    investigation_date: Mapped[date] = mapped_column(Date, nullable=False)
    uploaded_at: Mapped[datetime] = now_col()
    uploaded_by: Mapped[int] = mapped_column(Integer, nullable=False)
    storage_key: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    mime_type: Mapped[str] = mapped_column(String(60), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    key_id: Mapped[str] = mapped_column(String(16), nullable=False)
    wrapped_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    review_status: Mapped[str] = mapped_column(String(12), default="pending", nullable=False)
    clinician_comment: Mapped[str] = mapped_column(Text, default="", nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(String(200))
    reviewed_at: Mapped[datetime | None] = mapped_column(TS)
    __table_args__ = (Index("ix_doc_patient_date", "patient_id", "investigation_date"),)


class SymptomReport(Base):
    __tablename__ = "symptom_reports"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), nullable=False)
    answers: Mapped[dict] = mapped_column(JSONB, nullable=False)
    level: Mapped[str] = mapped_column(String(12), nullable=False)
    triggered_rules: Mapped[list] = mapped_column(JSONB, nullable=False)
    ruleset_version: Mapped[str] = mapped_column(String(40), nullable=False)
    free_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    free_text_language: Mapped[str] = mapped_column(String(4), default="", nullable=False)
    submitted_by: Mapped[int] = mapped_column(Integer, nullable=False)
    submitted_at: Mapped[datetime] = now_col()
    review_status: Mapped[str] = mapped_column(String(12), default="pending", nullable=False)
    clinician_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(String(200))
    __table_args__ = (Index("ix_sym_patient_time", "patient_id", "submitted_at"),)


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), index=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str] = mapped_column(String(4), nullable=False)
    sent_by: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = now_col()
    reply: Mapped[str] = mapped_column(Text, default="", nullable=False)
    replied_by: Mapped[str | None] = mapped_column(String(200))
    replied_at: Mapped[datetime | None] = mapped_column(TS)


class Appointment(Base):
    __tablename__ = "appointments"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), nullable=False)
    date_time: Mapped[datetime] = mapped_column(TS, nullable=False)
    place: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    purpose: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    created_by: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    __table_args__ = (Index("ix_appt_patient_time", "patient_id", "date_time"),)


class ClinicalNote(Base):
    __tablename__ = "clinical_notes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), index=True)
    author: Mapped[str] = mapped_column(String(200), nullable=False)
    author_id: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = now_col()


# ---------------------------------------------------------------------------
# Privacy / governance
# ---------------------------------------------------------------------------


class Consent(Base):
    __tablename__ = "consents"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), nullable=False)
    purpose: Mapped[str] = mapped_column(String(30), nullable=False)
    granted: Mapped[bool] = mapped_column(Boolean, nullable=False)
    notice_version: Mapped[str] = mapped_column(String(30), nullable=False)
    recorded_by: Mapped[int] = mapped_column(Integer, nullable=False)
    recorded_role: Mapped[str] = mapped_column(String(16), nullable=False)
    timestamp: Mapped[datetime] = now_col()
    __table_args__ = (Index("ix_consent_patient_purpose", "patient_id", "purpose", "id"),)


class PrivacyRequest(Base):
    __tablename__ = "privacy_requests"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), index=True)
    req_type: Mapped[str] = mapped_column(String(20), nullable=False)
    details: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(12), default="open", nullable=False)
    created_at: Mapped[datetime] = now_col()
    resolution: Mapped[str] = mapped_column(Text, default="", nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(TS)
    resolved_by: Mapped[int | None] = mapped_column(Integer)


class SecurityIncident(Base):
    __tablename__ = "security_incidents"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    reported_by: Mapped[str] = mapped_column(String(200), nullable=False)
    detected_at: Mapped[datetime] = mapped_column(TS, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(String(10), nullable=False)
    actions_taken: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(12), default="open", nullable=False)


class ProtocolNote(Base):
    __tablename__ = "protocol_notes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    category: Mapped[str] = mapped_column(String(40), index=True, nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False)
    version: Mapped[str] = mapped_column(String(30), nullable=False)
    edited_by: Mapped[str] = mapped_column(String(200), nullable=False)
    edited_at: Mapped[datetime] = now_col()


class Alert(Base):
    """Escalation item: created by rules, acknowledged and resolved by clinicians."""

    __tablename__ = "alerts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), nullable=False)
    source_type: Mapped[str] = mapped_column(String(20), nullable=False)  # inr|vital|symptom
    source_id: Mapped[int] = mapped_column(Integer, nullable=False)
    severity: Mapped[str] = mapped_column(String(12), nullable=False)  # urgent|attention
    summary: Mapped[str] = mapped_column(String(300), nullable=False)
    status: Mapped[str] = mapped_column(String(14), default="open", nullable=False)  # open|acknowledged|resolved
    created_at: Mapped[datetime] = now_col()
    acknowledged_by: Mapped[str | None] = mapped_column(String(200))
    acknowledged_at: Mapped[datetime | None] = mapped_column(TS)
    resolved_by: Mapped[str | None] = mapped_column(String(200))
    resolved_at: Mapped[datetime | None] = mapped_column(TS)
    resolution_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    __table_args__ = (
        Index("ix_alert_status_time", "status", "created_at"),
        Index("ix_alert_patient", "patient_id", "status"),
    )


class AuditLog(Base):
    """Append-only, hash-chained per stream (patient:<id>, user:<id> or system)."""

    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    stream: Mapped[str] = mapped_column(String(40), nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    ts: Mapped[datetime] = mapped_column(TS, nullable=False)
    actor_user_id: Mapped[int | None] = mapped_column(Integer)
    actor_role: Mapped[str] = mapped_column(String(16), nullable=False)
    action: Mapped[str] = mapped_column(String(60), nullable=False)
    entity: Mapped[str] = mapped_column(String(40), nullable=False)
    entity_id: Mapped[int | None] = mapped_column(Integer)
    patient_id: Mapped[int | None] = mapped_column(Integer)  # no FK: survives erasure
    request_id: Mapped[str] = mapped_column(String(36), default="", nullable=False)
    details: Mapped[str] = mapped_column(Text, default="", nullable=False)
    prev_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    hash: Mapped[str] = mapped_column(String(64), nullable=False)
    __table_args__ = (
        UniqueConstraint("stream", "seq"),
        Index("ix_audit_patient", "patient_id", "id"),
    )


# ---------------------------------------------------------------------------
# Module: home monitoring
# ---------------------------------------------------------------------------


class MonitoringPlan(Base):
    __tablename__ = "monitoring_plans"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), nullable=False)
    frequency_instructions: Mapped[str] = mapped_column(Text, default="", nullable=False)
    escalation_instructions: Mapped[str] = mapped_column(Text, default="", nullable=False)
    guideline_ref: Mapped[str] = mapped_column(Text, nullable=False)
    protocol_version: Mapped[str] = mapped_column(String(60), nullable=False)
    approved_by: Mapped[str] = mapped_column(String(200), nullable=False)
    approval_date: Mapped[date] = mapped_column(Date, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_by: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = now_col()
    __table_args__ = (
        Index("uq_monitoring_plan_active", "patient_id", unique=True, postgresql_where=text("is_active")),
    )


class MonitoringThreshold(Base):
    __tablename__ = "monitoring_thresholds"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("monitoring_plans.id", ondelete="CASCADE"), index=True)
    parameter: Mapped[str] = mapped_column(String(24), nullable=False)
    alert_low: Mapped[float | None] = mapped_column(Float)
    alert_high: Mapped[float | None] = mapped_column(Float)
    urgent_low: Mapped[float | None] = mapped_column(Float)
    urgent_high: Mapped[float | None] = mapped_column(Float)
    window_days: Mapped[int | None] = mapped_column(Integer)  # only for weight_gain
    __table_args__ = (UniqueConstraint("plan_id", "parameter"),)


class VitalReading(Base):
    __tablename__ = "vital_readings"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), nullable=False)
    parameter: Mapped[str] = mapped_column(String(24), nullable=False)
    value: Mapped[float] = mapped_column(Float, nullable=False)
    value2: Mapped[float | None] = mapped_column(Float)  # diastolic for blood pressure
    unit: Mapped[str] = mapped_column(String(12), nullable=False)
    measured_at: Mapped[datetime] = mapped_column(TS, nullable=False)
    recorded_at: Mapped[datetime] = now_col()
    source: Mapped[str] = mapped_column(String(20), nullable=False)  # patient_manual|caregiver_manual|clinic|device
    device_model: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    device_id: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    context: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    entered_by: Mapped[int] = mapped_column(Integer, nullable=False)
    classification: Mapped[str] = mapped_column(String(20), nullable=False)
    flags: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    plan_id: Mapped[int | None] = mapped_column(Integer)
    review_status: Mapped[str] = mapped_column(String(12), default="pending", nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(String(200))
    reviewed_at: Mapped[datetime | None] = mapped_column(TS)
    review_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    __table_args__ = (
        Index("ix_vital_patient_param_time", "patient_id", "parameter", "measured_at"),
        Index("ix_vital_review", "review_status"),
    )


# ---------------------------------------------------------------------------
# Module: dietary guidance
# ---------------------------------------------------------------------------


class DietTemplate(Base):
    __tablename__ = "diet_templates"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(60), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    procedures: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)  # [] = any
    phase: Mapped[str] = mapped_column(String(20), nullable=False)  # early|recovery|long_term|any
    condition: Mapped[str] = mapped_column(String(20), default="general", nullable=False)
    content: Mapped[dict] = mapped_column(JSONB, nullable=False)  # {"en": [{heading, points}], "hi": [...]}
    status: Mapped[str] = mapped_column(String(12), default="draft", nullable=False)  # draft|approved|retired
    authored_by: Mapped[str] = mapped_column(String(200), nullable=False)
    authored_by_id: Mapped[int | None] = mapped_column(Integer)
    approved_by: Mapped[str | None] = mapped_column(String(200))
    approved_by_id: Mapped[int | None] = mapped_column(Integer)
    approved_at: Mapped[datetime | None] = mapped_column(TS)
    source_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    __table_args__ = (UniqueConstraint("key", "version"),)


class DietPlan(Base):
    __tablename__ = "diet_plans"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), nullable=False)
    template_ids: Mapped[list] = mapped_column(JSONB, nullable=False)
    content_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    phase: Mapped[str] = mapped_column(String(20), nullable=False)
    sodium_restriction: Mapped[str] = mapped_column(Text, default="", nullable=False)
    fluid_limit_ml_per_day: Mapped[int | None] = mapped_column(Integer)
    diabetic_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    renal_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    anticoagulation_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    other_restrictions: Mapped[str] = mapped_column(Text, default="", nullable=False)
    patient_instructions: Mapped[str] = mapped_column(Text, default="", nullable=False)
    valid_from: Mapped[date] = mapped_column(Date, nullable=False)
    review_date: Mapped[date | None] = mapped_column(Date)
    approved_by: Mapped[str] = mapped_column(String(200), nullable=False)
    approval_date: Mapped[date] = mapped_column(Date, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_by: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = now_col()
    __table_args__ = (Index("uq_diet_plan_active", "patient_id", unique=True, postgresql_where=text("is_active")),)
