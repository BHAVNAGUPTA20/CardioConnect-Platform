"""Security tests: patient-level access control (IDOR), roles, caregiver authorisation,
consent enforcement, and admin least privilege."""

from sqlalchemy import select

from app import db as dbmod
from app.models import AuditLog

from .conftest import PIN, PLAN, bearer, register_and_activate, staff_headers

PATIENT_GETS = [
    "/patients/{id}",
    "/patients/{id}/summary",
    "/patients/{id}/profile",
    "/patients/{id}/inr-results",
    "/patients/{id}/vitals",
    "/patients/{id}/documents",
    "/patients/{id}/symptoms",
    "/patients/{id}/messages",
    "/patients/{id}/export",
    "/patients/{id}/diet-plan",
    "/patients/{id}/monitoring-plan",
    "/patients/{id}/medications",
    "/patients/{id}/consents",
]


async def test_patient_cannot_read_another_patient(client):
    dr = await staff_headers(client)
    a, ha = await register_and_activate(client, dr, mobile="9000000001")
    b, _ = await register_and_activate(client, dr, mobile="9000000002", name="Other Synthetic")
    for path in PATIENT_GETS:
        r = await client.get(path.format(id=b["patient"]["id"]), headers=ha)
        assert r.status_code == 404, f"{path} leaked: {r.status_code}"
    # Writes into another patient's record are refused too.
    r = await client.post(
        f"/patients/{b['patient']['id']}/inr-results", headers=ha, json={"value": "2.5", "sample_date": "2026-12-01"}
    )
    assert r.status_code == 404
    async with dbmod.sessionmaker()() as s:
        denials = (await s.execute(select(AuditLog).where(AuditLog.action == "access_denied"))).scalars().all()
    assert len(denials) >= len(PATIENT_GETS)


async def test_clinician_limited_to_care_team(client):
    dr1 = await staff_headers(client, "DR1")
    dr2 = await staff_headers(client, "DR2", "Dr Two")
    reg, _ = await register_and_activate(client, dr1)
    pid = reg["patient"]["id"]
    assert (await client.get(f"/patients/{pid}", headers=dr2)).status_code == 404
    assert (await client.get("/patients", headers=dr2)).json()["total"] == 0
    me2 = (await client.get("/auth/me", headers=dr2)).json()["user"]["id"]
    assert (await client.post(f"/patients/{pid}/care-team", json={"user_id": me2}, headers=dr1)).status_code == 201
    assert (await client.get(f"/patients/{pid}", headers=dr2)).status_code == 200
    assert (await client.get("/patients", headers=dr2)).json()["total"] == 1


async def test_admin_has_no_clinical_access(client):
    dr = await staff_headers(client, "DR1")
    admin = await staff_headers(client, "ADMIN1", "Admin", role="admin")
    reg, _ = await register_and_activate(client, dr)
    pid = reg["patient"]["id"]
    assert (await client.get(f"/patients/{pid}/summary", headers=admin)).status_code == 404
    assert (await client.get("/patients", headers=admin)).status_code == 403
    assert (await client.get("/privacy-requests", headers=admin)).status_code == 200


async def test_patient_cannot_change_clinical_plan_or_prescription(client):
    dr = await staff_headers(client)
    reg, hp = await register_and_activate(client, dr)
    pid = reg["patient"]["id"]
    assert (await client.post(f"/patients/{pid}/inr-plans", json=PLAN, headers=hp)).status_code == 403
    assert (
        await client.put(f"/patients/{pid}/next-inr-date", json={"next_test_date": "2027-01-01"}, headers=hp)
    ).status_code == 403
    rx = {
        "drug": "Warfarin",
        "weekly_dose_mg": [5] * 7,
        "effective_from": "2026-12-01",
        "prescribed_by": "me",
        "attested": True,
    }
    assert (await client.post(f"/patients/{pid}/prescriptions", json=rx, headers=hp)).status_code == 403
    assert (await client.post(f"/patients/{pid}/medications", json={"name": "X"}, headers=hp)).status_code == 403
    assert (
        await client.post(
            f"/patients/{pid}/monitoring-plans",
            headers=hp,
            json={
                "guideline_ref": "x",
                "protocol_version": "x",
                "approved_by": "x",
                "approval_date": "2026-12-01",
                "thresholds": [],
                "attested": True,
            },
        )
    ).status_code == 403
    assert (await client.get("/dashboard", headers=hp)).status_code == 403
    assert (await client.get(f"/patients/{pid}/notes", headers=hp)).status_code == 403


