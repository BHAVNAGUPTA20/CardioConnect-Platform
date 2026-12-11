from datetime import UTC, datetime, timedelta

import jwt
import pyotp
from sqlalchemy import update

from app import db as dbmod
from app.config import get_settings
from app.models import RefreshToken

from .conftest import PIN, STAFF_SECRET, bearer, login, make_staff, register_and_activate, registration, staff_headers


async def test_staff_login_and_me(client):
    dr = await staff_headers(client)
    r = await client.get("/auth/me", headers=dr)
    assert r.status_code == 200
    assert r.json()["user"]["role"] == "clinician"
    assert "pin_hash" in r.json()["user"] and r.json()["user"]["pin_hash"] == ""


async def test_wrong_password_counts_down_then_locks(client):
    await make_staff("DR1")
    for i in range(1, 5):
        r = await client.post("/auth/login", json={"role": "clinician", "identifier": "DR1", "secret": "wrong"})
        assert r.status_code == 401
        assert r.json()["detail"]["remaining"] == 5 - i
    r = await client.post("/auth/login", json={"role": "clinician", "identifier": "DR1", "secret": "wrong"})
    assert r.status_code == 423
    r = await client.post("/auth/login", json={"role": "clinician", "identifier": "DR1", "secret": STAFF_SECRET})
    assert r.status_code == 423, "correct password must not bypass an active lockout"


async def test_unknown_user_is_indistinguishable(client):
    r = await client.post("/auth/login", json={"role": "patient", "identifier": "CC-AAAA-AAAA", "secret": "123456"})
    assert r.status_code == 401
    assert r.json()["detail"]["code"] == "unknown_or_wrong"


async def test_patient_activation_flow(client):
    dr = await staff_headers(client)
    reg = (await client.post("/patients", json=registration(), headers=dr)).json()
    code = reg["patient_code"]
    assert code.startswith("CC-")
    # Cannot log in before activation
    r = await client.post("/auth/login", json={"role": "patient", "identifier": code, "secret": PIN})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "not_activated"
    # Wrong activation code
    r = await client.post(
        "/auth/activate",
        json={"role": "patient", "identifier": code, "activation_code": "XXXXX-XXXXX", "new_secret": PIN},
    )
    assert r.status_code == 400
    # Weak PIN
    r = await client.post(
        "/auth/activate",
        json={"role": "patient", "identifier": code, "activation_code": reg["activation_code"], "new_secret": "123456"},
    )
    assert r.status_code == 422
    # Correct
    r = await client.post(
        "/auth/activate",
        json={"role": "patient", "identifier": code, "activation_code": reg["activation_code"], "new_secret": PIN},
    )
    assert r.status_code == 200
    assert r.json()["context"]["patient_ids"] == [reg["patient"]["id"]]
    # Code is single-use
    r = await client.post(
        "/auth/activate",
        json={"role": "patient", "identifier": code, "activation_code": reg["activation_code"], "new_secret": PIN},
    )
    assert r.status_code == 400
    # Login by mobile number also works when unique
    r = await client.post("/auth/login", json={"role": "patient", "identifier": "9000000001", "secret": PIN})
    assert r.status_code == 200


async def test_refresh_rotation_and_reuse_detection(client):
    await make_staff("DR1")
    t1 = await login(client, "clinician", "DR1", STAFF_SECRET)
    r = await client.post("/auth/refresh", json={"refresh_token": t1["refresh_token"]})
    assert r.status_code == 200
    t2 = r.json()
    assert t2["refresh_token"] != t1["refresh_token"]
    assert (await client.get("/auth/me", headers=bearer(t2))).status_code == 200
    # Replaying the rotated token = theft signal: whole family revoked.
    r = await client.post("/auth/refresh", json={"refresh_token": t1["refresh_token"]})
    assert r.status_code == 401 and r.json()["detail"]["code"] == "session_revoked"
    assert (await client.get("/auth/me", headers=bearer(t2))).status_code == 401
    assert (await client.post("/auth/refresh", json={"refresh_token": t2["refresh_token"]})).status_code == 401


async def test_logout_revokes_access_immediately(client):
    await make_staff("DR1")
    t = await login(client, "clinician", "DR1", STAFF_SECRET)
    assert (await client.post("/auth/logout", headers=bearer(t))).status_code == 204
    assert (await client.get("/auth/me", headers=bearer(t))).status_code == 401


async def test_staff_idle_timeout_on_refresh(client):
    await make_staff("DR1")
    t = await login(client, "clinician", "DR1", STAFF_SECRET)
    async with dbmod.sessionmaker()() as s:
        await s.execute(update(RefreshToken).values(last_used_at=datetime.now(UTC) - timedelta(minutes=45)))
        await s.commit()
    r = await client.post("/auth/refresh", json={"refresh_token": t["refresh_token"]})
    assert r.status_code == 401 and r.json()["detail"]["code"] == "idle_timeout"


