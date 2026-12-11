# Security and privacy design (v0.2, server mode)

Scope: the backend in `backend/` and the app in server mode. Offline demo mode
is unchanged and is described in `PRIVACY_SECURITY_GAP_CHECKLIST.md`. This document
describes what is **implemented and tested**. §9 lists what is **not** done yet.

## 1. Threats considered

| Threat | Main controls |
|---|---|
| Someone guesses a patient's PIN or a staff password | Argon2id hashing; 5 failures lock the account for 15 min; per-IP login rate limit; staff need password + TOTP |
| A stolen phone | Tokens are held in memory only, so the PIN is needed after every app start. Idle timeout is 15 min for patients and 5 min for staff. The offline queue and summary cache are in Android Keystore-backed secure storage. A clinician can end all sessions and issue a new code |
| A stolen or replayed refresh token | Opaque random token, stored only as a hash; rotated on every use; reusing an old token revokes the whole session family |
| Patient A reads patient B's data | Every patient-scoped endpoint calls `authorize_patient`. Unauthorised access gets **404** (existence not revealed) and is audited. Tested for every role |
| A clinician browses patients outside their care team | Access requires care-team membership, which is set at registration or by another team member. Admins have no clinical access |
| A caregiver keeps access after the patient revokes it | Access needs the patient's authorisation **and** an active caregiver consent. Revoking either ends access at once, including live sessions |
| A database or backup is stolen | Disk encryption (deployment requirement). Documents are encrypted by the app with AES-256-GCM. Backups are encrypted with `age` to an offline key |
| Audit records are altered | Append-only table, enforced by a database trigger; per-stream SHA-256 hash chain; `verify-audit` checks every chain |
| Duplicate or lost submissions on a poor network | Idempotency keys; an offline queue with a fixed key per item; rejected items are kept and shown to the patient |
| Health data leaks into logs | Access logs hold route templates only. Validation errors never echo the submitted values. Request bodies and tokens are never logged |
| Network interception | Release builds are HTTPS-only (Android network security config, system CAs only). Caddy serves TLS 1.2+ with HSTS |

## 2. Authentication

- **Patients and caregivers:** login ID (patient code `CC-XXXX-XXXY` with a check
  character, or a mobile number) and a **6-digit PIN chosen by the patient** during
  activation. Trivial PINs (repeated digits, sequences) are rejected.
- **Staff (clinician, admin):** password of at least 12 characters with 3 character
  classes, plus **TOTP** (RFC 6238, any authenticator app), enrolled during activation.
  Production refuses to start if TOTP is disabled.
- **Activation:** clinic staff issue a one-time code (72 h). It is stored only as an
  Argon2 hash and shown once. Reset (forgotten PIN, lost phone, staff leaver) ends all
  sessions and issues a new code. Every reset is audited.
- **Tokens:** a 15-minute access JWT (HS256, with `iss`, `aud`, `jti` and a session-family
  claim), plus a refresh token rotated on use. Patient refresh tokens last 30 days, staff
  12 hours, and staff sessions also have a 30-minute server-side idle limit.
- **Hashing:** Argon2id with m = 19 MiB, t = 2, p = 1, which meets the OWASP minimum.
  Hashing runs off the event loop, and the database connection is released while it runs.

## 3. Authorisation (role-based plus per patient)

| Role | Can see | Can change |
|---|---|---|
| Patient | Own record only | Own submissions, consents, language, privacy requests |
| Caregiver | The linked patient, only while authorised **and** consented | Submissions on the patient's behalf (recorded as caregiver entries) |
| Clinician | Patients on their care team | Plans (each with a signed attestation), reviews, notes, appointments, alerts |
| Admin | Staff list, audit, privacy requests, incidents | Staff accounts and resets. **No clinical data** |

Clinical plans (INR range, monitoring limits, diet plan) need an explicit attestation
by the approving clinician. New versions replace old ones; old versions are kept.
Partial unique indexes guarantee only one active plan of each kind per patient, even
under concurrent edits. Diet templates need **four-eyes approval**: the author cannot
approve their own template.

## 4. Consent and DPDP features

- Consents are purpose-specific (core care, reminders, caregiver access, de-identified
  quality use). Each is timestamped with the notice version (`PN-2.0-draft`).
