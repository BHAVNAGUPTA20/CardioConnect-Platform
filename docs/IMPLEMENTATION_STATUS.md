# Implementation status: v0.2 platform (branch `dev/platform-backend`)

**Not ready for real patient use.** This is a working development platform tested with
synthetic data only. Security review, clinical validation, legal review and institutional
approval are still outstanding (§4).

Starting point: `master` at `7ef2327`, preserved as tag `backup/master-2026-12-11`.
Gradle, Kotlin, AGP and the `android.yml` workflow are unchanged.

## 1. Implemented

### Backend (`backend/`): FastAPI + PostgreSQL 16 (see `ARCHITECTURE.md` for why)

| Area | What exists | Tested here |
|---|---|---|
| Accounts and authentication | Patient, caregiver, clinician and admin roles. One-time activation codes. Patient PIN, staff password + TOTP. Lockout. Rotating refresh tokens with reuse detection. Idle timeout. Credential resets | ✅ |
| Patient registration | By clinicians, with consents, surgical profile (now incl. diabetes and kidney disease) and care team. Issues the patient code and activation code | ✅ |
| Access control | Per-patient checks on every endpoint; care-team scoping; caregiver authorisation + consent; admin without clinical access; denials audited | ✅ |
| Consent / DPDP | Purpose-specific consents with notice version, privacy requests, export, two erasure modes | ✅ |
| Audit | Hash-chained per stream, append-only trigger, reads audited, verification command and endpoint | ✅ |
| INR | Plans (attested, versioned), results with server-side evaluation (same rules as the app), review, alerts for non-clinician entries | ✅ |
| Medicines, symptoms, reports, messages, appointments, notes | Same functions as the offline app, now multi-user | ✅ |
| Home monitoring | BP, pulse, SpO₂, temperature (°C/°F), weight (plus a weight-gain-over-window rule), breathing rate, blood glucose with context. Timestamp, source (patient / caregiver / clinic / device + model) and review status. **No built-in clinical limits**: readings are classified only against clinician-approved, per-patient limits; otherwise they are stored uninterpreted. Values outside physiological plausibility are rejected at entry | ✅ |
| Escalation | Alerts from INR, vitals and symptoms. Open → acknowledged → resolved, with notes. Unacknowledged alerts flagged after a configurable time | ✅ |
| Diet guidance | Template library (6 **draft** templates, English + Hindi, no numeric limits), four-eyes approval, suggestions by procedure / phase / conditions, patient plans with clinician-entered restrictions (fluid, salt, anticoagulation, diabetes, renal) and attestation. Plans snapshot the template text | ✅ |
| Documents | Upload with MIME sniffing; AES-256-GCM envelope encryption at rest | ✅ |
| Concurrency and scale | Async I/O; connection pool; partial unique indexes (one active plan each); row locks on plan changes; idempotency keys; pagination; rate limiting; Prometheus metrics | ✅ (load test) |
| Deployment | Dockerfile, docker-compose (Postgres + API + Caddy TLS), `.env.example` | Built config only; not deployed to a real host |
| Backup / recovery | Encrypted backup, restore, automated drill | ✅ drill passed |
| CI | `backend.yml`: lint, bandit, pip-audit, tests on Postgres | Workflow written; runs after push |

### App (Flutter)

| Area | What exists | Tested here |
|---|---|---|
| Two modes | **Server mode** (hospital server, HTTPS) or **offline demo** (the original app, unchanged). Chosen at first start | Syntax only |
| Dashboards | Patient, Caregiver and Clinician dashboards kept, using the same screens in both modes. New Admin view in server mode | Syntax only |
| Activation | Patient PIN or staff password + TOTP enrolment | Syntax only |
| Offline use in server mode | Submissions are queued per user in secure storage, sent automatically with the same idempotency key, and shown in a banner. INR results are evaluated provisionally against the last downloaded plan and labelled as provisional. Rejected items are shown, never dropped silently | Unit tests written (run in CI) |
| Home monitoring (patient) | Entry screen (typed vs device + model, measurement time, glucose context, °F option), result with the clinic's escalation instructions, history with source and review | Syntax only |
| Diet (patient) | Clinician-approved plan with restrictions and guidance blocks, with language fallback noted | Syntax only |
| Clinician | Home-readings tab with review; monitoring-plan editor (no defaults, attestation); diet tab and plan editor (approved templates only); diet template approval; alerts card on the dashboard; credential codes and resets | Syntax only |
| Android | INTERNET permission added; release is HTTPS-only (network security config); debug allows emulator HTTP | XML validated |
| Strings | 109 new keys in English and Hindi. Garhwali and Kumaoni fall back to Hindi and are listed as untranslated in the translation worksheet | Parity checked |

