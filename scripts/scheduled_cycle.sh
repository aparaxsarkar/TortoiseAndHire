#!/bin/bash
# One scheduled cycle (roadmap 3.7): discovery, then - as soon as it is done - the apply run.
# launchd starts this on the clock (0, 4, 8, 12, 16, 20) - install it with `make cycle-install`,
# see scripts/schedule.py. Discovery is the first half so the apply run always has every posting
# found in the last four hours, however long discovery took; the apply run never starts before it.
#
# The whole cycle runs under `caffeinate`, so the Mac does not idle-sleep between the two. Each
# half keeps its own log (ingest-<time>.log, apply-<time>.log) and its own failure notification;
# this wrapper adds cycle-<time>.log. If discovery fails the apply run still goes ahead on what
# is stored (it is the same database), and says so in the cycle log. Extra arguments (`--check`)
# go to the apply half only.

set -uo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
LOG_DIR="${TORTOISEANDHIRE_LOG_DIR:-$HOME/Library/Logs/TortoiseAndHire}"

# no idle or system sleep (on power) until both halves are done, and the display on (-u, -d:
# with it off Chrome paints nothing and a screenshot times out - the 2026-12-09 4 AM run)
if [ -z "${TORTOISEANDHIRE_CYCLE_AWAKE:-}" ]; then
  TORTOISEANDHIRE_CYCLE_AWAKE=1 exec /usr/bin/caffeinate -d -u -i -s /bin/bash "$0" "$@"
fi

mkdir -p "$LOG_DIR"
STAMP="$(date +%Y-%m-%dT%H%M%S)"
LOG="$LOG_DIR/cycle-$STAMP.log"
exec >>"$LOG" 2>&1

TAG=scheduled_cycle
WHAT="Discovery and apply cycle"
# shellcheck source=scripts/schedule_common.sh
. "$REPO/scripts/schedule_common.sh"

prune_logs 'cycle-*'

say "cycle starting: discovery first"
/bin/bash "$REPO/scripts/scheduled_ingest.sh"
ingest=$?
if [ "$ingest" -eq 0 ]; then
  say "discovery finished: apply next"
else
  say "discovery exited with status $ingest: the apply run goes ahead on what is stored"
fi

/bin/bash "$REPO/scripts/scheduled_apply.sh" "$@"
apply=$?
say "cycle finished (discovery $ingest, apply $apply)"
# what the apply half did, in its own words (counts only) - "finished" alone says nothing
newest="$(ls -t "$LOG_DIR"/apply-*.log 2>/dev/null | head -1)"
[ -n "$newest" ] && grep -h "summary:" "$newest" | tail -1 | sed 's/^/  /'

[ "$ingest" -eq 0 ] && [ "$apply" -eq 0 ]
