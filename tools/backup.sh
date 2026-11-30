#!/usr/bin/env bash
# SQLite online backup + media copy for M-Group Platform (spec §15).
#
# Environment (all optional):
#   DATABASE_URL  sqlite:///path/to/mgroup.db   (default: sqlite:///./mgroup.db, same as server)
#   MEDIA_DIR     directory with product images  (default: ./media)
#   BACKUP_DIR    destination root               (default: ./backups)
#   KEEP          number of backups to keep      (default: 14)
#
# Output:
#   $BACKUP_DIR/<UTC timestamp>/mgroup.db   consistent copy via sqlite3 backup API (safe with WAL)
#   $BACKUP_DIR/<UTC timestamp>/media/      copy of MEDIA_DIR (if present)
#   $BACKUP_DIR/last_backup.json            marker read by the WebUI System Information page
#
# The database is copied with the SQLite backup API, not `cp`, so a backup taken while the
# server is writing is still a consistent snapshot.

set -euo pipefail

DATABASE_URL="${DATABASE_URL:-sqlite:///./mgroup.db}"
MEDIA_DIR="${MEDIA_DIR:-./media}"
BACKUP_DIR="${BACKUP_DIR:-./backups}"
KEEP="${KEEP:-14}"

case "$DATABASE_URL" in
  sqlite:///*) DB_PATH="${DATABASE_URL#sqlite:///}" ;;
  *)
    echo "ERROR: only sqlite DATABASE_URL is supported by backup.sh (got: $DATABASE_URL)" >&2
    exit 2
    ;;
esac

if [[ ! -f "$DB_PATH" ]]; then
  echo "ERROR: database file not found: $DB_PATH" >&2
  exit 1
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "ERROR: python3 is required for the SQLite backup API." >&2
  exit 1
fi

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
DEST="$BACKUP_DIR/$STAMP"
mkdir -p "$DEST"

python3 - "$DB_PATH" "$DEST/mgroup.db" <<'PY'
import sqlite3
import sys

src_path, dst_path = sys.argv[1], sys.argv[2]
src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True, timeout=30)
dst = sqlite3.connect(dst_path)
try:
    src.backup(dst)
    result = dst.execute("PRAGMA integrity_check").fetchone()[0]
    if result != "ok":
        raise SystemExit(f"integrity_check failed on backup: {result}")
finally:
    dst.close()
    src.close()
PY

MEDIA_COUNT=0
if [[ -d "$MEDIA_DIR" ]]; then
  cp -a "$MEDIA_DIR" "$DEST/media"
  MEDIA_COUNT="$(find "$DEST/media" -type f | wc -l | tr -d ' ')"
fi

DB_BYTES="$(stat -c %s "$DEST/mgroup.db" 2>/dev/null || stat -f %z "$DEST/mgroup.db")"

# Marker for System Information: written only after the backup verified successfully.
cat > "$BACKUP_DIR/last_backup.json" <<JSON
{
  "completed_at_utc": "$STAMP",
  "path": "$DEST",
  "db_bytes": $DB_BYTES,
  "media_files": $MEDIA_COUNT
}
JSON

# Retention: keep the newest $KEEP timestamped directories.
mapfile -t OLD < <(ls -1dt "$BACKUP_DIR"/*/ 2>/dev/null | tail -n +"$((KEEP + 1))")
for dir in "${OLD[@]:-}"; do
  [[ -n "$dir" ]] && rm -rf -- "$dir"
done

echo "backup complete: $DEST (db ${DB_BYTES} bytes, media files ${MEDIA_COUNT})"
