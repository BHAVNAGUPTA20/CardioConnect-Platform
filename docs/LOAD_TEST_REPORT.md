# Load test report (backend v0.2, synthetic data)

**Date:** 11 Dec 2026 · **Branch:** `dev/platform-backend` · **Tool:** Locust 2.48 ·
**Harness:** `backend/loadtest/` (`run_loadtest.sh`, `locustfile.py`, `summarise.py`)

All figures below are **measured**, copied from the Locust CSV output. Nothing is
extrapolated. Read the caveats before using any number for capacity planning.

## 1. Set-up

| Item | Value |
|---|---|
| Host | One cloud VM: **2 vCPU, 7 GB RAM**, no GPU |
| On the same host | PostgreSQL 16, the API (uvicorn, **2 workers**, uvloop/httptools) **and** the Locust load generator |
| Data | Fresh database `cardioconnect_load`: 25 synthetic clinicians, 500 synthetic patients (each with a care team, INR plan, monitoring plan with synthetic limits, consents) |
| User mix | 16 patients : 3 clinicians : 1 caregiver. Each simulated user logs in once, then waits 2–8 s between actions |
| Patient actions | view summary, INR history, vitals, diet plan; submit vitals, INR results, symptom checks (with Idempotency-Key) |
| Clinician actions | dashboard, alerts, patient list, open a patient |
| Ramp-up | U/10 users per second (max 25/s). Statistics reset after ramp-up; then **90 s** measured per level |
| Security settings | Argon2id as in production. Rate limits raised for the test (all users share one IP). Staff TOTP off (Locust cannot enrol it) |
| TLS | **Not included** (plain HTTP on localhost). Caddy TLS termination adds CPU cost in production |

"Concurrent users" means simulated people using the app at the same moment with
realistic pauses. It does **not** mean simultaneous requests: 500 users produced about
80–110 requests per second.

## 2. Run 1: baseline (DB pool 10 + 10 overflow, 10 s pool timeout)

| Users | Requests | Req/s | Failures | Median ms | p95 ms | p99 ms | Max ms |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 | 186 | 2.3 | 0 (0.00%) | 23 | 35 | 64 | 78 |
| 50 | 948 | 11.7 | 0 (0.00%) | 21 | 33 | 55 | 190 |
| 100 | 1919 | 23.7 | 1 (0.05%) | 21 | 35 | 93 | 331 |
| 250 | 4794 | 59.2 | 0 (0.00%) | 25 | 90 | 1400 | 4059 |
| 500 | 7591 | 106.7 | 27 (0.36%) | 410 | 2500 | 5800 | 10593 |

Failures:
- 100 users: 1 dropped connection (`RemoteDisconnected`).
- 500 users: 4 HTTP 500 caused by **database pool timeouts** (`QueuePool limit … timed out`); the remaining 23 were TCP connection resets.

Per endpoint at 250 users:

| Endpoint | Requests | Failures | Median ms | p95 ms | p99 ms |
|---|---:|---:|---:|---:|---:|
| GET /alerts | 139 | 0 | 17 | 57 | 910 |
| GET /dashboard | 116 | 0 | 45 | 87 | 3200 |
| GET /patients | 88 | 0 | 24 | 540 | 707 |
| GET /patients/[id]/diet-plan | 254 | 0 | 13 | 30 | 540 |
| GET /patients/[id]/inr-results | 779 | 0 | 21 | 58 | 880 |
| GET /patients/[id]/summary | 1562 | 0 | 27 | 69 | 1500 |
| GET /patients/[id]/vitals | 605 | 0 | 21 | 53 | 1400 |
| POST /auth/login | 45 | 0 | 1100 | 2900 | 3200 |
| POST /patients/[id]/inr-results | 265 | 0 | 27 | 71 | 930 |
| POST /patients/[id]/symptoms | 227 | 0 | 25 | 54 | 890 |
| POST /patients/[id]/vitals | 714 | 0 | 28 | 100 | 1200 |

Per endpoint at 500 users:

| Endpoint | Requests | Failures | Median ms | p95 ms | p99 ms |
|---|---:|---:|---:|---:|---:|
| GET /alerts | 200 | 0 | 290 | 1600 | 5700 |
| GET /dashboard | 193 | 3 | 640 | 4900 | 9400 |
| GET /patients | 155 | 0 | 390 | 3100 | 5700 |
| GET /patients/[id]/diet-plan | 408 | 3 | 220 | 2200 | 6400 |
| GET /patients/[id]/inr-results | 1245 | 6 | 370 | 1800 | 5000 |
| GET /patients/[id]/summary | 2492 | 7 | 470 | 2900 | 5800 |
| GET /patients/[id]/vitals | 906 | 0 | 340 | 1700 | 5200 |
| POST /auth/login | 66 | 1 | 3200 | 7300 | 10593 |
| POST /patients/[id]/inr-results | 387 | 3 | 460 | 2300 | 7000 |
| POST /patients/[id]/symptoms | 363 | 1 | 470 | 1900 | 5900 |
| POST /patients/[id]/vitals | 1176 | 3 | 480 | 1600 | 3600 |

