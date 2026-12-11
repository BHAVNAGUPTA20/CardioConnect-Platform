# CardioConnect platform architecture (v0.2, branch `dev/platform-backend`)

Status: development. **Not approved for real patient use.** See §9.

## 1. Starting point: master at commit 7ef2327

| Area | Master (v0.1) | Risk for real-world use |
|---|---|---|
| Data | SQLCipher database on each phone. The clinician module runs on the same device. | No data exchange between patient and clinic. Data loss if the phone is lost. One device per patient. |
| Auth | Local PIN, HMAC-SHA256 ×20k, local lockout | Not centrally revocable. No staff 2FA. PIN reset is manual. |
| Access control | Repository-level checks in Dart | The enforcement point is on the client. A real service must enforce on the server. |
| Audit | Single hash chain in the local database | Can be erased with the device. Reads are not audited. |
| Files | App-private storage, Android FBE only | No application-level encryption. |
| Backup | Unencrypted JSON export | Patient data in plaintext files. |
| Clinical logic | Deterministic Dart INR + symptom engines | Sound. Must be kept identical on the server. |
| Build | Flutter stable, AGP 9.1.1, Kotlin 2.4.10, Gradle 9.3.1, new DSL (your fixes) | **Preserved unchanged.** |

## 2. Options considered

| Option | Pros | Cons | Verdict |
|---|---|---|---|
| Firebase (Firestore + Auth) | Fast to build, offline sync | Data held by a US vendor, with region and residency questions for health data. Rules language is weak for clinical RBAC. Hard to audit every read. Vendor lock-in. | Rejected |
| Supabase (hosted) | Postgres + RLS | Same residency and lock-in questions for hosted use. Self-hosting has many moving parts. | Rejected for now |
| Django + DRF | Batteries included, admin UI | Heavier. The admin UI is a risk surface. | Viable alternative |
| **FastAPI + PostgreSQL 16 (self-hosted in India)** | Python (your existing skill set). Async I/O for concurrent users. Typed schemas with OpenAPI generated automatically. Postgres offers strong relational integrity, partial unique indexes, JSONB, row locking, mature backup/PITR and encryption at rest via the volume. Runs on any Indian cloud region or institutional data centre. | More code to own | **Selected** |

Hosting location (institutional data centre, MeitY-empanelled cloud, or a commercial Indian
region) is an **infrastructure decision for the institution**. The stack is cloud-agnostic
(Docker Compose; the same containers run on Kubernetes).

## 3. Target architecture

```
 Android app (Flutter)                       Server (India region)
 ┌──────────────────────┐   HTTPS/TLS 1.2+   ┌────────────┐   ┌───────────────────────┐
 │ Patient / Caregiver / │ ─────────────────▶ │ Caddy      │──▶│ FastAPI (uvicorn ×N)   │
 │ Clinician dashboards  │ ◀───────────────── │ TLS, HSTS  │   │  auth · RBAC · audit   │
 │ ApiRepository         │                    └────────────┘   │  engines (INR, symptom,│
 │ Outbox (offline queue)│                                     │  vitals) · rate limits │
 │ Secure storage: tokens│                                     └──────────┬────────────┘
 └──────────────────────┘                                                │ asyncpg pool
                                                           ┌──────────────▼─────────────┐
                                                           │ PostgreSQL 16 (encrypted    │
                                                           │ volume) · WAL / PITR        │
                                                           └──────────────┬─────────────┘
                                                   encrypted documents │ age-encrypted backups
                                                   (AES-256-GCM files) ▼ (off-site)
```

### Key decisions

1. **Server is the source of truth.** The app keeps a small read cache and an **outbox**
   for submissions (INR, vitals, symptoms, dose logs, messages). Each submission carries a
   client-generated **Idempotency-Key**. Retries after a dropped mobile connection can
   never create duplicates. This matters in hill districts with intermittent coverage.
2. **Server-side clinical engines are authoritative.** The INR and symptom engines are
   ported to Python. Shared test vectors (`shared/test_vectors/`) are checked by both the
   Dart and the Python test suites, so the two cannot drift apart. The app's own engine
   is used only for provisional offline display, clearly labelled.
3. **Integer primary keys + non-guessable patient code** (`CC-XXXX-XXXX`, with a check
   character). Integer keys keep the existing Flutter models unchanged. Guessing an ID
   gives nothing, because every request is authorised server-side, and unauthorised
   lookups return 404 so the patient's existence isn't revealed.
4. **Access model**
   * `patient`: own record only.
   * `caregiver`: linked patient only, while the patient's authorisation **and** the
     caregiver consent are both active.
   * `clinician`: only patients on their **care team**. The registering clinician is
     added automatically; colleagues can be added.
   * `admin`: staff management, audit, privacy requests and erasure. **No clinical read
     access by default** (least privilege).
5. **Authentication**
   * Argon2id hashes. Patients use a 6-digit PIN; staff use a 12+ character password
     plus **TOTP 2FA** (configurable; on by default in production).
   * Accounts are activated with a one-time activation code issued by the clinic (72 h,
     single use), so no default passwords exist.
   * Access JWT lasts 15 min. Refresh tokens are opaque, stored hashed and rotated on
     every use. **Reuse of a rotated token revokes the whole session family** (theft
     detection).
   * Staff sessions also expire after 30 min of inactivity.
6. **Audit**
   * Append-only and hash-chained **per stream** (one stream per patient, plus one per
     user for authentication events). A per-stream `pg_advisory_xact_lock` keeps chains
     linear under concurrency without a global bottleneck.
   * Covers reads of clinical records, every modification, access denials and
     authentication events.
