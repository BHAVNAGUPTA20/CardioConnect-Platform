# Test report

This report has three parts:

- **Part A**: v0.2 backend (server). Tests were **executed** in the authoring environment; results below.
- **Part B**: v0.2 Flutter app changes. Tests were written but **not executed** here, because the environment has no Flutter SDK. GitHub Actions (`android.yml`) runs them on every push.
- **Part C**: the original v0.1 offline-app test plan, unchanged.

## Part A: backend, executed 11 Dec 2026

Environment: Python 3.12, PostgreSQL 16, Linux (2 vCPU). Command: `cd backend && python -m pytest -q`.

| Check | Result |
|---|---|
| pytest: 53 tests (auth 12, access control 10, INR 8, monitoring and diet 9, governance 14) | **53 passed**, 0 failed (24 s) |
| Alembic migrations: upgrade → downgrade to base → upgrade | passed (29 tables; audit append-only trigger present) |
| Shared engine vectors: INR (16 evaluate + 8 entry), symptoms (15) against the Python engines | **0 mismatches** |
| Every message key the engines emit exists in `en/hi/gbm/kfy.json` | passed |
| `ruff check` + `ruff format --check` (whole backend) | clean |
| `bandit -r app` | 0 findings |
| `pip-audit -r requirements.txt` | no known vulnerabilities |
| Backup drill (`scripts/backup_drill.sh`): 3 clinicians, 30 patients, 5 encrypted documents | **PASSED**: all 29 tables matched, documents 5 = 5, audit chain intact, backup unreadable without the recovery key |
| Load test (10 to 500 users) | see `LOAD_TEST_REPORT.md` |

Security-relevant tests, all passing:

- **Access control:**
  - cross-patient reads are denied;
  - clinicians are limited to their care team;
  - admins have no clinical access;
  - patients cannot change plans;
  - caregiver access follows the patient's authorisation and consent;
  - unauthenticated requests are rejected;
  - search is injection-safe;
  - validation errors do not echo the input.
- **Authentication:**
  - unknown user and wrong secret are indistinguishable;
  - lockout;
  - refresh-token rotation and reuse detection;
  - logout revokes access immediately;
  - staff idle timeout;
  - forged and expired tokens are rejected;
  - TOTP enrolment;
  - weak passwords are rejected;
  - credential resets are scoped to the care team.
- **Data protection:**
  - documents are encrypted at rest, and tampered ciphertext is rejected;
  - the audit log is append-only and tamper-evident;
  - reads are audited;
  - both erasure modes keep the audit trail;
  - exports contain no credentials;
  - rate limiting and security headers work.
- **Clinical safety:**
  - no INR plan means no interpretation;
  - no monitoring plan means readings are stored uninterpreted;
  - entry validation and confirmation;
  - duplicate and idempotent retries;
  - alert lifecycle and acknowledgement SLA;
  - diet four-eyes approval;
  - a diet plan snapshot survives later template changes.

## Part B: Flutter app v0.2, not executed here

| File | What it tests |
|---|---|
| `test/engine_vectors_test.dart` | The same shared vectors as Part A, against the Dart engines (parity between phone and server) |
| `test/api_repository_test.dart` | Against a scripted fake server: login error mapping (wrong PIN with remaining attempts, TOTP, not activated, locked, offline); one token refresh then retry; a refused refresh ends the session; consent and 404 mapping; an offline INR entry is queued, evaluated without inventing a range, then sent once with the same Idempotency-Key; a rejected queued item is kept and shown, not retried forever; HTTPS-only server URLs |
| `test/i18n_test.dart` | Extended: every vitals key (parameter, source, class, context, `vit.msg.*`) exists in all four languages |
| Existing tests | Unchanged. Offline mode still uses the same `Repository` |

Checks done here without the SDK:

- every Dart file in `lib/` and `test/` parses with a Dart grammar (tree-sitter), with 0 syntax errors;
- every `CareRepository` member is implemented by both repositories;
- i18n key parity across the four languages is checked by script (477 keys).

**Type errors can only be found by compiling.** Check the first CI run of the branch. If
it fails, the log shows the exact file and line.

