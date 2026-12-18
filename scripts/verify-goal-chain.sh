#!/usr/bin/env bash
# Test the repository without using deployed data, credentials, or real models.
set -uo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH="$PWD/backend/orca:$PWD/backend/collector:$PWD/backend:$PWD/backend/channels"
export PYTHONDONTWRITEBYTECODE=1
unset CONSOLE_GOAL_AUTORUN_CONFIG CONSOLE_ACP_REUSE_ADAPTERS
scratch="$(mktemp -d)" || exit 1
trap 'rm -rf "$scratch"' EXIT
mkdir -p "$scratch/data" "$scratch/home"
status=0
run() {
  printf '\n=== %s ===\n' "$*"
  "$@" || status=1
}
for suite in channels orca collector; do
  run env HOME="$scratch/home" CONSOLE_DATA_DIR="$scratch/data" CONSOLE_HOOK_INBOX="$scratch/data/hook-inbox" python3 -m unittest discover -s "backend/$suite" -p 'test_*.py'
done
run npm run typecheck
run npm run test:record-search-date-buckets-ui
run npm run test:orca-step-handoff-ui
run npm run test:orca-goal-images-ui
run npm run test:orca-goal-snapshot-selection-ui
run npm run check:arch
run npm run build
exit "$status"
