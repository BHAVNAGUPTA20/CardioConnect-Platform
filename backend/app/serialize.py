"""Response serialisers. Keys intentionally match the Flutter models' map keys
(lib/domain/models.dart) so the app reuses its existing fromMap() code."""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any

from . import models as m


def _d(v: date | datetime | None) -> str | None:
    if v is None:
        return None
    return v.isoformat()


def user(u: m.User) -> dict[str, Any]:
    return {
        "id": u.id,
        "role": u.role,
        "login_id": u.login_id,
        "display_name": u.display_name,
        "pin_hash": "",
        "salt": "",
        "patient_id": u.patient_id,
        "failed_attempts": 0,
        "locked_until": None,
        "is_active": u.is_active,
        "totp_enabled": u.totp_enabled,
    }


def patient(p: m.Patient, caregiver_authorised: bool = False) -> dict[str, Any]:
    return {
        "id": p.id,
        "patient_code": p.patient_code,
        "name": p.name,
        "dob": _d(p.dob),
        "sex": p.sex,
        "mobile": p.mobile,
        "district": p.district,
        "pin_code": p.pin_code,
        "language": p.language,
        "emergency_contact_name": p.emergency_contact_name,
        "emergency_contact_phone": p.emergency_contact_phone,
        "caregiver_name": p.caregiver_name,
        "caregiver_phone": p.caregiver_phone,
        "caregiver_authorised": caregiver_authorised,
        "hospital_ref": p.hospital_ref,
        "is_synthetic": p.is_synthetic,
        "created_at": _d(p.created_at),
    }


def profile(sp: m.SurgicalProfile) -> dict[str, Any]:
    return {
        "id": sp.patient_id,
        "patient_id": sp.patient_id,
        "surgery_date": _d(sp.surgery_date),
        "discharge_date": _d(sp.discharge_date),
        "primary_diagnosis": sp.primary_diagnosis,
        "procedure": sp.procedure,
        "procedure_details": sp.procedure_details,
        "valve_position": sp.valve_position,
        "prosthesis_kind": sp.prosthesis_kind,
        "prosthesis_model": sp.prosthesis_model,
        "risk_factors": sp.risk_factors,
        "af_status": sp.af_status,
        "previous_te": sp.previous_te,
        "other_anticoag_indication": sp.other_anticoag_indication,
        "anticoag_decision": sp.anticoag_decision,
        "treating_clinician": sp.treating_clinician,
        "diabetes": sp.diabetes,
        "renal_disease": sp.renal_disease,
    }


def inr_plan(p: m.InrPlan) -> dict[str, Any]:
    return {
        "id": p.id,
        "patient_id": p.patient_id,
        "anticoagulant": p.anticoagulant,
        "target_inr": p.target_inr,
        "lower_limit": p.lower_limit,
        "upper_limit": p.upper_limit,
        "critical_low": p.critical_low,
        "critical_high": p.critical_high,
        "repeat_instructions": p.repeat_instructions,
        "next_test_date": _d(p.next_test_date),
        "guideline_ref": p.guideline_ref,
        "protocol_version": p.protocol_version,
        "approved_by": p.approved_by,
        "approval_date": _d(p.approval_date),
        "effective_from": _d(p.effective_from),
        "patient_instructions": p.patient_instructions,
        "is_active": p.is_active,
        "created_at": _d(p.created_at),
    }


ROLE_FOR_SOURCE = {
    "patient_manual": "patient",
    "caregiver_manual": "caregiver",
    "clinic": "clinician",
    "lab_import": "clinician",
}


def inr_result(r: m.InrResult) -> dict[str, Any]:
    return {
        "id": r.id,
        "patient_id": r.patient_id,
        "value": r.value,
        "sample_date": _d(r.sample_date),
        "lab_name": r.lab_name,
        "entered_by_user_id": r.entered_by,
        "entered_by_role": ROLE_FOR_SOURCE.get(r.source, "patient"),
        "source": r.source,
        "entered_at": _d(r.entered_at),
        "attachment_path": f"doc:{r.document_id}" if r.document_id else None,
        "classification": r.classification,
        "plan_id": r.plan_id,
        "plan_lower": r.plan_lower,
        "plan_upper": r.plan_upper,
        "ruleset": r.ruleset,
        "review_status": r.review_status,
        "reviewed_by": r.reviewed_by,
        "reviewed_at": _d(r.reviewed_at),
        "review_note": r.review_note,
    }