## 3. Change made after run 1

Login and activation held a pooled database connection while Argon2 (deliberately slow)
ran. Each now commits and releases the connection before password verification
(`backend/app/routers/auth.py`). For run 2 the pool was also raised to 15 + 15 with a
30 s timeout (`CC_DB_POOL_SIZE`, `CC_DB_MAX_OVERFLOW`, `CC_DB_POOL_TIMEOUT_S`).

## 4. Run 2: after the change (250 and 500 users only)

| Users | Requests | Req/s | Failures | Median ms | p95 ms | p99 ms | Max ms |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 250 | 4817 | 59.5 | 1 (0.02%) | 26 | 380 | 1700 | 2673 |
| 500 | 5577 | 78.4 | 49 (0.88%) | 1400 | 8800 | 16000 | 24014 |

- **HTTP 500 errors: none.** The server log has 0 pool timeouts, against 4 HTTP 500s in run 1.
- **All 49 failures at 500 users were TCP connection resets or drops.** They were not
  application errors: the host could not accept connections fast enough.
- **Throughput and latency at 500 users were worse than in run 1.** A larger pool means
  more PostgreSQL backends competing for the same 2 vCPUs. That host was also running
  Argon2 hashing, the API workers and Locust. Run 2 also happened to have more logins
  (141 against 66). Each login runs Argon2id with 19 MiB of memory, which is
  deliberately expensive.

## 5. Interpretation

1. **Up to 100 concurrent users** (one host, 2 vCPU): median about 21 ms, p95 ≤ 35 ms, p99 ≤ 93 ms.
   Failures were 0–1 per run.
2. **At 250 users:** the median stays around 25 ms, but the tail grows (p99 1.4–1.7 s).
   The host is near CPU saturation.
3. **At 500 users this single 2-vCPU host is overloaded.** Medians are 0.4–1.4 s, p95 is
   2.5–8.8 s, and 0.4–0.9 % of requests fail at the connection level. **Do not run 500
   concurrent users on this size of host.**
4. The bottleneck is CPU, not database locking: no deadlocks, serialisation errors or
   lock waits were logged. Tuning the pool alone cannot fix it.
5. Logins are expensive by design (Argon2id against password guessing). Patients stay
   logged in for 30 days through refresh tokens, so real-world login rates are far lower
   than in this test, where every simulated user logs in at the start.

## 6. Caveats

- The load generator ran on the same 2 vCPUs as the system under test. This
  **understates** capacity, possibly by a lot. The numbers above are a floor for this
  hardware, not a measurement of production hardware.
- No TLS, no reverse proxy and no network latency are included.
- The test lasted 90 s per level. No soak test (hours) or memory-leak test has been run.
- Rate limiting is per worker and in memory. It was raised for the test because all
  traffic came from one IP.
- Synthetic data volume is small (500 patients, short history). Queries over years of
  readings per patient have not been tested; endpoints are paginated (limit ≤ 200).

## 7. Recommended production sizing to verify (not measured)

- Database on its own host or a managed PostgreSQL with ≥ 2 vCPU. API on ≥ 4 vCPU with
  `CC_WORKERS` = number of vCPUs. Load generator on a separate machine.
- Then rerun `backend/loadtest/run_loadtest.sh` against that environment, add a 2-hour
  soak at the expected peak, and record the results here before go-live.
- If several API hosts are used, move rate limiting to a shared store (e.g. Redis) or to
  the reverse proxy.

## 8. How to reproduce

```bash
cd backend
pip install -r requirements-dev.txt
export PGUSER=... PGPASSWORD=... PGHOST=localhost      # a local PostgreSQL 16 superuser for test DBs
LT_DURATION=90s loadtest/run_loadtest.sh                # all five levels; ~10 min
# run 2 settings:
CC_DB_POOL_SIZE=15 CC_DB_MAX_OVERFLOW=15 CC_DB_POOL_TIMEOUT_S=30 LT_LEVELS="250 500" LT_DURATION=90s loadtest/run_loadtest.sh
```
Output: `backend/loadtest/work/summary.md` plus raw Locust CSVs (git-ignored; they contain
synthetic account IDs).
