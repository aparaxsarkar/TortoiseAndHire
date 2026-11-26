# ADR-0006: Deployment — Neon + Render + a GitHub Actions cron

## Status
Accepted — 2026-09-10

## Context
This is a single-user tool that needs to run somewhere cheap, keep discovering
jobs on a schedule, and be redeployable in one push. It does **not** need a
cluster, an orchestrator, a message broker, or infrastructure-as-code beyond a
single service declaration — those were on the blueprint's "Not used" list from
the start, and nothing since has changed that.

## Decision

**Managed Postgres (Neon) + one container on Render + a scheduled GitHub Actions
workflow for ingestion.** 12-factor throughout: all config from the environment,
the container stateless, the database reached only via `DATABASE_URL`.

### Database — Neon
- A Neon project; the API uses the **pooled** connection string. The scheme must
  be `postgresql+psycopg://` (SQLAlchemy selects the driver from the scheme; a
  bare `postgresql://` picks the uninstalled `psycopg2`).
- Neon is the system of record. No read replicas, no separate analytics store.

### API — Render (Docker)
- `render.yaml` (a Render Blueprint) declares one `web` service built from
  `docker/Dockerfile`. `autoDeploy: true` → a push to `main` that passes CI
  triggers a build + deploy. No `deploy.yml` — Render owns this.
- `healthCheckPath: /api/v1/health/ready` — Render polls it; a `503` (DB
  unreachable) holds the deploy rather than routing to a broken instance.
- **Migrations run out of band, never on container start.** Multiple instances
  starting at once would race, and a slow migration would fail the health check.
  `render.yaml` sets `preDeployCommand: "alembic upgrade head && python -m
  scripts.seed_sources"`. Render's free plan doesn't run `preDeployCommand`; on
  free, migrations are applied by hand once per schema change (Render Shell, or
  locally against the Neon URL) — acceptable because schema changes are rare and
  deliberate. The `Dockerfile` `CMD` is only `uvicorn`.
- The container runs as a non-root user; the image carries `app/`, `migrations/`,
  `config/`, `scripts/`.
- Free plan spins the service down after ~15 min idle → a cold start on the next
  request. Fine for a personal API; the cron is unaffected (see below).

### Scheduled ingestion — GitHub Actions, not the HTTP endpoint
`ingest.yml` runs every 6 hours (**superseded 2026-09-13 — see the addendum:
once daily, and this workflow now belongs to the demo instance only**):
checkout → `pip install -e .` → `python -m scripts.seed_sources` →
`python -m scripts.run_ingestion`, with `DATABASE_URL` from a repo secret.

It talks to the **database directly**, not `POST /ingestion/runs`. Reasons: no
dependency on the (possibly spun-down) web service; the cron is exactly as
reliable as GitHub Actions + Neon; and the per-source advisory lock
(`pg_try_advisory_xact_lock`) already makes a run that overlaps a manual API
trigger safe. `scripts/run_ingestion.py` reads `config/sources.yml` (checked in,
public board tokens **— superseded 2026-09-13: the demo instance now reads its
own config/sources.demo.yml instead, see the addendum**) and exits non-zero if
any source's run ends `failed`, so a broken adapter shows as a red workflow run.

`nightly-live.yml` runs the `@live` adapter smoke tests against real Greenhouse
and Lever once a day — a board changing its response shape turns it red within a
day and blocks nothing.

### Frontend
Out of MVP scope. If built, Cloudflare Pages / static host, shipping **no**
credential (ADR-0008) — functionally a read-only view of `GET /jobs`.

## Consequences
- Redeploy = `git push`. Rollback = redeploy the previous commit (Render keeps
  prior deploys) or `git revert`; a bad migration is `alembic downgrade` run the
  same out-of-band way it went up.
- Two secrets to manage: `DATABASE_URL` (Render env + GitHub Actions secret) and
  `TORTOISEANDHIRE_API_TOKEN` (Render env). Rotating the token is an env change +
  redeploy.
