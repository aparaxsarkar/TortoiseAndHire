#!/bin/bash
# The scheduled discovery run (roadmap 1.6). launchd starts this every 4 hours
# (and at login) - install it with `make schedule-install`, see scripts/schedule.py.
#
#   1. Docker Desktop up (its own start-at-login can be blocked by macOS)
#   2. Postgres up and accepting connections
#   3. `run_ingestion --trigger scheduled` - incremental, minutes not hours
#
# Each run writes ingest-<time>.log (+ .json report) to the log directory;
# files older than 14 days are deleted. Anything that stops a run shows a
# macOS notification. Logs carry board names and counts - never personal data.

set -uo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
LOG_DIR="${TORTOISEANDHIRE_LOG_DIR:-$HOME/Library/Logs/TortoiseAndHire}"
VENV="${TORTOISEANDHIRE_VENV:-$HOME/.venvs/tortoiseandhire}"

mkdir -p "$LOG_DIR"
STAMP="$(date +%Y-%m-%dT%H%M%S)"
LOG="$LOG_DIR/ingest-$STAMP.log"
REPORT="$LOG_DIR/ingest-$STAMP.json"
exec >>"$LOG" 2>&1

TAG=scheduled_ingest
WHAT="Discovery run"
# shellcheck source=scripts/schedule_common.sh
. "$REPO/scripts/schedule_common.sh"

prune_logs 'ingest-*'

cd "$REPO" || fail "repo not found at $REPO"
[ -x "$VENV/bin/python" ] || fail "no Python at $VENV/bin/python"

ensure_database

say "ingestion starting"
# A wall-clock limit (minutes): boards not started by then wait for the next run. Normal is 11-15
# minutes; on 2026-12-09 a Mac asleep on battery took nine hours. Nothing is lost - a board not
# reached keeps its watermark.
LIMIT="${TORTOISEANDHIRE_DISCOVERY_MINUTES:-45}"
"$VENV/bin/python" -m scripts.run_ingestion --trigger scheduled --time-limit-minutes "$LIMIT" --json >"$REPORT"
code=$?
[ -s "$REPORT" ] && "$VENV/bin/python" -c '
import json, sys
for r in json.load(open(sys.argv[1]))["results"]:
    print("  {source:<10} {status:<8} new={inserted} fetched={fetched}"
          " boards_failed={targets_failed}/{targets}"
          " not_reached={targets_skipped}".format(**r))
' "$REPORT"
[ "$code" -eq 0 ] || fail "ingestion exited with status $code"
say "ingestion finished"
