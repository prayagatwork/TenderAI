#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

cd "$ROOT_DIR/apps/api"
if [[ -n "${PYTHON_BIN:-}" ]]; then
  :
elif [[ -x ".venv312/bin/python" ]]; then
  PYTHON_BIN=".venv312/bin/python"
elif [[ -x ".venv/bin/python" ]]; then
  PYTHON_BIN=".venv/bin/python"
else
  BASE_PYTHON="$(command -v python3.12 || command -v python3)"
  "$BASE_PYTHON" -m venv .venv
  PYTHON_BIN=".venv/bin/python"
fi
"$PYTHON_BIN" -m pip install -r requirements-dev.txt
"$PYTHON_BIN" -m pytest
"$PYTHON_BIN" -m pip check
"$PYTHON_BIN" -m pip_audit --local

MIGRATION_DB="$(mktemp "${TMPDIR:-/tmp}/tenderai-migration-XXXXXX")"
trap 'rm -f "$MIGRATION_DB"' EXIT
DATABASE_URL="sqlite:///$MIGRATION_DB" "$PYTHON_BIN" -m alembic upgrade head
DATABASE_URL="sqlite:///$MIGRATION_DB" "$PYTHON_BIN" -m alembic check
DATABASE_URL="sqlite:///$MIGRATION_DB" "$PYTHON_BIN" -m alembic downgrade base

cd "$ROOT_DIR/apps/web"
npm ci
npm run build
npm audit --audit-level=high

cd "$ROOT_DIR/apps/widget"
npm ci
npm test
npm run build
npm audit --audit-level=high
