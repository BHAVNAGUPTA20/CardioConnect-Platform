#!/usr/bin/env bash
# Automated recovery drill: back up the live DB, restore into a scratch DB, then
# compare per-table row counts and verify every audit hash chain on the restored copy.
# Run monthly and keep the output as evidence. Requires a throwaway identity for the drill
# OR the real offline key on a secure workstation.
set -euo pipefail
umask 077
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
SRC_DB="${PGDATABASE:?}"
SCRATCH="${SRC_DB}_restore_drill"
age-keygen -o "$WORK/drill.key" 2>/dev/null
RECIP="$(grep -o 'age1[0-9a-z]*' "$WORK/drill.key")"

CC_BACKUP_RECIPIENT="$RECIP" CC_BACKUP_DIR="$WORK/b" "$(dirname "$0")/backup.sh" >/dev/null
DB_FILE="$(ls "$WORK"/b/db-*.age)"; DOC_FILE="$(ls "$WORK"/b/documents-*.age)"

# A backup file must not contain plaintext.
if age -d -i /dev/null "$DB_FILE" >/dev/null 2>&1; then echo "FAIL: backup decrypts without key"; exit 3; fi

dropdb --if-exists "$SCRATCH"; createdb "$SCRATCH"
PGDATABASE="$SCRATCH" "$(dirname "$0")/restore.sh" "$DB_FILE" "$DOC_FILE" "$WORK/drill.key" "$WORK/docs" >/dev/null

TABLES="$(psql -d "$SRC_DB" -Atc "select tablename from pg_tables where schemaname='public' order by 1")"
FAIL=0
printf "%-26s %10s %10s\n" table live restored
for t in $TABLES; do
  a="$(psql -d "$SRC_DB" -Atc "select count(*) from \"$t\"")"
  b="$(psql -d "$SCRATCH" -Atc "select count(*) from \"$t\"")"
  printf "%-26s %10s %10s %s\n" "$t" "$a" "$b" "$([ "$a" = "$b" ] && echo ok || echo MISMATCH)"
  [ "$a" = "$b" ] || FAIL=1
done
SRC_DOCS="$(find "${CC_DOCUMENT_DIR:?}" -type f | wc -l)"; RST_DOCS="$(find "$WORK/docs" -type f | wc -l)"
echo "documents: live=$SRC_DOCS restored=$RST_DOCS"
[ "$SRC_DOCS" = "$RST_DOCS" ] || FAIL=1
( cd "$(dirname "$0")/.." && CC_DATABASE_URL="postgresql+asyncpg://${PGUSER}:${PGPASSWORD}@${PGHOST:-localhost}:${PGPORT:-5432}/$SCRATCH" \
    python3 -m app.cli verify-audit ) || FAIL=1
dropdb "$SCRATCH"
[ "$FAIL" = 0 ] && echo "DRILL PASSED" || { echo "DRILL FAILED"; exit 1; }
