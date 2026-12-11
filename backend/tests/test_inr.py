import uuid
from datetime import date, timedelta

from .conftest import PLAN, register_and_activate, staff_headers

TODAY = date.today()


def d(days_ago: int) -> str:
    return (TODAY - timedelta(days=days_ago)).isoformat()


async def setup(client, with_plan=True):
    dr = await staff_headers(client)
    reg, hp = await register_and_activate(client, dr)
    pid = reg["patient"]["id"]
    if with_plan:
        r = await client.post(f"/patients/{pid}/inr-plans", json=PLAN, headers=dr)
        assert r.status_code == 201, r.text
    return dr, hp, pid


async def submit(client, h, pid, value, days_ago=0, key=None, confirmed=False):
    headers = dict(h)
    if key:
        headers["Idempotency-Key"] = key
    return await client.post(
        f"/patients/{pid}/inr-results",
        headers=headers,
        json={"value": value, "sample_date": d(days_ago), "confirmed": confirmed},
    )


async def test_classification_against_plan_and_alerts(client):
    dr, hp, pid = await setup(client)
    cases = [
        ("2.4", 1, "withinRange", "ok"),
        ("1.6", 2, "belowRange", "contactToday"),
        ("3.6", 3, "aboveRange", "contactToday"),
        ("6.2", 4, "criticalHigh", "urgent"),
    ]
    for v, ago, cls, alert in cases:
        r = await submit(client, hp, pid, v, ago)
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["evaluation"]["classification"] == cls
        assert body["evaluation"]["alert"] == alert
        assert body["result"]["review_status"] == "pending"
        assert body["result"]["source"] == "patient_manual"
        assert body["result"]["plan_lower"] == 2.0
    alerts = (await client.get("/alerts", headers=dr)).json()
    assert alerts["total"] == 3  # below, above, critical
    sev = sorted(a["severity"] for a in alerts["items"])
    assert sev == ["attention", "attention", "urgent"]


async def test_no_plan_means_no_interpretation(client):
    dr, hp, pid = await setup(client, with_plan=False)
    r = await submit(client, hp, pid, "2.5")
    assert r.status_code == 201
    ev = r.json()["evaluation"]
    assert ev["classification"] == "noApprovedPlan"
    assert ev["lower"] is None
    assert "inr.msg.within" not in ev["message_keys"]


async def test_entry_validation_and_confirmation(client):
    dr, hp, pid = await setup(client)
    r = await submit(client, hp, pid, "abc")
    assert r.status_code == 200 and r.json()["check"]["error"] == "notANumber" and "result" not in r.json()
    r = await submit(client, hp, pid, "25")
    assert r.json()["check"]["error"] == "outOfEntryRange"
    r = await client.post(
        f"/patients/{pid}/inr-results",
        headers=hp,
        json={"value": "2.5", "sample_date": (TODAY + timedelta(days=2)).isoformat()},
    )
    assert r.json()["check"]["error"] == "futureDate"
    r = await submit(client, hp, pid, "9.4", 5)
    assert r.status_code == 200 and r.json()["check"]["needs_confirmation"] is True
    r = await submit(client, hp, pid, "9.4", 5, confirmed=True)
    assert r.status_code == 201 and r.json()["evaluation"]["classification"] == "criticalHigh"
    r = await submit(client, hp, pid, "२.५", 6)
    assert r.status_code == 201 and r.json()["result"]["value"] == 2.5


async def test_duplicate_and_idempotent_retry(client):
    dr, hp, pid = await setup(client)
    key = "inr-" + uuid.uuid4().hex
    r1 = await submit(client, hp, pid, "2.6", 1, key=key)
    r2 = await submit(client, hp, pid, "2.6", 1, key=key)  # network retry
    assert r1.status_code == r2.status_code == 201
    assert r1.json()["result"]["id"] == r2.json()["result"]["id"]
    r3 = await submit(client, hp, pid, "2.6", 1)  # same value/day without key
    assert r3.json()["check"]["error"] == "duplicate"
    assert (await client.get(f"/patients/{pid}/inr-results", headers=hp)).json()["total"] == 1


async def test_plan_rules(client):
    dr, hp, pid = await setup(client, with_plan=False)
    bad = {**PLAN, "target_inr": 4.0}
    r = await client.post(f"/patients/{pid}/inr-plans", json=bad, headers=dr)
    assert r.status_code == 422 and "Target INR" in str(r.json())
    r = await client.post(f"/patients/{pid}/inr-plans", json={**PLAN, "attested": False}, headers=dr)
    assert r.status_code == 422
    r = await client.post(f"/patients/{pid}/inr-plans", json={**PLAN, "critical_high": 2.8}, headers=dr)
    assert r.status_code == 422
    for version in ("A", "B"):
        r = await client.post(f"/patients/{pid}/inr-plans", json={**PLAN, "protocol_version": version}, headers=dr)
        assert r.status_code == 201
    plans = (await client.get(f"/patients/{pid}/inr-plans", headers=dr)).json()
    assert len(plans) == 2 and sum(p["is_active"] for p in plans) == 1
    assert (await client.get(f"/patients/{pid}/inr-plan", headers=hp)).json()["protocol_version"] == "B"


async def test_clinician_entry_is_verified_without_alert(client):
    dr, hp, pid = await setup(client)
    r = await submit(client, dr, pid, "3.8", 1)
    assert r.status_code == 201
    assert r.json()["result"]["review_status"] == "verified"
    assert r.json()["result"]["source"] == "clinic"
    assert (await client.get("/alerts", headers=dr)).json()["total"] == 0


async def test_review_and_summary(client):
    dr, hp, pid = await setup(client)
    rid = (await submit(client, hp, pid, "2.2", 1)).json()["result"]["id"]
    assert (
        await client.post(f"/inr-results/{rid}/review", json={"status": "verified", "note": "ok"}, headers=hp)
    ).status_code == 403
    r = await client.post(f"/inr-results/{rid}/review", json={"status": "verified", "note": "ok"}, headers=dr)
    assert r.json()["review_status"] == "verified"
    s = (await client.get(f"/patients/{pid}/summary", headers=hp)).json()
    assert s["latest_inr"]["id"] == rid and s["plan"]["target_inr"] == 2.5


async def test_prescription_versioning_and_next_date(client):
    dr, hp, pid = await setup(client)
    rx = {
        "drug": "Warfarin",
        "tablet_strength": "5 mg",
        "weekly_dose_mg": [5, 5, 2.5, 5, 5, 2.5, 5],
        "effective_from": d(0),
        "next_inr_date": (TODAY + timedelta(days=7)).isoformat(),
        "prescribed_by": "Dr Test",
        "attested": True,
    }
    assert (await client.post(f"/patients/{pid}/prescriptions", json=rx, headers=dr)).status_code == 201
    assert (
        await client.post(f"/patients/{pid}/prescriptions", json={**rx, "weekly_dose_mg": [5] * 7}, headers=dr)
    ).status_code == 201
    rows = (await client.get(f"/patients/{pid}/prescriptions", headers=hp)).json()
    assert [r["is_active"] for r in rows] == [True, False]
    assert (await client.get(f"/patients/{pid}/inr-plan", headers=hp)).json()["next_test_date"] == rx["next_inr_date"]
    bad = {**rx, "weekly_dose_mg": [50] * 7}
    assert (await client.post(f"/patients/{pid}/prescriptions", json=bad, headers=dr)).status_code == 422
