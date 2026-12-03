#!/usr/bin/env bash
# Nightly Postgres dump + optional restic upload (Part 16.3).
set -euo pipefail

: "${DATABASE_URL:?DATABASE_URL required}"
BACKUP_DIR="${BACKUP_DIR:-./data/backups}"
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
OUT="${BACKUP_DIR}/krtime-${STAMP}.dump"
mkdir -p "${BACKUP_DIR}"

echo "[backup] dumping to ${OUT}"
# Convert SQLAlchemy-style URL if needed
DUMP_URL="${DATABASE_URL/postgresql+asyncpg:/postgresql:}"
pg_dump --format=custom --file="${OUT}" "${DUMP_URL}"
echo "[backup] dump ok ($(du -h "${OUT}" | cut -f1))"

if [[ -n "${RESTIC_REPOSITORY:-}" ]]; then
  : "${RESTIC_PASSWORD:?RESTIC_PASSWORD required when RESTIC_REPOSITORY is set}"
  echo "[backup] restic backup ${OUT}"
  restic backup "${OUT}" --tag krtime --tag postgres
  restic forget --keep-daily 7 --keep-weekly 4 --keep-monthly 6 --prune
  echo "[backup] restic ok"
else
  echo "[backup] RESTIC_REPOSITORY unset — local dump only"
fi

# Optional: also archive STORAGE_PATH
if [[ -n "${STORAGE_PATH:-}" && -d "${STORAGE_PATH}" ]]; then
  TAR="${BACKUP_DIR}/storage-${STAMP}.tar.gz"
  tar -czf "${TAR}" -C "$(dirname "${STORAGE_PATH}")" "$(basename "${STORAGE_PATH}")"
  echo "[backup] storage archive ${TAR}"
  if [[ -n "${RESTIC_REPOSITORY:-}" ]]; then
    restic backup "${TAR}" --tag krtime --tag storage
  fi
fi

echo "[backup] done ${STAMP}"
