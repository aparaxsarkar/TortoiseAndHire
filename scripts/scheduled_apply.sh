#!/bin/bash
# The scheduled apply run (roadmap 3.7). launchd starts this during the chosen hours - install
# it with `make apply-schedule-install`, see scripts/schedule.py.
#
#   1. Docker Desktop and Postgres up (as for discovery)
#   2. `scripts.scheduled_apply`, under `caffeinate` so the Mac doesn't idle-sleep mid-run
#      (a closed lid still sleeps it: launchd runs the missed slot once on wake)
#
# Each run writes apply-<time>.log to the log directory; files older than 14 days are
# deleted. Anything that stops a run shows a macOS notification, and so does a run's summary.
# Logs carry counts and job labels - never personal data. Extra arguments (`--check`) are
# passed on.

set -uo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
LOG_DIR="${TORTOISEANDHIRE_LOG_DIR:-$HOME/Library/Logs/TortoiseAndHire}"
VENV="${TORTOISEANDHIRE_VENV:-$HOME/.venvs/tortoiseandhire}"

mkdir -p "$LOG_DIR"
STAMP="$(date +%Y-%m-%dT%H%M%S)"
LOG="$LOG_DIR/apply-$STAMP.log"
exec >>"$LOG" 2>&1

TAG=scheduled_apply
WHAT="Apply run"
# shellcheck source=scripts/schedule_common.sh
. "$REPO/scripts/schedule_common.sh"

prune_logs 'apply-*'

cd "$REPO" || fail "repo not found at $REPO"
[ -x "$VENV/bin/python" ] || fail "no Python at $VENV/bin/python"

ensure_database

say "apply run starting"
# -i: no idle sleep; -s: no system sleep while on power; -u: turn the display on now (a Mac in a
# dark wake has it off, and Chrome paints nothing then - a screenshot times out: 2026-12-09, 4 AM);
# -d: keep it on. All end when the run does.
/usr/bin/caffeinate -d -u -i -s "$VENV/bin/python" -m scripts.scheduled_apply "$@"
code=$?
[ "$code" -eq 0 ] || fail "the apply run exited with status $code"
say "apply run finished"