def prescription(r: m.AnticoagPrescription) -> dict[str, Any]:
    return {
        "id": r.id,
        "patient_id": r.patient_id,
        "drug": r.drug,
        "tablet_strength": r.tablet_strength,
        "weekly_dose_json": json.dumps(r.weekly_dose_mg),
        "effective_from": _d(r.effective_from),
        "next_inr_date": _d(r.next_inr_date),
        "instructions": r.instructions,
        "prescribed_by": r.prescribed_by,
        "created_at": _d(r.created_at),
        "is_active": r.is_active,
    }


def medication(r: m.Medication) -> dict[str, Any]:
    return {
        "id": r.id,
        "patient_id": r.patient_id,
        "name": r.name,
        "dose": r.dose,
        "frequency": r.frequency,
        "timing": r.timing,
        "instructions": r.instructions,
        "is_anticoagulant": r.is_anticoagulant,
        "is_active": r.is_active,
        "prescribed_by": r.prescribed_by,
        "reminder_times": ",".join(r.reminder_times or []),
        "updated_at": _d(r.updated_at),
    }


def dose_log(r: m.DoseLog) -> dict[str, Any]:
    return {
        "id": r.id,
        "patient_id": r.patient_id,
        "medication_id": r.medication_id,
        "date": _d(r.day),
        "taken": r.taken,
        "note": r.note,
        "recorded_at": _d(r.recorded_at),
    }


def document(r: m.Document) -> dict[str, Any]:
    return {
        "id": r.id,
        "patient_id": r.patient_id,
        "type": r.doc_type,
        "investigation_date": _d(r.investigation_date),
        "uploaded_at": _d(r.uploaded_at),
        "file_path": f"doc:{r.id}",
        "mime_type": r.mime_type,
        "size_bytes": r.size_bytes,
        "notes": r.notes,
        "review_status": r.review_status,
        "clinician_comment": r.clinician_comment,
        "reviewed_by": r.reviewed_by,
        "reviewed_at": _d(r.reviewed_at),
    }


def symptom(r: m.SymptomReport) -> dict[str, Any]:
    return {
        "id": r.id,
        "patient_id": r.patient_id,
        "answers_json": json.dumps(r.answers),
        "level": r.level,
        "triggered_rules": ",".join(r.triggered_rules),
        "ruleset_version": r.ruleset_version,
        "free_text": r.free_text,
        "free_text_language": r.free_text_language,
        "submitted_at": _d(r.submitted_at),
        "review_status": r.review_status,
        "clinician_note": r.clinician_note,
        "reviewed_by": r.reviewed_by,
    }


def message(r: m.Message) -> dict[str, Any]:
    return {
        "id": r.id,
        "patient_id": r.patient_id,
        "text": r.text,
        "language": r.language,
        "created_at": _d(r.created_at),
        "reply": r.reply,
        "replied_by": r.replied_by,
        "replied_at": _d(r.replied_at),
    }


def appointment(r: m.Appointment) -> dict[str, Any]:
    return {
        "id": r.id,
        "patient_id": r.patient_id,
        "date_time": _d(r.date_time),
        "place": r.place,
        "purpose": r.purpose,
        "created_by": r.created_by,
    }


def note(r: m.ClinicalNote) -> dict[str, Any]:
    return {"id": r.id, "patient_id": r.patient_id, "author": r.author, "text": r.text, "created_at": _d(r.created_at)}


def consent(r: m.Consent) -> dict[str, Any]:
    return {
        "id": r.id,
        "patient_id": r.patient_id,
        "purpose": r.purpose,
        "granted": r.granted,
        "notice_version": r.notice_version,
        "timestamp": _d(r.timestamp),
        "recorded_role": r.recorded_role,
    }


def privacy_request(r: m.PrivacyRequest) -> dict[str, Any]:
    return {
        "id": r.id,
        "patient_id": r.patient_id,
        "type": r.req_type,
        "details": r.details,
        "status": r.status,
        "created_at": _d(r.created_at),
        "resolution": r.resolution,
        "resolved_at": _d(r.resolved_at),
    }


def incident(r: m.SecurityIncident) -> dict[str, Any]:
    return {
        "id": r.id,
        "reported_by": r.reported_by,
        "detected_at": _d(r.detected_at),
        "description": r.description,
        "severity": r.severity,
        "actions_taken": r.actions_taken,
        "status": r.status,
    }


