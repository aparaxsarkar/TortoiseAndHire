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
KEEP_DAYS=14
DB_USER=tortoiseandhire   # docker-compose.yml's POSTGRES_USER / POSTGRES_DB

mkdir -p "$LOG_DIR"
STAMP="$(date +%Y-%m-%dT%H%M%S)"
LOG="$LOG_DIR/ingest-$STAMP.log"
REPORT="$LOG_DIR/ingest-$STAMP.json"
exec >>"$LOG" 2>&1

say() { echo "$(date -u +%FT%TZ) [scheduled_ingest] $*"; }

notify() {
  # The message goes in as an argument, so no quoting in it can break the script.
  /usr/bin/osascript \
    -e 'on run argv' \
    -e 'display notification (item 1 of argv) with title "TortoiseAndHire" sound name "Basso"' \
    -e 'end run' "$1" || true
}

fail() {
  say "FAILED: $1"
  notify "Discovery run failed: $1. Log: $LOG"
  exit 1
}

find "$LOG_DIR" -name 'ingest-*' -mtime +"$KEEP_DAYS" -delete 2>/dev/null || true

cd "$REPO" || fail "repo not found at $REPO"
[ -x "$VENV/bin/python" ] || fail "no Python at $VENV/bin/python"

if ! docker info >/dev/null 2>&1; then
  say "Docker is not running - starting Docker Desktop"
  open -g -a Docker || fail "could not launch Docker Desktop"
  for _ in $(seq 1 60); do
    docker info >/dev/null 2>&1 && break
    sleep 5
  done
  docker info >/dev/null 2>&1 || fail "Docker Desktop did not start within 5 minutes"
fi

docker compose up -d postgres || fail "could not start Postgres"
for _ in $(seq 1 30); do
  docker compose exec -T postgres pg_isready -q -U "$DB_USER" -d "$DB_USER" && break
  sleep 2
done
docker compose exec -T postgres pg_isready -q -U "$DB_USER" -d "$DB_USER" \
  || fail "Postgres did not become ready"

say "ingestion starting"
"$VENV/bin/python" -m scripts.run_ingestion --trigger scheduled --json >"$REPORT"
code=$?
[ -s "$REPORT" ] && "$VENV/bin/python" -c '
import json, sys
for r in json.load(open(sys.argv[1]))["results"]:
    print("  {source:<10} {status:<8} new={inserted} fetched={fetched}"
          " boards_failed={targets_failed}/{targets}".format(**r))
' "$REPORT"
[ "$code" -eq 0 ] || fail "ingestion exited with status $code"
say "ingestion finished"
