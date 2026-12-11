#!/usr/bin/env bash
# Encrypted backup of the database and the (already encrypted) document store.
# The backup is encrypted to an age PUBLIC key; the private recovery key is kept
# offline, so a stolen backup cannot be read.
#
# Env: PGHOST PGPORT PGUSER PGPASSWORD PGDATABASE  CC_BACKUP_RECIPIENT  CC_BACKUP_DIR
#      CC_DOCUMENT_DIR  CC_BACKUP_RETENTION_DAYS (default 35)
set -euo pipefail
umask 077
: "${CC_BACKUP_RECIPIENT:?age recipient (public key) required}"
DIR="${CC_BACKUP_DIR:-/var/backups/cardioconnect}"
DOCS="${CC_DOCUMENT_DIR:-/srv/data/documents}"
KEEP="${CC_BACKUP_RETENTION_DAYS:-35}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$DIR"

DB_OUT="$DIR/db-$STAMP.dump.age"
pg_dump --format=custom --no-owner --no-privileges | age -r "$CC_BACKUP_RECIPIENT" -o "$DB_OUT"
DOC_OUT="$DIR/documents-$STAMP.tar.age"
tar -C "$DOCS" -cf - . | age -r "$CC_BACKUP_RECIPIENT" -o "$DOC_OUT"
( cd "$DIR" && sha256sum "$(basename "$DB_OUT")" "$(basename "$DOC_OUT")" > "manifest-$STAMP.sha256" )

# Retention
find "$DIR" -maxdepth 1 -type f \( -name 'db-*.age' -o -name 'documents-*.age' -o -name 'manifest-*' \) \
     -mtime +"$KEEP" -delete
echo "backup ok: $DB_OUT $DOC_OUT"
