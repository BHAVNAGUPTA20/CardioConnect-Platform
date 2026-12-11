import uuid
from datetime import UTC, date, datetime, timedelta

from app.seed_data import DRAFT_TEMPLATES

from .conftest import register_and_activate, staff_headers

NOW = datetime.now(UTC)


def ts(hours_ago: float = 0) -> str:
    return (NOW - timedelta(hours=hours_ago)).isoformat()


MON_PLAN = {
    "frequency_instructions": "SYNTHETIC: twice daily",
    "escalation_instructions": "SYNTHETIC: call the clinic",
    "guideline_ref": "SYNTHETIC TEST VALUES",
    "protocol_version": "T1",
    "approved_by": "Dr Test",
    "approval_date": date.today().isoformat(),
    "attested": True,
    "thresholds": [
        {"parameter": "bp_systolic", "alert_low": 90, "alert_high": 150, "urgent_low": 80, "urgent_high": 180},
        {"parameter": "bp_diastolic", "alert_high": 95, "urgent_high": 110},
        {"parameter": "spo2", "alert_low": 92, "urgent_low": 88},
        {"parameter": "weight_gain", "alert_high": 1.5, "urgent_high": 2.5, "window_days": 3},
    ],
}


async def setup(client, plan=True):
    dr = await staff_headers(client)
    reg, hp = await register_and_activate(client, dr)
    pid = reg["patient"]["id"]
    if plan:
        r = await client.post(f"/patients/{pid}/monitoring-plans", json=MON_PLAN, headers=dr)
        assert r.status_code == 201, r.text
    return dr, hp, pid


async def reading(client, h, pid, **kw):
    body = {"measured_at": ts(), **kw}
    return await client.post(f"/patients/{pid}/vitals", json=body, headers=h)


async def test_without_plan_readings_are_stored_uninterpreted(client):
    dr, hp, pid = await setup(client, plan=False)
    r = await reading(client, hp, pid, parameter="heart_rate", value=140)
    assert r.status_code == 201
    assert r.json()["evaluation"]["classification"] == "noPlan"
    assert r.json()["evaluation"]["message_keys"] == ["vit.msg.noPlan"]
    dash = (await client.get("/dashboard", headers=dr)).json()
    assert len(dash["vitals_attention"]) == 1


async def test_classification_flags_and_alerts(client):
    dr, hp, pid = await setup(client)
    r = await reading(client, hp, pid, parameter="blood_pressure", value=130, value2=80)
    assert r.json()["evaluation"]["classification"] == "within"
    r = await reading(client, hp, pid, parameter="blood_pressure", value=160, value2=85, measured_at=ts(1))
    assert r.json()["evaluation"]["classification"] == "attention"
    assert r.json()["evaluation"]["flags"] == ["bp_systolic:high"]
    r = await reading(client, hp, pid, parameter="spo2", value=87)
    assert r.json()["evaluation"]["classification"] == "urgent"
    assert r.json()["evaluation"]["escalation_instructions"] == "SYNTHETIC: call the clinic"
    r = await reading(client, hp, pid, parameter="heart_rate", value=150)
    assert r.json()["evaluation"]["classification"] == "notMonitored"
    alerts = (await client.get("/alerts", headers=dr)).json()
    assert sorted(a["severity"] for a in alerts["items"]) == ["attention", "urgent"]


async def test_weight_gain_window(client):
    dr, hp, pid = await setup(client)
    assert (await reading(client, hp, pid, parameter="weight", value=60.0, measured_at=ts(48))).status_code == 201
    r = await reading(client, hp, pid, parameter="weight", value=61.0, measured_at=ts(24))
    assert r.json()["evaluation"]["classification"] == "within"
    r = await reading(client, hp, pid, parameter="weight", value=62.8)
    assert r.json()["evaluation"]["classification"] == "urgent"
    assert r.json()["evaluation"]["flags"] == ["weight_gain:urgent_high"]


