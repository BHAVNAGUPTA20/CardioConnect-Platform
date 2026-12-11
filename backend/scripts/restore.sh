#!/usr/bin/env bash
# Restore a backup into an EMPTY target database (never restore over live data).
# Usage: restore.sh <db-*.dump.age> <documents-*.tar.age> <age-identity-file> <target-docs-dir>
# Env: PGHOST PGPORT PGUSER PGPASSWORD PGDATABASE (the empty target database)
set -euo pipefail
umask 077
DB_IN="$1"; DOC_IN="$2"; KEY="$3"; DOCS="$4"
( cd "$(dirname "$DB_IN")" && sha256sum -c --ignore-missing manifest-*.sha256 ) || { echo "checksum failure"; exit 2; }
age -d -i "$KEY" "$DB_IN" | pg_restore --no-owner --no-privileges --exit-on-error -d "$PGDATABASE"
mkdir -p "$DOCS"
age -d -i "$KEY" "$DOC_IN" | tar -C "$DOCS" -xf -
echo "restore ok into database $PGDATABASE and $DOCS"