## 2. Not done / pending

1. **The Flutter changes have not been compiled.** The authoring environment has no
   Flutter SDK. The first CI run on this branch will show any type errors. Expect a few.
2. **No APK or AAB was built here.** `android.yml` builds both after the branch is pushed.
3. **The branch is not on GitHub yet.** Pushing needs the GitHub connection (see the
   hand-over message). A git bundle is provided meanwhile.
4. No push notifications or SMS. Patients are not alerted when a clinician responds, and
   clinicians are not paged for urgent alerts. The dashboard must be watched.
5. No Bluetooth device integration. "Device" readings are entered with the device name;
   automatic import (e.g. BLE blood-pressure cuffs or Health Connect) is not built.
6. Garhwali and Kumaoni translations of the new screens; professional review of all
   Hindi text; clinician screens remain English only.
7. Diet template content is a **draft written for structure, not clinical advice**. It
   needs dietitian and cardiac surgeon authorship and review.
8. Monitoring limits, escalation text and frequency are entered per patient by
   clinicians. No institutional default protocol exists (by design, pending §3).
9. Key management in KMS/HSM; document re-encryption on key rotation; WAL archiving
   (point-in-time recovery); multi-host rate limiting; soak test; penetration test.
10. Web-based clinician console (clinicians currently use the Android app).
11. Integration with hospital systems (HIS/LIS, ABDM/ABHA) is not designed yet.
12. A migration path for data already in offline-demo phones does not exist. Demo data is synthetic and should not be migrated.

## 3. Decisions needed from the clinical team

| # | Decision | Why it matters |
|---|---|---|
| 1 | Default monitoring protocol per procedure (which parameters, how often, limits, escalation wording), or confirm that limits stay purely per patient | The app will not invent limits; without a protocol each clinician sets them by hand |
| 2 | Who watches alerts, during which hours, and the acknowledgement target (currently 240 min) | There is no paging. An unwatched urgent alert is a patient-safety risk |
| 3 | Whether glucose and respiratory rate are in scope for all patients or only some | Affects patient workload and alert volume |
| 4 | Diet content owner (dietitian / surgeon) and second approver | Needed for four-eyes approval |
| 5 | Retention schedule: which erasure mode applies, and how long records are kept | Legal obligation; drives deletion behaviour |
| 6 | Hosting: on-premises hospital server or approved cloud region in India; who operates it | Determines deployment, backup site and contracts |
| 7 | Whether caregivers may submit INR results (currently yes, flagged for review) | Accountability for entered values |

## 4. Before any real patient data (institutional)

- Ethics committee / institutional approval for a pilot, with a protocol.
- Clinical validation of INR rules, symptom rules (`SYM-RULES-0.1.0-DRAFT`), alert
  wording and all patient-facing text in every language.
- Medical-device regulatory assessment (CDSCO software-as-a-medical-device
  classification) by a qualified person.
- DPIA, privacy notice and consent wording reviewed by legal counsel. Data-processing
  agreement with the hosting provider.
- Penetration test and remediation; key-management procedure; incident and breach SOP.
- Staff training and a written escalation SOP; downtime procedure (what patients do when
  the server is unreachable).

## 5. Main risks

| Risk | Likelihood / impact | Mitigation in place | Still needed |
|---|---|---|---|
| Urgent alert not seen in time | Medium / high | Alerts on dashboard; overdue flag; patients always told to call 108 or the clinic, and not to wait for the app | Paging/SMS, rota, SOP (§3 #2) |
| First build fails on type errors | High / low | Syntax-checked; interface coverage checked; CI shows exact errors | Fix on first CI run |
| Capacity at peak | Low for a single-centre pilot / medium | Load-tested; bottleneck identified (CPU) | Size the host per `LOAD_TEST_REPORT.md` §7; rerun test |
| Loss of master key | Low / high | Documented; kid-tagged keys | KMS/HSM, key custodians |
| Wrong value entered by patient | Medium / medium | Plausibility checks, confirmation of extreme INR, source labelling, clinician review | Device integration |
| Draft text treated as clinical advice | Medium / high | All drafts labelled; templates unusable until approved by a second clinician | Content authorship and review (§3 #4) |
| Offline provisional INR evaluation uses an outdated plan | Low / medium | Labelled provisional; server re-evaluates on sending; patient told to call if unwell | — |
