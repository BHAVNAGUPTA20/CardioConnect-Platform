"""Operator commands.

python -m app.cli create-admin --login-id admin1 --name "Admin Name"
python -m app.cli load-diet-drafts
python -m app.cli verify-audit
python -m app.cli seed-synthetic --clinicians 25 --patients 500   (never in production)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
from datetime import date, timedelta

from sqlalchemy import select

from .audit import verify_all, write_audit
from .config import get_settings
from .db import dispose_engine, sessionmaker
from .models import (
    CaregiverLink,
    CareTeam,
    Consent,
    DietTemplate,
    InrPlan,
    MonitoringPlan,
    MonitoringThreshold,
    Patient,
    SurgicalProfile,
    User,
)
from .routers.auth import issue_activation_code
from .security import hash_password, new_patient_code
from .seed_data import DRAFT_TEMPLATES, SOURCE_NOTE


async def create_admin(login_id: str, name: str) -> None:
    async with sessionmaker()() as db:
        if await db.scalar(select(User).where(User.login_id == login_id)):
            raise SystemExit("login id exists")
        u = User(role="admin", login_id=login_id, display_name=name, is_activated=False)
        db.add(u)
        await db.flush()
        code = await issue_activation_code(db, u, u.id)
        await write_audit(
            db, actor_user_id=None, actor_role="system", action="bootstrap_admin", entity="user", entity_id=u.id
        )
        await db.commit()
        print(
            json.dumps(
                {
                    "login_id": login_id,
                    "activation_code": code,
                    "note": "Activate in the app (Doctor/Staff > Activate account) within 72 h.",
                }
            )
        )


async def load_diet_drafts() -> None:
    async with sessionmaker()() as db:
        n = 0
        for t in DRAFT_TEMPLATES:
            if await db.scalar(select(DietTemplate).where(DietTemplate.key == t["key"])):
                continue
            db.add(
                DietTemplate(
                    version=1, status="draft", authored_by="system (draft content)", source_note=SOURCE_NOTE, **t
                )
            )
            n += 1
        await write_audit(
            db,
            actor_user_id=None,
            actor_role="system",
            action="load_diet_drafts",
            entity="diet_template",
            details=f"n={n}",
        )
        await db.commit()
        print(f"loaded {n} draft templates (status=draft; approval required before patient use)")


async def verify_audit() -> None:
    async with sessionmaker()() as db:
        broken = await verify_all(db)
        print(json.dumps({"intact": not broken, "broken": broken}))
        if broken:
            raise SystemExit(2)


PROCS = [
    "mechanicalValveReplacement",
    "biologicalValveReplacement",
    "mitralValveRepair",
    "cabg",
    "combinedValveCabg",
    "aorticSurgery",
]


async def seed_synthetic(clinicians: int, patients: int, secret_patient: str, secret_staff: str, out_file: str) -> None:
    """Activated synthetic accounts for development and load testing ONLY."""
    if get_settings().environment == "production":
        raise SystemExit("refusing to seed synthetic data in production")
    rng = random.Random(42)  # nosec B311 - synthetic test data only
    staff_hash = hash_password(secret_staff)
    pat_hash = hash_password(secret_patient)
    accounts = {"clinicians": [], "patients": [], "caregivers": []}
    async with sessionmaker()() as db:
        docs = []
        for i in range(clinicians):
            u = User(
                role="clinician",
                login_id=f"SYN-DR{i + 1:03d}",
                display_name=f"Dr Synthetic {i + 1}",
                password_hash=staff_hash,
                is_activated=True,
            )
            db.add(u)
            docs.append(u)
        await db.flush()
        accounts["clinicians"] = [u.login_id for u in docs]
        for i in range(patients):
            code = new_patient_code()
            p = Patient(
                patient_code=code,
                name=f"Synthetic Patient {i + 1}",
                dob=date(1950 + rng.randint(0, 40), rng.randint(1, 12), rng.randint(1, 28)),
                sex=rng.choice(["female", "male"]),
                mobile=f"9{rng.randint(100000000, 999999999)}",
                district=rng.choice(["Dehradun", "Pauri Garhwal", "Almora", "Tehri Garhwal", "Haridwar"]),
                language=rng.choice(["hi", "gbm", "kfy", "en"]),
                is_synthetic=True,
                caregiver_name="Synthetic Caregiver" if i % 10 == 0 else "",
            )
            db.add(p)
            await db.flush()
            proc = PROCS[i % len(PROCS)]
            mech = proc in ("mechanicalValveReplacement", "combinedValveCabg")
            db.add(
                SurgicalProfile(
                    patient_id=p.id,
                    surgery_date=date.today() - timedelta(days=rng.randint(5, 80)),
                    procedure=proc,
                    valve_position="aortic" if mech else "notApplicable",
                    prosthesis_kind="mechanical" if mech else "none",
                    anticoag_decision="indicated" if mech else "notIndicated",
                    treating_clinician="Dr Synthetic",
                )
            )
            db.add(
                User(
                    role="patient",
                    login_id=code,
                    display_name=p.name,
                    patient_id=p.id,
                    password_hash=pat_hash,
                    is_activated=True,
                )
            )
            doc = docs[i % len(docs)]
            db.add(CareTeam(patient_id=p.id, user_id=doc.id, team_role="synthetic"))
            for purpose in ("coreCare", "reminders"):
                db.add(
                    Consent(
                        patient_id=p.id,
                        purpose=purpose,
                        granted=True,
                        notice_version="SYN",
                        recorded_by=doc.id,
                        recorded_role="clinician",
                    )
                )
            if mech:
                db.add(
                    InrPlan(
                        patient_id=p.id,
                        anticoagulant="Warfarin",
                        target_inr=2.5,
                        lower_limit=2.0,
                        upper_limit=3.0,
                        critical_high=5.0,
                        repeat_instructions="SYNTHETIC",
                        guideline_ref="SYNTHETIC DEMO VALUES - not clinical",
                        protocol_version="SYN-0",
                        approved_by=doc.display_name,
                        approval_date=date.today(),
                        effective_from=date.today(),
                        next_test_date=date.today() + timedelta(days=7),
                    )
                )
            mp = MonitoringPlan(
                patient_id=p.id,
                guideline_ref="SYNTHETIC DEMO VALUES - not clinical",
                protocol_version="SYN-0",
                approved_by=doc.display_name,
                approval_date=date.today(),
                escalation_instructions="SYNTHETIC: call the clinic.",
            )
            db.add(mp)
            await db.flush()
            db.add_all(
                [
                    MonitoringThreshold(
                        plan_id=mp.id,
                        parameter="bp_systolic",
                        alert_low=90,
                        alert_high=150,
                        urgent_low=80,
                        urgent_high=180,
                    ),
                    MonitoringThreshold(plan_id=mp.id, parameter="spo2", alert_low=92, urgent_low=88),
                ]
            )
            accounts["patients"].append({"login": code, "patient_id": p.id})
            if i % 10 == 0:
                cg = User(
                    role="caregiver",
                    login_id="CG" + new_patient_code()[2:],
                    display_name="Synthetic Caregiver",
                    password_hash=pat_hash,
                    is_activated=True,
                )
                db.add(cg)
                await db.flush()
                db.add(CaregiverLink(patient_id=p.id, caregiver_user_id=cg.id, authorised_by_patient=True))
                db.add(
                    Consent(
                        patient_id=p.id,
                        purpose="caregiverAccess",
                        granted=True,
                        notice_version="SYN",
                        recorded_by=doc.id,
                        recorded_role="clinician",
                    )
                )
                accounts["caregivers"].append({"login": cg.login_id, "patient_id": p.id})
        await write_audit(
            db,
            actor_user_id=None,
            actor_role="system",
            action="seed_synthetic",
            entity="system",
            details=f"clinicians={clinicians} patients={patients}",
        )
        await db.commit()
    with open(out_file, "w") as f:
        json.dump(accounts, f)
    print(f"seeded {clinicians} clinicians, {patients} patients; accounts -> {out_file}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("create-admin")
    a.add_argument("--login-id", required=True)
    a.add_argument("--name", required=True)
    sub.add_parser("load-diet-drafts")
    sub.add_parser("verify-audit")
    s = sub.add_parser("seed-synthetic")
    s.add_argument("--clinicians", type=int, default=5)
    s.add_argument("--patients", type=int, default=50)
    s.add_argument("--patient-secret", default="482615")
    s.add_argument("--staff-secret", default="Synthetic-Staff-2026!")
    s.add_argument("--out", default="synthetic_accounts.json")
    args = ap.parse_args()

    async def run():
        try:
            if args.cmd == "create-admin":
                await create_admin(args.login_id, args.name)
            elif args.cmd == "load-diet-drafts":
                await load_diet_drafts()
            elif args.cmd == "verify-audit":
                await verify_audit()
            elif args.cmd == "seed-synthetic":
                await seed_synthetic(args.clinicians, args.patients, args.patient_secret, args.staff_secret, args.out)
        finally:
            await dispose_engine()

    asyncio.run(run())


if __name__ == "__main__":
    main()
