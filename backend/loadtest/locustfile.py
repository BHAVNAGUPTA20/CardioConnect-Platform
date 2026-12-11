"""CardioConnect load scenarios (synthetic accounts only).

Mix per 20 users: 16 patients, 3 clinicians, 1 caregiver. Think time is between
2 and 8 seconds, which is generous for a follow-up app (real patients use it a few
times a day). Endpoints are grouped by route template in the statistics.
"""

import datetime as dt
import itertools
import json
import os
import random
import uuid

from locust import HttpUser, between, task

ACC = json.load(open(os.environ.get("CC_ACCOUNTS", "work/accounts.json")))
_patients = itertools.cycle(ACC["patients"])
_clinicians = itertools.cycle(ACC["clinicians"])
_caregivers = itertools.cycle(ACC["caregivers"])
PATIENT_SECRET = os.environ.get("CC_PATIENT_SECRET", "482615")
STAFF_SECRET = os.environ.get("CC_STAFF_SECRET", "Synthetic-Staff-2026!")
API = "/api/v1"


def now_iso() -> str:
    return dt.datetime.now(dt.UTC).isoformat()


class _Base(HttpUser):
    abstract = True

    def login(self, role: str, ident: str, secret: str) -> None:
        r = self.client.post(
            f"{API}/auth/login", json={"role": role, "identifier": ident, "secret": secret}, name="POST /auth/login"
        )
        r.raise_for_status()
        self.client.headers["Authorization"] = "Bearer " + r.json()["access_token"]


class PatientUser(_Base):
    weight = 16
    wait_time = between(2, 6)

    def on_start(self):
        acc = next(_patients)
        self.pid = acc["patient_id"]
        self.login("patient", acc["login"], PATIENT_SECRET)

    @task(5)
    def summary(self):
        self.client.get(f"{API}/patients/{self.pid}/summary", name="GET /patients/[id]/summary")

    @task(3)
    def inr_history(self):
        self.client.get(f"{API}/patients/{self.pid}/inr-results?limit=20", name="GET /patients/[id]/inr-results")

    @task(2)
    def vitals_history(self):
        self.client.get(f"{API}/patients/{self.pid}/vitals?limit=20", name="GET /patients/[id]/vitals")

    @task(3)
    def submit_vital(self):
        p = random.choice(["blood_pressure", "heart_rate", "spo2", "weight"])
        body = {
            "parameter": p,
            "measured_at": now_iso(),
            "value": {
                "blood_pressure": random.randint(105, 165),
                "heart_rate": random.randint(60, 110),
                "spo2": random.randint(89, 99),
                "weight": round(random.uniform(50, 80), 1),
            }[p],
        }
        if p == "blood_pressure":
            body["value2"] = random.randint(60, 95)
        self.client.post(
            f"{API}/patients/{self.pid}/vitals",
            json=body,
            name="POST /patients/[id]/vitals",
            headers={"Idempotency-Key": "lt-" + uuid.uuid4().hex},
        )

    @task(1)
    def submit_inr(self):
        day = (dt.date.today() - dt.timedelta(days=random.randint(0, 3000))).isoformat()
        with self.client.post(
            f"{API}/patients/{self.pid}/inr-results",
            name="POST /patients/[id]/inr-results",
            json={"value": f"{random.uniform(1.6, 3.6):.1f}", "sample_date": day, "confirmed": True},
            headers={"Idempotency-Key": "lt-" + uuid.uuid4().hex},
            catch_response=True,
        ) as r:
            # A same-day duplicate is a correct business response, not a failure.
            if r.status_code in (200, 201):
                r.success()

    @task(1)
    def diet(self):
        self.client.get(f"{API}/patients/{self.pid}/diet-plan", name="GET /patients/[id]/diet-plan")

    @task(1)
    def symptoms(self):
        answers = {s: {"present": False, "followUp": False} for s in ("chestPain", "breathless", "fever")}
        self.client.post(
            f"{API}/patients/{self.pid}/symptoms",
            json={"answers": answers},
            name="POST /patients/[id]/symptoms",
            headers={"Idempotency-Key": "lt-" + uuid.uuid4().hex},
        )


class ClinicianUser(_Base):
    weight = 3
    wait_time = between(3, 8)

    def on_start(self):
        self.login("clinician", next(_clinicians), STAFF_SECRET)
        r = self.client.get(f"{API}/patients?limit=50", name="GET /patients")
        self.pids = [p["id"] for p in r.json()["items"]] or [0]

    @task(3)
    def dashboard(self):
        self.client.get(f"{API}/dashboard", name="GET /dashboard")

    @task(3)
    def alerts(self):
        self.client.get(f"{API}/alerts?status=active&limit=50", name="GET /alerts")

    @task(2)
    def patient_list(self):
        self.client.get(f"{API}/patients?limit=50", name="GET /patients")

    @task(4)
    def patient_summary(self):
        self.client.get(f"{API}/patients/{random.choice(self.pids)}/summary", name="GET /patients/[id]/summary")

    @task(2)
    def patient_vitals(self):
        self.client.get(f"{API}/patients/{random.choice(self.pids)}/vitals?limit=50", name="GET /patients/[id]/vitals")


class CaregiverUser(_Base):
    weight = 1
    wait_time = between(3, 8)

    def on_start(self):
        acc = next(_caregivers)
        self.pid = acc["patient_id"]
        self.login("caregiver", acc["login"], PATIENT_SECRET)

    @task(3)
    def summary(self):
        self.client.get(f"{API}/patients/{self.pid}/summary", name="GET /patients/[id]/summary")

    @task(1)
    def inr(self):
        self.client.get(f"{API}/patients/{self.pid}/inr-results?limit=20", name="GET /patients/[id]/inr-results")
