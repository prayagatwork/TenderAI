#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/../apps/api"
PYTHON_BIN="${PYTHON_BIN:-$(command -v python3.12 || command -v python3)}"
"$PYTHON_BIN" -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