async def test_caregiver_access_follows_patient_authorisation(client):
    dr = await staff_headers(client)
    reg, hp = await register_and_activate(
        client,
        dr,
        consents={"coreCare": True, "caregiverAccess": True},
        caregiver={"name": "Synthetic Caregiver", "phone": "9100000001", "relationship": "son"},
    )
    pid = reg["patient"]["id"]
    cg = reg["caregiver"]
    act = await client.post(
        "/auth/activate",
        json={
            "role": "caregiver",
            "identifier": cg["login_id"],
            "activation_code": cg["activation_code"],
            "new_secret": "739164",
        },
    )
    assert act.status_code == 200
    hc = bearer(act.json())
    assert act.json()["context"]["patient_ids"] == [pid]
    assert (await client.get(f"/patients/{pid}/summary", headers=hc)).status_code == 200
    # Caregiver may submit data for the patient
    r = await client.post(
        f"/patients/{pid}/inr-results", headers=hc, json={"value": "2.4", "sample_date": "2026-12-01"}
    )
    assert r.status_code == 201 and r.json()["result"]["source"] == "caregiver_manual"
    # ...but cannot change consent, export data, or authorise itself
    assert (
        await client.post(f"/patients/{pid}/consents", json={"purpose": "coreCare", "granted": False}, headers=hc)
    ).status_code == 403
    assert (await client.get(f"/patients/{pid}/export", headers=hc)).status_code == 403
    assert (
        await client.put(f"/patients/{pid}/caregiver-authorisation", json={"allow": True}, headers=hc)
    ).status_code == 403
    # Patient revokes: caregiver session ends at once and new logins are refused.
    assert (
        await client.put(f"/patients/{pid}/caregiver-authorisation", json={"allow": False}, headers=hp)
    ).status_code == 204
    assert (await client.get(f"/patients/{pid}/summary", headers=hc)).status_code == 401
    r = await client.post("/auth/login", json={"role": "caregiver", "identifier": "9100000001", "secret": "739164"})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "caregiver_not_authorised"


async def test_withdrawn_consent_blocks_writes_not_reads(client):
    dr = await staff_headers(client)
    reg, hp = await register_and_activate(client, dr)
    pid = reg["patient"]["id"]
    assert (
        await client.post(f"/patients/{pid}/consents", json={"purpose": "coreCare", "granted": False}, headers=hp)
    ).status_code == 201
    r = await client.post(
        f"/patients/{pid}/inr-results", headers=hp, json={"value": "2.5", "sample_date": "2026-12-01"}
    )
    assert r.status_code == 403 and r.json()["detail"]["code"] == "consent_required"
    assert (await client.get(f"/patients/{pid}/inr-results", headers=hp)).status_code == 200


async def test_unauthenticated_requests_rejected(client):
    for path in ["/patients", "/patients/1", "/dashboard", "/alerts", "/audit", "/diet/templates"]:
        assert (await client.get(path)).status_code == 401, path


async def test_search_is_injection_safe(client):
    dr = await staff_headers(client)
    await register_and_activate(client, dr)
    r = await client.get("/patients", params={"q": "' OR 1=1; DROP TABLE patients; --"}, headers=dr)
    assert r.status_code == 200 and r.json()["total"] == 0
    assert (await client.get("/patients", headers=dr)).json()["total"] == 1


async def test_validation_errors_do_not_echo_input(client):
    dr = await staff_headers(client)
    r = await client.post("/patients", json={"name": "Secret Name Ravi", "mobile": "123"}, headers=dr)
    assert r.status_code == 422
    assert "Secret Name Ravi" not in r.text


async def test_pin_login_by_patient_code(client):
    dr = await staff_headers(client)
    reg, _ = await register_and_activate(client, dr)
    r = await client.post(
        "/auth/login", json={"role": "patient", "identifier": reg["patient_code"].lower(), "secret": PIN}
    )
    assert r.status_code == 200