- Total run cost at rest: $0 (Neon free + Render free + Actions minutes).
- `docs/runbook.md` has the first-time setup and the incident playbook.

## Addendum — 2026-09-13: two independent environments, same codebase

This ADR originally described *one* deployment. There are now two, deliberately
kept from ever touching each other's data:

- **Personal** — my real instance. Local Postgres on my laptop (docker-compose
  or a native install), `DATABASE_URL` from a gitignored `.env`, never Render or
  Neon. Ingestion is **manual only** — `make ingest` / `python -m
  scripts.run_ingestion`, run whenever I want. No cron, no GitHub Actions
  involvement at all. Holds my real applications, notes, and statuses.
- **Demo** — the public portfolio instance. Render + Neon, exactly as this ADR
  already described, now labeled `TORTOISEANDHIRE_DEPLOYMENT=demo`.
  `ingest.yml`'s scheduled trigger is **enabled, once a day** (previously
  described as 6-hourly, and previously disabled outright — both superseded by
  this addendum) and reads `config/sources.demo.yml`, a small fixed board list
  kept separate from `config/sources.yml` (the personal instance's own,
  changing target list). `workflow_dispatch` still works for an on-demand run.

**Why the demo's ingested postings count as safe sample data, not "my data":**
ingestion can only ever write `companies` / `jobs` / `source_postings`
(ADR-0011) — never `applications`. The demo's `jobs` table is real public
postings from a handful of well-known company boards, which carries no
personal information regardless of which database it lands in; the sensitive
part of this system (`applications`: what I've applied to, my notes, my
outcomes) is never written by ingestion in *either* environment, and simply
never exists in the demo's fresh Neon database because I never PATCH or
Excel-import my real data into it. Restoring a personal backup/export into the
demo DB, or vice versa, would defeat this — never do it; there is no shared
storage between the two to make that easy or automatic in the first place.

**Fail closed, not silently wrong.** Two new guards close the exact hole that
caused the ~130-run outage referenced above (a missing `DATABASE_URL` silently
resolving to the local-dev default, then failing instantly and confusingly
against a runner with no Postgres):
- `Settings.deployment: Literal["personal", "demo"]` (`TORTOISEANDHIRE_DEPLOYMENT`,
  default `"personal"`) is a label independent of `env` (`env` only picks a log
  format).
- A `Settings` validator (`app/core/config.py`) refuses to construct at all when
  `deployment == "demo"` and `DATABASE_URL` resolves to `localhost` /
  `127.0.0.1` / `::1` — a named, immediate startup error instead of a mysterious
  connection refusal three steps later. `render.yaml` and `ingest.yml` both set
  `TORTOISEANDHIRE_DEPLOYMENT=demo`, so this guard is live in every context the
  public deployment actually runs in.

This does **not** attempt to detect the reverse mistake (personal pointed at
the demo's Neon database) — there's no reliable, hardcode-free signal to
recognize "the demo database" from a connection string. That direction is kept
safe by never sharing secrets between the two: the demo's `DATABASE_URL` lives
only in Render's env and the GitHub Actions secret; my personal one lives only
in a `.env` that is gitignored and never leaves my laptop.

**Principle:** same codebase, independent environments and databases. Nothing
in `app/` branches on `deployment` except this one startup guard and a log
field — the two environments differ entirely in *configuration*, never in code
path, per the "12-factor, all config from the environment" decision above.

## Addendum — 2026-11-26: personal ingestion is scheduled on the laptop

"Ingestion is **manual only**" above is superseded by
[ADR-0014](0014-auto-apply-scope-topology-and-limits.md): the personal instance
now runs discovery from a macOS `launchd` agent every 4 hours (roadmap 1.6),
still entirely on the laptop against local Postgres — no cron in the cloud, no
GitHub Actions, and the two environments stay as separate as before. `make
ingest` remains for runs by hand.
