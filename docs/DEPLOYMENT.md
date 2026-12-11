# Deployment guide (backend v0.2)

This guide sets up the CardioConnect server for a **pilot with synthetic data or an
approved test environment**. Real patient data must not be loaded until the institutional
approvals in `docs/IMPLEMENTATION_STATUS.md` §4 are in place.

## 1. What runs where

```
 Android app ──HTTPS──▶ Caddy (TLS 1.2+, HSTS) ──▶ API (FastAPI, uvicorn, non-root)
                                                     │
                                        PostgreSQL 16 (internal network only)
                                        Encrypted document store (volume)
```

- `backend/Dockerfile` builds the API image. It runs as uid 10001 with umask 077, applies
  database migrations (`alembic upgrade head`) at start, then starts uvicorn.
- `backend/deploy/docker-compose.yml` runs `db`, `api` and `caddy` on one host.
  Only Caddy publishes ports (80/443). PostgreSQL is reachable only on the internal
  Docker network. Its TLS is off there; the database is never exposed.
- Caddy obtains a Let's Encrypt certificate for `CC_DOMAIN` automatically and blocks
  `/metrics` from the internet.

## 2. Server requirements

- Linux host in India or an approved data centre: Docker Engine 24+ with the Compose
  plugin, and a DNS name pointing to it. Ports 80 and 443 must be open for certificate issuance.
