"""Documents (encryption at rest), audit integrity, erasure, alerts, dashboard, rate
limiting, and engine parity with the Flutter app."""

import json
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import select, text

from app import db as dbmod
from app.config import get_settings
from app.engines import inr, symptoms
from app.models import AuditLog, Document

from .conftest import PLAN, register_and_activate, staff_headers

PDF = b"%PDF-1.4\n% synthetic test document SYNTHETIC-MARKER-123\n%%EOF"
VECTORS = Path(__file__).resolve().parents[2] / "shared" / "test_vectors"


async def upload(client, h, pid, data=PDF, name="r.pdf", doc_type="ecgPdf"):
    return await client.post(
        f"/patients/{pid}/documents",
        headers=h,
        files={"file": (name, data, "application/pdf")},
        data={"doc_type": doc_type, "investigation_date": date.today().isoformat()},
    )


async def test_documents_encrypted_at_rest_and_access_controlled(client):
    dr = await staff_headers(client)
    a, ha = await register_and_activate(client, dr, mobile="9000000001")
    b, hb = await register_and_activate(client, dr, mobile="9000000002", name="Other")
    r = await upload(client, ha, a["patient"]["id"])
    assert r.status_code == 201, r.text
    doc_id = r.json()["id"]
    async with dbmod.sessionmaker()() as s:
        d = await s.get(Document, doc_id)
    files = list(Path(get_settings().document_dir).rglob(d.storage_key))
    assert files and b"SYNTHETIC-MARKER-123" not in files[0].read_bytes(), "file must be encrypted on disk"
    got = await client.get(f"/documents/{doc_id}/content", headers=ha)
    assert got.status_code == 200 and got.content == PDF and got.headers["cache-control"] == "no-store"
    assert (await client.get(f"/documents/{doc_id}/content", headers=hb)).status_code == 404
    assert (await client.get(f"/documents/{doc_id}/content", headers=dr)).status_code == 200


async def test_upload_validation(client):
    dr = await staff_headers(client)
    reg, hp = await register_and_activate(client, dr)
    pid = reg["patient"]["id"]
    assert (await upload(client, hp, pid, data=b"MZ\x90\x00 fake exe", name="x.pdf")).status_code == 415
    assert (await upload(client, hp, pid, data=b"")).status_code == 422
    big = b"%PDF" + b"0" * (get_settings().max_upload_mb * 1024 * 1024 + 10)
    assert (await upload(client, hp, pid, data=big)).status_code == 413
    assert (await upload(client, hp, pid, doc_type="malware")).status_code == 422


async def test_tampered_ciphertext_is_rejected(client):
    dr = await staff_headers(client)
    reg, hp = await register_and_activate(client, dr)
    doc_id = (await upload(client, hp, reg["patient"]["id"])).json()["id"]
    async with dbmod.sessionmaker()() as s:
        d = await s.get(Document, doc_id)
    f = next(Path(get_settings().document_dir).rglob(d.storage_key))
    raw = bytearray(f.read_bytes())
    raw[-1] ^= 0xFF
    f.write_bytes(bytes(raw))
    r = await client.get(f"/documents/{doc_id}/content", headers=hp)
    assert r.status_code == 500 and b"SYNTHETIC" not in r.content


async def test_audit_chain_is_append_only_and_tamper_evident(client):
    dr = await staff_headers(client)
    admin = await staff_headers(client, "ADMIN1", "Admin", role="admin")
    reg, hp = await register_and_activate(client, dr)
    await client.post(f"/patients/{reg['patient']['id']}/inr-plans", json=PLAN, headers=dr)
    assert (await client.get("/audit/verify", headers=admin)).json()["intact"] is True
    # The database refuses UPDATE / DELETE on the audit log.
    async with dbmod.sessionmaker()() as s:
        with pytest.raises(Exception, match="append-only"):
            await s.execute(text("UPDATE audit_log SET details='x' WHERE id=1"))
            await s.commit()
    # Even if someone with superuser rights bypasses the trigger, verification detects it.
    async with dbmod.sessionmaker()() as s:
        await s.execute(text("SET session_replication_role = replica"))
        target = await s.scalar(select(AuditLog.id).where(AuditLog.action == "save_inr_plan"))
        await s.execute(text("UPDATE audit_log SET details='forged' WHERE id=:i"), {"i": target})
        await s.commit()
    res = (await client.get("/audit/verify", headers=admin)).json()
    assert res["intact"] is False and target in res["broken"].values()