async def test_forged_and_expired_tokens_rejected(client):
    await make_staff("DR1")
    t = await login(client, "clinician", "DR1", STAFF_SECRET)
    claims = jwt.decode(t["access_token"], options={"verify_signature": False})
    s = get_settings()
    forged = jwt.encode({**claims, "role": "admin"}, "wrong-secret-" + "y" * 40, algorithm="HS256")
    assert (await client.get("/auth/me", headers={"Authorization": f"Bearer {forged}"})).status_code == 401
    role_swap = jwt.encode({**claims, "role": "admin"}, s.jwt_secret, algorithm="HS256")
    assert (await client.get("/auth/me", headers={"Authorization": f"Bearer {role_swap}"})).status_code == 401
    expired = jwt.encode(
        {**claims, "exp": int((datetime.now(UTC) - timedelta(minutes=1)).timestamp())}, s.jwt_secret, algorithm="HS256"
    )
    assert (await client.get("/auth/me", headers={"Authorization": f"Bearer {expired}"})).status_code == 401
    wrong_aud = jwt.encode({**claims, "aud": "other"}, s.jwt_secret, algorithm="HS256")
    assert (await client.get("/auth/me", headers={"Authorization": f"Bearer {wrong_aud}"})).status_code == 401
    unsigned = jwt.encode(claims, key=None, algorithm="none")
    assert (await client.get("/auth/me", headers={"Authorization": f"Bearer {unsigned}"})).status_code == 401
    assert (await client.get("/auth/me")).status_code == 401


async def test_staff_totp_enrolment_and_login(client):
    s = get_settings()
    admin = await staff_headers(client, "ADMIN1", "Admin", role="admin")
    s.require_staff_totp = True
    try:
        r = await client.post(
            "/staff", json={"login_id": "DR9", "display_name": "Dr Nine", "role": "clinician"}, headers=admin
        )
        assert r.status_code == 201
        code = r.json()["activation_code"]
        body = {"role": "clinician", "identifier": "DR9", "activation_code": code, "new_secret": "Strong-Pass-2026!"}
        step1 = await client.post("/auth/activate", json=body)
        assert step1.status_code == 200 and step1.json()["totp_required"]
        secret = step1.json()["totp_secret"]
        bad = await client.post("/auth/activate", json={**body, "totp_code": "000000"})
        assert bad.status_code == 400
        ok = await client.post("/auth/activate", json={**body, "totp_code": pyotp.TOTP(secret).now()})
        assert ok.status_code == 200
        r = await client.post(
            "/auth/login", json={"role": "clinician", "identifier": "DR9", "secret": "Strong-Pass-2026!"}
        )
        assert r.status_code == 401 and r.json()["detail"]["code"] == "totp_required"
        r = await client.post(
            "/auth/login",
            json={
                "role": "clinician",
                "identifier": "DR9",
                "secret": "Strong-Pass-2026!",
                "totp_code": pyotp.TOTP(secret).now(),
            },
        )
        assert r.status_code == 200
    finally:
        s.require_staff_totp = False


async def test_weak_staff_password_rejected(client):
    admin = await staff_headers(client, "ADMIN1", "Admin", role="admin")
    code = (
        await client.post(
            "/staff", json={"login_id": "DR9", "display_name": "Dr Nine", "role": "clinician"}, headers=admin
        )
    ).json()["activation_code"]
    r = await client.post(
        "/auth/activate",
        json={"role": "clinician", "identifier": "DR9", "activation_code": code, "new_secret": "password"},
    )
    assert r.status_code == 422


async def test_credential_reset_scoped_to_care_team(client):
    dr1 = await staff_headers(client, "DR1")
    dr2 = await staff_headers(client, "DR2", "Dr Two")
    reg, _ = await register_and_activate(client, dr1)
    uid = (await client.get("/auth/me", headers=_)).json()["user"]["id"]
    assert (await client.post(f"/staff/users/{uid}/reset", headers=dr2)).status_code == 404
    r = await client.post(f"/staff/users/{uid}/reset", headers=dr1)
    assert r.status_code == 201 and r.json()["activation_code"]
    # Old session is gone and the account must be re-activated.
    assert (await client.get("/auth/me", headers=_)).status_code == 401
    r = await client.post("/auth/login", json={"role": "patient", "identifier": reg["patient_code"], "secret": PIN})
    assert r.status_code == 403


async def test_reset_patient_credentials_by_patient_id(client):
    dr1 = await staff_headers(client, "DR1")
    dr2 = await staff_headers(client, "DR2", "Dr Two")
    reg, hp = await register_and_activate(client, dr1)
    pid = reg["patient"]["id"]
    assert (await client.post(f"/patients/{pid}/reset-credentials", headers=dr2)).status_code == 404
    assert (await client.post(f"/patients/{pid}/reset-credentials", headers=hp)).status_code == 403
    r = await client.post(f"/patients/{pid}/reset-credentials", headers=dr1)
    assert r.status_code == 201
    assert (await client.get("/auth/me", headers=hp)).status_code == 401
    a = await client.post(
        "/auth/activate",
        json={
            "role": "patient",
            "identifier": reg["patient_code"],
            "activation_code": r.json()["activation_code"],
            "new_secret": "739164",
        },
    )
    assert a.status_code == 200