- **Full-disk encryption** for the volumes (LUKS or the cloud provider's disk encryption).
  Documents are also encrypted by the application. Database rows are protected by disk
  encryption only.
- Size: see `docs/LOAD_TEST_REPORT.md`. A single 2-vCPU host handled about 100–250
  concurrent users in testing and was overloaded at 500.
- `age` (https://age-encryption.org) and the PostgreSQL 16 client tools on the backup host.

## 3. First installation

```bash
git clone -b dev/platform-backend https://github.com/BHAVNAGUPTA20/cardioconnect.git
cd cardioconnect/backend
cp .env.example .env && chmod 600 .env
```

Fill in `.env`; never commit it (it is git-ignored):

| Variable | How to set |
|---|---|
| `CC_DOMAIN` | e.g. `cardioconnect.hospital.example` |
| `POSTGRES_PASSWORD` | long random value |
| `CC_JWT_SECRET` | `python3 -c "import secrets;print(secrets.token_urlsafe(48))"` |
| `CC_MASTER_KEYS` | `k1:` + `python3 -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())"` |
| `CC_ACTIVE_KEY_ID` | `k1` |
| `CC_METRICS_TOKEN` | random value (for internal Prometheus scraping) |
| `CC_REQUIRE_STAFF_TOTP` | keep `true` |

The server **refuses to start in production** if the JWT secret is short or missing, if
no master key is set, or if staff two-step verification is disabled
(`Settings.validate_for_runtime`).

Store a copy of `CC_MASTER_KEYS` and `CC_JWT_SECRET` in the institution's secret store,
or offline in two sealed copies. **Losing `CC_MASTER_KEYS` makes every uploaded document
unreadable.**

```bash
docker compose -f deploy/docker-compose.yml --env-file .env up -d --build
docker compose -f deploy/docker-compose.yml logs -f api     # wait for "Application startup complete"
curl https://$CC_DOMAIN/api/v1/health                        # {"status":"ok","version":...}
```

Create the first administrator and load the draft diet templates:

```bash
docker compose -f deploy/docker-compose.yml exec api python -m app.cli create-admin --login-id ADMIN01 --name "Name Surname"
docker compose -f deploy/docker-compose.yml exec api python -m app.cli load-diet-drafts
```

`create-admin` prints a one-time activation code. On the phone, the administrator chooses
**Activate account**, sets a password (≥ 12 characters, 3 character classes) and enrols an
authenticator app. The administrator then creates clinician accounts in the app
(Admin → Staff). Each clinician activates the same way. Administrators have **no access
to clinical records**.

The six diet templates load as **drafts**. A clinician other than the author must review
and approve each one (Reference → Diet guidance templates) before it can be used.

## 4. Connecting the app

On first start, the app asks for the server address, e.g.
`https://cardioconnect.hospital.example`. `/api/v1` is added automatically. Release
builds accept HTTPS only. A build can also have the address pre-set:
`flutter build apk --release --dart-define=CC_API_URL=https://…/api/v1`.

Patients are registered by a clinician. The app then shows a one-time activation code
(valid 72 hours) and the patient sets their own 6-digit PIN on their phone.

## 5. Backups and recovery

```bash
# On the backup host (cron, e.g. 02:15 daily). Needs network access to the DB and
# read access to the documents volume.
export PGHOST=… PGUSER=cc PGPASSWORD=… PGDATABASE=cardioconnect
export CC_BACKUP_RECIPIENT=age1…            # PUBLIC key of the offline recovery key
export CC_BACKUP_DIR=/var/backups/cardioconnect CC_DOCUMENT_DIR=/path/to/documents
backend/scripts/backup.sh
```

- Each run writes `db-<time>.dump.age`, `documents-<time>.tar.age` and a SHA-256
  manifest. Files older than `CC_BACKUP_RETENTION_DAYS` (default 35) are deleted.
- Backups are encrypted to the **public** key. The private recovery key
  (`age-keygen -o recovery.key`) is kept **offline**, e.g. on two encrypted USB drives in
  separate safes. A stolen backup cannot be read without it.
- Copy backups off the host (a second site or approved object storage).
- **Restore:** `scripts/restore.sh <db.dump.age> <documents.tar.age> <recovery.key> <target-docs-dir>`
  into an empty database, then run `python -m app.cli verify-audit`.
- **Drill:** `scripts/backup_drill.sh` backs up, restores into a scratch database and
  compares every table's row count, the document count and the audit hash chain. Run it
  at least quarterly and record the result. The run on 11 Dec 2026 (synthetic data) passed.

Recovery objectives must be set by the institution. With daily backups, up to 24 hours
of data can be lost (RPO). Continuous WAL archiving (e.g. pgBackRest) would reduce this.
It is not set up yet.

## 6. Operations

- **Upgrades:** `git pull && docker compose … up -d --build`. Migrations run
  automatically at start. **Take a backup before every upgrade.**
- **Monitoring:** `GET /metrics` (Prometheus format) with the header
  `Authorization: Bearer $CC_METRICS_TOKEN`, from the internal network only.
  It carries request counts, latency and in-flight requests. Alert on 5xx rate, p95
  latency and disk space.
- **Logs:** JSON access logs carry the request ID, method, route template, status and
  duration. They contain **no** names, phone numbers, request bodies or tokens.
  Keep them for the period set in the retention policy.
- **Audit:** `python -m app.cli verify-audit` checks every hash chain. Run it daily and
  record a security incident if it reports a break.
- **Key rotation:** add a new key (`CC_MASTER_KEYS=k1:…,k2:…`), set
  `CC_ACTIVE_KEY_ID=k2`, then restart. New documents use k2 and old ones still decrypt
  with k1. Re-encrypting old documents with k2 has no script yet.
  Rotating `CC_JWT_SECRET` signs everyone out.
- **Clinical alert SLA:** alerts unacknowledged after `CC_ALERT_ACK_SLA_MINUTES` are
  flagged as overdue on the clinician dashboard. The server **does not send push
  notifications or SMS**. Someone must watch the dashboard during agreed hours (see risks).

## 7. Local development

```bash
cd backend && python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
createdb cardioconnect_dev
export CC_ENVIRONMENT=development CC_DATABASE_URL=postgresql+asyncpg://USER:PW@localhost:5432/cardioconnect_dev \
       CC_JWT_SECRET=$(python3 -c "import secrets;print(secrets.token_urlsafe(48))") \
       CC_MASTER_KEYS=k1:$(python3 -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())") \
       CC_ACTIVE_KEY_ID=k1 CC_REQUIRE_STAFF_TOTP=false
alembic upgrade head
python -m app.cli seed-synthetic --clinicians 3 --patients 30   # writes synthetic_accounts.json (git-ignored)
uvicorn app.main:app --reload --port 8000
```

In an Android emulator with a **debug** build, connect to `http://10.0.2.2:8000`.
Tests: `createdb cardioconnect_test && python -m pytest -q`
(the URL can be overridden with `CC_TEST_DATABASE_URL`).
