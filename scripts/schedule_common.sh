# Shared by scheduled_ingest.sh and scheduled_apply.sh (sourced, not run).
# The caller sets REPO, LOG_DIR, LOG, TAG (the name in log lines) and WHAT (the name in a
# failure notification, e.g. "Discovery run") before calling these.

DB_USER=tortoiseandhire   # docker-compose.yml's POSTGRES_USER / POSTGRES_DB
KEEP_DAYS=14

say() { echo "$(date -u +%FT%TZ) [$TAG] $*"; }

notify() {
  # The message goes in as an argument, so no quoting in it can break the script.
  /usr/bin/osascript \
    -e 'on run argv' \
    -e 'display notification (item 1 of argv) with title "TortoiseAndHire" sound name "Basso"' \
    -e 'end run' "$1" || true
}

fail() {
  say "FAILED: $1"
  notify "$WHAT failed: $1. Log: $LOG"
  exit 1
}

prune_logs() {  # $1: the file pattern of this job's logs
  find "$LOG_DIR" -name "$1" -mtime +"$KEEP_DAYS" -delete 2>/dev/null || true
}

ensure_database() {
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
}