7. **Escalation workflow.** INR results outside range, out-of-range vitals and
   symptom-rule hits create an **alert**: open → acknowledged → resolved, each step with
   a note. Unacknowledged alerts older than the configured SLA are flagged as overdue on
   the clinician dashboard. The app never replaces the clinician's decision.
8. **Encryption**
   * In transit: TLS at Caddy. The app refuses non-HTTPS servers except emulator/localhost
     in debug builds.
   * At rest: encrypted Postgres volume (infrastructure).
   * Application level: documents and TOTP secrets use AES-256-GCM with per-object data
     keys wrapped by a versioned master key (`CC_MASTER_KEYS`), which can be rotated.
   * Backups are encrypted with `age` to an offline recovery key.
9. **Modules** (separate routers and tables, so each can be enabled independently):
   `core` (patients, INR, meds, symptoms, messages, documents), `monitoring` (home
   vitals), `diet` (dietary guidance).

## 4. Data model (main tables)

`users`, `activation_codes`, `refresh_tokens`, `patients`, `care_team`,
`caregiver_links`, `surgical_profiles`, `inr_plans` (partial unique index: one active plan
per patient), `inr_results`, `anticoag_prescriptions`, `medications`, `dose_logs`,
`documents`, `symptom_reports`, `messages`, `appointments`, `clinical_notes`,
`consents`, `privacy_requests`, `security_incidents`, `protocol_notes`, `alerts`,
`idempotency_keys`, `audit_log`, plus `monitoring_plans`, `monitoring_thresholds`,
`vital_readings` and `diet_templates`, `diet_plans`. Migrations: `backend/migrations`.

## 5. Clinical safety rules kept from v0.1 and extended

* No dosing calculator. Prescriptions are clinician-entered and read-only for patients.
* INR: per-patient approved plan only. With no plan, a result is stored but not
  interpreted. Critical thresholds come only from the plan.
* Vitals: **no built-in clinical thresholds.** Readings are classified only against the
  clinician-approved monitoring plan. Without a plan they are stored and queued for
  clinician review. Data-entry plausibility limits (e.g. SpO₂ 50–100) catch typing errors
  only.
* Every reading records its **source**: patient-entered, caregiver-entered, clinic, or
  device. Device readings also record the device model/ID. Device readings are not
  treated as more trustworthy than manual ones.
* Diet: templates are **drafts until approved** by an authorised clinician. Patients only
  see a plan that a clinician approved for them. Restrictions (salt, fluid, diabetic,
  renal, anticoagulation) are fields entered by the clinician, with **no default numbers**.

## 6. Scalability

* Async I/O; asyncpg connection pool per worker (pool size and overflow configurable);
  `pool_pre_ping`.
* Indexes on every patient-scoped `(patient_id, time)` access path, alerts
  `(status, created_at)`, and audit `(stream, seq)`.
* Pagination on every list (`limit` ≤ 200).
* Rate limits: login per IP+account and per token; account lockout persisted in the DB.
  The in-memory limiter is per worker, so add Redis for multi-host deployments
  (documented).
* Retries: client-side exponential backoff for idempotent requests and idempotent POSTs.
* Monitoring: Prometheus `/metrics` (token-protected) for request latency histograms by
  route and error counts, plus JSON request logs without PHI.
* Measured load results: `docs/LOAD_TEST_REPORT.md`.

## 7. Flutter integration

* `CareRepository` interface. `Repository` (old code, kept for offline demo mode and
  tests) and the new `ApiRepository` implement the same methods, so the three
  dashboards are unchanged.
* First-run choice: **Connect to clinic server** (production path) or **Demo mode**
  (synthetic, on-device).
* New screens: home monitoring (patient entry/history; clinician plan and review), diet
  (patient view; clinician plan editor), alerts (clinician).

**As built (8a2335a and later):**

| Change | Where | Why |
|---|---|---|
| `CareRepository` interface; shared exception and result types moved into it | `lib/data/care_repository.dart` | Lets one set of screens run on either store |
| `ApiClient`: bearer token, single-flight refresh, bounded retry only for GET and idempotent POST | `lib/data/api_client.dart` | Avoids duplicate clinical entries on retries. Going offline never logs the user out |
| Per-user offline outbox (secure storage) with a fixed Idempotency-Key; rejected items kept and shown | `lib/data/outbox.dart`, `ApiRepository.flushOutbox` | Patients in low-connectivity areas can still record results; no silent loss |
| Tokens held in memory only | `ApiClient` | A lost phone needs the PIN; there is no long-lived token on disk |
| `AppState` chooses the backend at runtime (`ServerConfig`) | `lib/core/` | Server address can be set by the user or at build time (`--dart-define=CC_API_URL`) |
| `admin` role with its own shell | app + backend | Separates staff administration from clinical access |
| Android: INTERNET permission; HTTPS-only network security config (cleartext only in debug, to emulator/localhost) | `android/app/src/{main,debug}` | v0.1 had no network access at all. Gradle untouched |
| `POST /patients/{id}/reset-credentials` | backend | Forgotten PIN or new phone without exposing user IDs to clinicians |
| Shared test vectors run by both test suites | `shared/test_vectors/` | Keeps phone and server rules identical |

## 8. What stays outside the code (institutional review needed)

Hosting location and contracts. DPDP legal review (notice wording, retention schedule,
breach SOP, Data Protection Officer / grievance officer, possible Significant Data
Fiduciary status). Ethics committee approval for a pilot. CDSCO Software as a Medical
Device classification. Clinical validation of every rule and template. Professional
translation. Penetration test. See `docs/SECURITY_PRIVACY.md` and
`docs/PRODUCTION_READINESS.md`.

## 9. Readiness statement

This branch implements the technical architecture for real patient data. It is **not
ready for real patients** until the items in §8 and the open items in
`docs/IMPLEMENTATION_STATUS.md` are closed.
