"""Test fixtures: a real PostgreSQL test database (migrated with Alembic), an ASGI
client, and helpers for synthetic accounts. No real patient data is used."""

from __future__ import annotations

import base64
import os
import tempfile
from datetime import date, timedelta

import pytest

os.environ["CC_ENVIRONMENT"] = "test"
os.environ["CC_DATABASE_URL"] = os.environ.get(
    "CC_TEST_DATABASE_URL", "postgresql+asyncpg://cc:cc_dev_pw@localhost:5432/cardioconnect_test"
)
os.environ["CC_JWT_SECRET"] = "test-only-secret-" + "x" * 40
os.environ["CC_MASTER_KEYS"] = "k1:" + base64.b64encode(bytes(range(32))).decode()
os.environ["CC_ACTIVE_KEY_ID"] = "k1"
os.environ["CC_REQUIRE_STAFF_TOTP"] = "false"
os.environ["CC_DOCUMENT_DIR"] = tempfile.mkdtemp(prefix="cc-docs-")
os.environ["CC_RATE_LIMIT_PER_MINUTE"] = "1000000"
os.environ["CC_LOGIN_RATE_LIMIT_PER_MINUTE"] = "1000000"

import httpx  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

from app import db as dbmod  # noqa: E402
from app.main import app  # noqa: E402
from app.models import User  # noqa: E402
from app.security import hash_password  # noqa: E402

STAFF_SECRET = "Clinician-Pass-2026!"
PIN = "482615"
SYNC_URL = os.environ["CC_DATABASE_URL"].replace("+asyncpg", "+psycopg2")
BACKEND_DIR = os.path.dirname(os.path.dirname(__file__))


@pytest.fixture(scope="session", autouse=True)
def migrated_db():
    eng = create_engine(SYNC_URL)
    with eng.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
    eng.dispose()
    cfg = Config(os.path.join(BACKEND_DIR, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(BACKEND_DIR, "migrations"))
    os.environ["CC_MIGRATION_URL"] = SYNC_URL
    command.upgrade(cfg, "head")
    yield


@pytest.fixture(autouse=True)
def clean_tables():
    eng = create_engine(SYNC_URL)
    with eng.begin() as c:
        tables = [
            r[0]
            for r in c.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename <> 'alembic_version'")
            )
        ]
        c.execute(text("TRUNCATE " + ", ".join(tables) + " RESTART IDENTITY CASCADE"))
    eng.dispose()
    from app.main import limiter

    limiter.windows.clear()
    yield


@pytest.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test/api/v1") as c:
        yield c
    await dbmod.dispose_engine()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def make_staff(login_id: str, name: str = "Dr Test", role: str = "clinician") -> int:
    async with dbmod.sessionmaker()() as s:
        u = User(
            role=role,
            login_id=login_id,
            display_name=name,
            password_hash=hash_password(STAFF_SECRET),
            is_activated=True,
        )
        s.add(u)
        await s.commit()
        return u.id


async def login(client, role: str, identifier: str, secret: str, totp: str | None = None) -> dict:
    r = await client.post(
        "/auth/login", json={"role": role, "identifier": identifier, "secret": secret, "totp_code": totp}
    )
    assert r.status_code == 200, r.text
    return r.json()


def bearer(tokens: dict) -> dict:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


async def staff_headers(client, login_id: str = "DR1", name: str = "Dr Test", role: str = "clinician") -> dict:
    await make_staff(login_id, name, role)
    return bearer(await login(client, role, login_id, STAFF_SECRET))


def registration(**over) -> dict:
    body = {
        "name": "Synthetic Patient",
        "dob": "1965-03-15",
        "sex": "female",
        "mobile": "9000000001",
        "district": "Dehradun",
        "pin_code": "248001",
        "language": "hi",
        "hospital_ref": "SYN-1",
        "profile": {
            "surgery_date": (date.today() - timedelta(days=20)).isoformat(),
            "procedure": "mechanicalValveReplacement",
            "valve_position": "aortic",
            "prosthesis_kind": "mechanical",
            "anticoag_decision": "indicated",
        },
        "consents": {"coreCare": True, "reminders": True, "caregiverAccess": False},
        "is_synthetic": True,
    }
    body.update(over)
    return body


async def register_and_activate(client, dr: dict, **over) -> tuple[dict, dict]:
    """Returns (registration_response, patient_headers)."""
    r = await client.post("/patients", json=registration(**over), headers=dr)
    assert r.status_code == 201, r.text
    reg = r.json()
    a = await client.post(
        "/auth/activate",
        json={
            "role": "patient",
            "identifier": reg["patient_code"],
            "activation_code": reg["activation_code"],
            "new_secret": PIN,
        },
    )
    assert a.status_code == 200, a.text
    return reg, bearer(a.json())


PLAN = {
    "anticoagulant": "Warfarin",
    "target_inr": 2.5,
    "lower_limit": 2.0,
    "upper_limit": 3.0,
    "critical_high": 5.0,
    "repeat_instructions": "SYNTHETIC",
    "guideline_ref": "SYNTHETIC TEST VALUES",
    "protocol_version": "T1",
    "approved_by": "Dr Test",
    "approval_date": date.today().isoformat(),
    "effective_from": date.today().isoformat(),
    "attested": True,
}