- Without core-care consent, new clinical data entry is blocked (`consent_required`).
- Privacy requests (access, correction, erasure, grievance) are tracked to closure.
- Patients can export their own data as JSON.
- Erasure has two modes, chosen by the institution's retention policy:
  - **retention:** identifiers are removed and clinical values kept;
  - **full:** the record is deleted.
  In both modes the audit trail is kept, pseudonymised.
- Patient-entered and device-generated measurements are always labelled with their
  source. A device reading must name the device model.

## 5. Encryption and keys

| Data | At rest | In transit |
|---|---|---|
| Database rows | Disk/volume encryption (deployment requirement, not enforced by code) | Internal Docker network only |
| Uploaded documents | AES-256-GCM per file, with a random data key wrapped by a master key (`CC_MASTER_KEYS`, kid-tagged). The storage key and patient ID are bound as associated data. File type is checked by magic bytes, not the file name | HTTPS |
| Backups | `age` encryption to the offline recovery public key | Copy over SSH or TLS |
| Phone: offline queue, summary cache | flutter_secure_storage (Android Keystore) | HTTPS |
| Phone: offline demo database | SQLCipher (unchanged) | n/a |

Master keys come from the environment. Production should use a secret manager or HSM;
that is not implemented (§9).

## 6. Audit trail

Every login, failure, lockout, denial, clinical **read** and change is written to
`audit_log`, recording actor, role, action, entity, patient, request ID and time.

- Records are chained per stream (`patient:<id>`, `user:<id>`, `system`) using
  `prev_hash`/`hash`.
- Writes to a stream are serialised with a PostgreSQL advisory lock, so concurrent
  requests cannot fork a chain.
- A trigger rejects `UPDATE` and `DELETE` on the table.
- `python -m app.cli verify-audit` and `GET /api/v1/audit/verify` check every chain.

## 7. Abuse resistance and robustness

- Per-IP rate limits: 300 requests/min in general, 10/min for logins (in memory, per worker).
- Upload limit 15 MB, accepting PDF, JPEG, PNG and WEBP only.
- Paginated lists (1–200 items).
- Security headers on every response: nosniff, DENY framing, no-referrer, and a CSP of `default-src 'none'`.
- Idempotency keys on all patient submissions. A replay returns the stored response.

## 8. Verification done

- **53 backend tests pass** against PostgreSQL 16, including:
  - cross-patient and cross-role access denial, for every role;
  - caregiver revocation;
  - refresh-token reuse detection;
  - lockout, TOTP and activation;
  - four-eyes diet approval;
  - audit chain verification and the append-only trigger;
  - document encryption round-trip and tamper detection.
- `ruff`, `bandit` (0 findings) and `pip-audit` (no known vulnerabilities) were clean on
  11 Dec 2026. CI runs all of them on every push.
- The backup drill passed: every table and document matched, and the audit chain was
  intact after restore.

## 9. Not done: required before real patient data

1. **Independent penetration test** and secure code review of the backend and app.
2. **Key management:** move master keys and the JWT secret to an HSM or cloud KMS; write
   a key-rotation script for existing documents; document key custodians.
3. **Database-level encryption of sensitive columns** (beyond disk encryption) if the
   institution's risk assessment requires it.
4. **Hosting agreement and DPIA:** data-processing agreement with the hosting provider,
   a DPIA, and a Significant Data Fiduciary assessment by legal counsel.
5. **Legal review** of the privacy notice text (`PN-2.0-draft`), consent wording,
   retention schedule (which erasure mode applies) and breach-notification SOP.
6. **Patient-facing notifications:** there is no SMS or push. Alerts appear only on the
   clinician dashboard, and staffing must cover them (see the risks in
   `IMPLEMENTATION_STATUS.md`).
7. **Rate limiting across multiple API hosts** (shared store), and WAF or DDoS
   protection at the edge.
8. **Mobile hardening:** certificate pinning (deliberately not done yet, because pinning
   without a rotation plan can lock users out), root detection, and the screenshot policy
   (FLAG_SECURE), decided by governance.
9. **Under-18 patients:** verifiable parental consent is not implemented, so the app is
   for adults only.
10. **Log retention and SIEM:** ship access and audit logs to the institution's
    monitoring system, with alerting on lockout spikes and audit-chain breaks.