async def test_entry_validation_source_and_units(client):
    dr, hp, pid = await setup(client)
    r = await reading(client, hp, pid, parameter="blood_pressure", value=80, value2=120)
    assert r.status_code == 422 and "Diastolic must be lower" in r.text
    r = await reading(client, hp, pid, parameter="spo2", value=990)
    assert r.status_code == 422
    r = await reading(
        client, hp, pid, parameter="heart_rate", value=80, measured_at=(NOW + timedelta(hours=2)).isoformat()
    )
    assert r.status_code == 422
    r = await reading(client, hp, pid, parameter="heart_rate", value=80, source="clinic")
    assert r.status_code == 422, "a patient must not be able to label data as clinic-measured"
    r = await reading(client, hp, pid, parameter="heart_rate", value=80, source="device")
    assert r.status_code == 422, "device readings need a device model"
    r = await reading(
        client,
        hp,
        pid,
        parameter="heart_rate",
        value=80,
        source="device",
        device_model="Synthetic Oximeter X1",
        device_id="SYN-123",
    )
    assert r.status_code == 201 and r.json()["reading"]["source"] == "device"
    assert r.json()["reading"]["review_status"] == "pending"
    r = await reading(client, hp, pid, parameter="temperature", value=100.4, unit="°F")
    assert r.status_code == 201 and r.json()["reading"]["value"] == 38.0 and r.json()["reading"]["unit"] == "°C"
    r = await reading(client, hp, pid, parameter="blood_glucose", value=140, context="after_meal")
    assert r.status_code == 201
    r = await reading(client, hp, pid, parameter="blood_glucose", value=140, context="tea_time")
    assert r.status_code == 422


async def test_reading_idempotency_and_review(client):
    dr, hp, pid = await setup(client)
    key = "vit-" + uuid.uuid4().hex
    h = {**hp, "Idempotency-Key": key}
    r1 = await reading(client, h, pid, parameter="heart_rate", value=88)
    r2 = await reading(client, h, pid, parameter="heart_rate", value=88)
    assert r1.json()["reading"]["id"] == r2.json()["reading"]["id"]
    page = (await client.get(f"/patients/{pid}/vitals", params={"parameter": "heart_rate"}, headers=hp)).json()
    assert page["total"] == 1
    rid = r1.json()["reading"]["id"]
    assert (await client.post(f"/vitals/{rid}/review", json={"note": "x"}, headers=hp)).status_code == 403
    assert (await client.post(f"/vitals/{rid}/review", json={"note": "seen"}, headers=dr)).json()[
        "review_status"
    ] == "verified"


async def test_monitoring_plan_validation(client):
    dr, hp, pid = await setup(client, plan=False)
    bad = {**MON_PLAN, "thresholds": [{"parameter": "spo2", "alert_low": 95, "urgent_low": 97}]}
    r = await client.post(f"/patients/{pid}/monitoring-plans", json=bad, headers=dr)
    assert r.status_code == 422 and "urgent low" in r.text
    bad = {**MON_PLAN, "thresholds": [{"parameter": "weight_gain", "alert_high": 2}]}
    assert (await client.post(f"/patients/{pid}/monitoring-plans", json=bad, headers=dr)).status_code == 422
    bad = {**MON_PLAN, "thresholds": [{"parameter": "spo2"}]}
    assert (await client.post(f"/patients/{pid}/monitoring-plans", json=bad, headers=dr)).status_code == 422


# ---------------------------------------------------------------------------
# Diet
# ---------------------------------------------------------------------------


async def make_template(client, h, key):
    t = next(x for x in DRAFT_TEMPLATES if x["key"] == key)
    r = await client.post(
        "/diet/templates",
        json={k: t[k] for k in ("key", "title", "procedures", "phase", "condition", "content")},
        headers=h,
    )
    assert r.status_code == 201, r.text
    return r.json()