async def test_reads_are_audited(client):
    dr = await staff_headers(client)
    reg, hp = await register_and_activate(client, dr)
    pid = reg["patient"]["id"]
    await client.get(f"/patients/{pid}/summary", headers=dr)
    rows = (await client.get("/audit", params={"patient_id": pid}, headers=dr)).json()["items"]
    assert any(r["action"] == "read" and r["entity"] == "summary" for r in rows)


async def test_erasure_modes_keep_audit_trail(client):
    dr = await staff_headers(client)
    admin = await staff_headers(client, "ADMIN1", "Admin", role="admin")
    a, ha = await register_and_activate(client, dr, mobile="9000000001")
    b, hb = await register_and_activate(client, dr, mobile="9000000002", name="Other")
    await upload(client, ha, a["patient"]["id"])
    await client.post(f"/patients/{a['patient']['id']}/inr-plans", json=PLAN, headers=dr)
    await client.post(
        f"/patients/{a['patient']['id']}/inr-results",
        headers=ha,
        json={"value": "2.5", "sample_date": date.today().isoformat()},
    )
    r = await client.post(
        f"/patients/{a['patient']['id']}/erase",
        headers=admin,
        json={"retain_clinical_record": True, "reason": "synthetic test"},
    )
    assert r.status_code == 200 and r.json()["files_deleted"] == 1
    assert (await client.get("/auth/me", headers=ha)).status_code == 401
    r = await client.post(
        f"/patients/{b['patient']['id']}/erase",
        headers=admin,
        json={"retain_clinical_record": False, "reason": "synthetic test"},
    )
    assert r.status_code == 200
    async with dbmod.sessionmaker()() as s:
        n = await s.scalar(text("SELECT count(*) FROM audit_log WHERE patient_id=:p"), {"p": b["patient"]["id"]})
        assert n > 0
        assert await s.scalar(text("SELECT count(*) FROM patients WHERE id=:p"), {"p": b["patient"]["id"]}) == 0
        assert (
            await s.scalar(text("SELECT count(*) FROM inr_results WHERE patient_id=:p"), {"p": a["patient"]["id"]}) == 1
        )
    assert (await client.get("/audit/verify", headers=admin)).json()["intact"] is True


async def test_export_has_no_credentials(client):
    dr = await staff_headers(client)
    reg, hp = await register_and_activate(client, dr)
    out = (await client.get(f"/patients/{reg['patient']['id']}/export", headers=hp)).json()
    blob = json.dumps(out)
    assert "password_hash" not in blob and "refresh" not in blob and "argon2" not in blob
    assert out["patient"]["patient_code"] == reg["patient_code"]


async def test_alert_lifecycle_and_sla(client):
    dr = await staff_headers(client)
    reg, hp = await register_and_activate(client, dr)
    pid = reg["patient"]["id"]
    await client.post(f"/patients/{pid}/inr-plans", json=PLAN, headers=dr)
    await client.post(
        f"/patients/{pid}/inr-results", headers=hp, json={"value": "6.0", "sample_date": date.today().isoformat()}
    )
    s = get_settings()
    old = s.alert_ack_sla_minutes
    s.alert_ack_sla_minutes = 0
    try:
        a = (await client.get("/alerts", headers=dr)).json()["items"][0]
        assert a["severity"] == "urgent" and a["ack_overdue"] is True
    finally:
        s.alert_ack_sla_minutes = old
    assert (await client.post(f"/alerts/{a['id']}/resolve", json={"note": ""}, headers=dr)).status_code == 422
    assert (await client.post(f"/alerts/{a['id']}/acknowledge", json={}, headers=dr)).json()["status"] == "acknowledged"
    r = await client.post(f"/alerts/{a['id']}/resolve", json={"note": "Phoned patient; dose plan reviewed"}, headers=dr)
    assert r.json()["status"] == "resolved"
    assert (await client.get("/alerts", headers=dr)).json()["total"] == 0
    other = await staff_headers(client, "DR2", "Dr Two")
    assert (await client.get("/alerts", params={"status": "resolved"}, headers=other)).json()["total"] == 0


