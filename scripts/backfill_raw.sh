#!/usr/bin/env bash
# Resumable raw backfill from NSE into RustFS. Safe to start repeatedly:
# a lock keeps it to one copy, and finished items are skipped.
#   scripts/backfill_raw.sh                 # everything
#   scripts/backfill_raw.sh --summary-only  # progress report
# Output appends to var/backfill.log.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p var
set -a; . ./.env; set +a
export PYTHONPATH=src
exec .venv/bin/python scripts/backfill_raw.py "$@" >> var/backfill.log 2>&1
