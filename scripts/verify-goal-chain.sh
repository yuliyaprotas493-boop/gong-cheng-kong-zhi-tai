#!/usr/bin/env bash
# Test the repository without using deployed data, credentials, or real models.
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH="$PWD/backend/orca:$PWD/backend/collector:$PWD/backend:$PWD/backend/channels"
export PYTHONDONTWRITEBYTECODE=1
unset CONSOLE_GOAL_AUTORUN_CONFIG CONSOLE_ACP_REUSE_ADAPTERS
python3 -m unittest discover -s backend/channels -p 'test_*.py'
python3 -m unittest discover -s backend/orca -p 'test_*.py'
python3 -m unittest discover -s backend/collector -p 'test_*.py'
npm run typecheck
npm run check:arch
npm run build