async def test_diet_four_eyes_and_patient_view(client):
    dr1 = await staff_headers(client, "DR1")
    dr2 = await staff_headers(client, "DR2", "Dr Two")
    reg, hp = await register_and_activate(client, dr1, language="gbm")
    pid = reg["patient"]["id"]
    t = await make_template(client, dr1, "general_early_recovery")
    plan = {
        "template_ids": [t["id"]],
        "phase": "early",
        "fluid_limit_ml_per_day": 1500,
        "sodium_restriction": "As advised in clinic (synthetic)",
        "valid_from": date.today().isoformat(),
        "approved_by": "Dr Two",
        "approval_date": date.today().isoformat(),
        "attested": True,
    }
    r = await client.post(f"/patients/{pid}/diet-plans", json=plan, headers=dr1)
    assert r.status_code == 422 and "template_not_approved" in r.text
    r = await client.post(f"/diet/templates/{t['id']}/approve", headers=dr1)
    assert r.status_code == 403 and "four_eyes" in r.text
    assert (await client.post(f"/diet/templates/{t['id']}/approve", headers=dr2)).json()["status"] == "approved"
    assert (await client.post(f"/patients/{pid}/diet-plans", json=plan, headers=dr1)).status_code == 201
    view = (await client.get(f"/patients/{pid}/diet-plan", headers=hp)).json()
    assert view["fluid_limit_ml_per_day"] == 1500
    # Garhwali patient: no Garhwali content yet -> Hindi fallback, flagged with language used.
    assert view["resolved"][0]["language"] == "hi"
    en = (await client.get(f"/patients/{pid}/diet-plan", params={"lang": "en"}, headers=hp)).json()
    assert en["resolved"][0]["language"] == "en"


async def test_diet_snapshot_survives_template_changes(client):
    dr1 = await staff_headers(client, "DR1")
    dr2 = await staff_headers(client, "DR2", "Dr Two")
    reg, hp = await register_and_activate(client, dr1)
    pid = reg["patient"]["id"]
    t1 = await make_template(client, dr1, "salt_awareness")
    await client.post(f"/diet/templates/{t1['id']}/approve", headers=dr2)
    plan = {
        "template_ids": [t1["id"]],
        "phase": "any",
        "valid_from": date.today().isoformat(),
        "approved_by": "Dr Two",
        "approval_date": date.today().isoformat(),
        "attested": True,
    }
    assert (await client.post(f"/patients/{pid}/diet-plans", json=plan, headers=dr1)).status_code == 201
    t2 = await make_template(client, dr1, "salt_awareness")
    assert t2["version"] == 2
    await client.post(f"/diet/templates/{t2['id']}/approve", headers=dr2)
    templates = {x["id"]: x for x in (await client.get("/diet/templates", headers=dr1)).json()}
    assert templates[t1["id"]]["status"] == "retired"
    view = (await client.get(f"/patients/{pid}/diet-plan", headers=hp)).json()
    assert view["template_ids"] == [t1["id"]]


async def test_diet_suggestions_follow_profile(client):
    dr1 = await staff_headers(client, "DR1")
    dr2 = await staff_headers(client, "DR2", "Dr Two")
    reg, _ = await register_and_activate(client, dr1)  # mechanical valve, anticoagulation indicated
    pid = reg["patient"]["id"]
    for key in ("anticoagulation_food", "diabetes_after_surgery", "heart_healthy_long_term"):
        t = await make_template(client, dr1, key)
        await client.post(f"/diet/templates/{t['id']}/approve", headers=dr2)
    keys = {
        t["key"]
        for t in (await client.get(f"/patients/{pid}/diet-suggestions", params={"phase": "early"}, headers=dr1)).json()
    }
    assert "anticoagulation_food" in keys
    assert "diabetes_after_surgery" not in keys  # no diabetes recorded
    assert "heart_healthy_long_term" not in keys  # CABG-only, long-term phase
