# TortoiseAndHire

*The hare naps and still loses. Here, you get to nap and still win —
TortoiseAndHire keeps discovering, filtering, and tracking jobs while you're
away from the keyboard.*

A personal job-search automation platform: discovers postings from ATS feeds
(Greenhouse, Lever, Ashby, and Workday — ~3,500 boards — plus big-tech and
other off-ATS postings from public community lists), stores them in PostgreSQL with
source-level idempotency, filters them to
relevant roles before they're ever persisted, and tracks applications — with a
strict, enforced boundary between job discovery (system-owned) and application
tracking (user-owned).

Status: **MVP complete** (10-day build). Discovery pipeline, deterministic
relevance filter, idempotent persistence, a public read API + a token-gated
write/ops API (RFC 7807 errors), the Excel round-trip, and a two-environment
deployment are all in place and tested.

[![ingest](https://github.com/aparaxsarkar/TortoiseAndHire/actions/workflows/ingest.yml/badge.svg)](https://github.com/aparaxsarkar/TortoiseAndHire/actions/workflows/ingest.yml)
[![CI](https://github.com/aparaxsarkar/TortoiseAndHire/actions/workflows/ci.yml/badge.svg)](https://github.com/aparaxsarkar/TortoiseAndHire/actions/workflows/ci.yml)

## Environments

**Same codebase, independent environments and databases** (ADR-0006 addendum) —
they never share a database, a secret, or a backup:

- **Personal** (real, private) — local PostgreSQL on my laptop, ingestion
  every 4 hours from `launchd` on that same laptop, my real
  applications/notes/statuses. No Render, Neon, or GitHub Actions involved.
- **Demo** (public, disposable) — Render + Neon, a daily GitHub Actions
  ingestion cron against a small fixed board list
  (`config/sources.demo.yml`), sample data only.

Full setup for both is in [`docs/runbook.md`](docs/runbook.md).

## Design

The full architecture — layered module boundaries, PostgreSQL schema and ERD,
ingestion/idempotency design, API design, the Excel round-trip, deployment, and
the CI/CD + testing plan — is in [`docs/architecture.md`](docs/architecture.md),
with each locked decision recorded in [`docs/adr/`](docs/adr/). Operations live
in [`docs/runbook.md`](docs/runbook.md).

**What's next:** the phased plan for turning discovery into prepared and
submitted applications is [`docs/roadmap.md`](docs/roadmap.md)
([ADR-0014](docs/adr/0014-auto-apply-scope-topology-and-limits.md)).

## Development (the personal instance)

```bash
uv venv --python 3.12 ~/.venvs/tortoiseandhire   # outside the repo
make install      # uv pip install -e ".[dev]" into that venv
# Every make target uses the venv's Python - no need to activate it.
# Activate it (source ~/.venvs/tortoiseandhire/bin/activate) only to git commit.
make up           # postgres via docker compose (restarts with Docker Desktop)
make lint         # ruff + format check
make typecheck    # mypy --strict on app/
make imports      # import-linter layer contracts
make test         # pytest — always against a *_test database, never the real one
```

```bash
make migrate      # alembic upgrade head
make seed         # insert the `sources` rows (idempotent)
make run          # uvicorn app.main:app --reload
make ingest       # run discovery for config/sources.yml now (s=greenhouse for one source)
make cycle-install      # ...and 0, 4, 8, 12, 16, 20 from launchd: discovery, then apply (status / run-now / remove too)
```

Copy `.env.example` to `.env` before running anything that touches the
database or the API — it defaults to local Postgres and
`TORTOISEANDHIRE_DEPLOYMENT=personal`. Keep the clone out of OneDrive / iCloud
Drive (`~/Projects/TortoiseAndHire`): macOS won't let the scheduled job read them.
Discovery (and then the apply run) runs every 4 hours by the clock on the laptop once `make cycle-install` is done;
see [`docs/runbook.md`](docs/runbook.md).

## Deploy (the public demo)

Neon (Postgres) + a Render Docker service + a GitHub Actions cron, once daily,
for scheduled ingestion — this instance only; the personal instance above never
touches any of it. `render.yaml` is a Render Blueprint. Full setup and the
incident playbook are in [`docs/runbook.md`](docs/runbook.md); the rationale is
[ADR-0006](docs/adr/0006-deployment.md).

## Repository layout

```
app/
├── api/           HTTP layer — routing, request/response schemas, auth, error mapping
├── core/          Config, logging, retry, rate-limit, observability — cross-cutting, imports nothing from app/
├── db/            Session + repositories — persistence operations only, no business rules
├── models/        SQLAlchemy ORM — persistence shape only
├── schemas/       Pydantic contracts — the canonical posting model + API DTOs
├── services/      Business logic; wires adapters + repositories + the ingestion runner
├── sources/       Fetch/parse/normalize per ATS — no DB access, no business logic
├── ingestion/     Run orchestration: retries, rate-limiting, the relevance gate, partial failure
├── deduplication/ Deterministic source-identity key + URL canonicalization — pure
├── discovery/     Deterministic relevance filter — pure, config-driven
└── exports/       Excel write + read (round-trip) — no DB
```

Module responsibilities and the enforced dependency rules are in
`docs/architecture.md` §3 and codified as `import-linter` contracts in
`pyproject.toml`.
