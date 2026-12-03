#!/usr/bin/env bash
# Restore drill — RPO 24h / RTO 2h target (Part 16.3).
set -euo pipefail

DUMP="${1:-}"
if [[ -z "$DUMP" ]]; then
  echo "Usage: restore.sh <dump-file>"
  echo "Example: ./infra/backup/restore.sh ./data/backups/krtime-….dump"
  exit 1
fi
if [[ ! -f "$DUMP" ]]; then
  echo "File not found: ${DUMP}"
  exit 1
fi

: "${DATABASE_URL:?DATABASE_URL required}"
DUMP_URL="${DATABASE_URL/postgresql+asyncpg:/postgresql:}"

echo "[restore] WARNING: this replaces the target database contents"
echo "[restore] target=${DUMP_URL%%@*}@…"
read -r -p "Type RESTORE to continue: " CONFIRM
if [[ "$CONFIRM" != "RESTORE" ]]; then
  echo "Aborted"
  exit 1
fi

echo "[restore] restoring ${DUMP}"
pg_restore --clean --if-exists --no-owner --dbname="${DUMP_URL}" "${DUMP}"
echo "[restore] complete — run alembic upgrade head if schema lag, then /health/ready"