def audit(r: m.AuditLog) -> dict[str, Any]:
    return {
        "id": r.id,
        "timestamp": _d(r.ts),
        "actor_user_id": r.actor_user_id or 0,
        "actor_role": r.actor_role,
        "action": r.action,
        "entity": r.entity,
        "entity_id": r.entity_id,
        "patient_id": r.patient_id,
        "details": r.details,
        "prev_hash": r.prev_hash,
        "hash": r.hash,
        "stream": r.stream,
        "seq": r.seq,
    }


def protocol_note(r: m.ProtocolNote) -> dict[str, Any]:
    return {
        "id": r.id,
        "category": r.category,
        "note": r.note,
        "version": r.version,
        "edited_by": r.edited_by,
        "edited_at": _d(r.edited_at),
    }


def alert(r: m.Alert, overdue: bool = False) -> dict[str, Any]:
    return {
        "id": r.id,
        "patient_id": r.patient_id,
        "source_type": r.source_type,
        "source_id": r.source_id,
        "severity": r.severity,
        "summary": r.summary,
        "status": r.status,
        "created_at": _d(r.created_at),
        "acknowledged_by": r.acknowledged_by,
        "acknowledged_at": _d(r.acknowledged_at),
        "resolved_by": r.resolved_by,
        "resolved_at": _d(r.resolved_at),
        "resolution_note": r.resolution_note,
        "ack_overdue": overdue,
    }


def monitoring_plan(p: m.MonitoringPlan, thresholds: list[m.MonitoringThreshold]) -> dict[str, Any]:
    return {
        "id": p.id,
        "patient_id": p.patient_id,
        "frequency_instructions": p.frequency_instructions,
        "escalation_instructions": p.escalation_instructions,
        "guideline_ref": p.guideline_ref,
        "protocol_version": p.protocol_version,
        "approved_by": p.approved_by,
        "approval_date": _d(p.approval_date),
        "is_active": p.is_active,
        "created_at": _d(p.created_at),
        "thresholds": [
            {
                "parameter": t.parameter,
                "alert_low": t.alert_low,
                "alert_high": t.alert_high,
                "urgent_low": t.urgent_low,
                "urgent_high": t.urgent_high,
                "window_days": t.window_days,
            }
            for t in thresholds
        ],
    }


def vital(r: m.VitalReading) -> dict[str, Any]:
    return {
        "id": r.id,
        "patient_id": r.patient_id,
        "parameter": r.parameter,
        "value": r.value,
        "value2": r.value2,
        "unit": r.unit,
        "measured_at": _d(r.measured_at),
        "recorded_at": _d(r.recorded_at),
        "source": r.source,
        "device_model": r.device_model,
        "device_id": r.device_id,
        "context": r.context,
        "entered_by": r.entered_by,
        "classification": r.classification,
        "flags": r.flags,
        "plan_id": r.plan_id,
        "review_status": r.review_status,
        "reviewed_by": r.reviewed_by,
        "reviewed_at": _d(r.reviewed_at),
        "review_note": r.review_note,
    }


def diet_template(t: m.DietTemplate) -> dict[str, Any]:
    return {
        "id": t.id,
        "key": t.key,
        "version": t.version,
        "title": t.title,
        "procedures": t.procedures,
        "phase": t.phase,
        "condition": t.condition,
        "content": t.content,
        "status": t.status,
        "authored_by": t.authored_by,
        "approved_by": t.approved_by,
        "approved_at": _d(t.approved_at),
        "source_note": t.source_note,
    }


def diet_plan(p: m.DietPlan) -> dict[str, Any]:
    return {
        "id": p.id,
        "patient_id": p.patient_id,
        "template_ids": p.template_ids,
        "content": p.content_snapshot,
        "phase": p.phase,
        "sodium_restriction": p.sodium_restriction,
        "fluid_limit_ml_per_day": p.fluid_limit_ml_per_day,
        "diabetic_notes": p.diabetic_notes,
        "renal_notes": p.renal_notes,
        "anticoagulation_notes": p.anticoagulation_notes,
        "other_restrictions": p.other_restrictions,
        "patient_instructions": p.patient_instructions,
        "valid_from": _d(p.valid_from),
        "review_date": _d(p.review_date),
        "approved_by": p.approved_by,
        "approval_date": _d(p.approval_date),
        "is_active": p.is_active,
        "created_at": _d(p.created_at),
    }


def page(items: list[dict], total: int, limit: int, offset: int) -> dict[str, Any]:
    return {"items": items, "total": total, "limit": limit, "offset": offset}