## Part C: v0.1 offline app test plan (unchanged)

### Execution status (v0.1): not run in the authoring environment

The tests below were written with the code, but **none has been executed**. The build
environment had no access to Flutter, pub.dev or the Android SDK. Do not cite any result
until CI or a local `flutter test` has produced `test-report.txt`. Fill in the results
column from that file.

How to run: `flutter test --reporter expanded` (Linux needs `libsqlite3-dev`).
The device flow test runs with `flutter test integration_test/app_flow_test.dart -d <device>`.


### Coverage against the specification (§15)

| Spec requirement | Test(s) | Result |
|---|---|---|
| 8 synthetic profiles: mech aortic, mech mitral, bio aortic, mitral repair, CABG, combined, AF on OAC, no-OAC | `repository_test: demo data covers the 8 synthetic profiles`; seed | _pending_ |
| Below-range result | `inr_engine_test: below range`; `repository_test: within / below / above / critical` | _pending_ |
| Within-range result (inclusive bounds) | `inr_engine_test: within range` | _pending_ |
| Above-range result | `inr_engine_test: above range` | _pending_ |
| Critical result (plan threshold only) | `inr_engine_test: critical high…`, `critical low` | _pending_ |
| Missing therapeutic range | `inr_engine_test: no approved plan…` (4 cases); `repository_test: missing therapeutic range` | _pending_ |
| Unverified result | `repository_test`: patient entry is `pending`; `clinician verification updates status` | _pending_ |
| Invalid result | `inr_engine_test: invalid text`, `implausible number`, `future date`; `repository_test: invalid and duplicate…` | _pending_ |
| Duplicate submission | `inr_engine_test: duplicate submission rejected`; repository test | _pending_ |
| Per-patient ranges (no universal range) | `inr_engine_test: target ranges are per patient` | _pending_ |
| Every language | `i18n_test`: key parity, placeholder parity, non-empty, engine-emitted keys present in all 4 languages; Hindi-in/Hindi-out; Kumaoni + Hindi companion widget test | _pending_ |
| Emergency symptom rules | `symptom_engine_test: emergency rules` (7 cases), same-day (9), soon, precedence | _pending_ |
| No patient can access another patient | `repository_test: a patient cannot read another patient`; denials audited | _pending_ |
| Patients cannot modify INR plans | `repository_test: a patient cannot modify the clinician INR plan or prescription` | _pending_ |
| Caregiver authorisation | `repository_test: caregiver: only linked patient, only while authorised` | _pending_ |
| Consent withdrawal | `repository_test: withdrawn core consent blocks new submissions` | _pending_ |
| Audit integrity | `repository_test: hash chain verifies and detects tampering` | _pending_ |
| Erasure | `repository_test`: full and retention-mode erasure | _pending_ |
| Backup / restore | `repository_test: backup round-trip restores all data` | _pending_ |
| Lockout | `repository_test: wrong PIN counts down then locks` | _pending_ |
| End-to-end patient flow | `integration_test/app_flow_test.dart` (device) | _pending_ |

### Manual test script (clinical walk-through, after install)
1. Load demo data. Sign in as patient 1 (Garhwali): the home screen shows INR 3.4 *above
   range*, Garhwali text and Hindi companion lines.
2. Patient 4: enter INR 2.5. The result shows *Range not set by clinic*, with no high/low
   wording.
3. Patient 6 (plan 2.0–3.0, critical high 5.0): enter 9.5. The app asks for confirmation,
   then shows *Very high – urgent* with the contact-now and emergency instructions.
4. Symptom check as patient 5: *fainted = yes* gives an emergency screen with a 108 button.
5. Sign in as clinician: the dashboard shows patient 2 critical, 4 missing plan,
   7 overdue, 1 symptom. Verify and reject results. Create a plan for patient 4. Confirm
   that patient 4's next entry is now interpreted.
6. As patient 2, revoke caregiver access. The caregiver login is then refused.
7. Admin → Verify audit chain: intact.
8. Leave the app idle for 5 minutes as clinician: it signs out automatically.
