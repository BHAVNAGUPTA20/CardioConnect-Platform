#!/usr/bin/env bash
# Measured load test at 10, 50, 100, 250 and 500 concurrent users.
# Fresh database seeded with 25 synthetic clinicians and 500 synthetic patients.
# Usage (from backend/): loadtest/run_loadtest.sh   (needs a local PostgreSQL; see docs/LOAD_TEST_REPORT.md)
set -euo pipefail
cd "$(dirname "$0")/.."
WORK=loadtest/work; mkdir -p "$WORK"; rm -f "$WORK"/*.csv
DB="${LT_DB:-cardioconnect_load}"
LEVELS="${LT_LEVELS:-10 50 100 250 500}"
DURATION="${LT_DURATION:-60s}"
WORKERS="${LT_WORKERS:-2}"
export CC_DATABASE_URL="postgresql+asyncpg://${PGUSER}:${PGPASSWORD}@${PGHOST:-localhost}:5432/$DB"
export CC_RATE_LIMIT_PER_MINUTE=1000000 CC_LOGIN_RATE_LIMIT_PER_MINUTE=1000000 CC_REQUIRE_STAFF_TOTP=false
dropdb --if-exists "$DB"; createdb "$DB"
alembic upgrade head >/dev/null
python3 -m app.cli seed-synthetic --clinicians 25 --patients 500 --out "$WORK/accounts.json"
( umask 077; uvicorn app.main:app --port 8001 --workers "$WORKERS" --log-level warning > "$WORK/server.log" 2>&1 & echo $! > "$WORK/server.pid" )
sleep 5
for U in $LEVELS; do
  RATE=$(( U / 10 )); [ "$RATE" -lt 1 ] && RATE=1; [ "$RATE" -gt 25 ] && RATE=25
  echo "=== $U users (spawn $RATE/s, run $DURATION) ==="
  CC_ACCOUNTS="$WORK/accounts.json" locust -f loadtest/locustfile.py --headless -H http://127.0.0.1:8001 \
     -u "$U" -r "$RATE" -t "$DURATION" --csv "$WORK/u$U" --only-summary --reset-stats >"$WORK/u$U.log" 2>&1 || true
  tail -3 "$WORK/u$U.log"
done
kill "$(cat "$WORK/server.pid")" || true
python3 loadtest/summarise.py "$WORK" > "$WORK/summary.md"
echo "summary: $WORK/summary.md"
