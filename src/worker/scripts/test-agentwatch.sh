#!/usr/bin/env bash
# Linux/macOS twin of Test-AgentWatch.ps1: offline tests plus mock evaluations.
# Setup once:  python3.11 -m venv src/worker/.venv && src/worker/.venv/bin/pip install -r src/worker/requirements.txt
set -euo pipefail
WORKER="$(cd "$(dirname "$0")/.." && pwd)"
REPO="$(cd "$WORKER/../.." && pwd)"
PY="$WORKER/.venv/bin/python"
cd "$WORKER"
# The repo root is on the path for the cross-component supervisor-state tests.
export PYTHONPATH="$REPO${PYTHONPATH:+:$PYTHONPATH}"
"$PY" -m pytest -q tests "$@"
"$PY" evaluate_agent.py --mode mock --output evaluation_results.mock.json
"$PY" evaluate_classifier.py --mode mock --output classification_results.mock.json