async def test_dashboard_scoped_to_care_team(client):
    dr1 = await staff_headers(client, "DR1")
    dr2 = await staff_headers(client, "DR2", "Dr Two")
    reg, hp = await register_and_activate(client, dr1)
    d1 = (await client.get("/dashboard", headers=dr1)).json()
    d2 = (await client.get("/dashboard", headers=dr2)).json()
    assert d1["total_patients"] == 1 and d2["total_patients"] == 0
    assert d1["missing_plan"][0]["patient_id"] == reg["patient"]["id"]


async def test_rate_limiting(client):
    s = get_settings()
    old = s.login_rate_limit_per_minute
    s.login_rate_limit_per_minute = 3
    try:
        codes = []
        for _ in range(5):
            r = await client.post("/auth/login", json={"role": "patient", "identifier": "CC-AAAA-AAAA", "secret": "1"})
            codes.append(r.status_code)
        assert codes[:3] == [401, 401, 401] and codes[3:] == [429, 429]
    finally:
        s.login_rate_limit_per_minute = old


async def test_security_headers(client):
    r = await client.get("/health")
    assert r.status_code == 200
    for h in ("x-request-id", "x-content-type-options", "x-frame-options", "cache-control"):
        assert h in r.headers


def test_inr_engine_matches_shared_vectors():
    from datetime import date as _d

    v = json.loads((VECTORS / "inr_cases.json").read_text())
    for c in v["evaluate"]:
        p = c["plan"]
        pv = (
            None
            if p is None
            else inr.PlanView(
                target=p["target"],
                lower=p["lower"],
                upper=p["upper"],
                critical_low=p["critical_low"],
                critical_high=p["critical_high"],
                approved_by=p["approved_by"],
                approval_date=_d.fromisoformat(p["approval_date"]),
                guideline_ref=p["guideline_ref"],
                protocol_version=p["protocol_version"],
                repeat_instructions=p["repeat_instructions"],
                anticoagulant=p["anticoagulant"],
                is_active=p["is_active"],
            )
        )
        e = inr.evaluate(c["value"], pv)
        assert (e.classification, e.alert, e.message_keys) == (c["classification"], c["alert"], c["message_keys"]), c[
            "name"
        ]
    today = _d(2026, 12, 11)
    for c in v["entry"]:
        value, error, confirm = inr.check_entry(c["raw"], today, today, [])
        assert (value, error, confirm) == (c["value"], c["error"], c["needs_confirmation"]), c["name"]


def test_symptom_engine_matches_shared_vectors():
    v = json.loads((VECTORS / "symptom_cases.json").read_text())
    for c in v["cases"]:
        a = symptoms.assess(c["answers"])
        assert (a.level, [r[0] for r in a.rules]) == (c["level"], c["rules"]), c["name"]


def test_engine_message_keys_exist_in_app_strings():
    """Every translation key a server engine can emit must exist in the app's strings,
    otherwise the patient would see a raw key instead of safety advice."""
    import json
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    en = json.loads((root / "assets/i18n/en.json").read_text(encoding="utf-8"))
    for lang in ("hi", "gbm", "kfy"):
        other = json.loads((root / f"assets/i18n/{lang}.json").read_text(encoding="utf-8"))
        assert set(other) == set(en), lang
    emitted = set()
    for f in (root / "backend/app/engines").glob("*.py"):
        emitted |= set(re.findall(r"[\"']((?:inr|sym|vit)\.(?:msg|level|rule)\.[A-Za-z]+)[\"']", f.read_text()))
    assert any(k.startswith("vit.msg.") for k in emitted)
    missing = sorted(k for k in emitted if k not in en)
    assert not missing, missing
