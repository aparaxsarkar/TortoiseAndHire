# TortoiseAndHire Architecture

This is the repo-resident reference for TortoiseAndHire's design. It records *what the
system looks like*; the *why* behind each locked decision lives in
[`docs/adr/`](adr/). This document grows alongside the code — each section is
filled in or corrected on the day the code it describes is written, per the
build plan in [ADR-0001](adr/0001-record-architecture-decisions.md).

## 1. Architecture overview

TortoiseAndHire is a single deployable Python service. Control flows top-down through
five layers; imports are only ever allowed to point downward. The one
deliberate inversion is at the ingestion → persistence seam: the
`IngestionRunner` writes through a narrow `SourcePostingSink` port (a
`Protocol`), so orchestration logic can be unit-tested with an in-memory fake
and never imports the ORM.

```
app/api            HTTP: routing, request/response schemas, auth, error mapping
app/services        business logic; wires adapters + repositories + the runner; owns transactions
app/ingestion       run orchestration: retries, rate-limit, relevance gate, partial failure
app/deduplication   deterministic source-identity key + URL canonicalization — pure
app/discovery       deterministic relevance filter — pure, config-driven
app/exports         Excel write + read (round-trip) — no DB
app/db/repositories persistence operations only — no business rules
app/models          SQLAlchemy ORM — persistence shape only
app/core            config, logging, retry, rate-limit, observability — cross-cutting, imported by
                    every layer, imports nothing from app/
app/sources         fetch/parse/normalize per ATS — no DB access, no business logic
```

Two runtime entry points exist, both landing in `services/`: the HTTP API
(FastAPI) and a thin CLI / scheduled trigger. Nothing reaches the database
except the repository sublayer. A deterministic **relevance filter**
(`app/discovery`) is a first-class pipeline stage between normalization and
persistence, not an AI-layer add-on — see §6.

## 2. Repository tree

See the top-level [README](../README.md#repository-layout) for the annotated
tree. Full file-by-file layout (as each file is added):

```
TortoiseAndHire/
├── app/
│   ├── main.py                  FastAPI app factory, middleware, router registration
│   ├── api/
│   │   ├── deps.py              require_token (bearer), service providers, job_filters query parsing
│   │   ├── errors.py            ProblemException + handlers → RFC 7807 application/problem+json
│   │   └── routes/              health · jobs (public) · applications · ingestion · exports · metrics (token)
│   ├── core/
│   │   ├── config.py            Settings (pydantic-settings), env-only
│   │   ├── logging.py           structlog: JSON in prod, key=value in dev
│   │   ├── observability.py     counters/histograms + request-timing middleware + /metrics
│   │   ├── errors.py            domain exception hierarchy
│   │   ├── retry.py             tenacity wrapper: exp backoff + jitter, honors Retry-After
│   │   └── rate_limit.py        token-bucket limiter, per source
│   ├── db/
│   │   ├── base.py              DeclarativeBase + constraint naming convention
│   │   ├── session.py           engine, sessionmaker, get_session
│   │   └── repositories/        companies · jobs · source_postings · filtered_postings · applications · ingestion · import_runs · target_scans · application_packets · llm_calls · drafts (application_forms + answer_drafts)
│   ├── models/                  SQLAlchemy ORM — persistence shape only
│   ├── schemas/
│   │   ├── canonical.py         RawPosting, CanonicalPosting — the adapter contract
│   │   ├── forms.py             FormQuestion — an application form's question, as an adapter reads it (2.6)
│   │   ├── jobs.py              JobFilters (search input) · JobSummary · JobSearchResult
│   │   ├── ingestion.py         RunRequest · SourceRunResult · IngestionReport · IngestionRunSummary
│   │   ├── applications.py      ApplicationPatch (user-owned fields only) · ApplicationView
│   │   └── exports.py           ExportRow · ImportReport (+ per-row result / change)
│   ├── services/                business logic; owns transactions; returns DTOs, never ORM rows
│   │   ├── ingestion.py         Repository{SourcePostingSink,FilteredPostingSink,RunStore} (ORM half of the seam) + IngestionService
│   │   ├── jobs.py              JobService.search / .get — read-side
│   │   ├── applications.py      ApplicationService (get / patch) + write_application (the one mutation path)
│   │   ├── exports.py           ExportService — snapshot + reconcile the Excel round-trip
│   │   ├── prepare.py           PrepareService — builds + stores a packet per job without one; --refresh rebuilds stale ones
│   │   ├── llm.py               RepositoryLedger (app/llm's CallLedger over llm_calls) + build_llm_client()
│   │   ├── judge.py             JudgeService — the resume judge over ready / review packets, in the queue's order (2.5b)
│   │   ├── drafting.py          DraftService — read Greenhouse forms ahead; draft, fact-check, revise once (2.6)
│   │   ├── apply.py             ApplyService — run and log one application attempt in the browser (3.1)
│   │   ├── review.py            ReviewService — the ranked queue + digest; my answer edits / approvals, applied, skip (2.7)
│   │   └── health.py            readiness probe
│   ├── sources/
│   │   ├── base.py              JobSource Protocol, SourceQuery, BaseSource lifecycle
│   │   ├── errors.py            SourceError taxonomy (Unavailable · RateLimited · Auth · Payload)
│   │   ├── http.py              shared async httpx wrapper: UA, token bucket, retry, status→error
│   │   ├── _html.py             minimal HTML → plain text (stdlib only)
│   │   ├── registry.py          slug → adapter factory (available() · get_source())
│   │   ├── boards.py            board_from_url() · is_ats_hosted() — recognise the four ATSs from a link
│   │   └── greenhouse.py · lever.py · ashby.py · workday.py · simplify.py   (greenhouse, lever and ashby also: fetch_form)
│   ├── ingestion/               ORM-free: persists only through the ports in ports.py
│   │   ├── runner.py            IngestionRunner — advisory lock, per-target fetch + retry, relevance gate, partial failure, run tally
│   │   ├── pipeline.py          prepare(raw): parse → identity → relevance → content_hash; PipelineError tags the failing stage
│   │   ├── ports.py             SourcePostingSink · FilteredPostingSink · RunStore Protocols; PersistOutcome
│   │   └── results.py           IngestionRunResult (also the ingestion_runs.stats shape) · PostingError
│   ├── deduplication/
│   │   ├── identity.py          deterministic (source, source_job_id | url) key
│   │   ├── url_canonical.py     URL canonicalization rules
│   │   └── suggestions.py       optional probabilistic cross-source matcher (stretch)
│   ├── discovery/
│   │   ├── ruleset.py           Ruleset model + loader for config/discovery.yml (version-stamped)
│   │   ├── rules.py             evaluate(posting, ruleset) → RelevanceVerdict — deterministic, pure
│   │   └── experience.py        parse "5+ years" / "3-5 years" / "min 2 years" → min_years
│   ├── profile/                 pure (ADR-0014): the private applicant profile
│   │   ├── model.py             Profile + sections; None = unknown; `_optional()` fields not reported
│   │   ├── loader.py            load_profile(private_dir) → LoadedProfile; errors name fields, never values
│   │   └── resume_text.py       a resume PDF's text, contact header removed + checked → RedactedResume (2.5b)
│   ├── eligibility/             pure (roadmap 2.1): posting requirements vs. the profile's answers
│   │   ├── phrases.py           find_mentions(text) → requirement sentences, quoted verbatim, by family
│   │   └── gate.py              check(description, work_authorization) → ok / unverified / blocked / unchecked
│   ├── resume_choice/           pure (roadmap 2.2): which resume fits a posting, and why
│   │   ├── signals.py           title words (tiered) + description keyword groups (strong / weak), quoted verbatim
│   │   ├── chooser.py           choose(title, description) → Choice(resume, basis, signals, shortlist, rules_version)
│   │   └── judge.py             the AI resume judge's request + the checks on its answer (2.5b)
│   ├── fit/                     pure (roadmap 2.3): how good a bet a posting is, and why
│   │   ├── skills.py            tech vocabulary; profile skills → terms; posting mentions (any-of groups, nice-to-haves)
│   │   ├── level.py             title level (entry / unstated / mid / above), required degree, profile's highest degree
│   │   └── score.py             score(title, description, FitProfile, choice) → Fit(total, band, dimensions) · rank()
│   │   └── excerpt.py           relevant_excerpt(description) → the role, responsibilities, qualifications; no benefits / pay / EEO
│   ├── packets/                 pure (roadmap 2.4): one packet's contents and its status
│   │   └── build.py             build_packet(title, description, PacketProfile) → PacketDraft · skip_reasons()
│   ├── applying/                pure (roadmap 3.1, 3.2): attempt statuses, fill plan, value-free audit, fill_form, human-check detector + Driver, browser ports
│   ├── fillers/                 pure (roadmap 3.3b): what goes into each form question - profile fact, standing answer, drafted answer, blank or review
│   ├── browser/                 the dedicated Chrome over CDP: ChromeLauncher + PlaywrightBrowser (3.1), MacNotifier + FixtureServer + window.py, which lifts the dedicated Chrome above other apps when a check pauses (3.2)
│   ├── drafting/                pure (roadmap 2.6): application questions and their drafted answers
│   │   ├── questions.py         classify(FormQuestion) → Kind (essay / cover letter / profile / eligibility / human check …); to_draft()
│   │   └── answers.py           draft / fact-check / revise requests; ground() — the grounding test in code
│   ├── llm/                     the AI port (roadmap 2.5) — no DB, no profile, no domain modules
│   │   ├── types.py             LLMRequest (cached `system` + per-call `prompt`) · LLMResponse · Usage · Purpose · Outcome
│   │   ├── routes.py            purpose → model + effort: judge → Claude Haiku 5.5, draft / factcheck → Claude Sonnet 5.5
│   │   ├── pricing.py           list prices per model (dated), cost(usage, batch) · estimate(request) upper bound
│   │   ├── ports.py             LLMProvider · CallLedger Protocols; CallRecord · PendingCall
│   │   ├── client.py            LLMClient — cache → spend caps → call (live or batch) → ledger
│   │   ├── anthropic_provider.py  the Anthropic SDK adapter (prompt caching, effort, JSON schema, fallbacks, Batches)
│   │   └── fake.py              FakeProvider + InMemoryLedger for tests and dry runs
│   └── exports/                 pure: no db/ models/ services/ (import-linter)
│       ├── layout.py            the 9 visible columns + hidden job_id / revision; which are editable
│       └── excel.py             write_workbook / read_workbook — openpyxl only, cell coercion, no DB
├── tests/                       unit · integration (needs Postgres) · api · fixtures
├── migrations/                  Alembic (env.py + versions/) — run out of band, never on container start
├── scripts/                     seed_sources · run_ingestion · discover_boards · check_profile · resume_choice_report · fit_report · prepare · judge · draft · llm_smoke (mypy-strict + ruff, like app/)
├── config/                      discovery.yml (relevance ruleset) · sources.yml (personal boards) ·
│                                 sources.demo.yml (demo's fixed board list, ADR-0006 addendum)
├── docs/
│   ├── architecture.md          this file
│   ├── data-model.md            ERD + constraints (day 3)
│   ├── runbook.md               deploy setup, routine ops, incident playbook (day 10)
│   ├── adr/                     0001..0006, 0008..0012 decision records
│   └── reference/               dated third-party reference notes (ADR-0012)
├── .github/workflows/           ci.yml (lint + test) · ingest.yml (daily discovery, demo only) · nightly-live.yml
├── docker/Dockerfile            non-root, carries app/ migrations/ config/ scripts/; CMD = uvicorn only
├── docker-compose.yml           local Postgres + API
├── render.yaml                  Render Blueprint (ADR-0006)
├── pyproject.toml · alembic.ini · Makefile · .dockerignore
├── .env.example · .pre-commit-config.yaml
└── README.md
```

## 3. Module rules & boundaries

| Module | Owns | May import | Must NOT import |
|---|---|---|---|
| `core/` | Config, logging, retry, rate-limit, metrics, base errors | stdlib, third-party infra libs | any other `app/` package |
| `schemas/` | Pydantic models: canonical posting, a form's questions (`forms.FormQuestion`) + API DTOs | `core/`, pydantic | `models/`, `db/`, `sources/`, SQLAlchemy |
| `sources/` | Fetch, parse, normalize → `CanonicalPosting` | `schemas/canonical`, `core/` (http, retry, rate_limit, errors) | `db/`, `models/`, `services/`, `ingestion/`, `api/`, SQLAlchemy |
| `deduplication/` | Deterministic identity key; URL canonicalization; (stretch) match scoring | `schemas/canonical`, stdlib | `db/`, `models/`, `services/`, `api/` |
| `discovery/` | Deterministic relevance filter: target-function / seniority / experience match → keep or reject + reason | `schemas/canonical`, `core/config`, stdlib | `db/`, `models/`, `services/`, `ingestion/`, `api/`, SQLAlchemy |
| `models/` | ORM table definitions, constraints, indexes | `db/base`, SQLAlchemy | `services/`, `api/`, `sources/`, `ingestion/` |
| `db/repositories/` | CRUD, queries, upsert — *no business rules* | `models/`, `db/session`, `schemas/`, SQLAlchemy | `services/`, `api/`, `sources/`, `ingestion/` |
| `ingestion/` | Run orchestration: advisory lock, retry-around-fetch, relevance gate, partial failure, run tally; defines its own `SourcePostingSink` / `FilteredPostingSink` / `RunStore` ports | `sources/`, `deduplication/`, `discovery/`, `schemas/`, `core/` | `db/`, `models/`, `services/`, `api/` (it never sees a session) |
| `services/` | Business logic; wires adapters + repos + runner; owns transactions | `db/repositories/`, `ingestion/`, `deduplication/`, `discovery/`, `exports/`, `sources/registry`, `schemas/`, `core/` | `api/` |
| `exports/` | Row data ↔ `.xlsx` bytes: write the export, parse an upload | `schemas/exports`, openpyxl | `db/`, `models/`, `services/` |
| `profile/` | The private applicant profile (`profile.yml` + resumes in `TORTOISEANDHIRE_PRIVATE_DIR`, outside the repo — ADR-0014): typed model, loader, unknown-field report, a resume's text with its contact header removed | `core/`, pydantic, PyYAML, pypdf | `db/`, `models/`, `services/`, `api/`, `sources/`, `ingestion/`, `exports/`, `deduplication/`, `discovery/` |
| `eligibility/` | The eligibility gate: finds citizenship / US-person / clearance / sponsorship requirements in a description and compares them with the profile's answers | `profile/` (types only), stdlib | `core/`, `db/`, `models/`, `services/`, `api/`, `sources/`, `ingestion/`, `exports/`, `deduplication/`, `discovery/` |
| `resume_choice/` | Resume selection: title words and description keywords → one of the profile's resume keys, with the signals that decided it and a shortlist; the AI judge's request and answer checks (no I/O) | `profile/` (types only), `llm/` (request types, routes), stdlib | `core/`, `db/`, `models/`, `services/`, `api/`, `sources/`, `ingestion/`, `exports/`, `deduplication/`, `discovery/`, `eligibility/` |
| `drafting/` | Application questions: what each one is, which a model drafts; the drafting, fact-check and revision requests; the grounding test | `llm/` (request types, routes), `schemas/forms`, stdlib | `core/`, `db/`, `models/`, `services/`, `api/`, `sources/`, `ingestion/`, `exports/`, `deduplication/`, `discovery/`, `profile/`, `eligibility/`, `resume_choice/`, `fit/`, `packets/` |
| `applying/` | The apply worker's pure parts (3.1, 3.2): attempt statuses and their moves, the fill plan, the value-free audit, `fill_form`, the human-check detector and the `Driver` that pauses a job at one, the `Browser` / `FormPage` / `Notifier` ports | stdlib | everything else in `app/` and the browser library (`playwright`) |
| `browser/` | The dedicated Chrome over CDP: the launcher and the Playwright implementation of the ports (3.1), the macOS notifier, raising the dedicated Chrome's window, and the loopback fixture server (3.2) | `applying/`, `httpx`, `playwright` | `db/`, `models/`, `services/`, `api/`, `sources/`, `ingestion/`, `review/`, `drafting/`, `packets/`, `llm/` |
| `fillers/` | What goes into each question of a stored form (3.3b): `decide` → fill / blank / review, from standing answers, the profile and drafted answers; option matching (`options.py`); the extra fields a Greenhouse page has beyond its API questions - city, self-identification (`greenhouse.py`, 3.4). Pure | stdlib, `drafting.questions`, `profile.model`, `schemas.forms` | the DB, `services/`, `api/`, `sources/`, `browser/`, `applying/`, `llm/`, `httpx`, `sqlalchemy`, `playwright` |
| `llm/` | The AI port: request / response types, prices, the guarded `LLMClient` (response cache, spend caps, cost ledger), the Anthropic adapter | stdlib, the `anthropic` SDK | `core/`, `db/`, `models/`, `services/`, `api/`, `sources/`, `ingestion/`, `exports/`, `deduplication/`, `discovery/`, `profile/`, `eligibility/`, `resume_choice/`, `fit/`, `packets/` |
| `packets/` | One application packet: runs eligibility, resume choice and fit, and decides the status (ready / review / blocked / skipped) with reasons | `profile/` (types only), `eligibility/`, `resume_choice/`, `fit/`, stdlib | `core/`, `db/`, `models/`, `services/`, `api/`, `sources/`, `ingestion/`, `exports/`, `deduplication/`, `discovery/rules` · `ruleset` |
| `fit/` | The fit score: skills overlap, level and function → 0–100 with a reason per dimension; a stable ranking | `profile/` (types only), `resume_choice/`, `discovery/experience` (years parser), stdlib | `core/`, `db/`, `models/`, `services/`, `api/`, `sources/`, `ingestion/`, `exports/`, `deduplication/`, `eligibility/`, `discovery/rules` · `ruleset` |
| `api/` | HTTP: routing, request/response schemas, auth, error mapping | `services/`, `schemas/`, `core/` | `db/repositories/`, `sources/`, `ingestion/` internals, raw SQL, `review/` |
| `review/` | The laptop-only review page (2.7): HTML from the review service's cards, the localhost app (Host check, per-run token, CSP) | `services/`, `schemas/`, `core/`, FastAPI | `db/`, `models/`, `sources/`, `ingestion/`, `deduplication/`, `discovery/`; and `app/main.py` / `api/` must never import it (it is not part of the deployed app) |

**Enforcement** — not aspirational, checked in CI (`make imports`, wired into `.github/workflows/ci.yml`'s `lint` job):

- `import-linter` — 19 contracts declared in `pyproject.toml` under `[tool.importlinter]`, mirroring the table above. `lint-imports` fails the build on a violation. Two are Day-5/6 boundary walls: *"sources/ have no DB access and no business logic"* and *"ingestion/ is ORM-free: it persists only through its ports"* (`app.ingestion` may not import `app.db` / `app.models` / `app.services` / `app.api`).
- `mypy --strict` on `app/` — the `Protocol` seams (`JobSource`, `SourcePostingSink`, `FilteredPostingSink`, `RunStore`) are only meaningful if types are checked.
- **Write-ownership** (ADR-0011) — the ORM-free-`ingestion/` contract above is what makes the seam physical: the runner literally cannot reach `applications`. A schema test (DB layer) also asserts `pg_trigger` is empty and `applications → jobs` is `ON DELETE RESTRICT`, and an integration test double-runs ingestion over a job that has an `applications` row and asserts that row is byte-identical afterwards.

## 4. Interfaces

Defined in full once `schemas/canonical.py`, `sources/base.py`, `deduplication/identity.py`,
`discovery/rules.py`, and the repository/service signatures land (days 4–9). The contracts
are fixed by the design and summarized here as they're implemented; see the ADRs for the
reasoning behind each one (ADR-0002 idempotency, ADR-0009 relevance, ADR-0011 write-ownership).

### `core/` (day 2)

| Symbol | Signature | Notes |
|---|---|---|
| `config.Settings` | `BaseSettings` | Env-var-backed, prefix `TORTOISEANDHIRE_` (except `DATABASE_URL`, unprefixed for PaaS compatibility). |
| `config.get_settings()` | `() -> Settings` | `lru_cache`d; the one place config enters the app. App code never reads `os.environ`. |
| `logging.configure_logging(settings)` | `(Settings) -> None` | Called once in `create_app()`. structlog: console renderer in dev, one JSON object per line in prod. |
| `logging.get_logger(*names)` | `(*str) -> BoundLogger` | Emit key/value events: `log.info("ingestion.run.finished", inserted=17)`. |
| `retry.retry_policy(...)` / `async_retry_policy(...)` | `(...) -> tenacity.Retrying` / `AsyncRetrying` | Callable: `retry_policy(retry_on=X)(fn, *args)`. Exponential backoff + jitter, capped, `reraise=True`. `Retry-After` handling is layered on in `sources/http.py`. |
| `rate_limit.TokenBucket` | `dataclass(rate, capacity, clock=time.monotonic)` | `consume(n) -> bool`, `time_until(n) -> float`, `async acquire(n)`. One bucket per source. `clock` injectable for tests. |
| `observability.metrics` | `Metrics` singleton | `inc(name, **labels)`, `observe(name, value)`, `render_prometheus() -> str`. In-memory; not a metrics backend. |
| `observability.TimingMiddleware` | raw ASGI middleware | One request counter + one duration observation + a structured log line per request. Wired in `create_app()`. |
| `errors.TortoiseError` | `Exception` | Root of the first-party exception hierarchy. |

Entrypoint: `app.main.create_app(settings=None) -> FastAPI`; `app.main:app` is the uvicorn target.
Routes so far: `GET /api/v1/health` (liveness), `GET /api/v1/health/ready` (503 if the DB is
unreachable).

### `schemas/`, `deduplication/`, `discovery/`, `db/repositories/` (day 4)

| Symbol | Signature | Notes |
|---|---|---|
| `schemas.canonical.CanonicalPosting` | pydantic model | The normalised posting; the only thing that leaves `sources/`. `RawPosting` is the pre-parse form. |
| `deduplication.url_canonical.canonicalize_url` | `(str) -> str` | Lowercase scheme/host, drop default port + fragment + tracking params, sort params, trim trailing slash. Deterministic, idempotent. |
| `deduplication.identity.derive` | `(CanonicalPosting) -> PostingIdentity` | `dedup_key = source_job_id or canonicalized_url`; raises `IdentityError` if neither is usable. |
| `deduplication.identity.content_hash` | `(CanonicalPosting) -> str` | SHA-256 over the human-meaningful fields; the change signal for the upsert. Ignores `url` and `source_metadata`. |
| `discovery.ruleset.load_ruleset` | `(path) -> Ruleset` | Parses/validates `config/discovery.yml` (frozen, `extra="forbid"`). No settings dependency. |
| `discovery.experience.parse_min_years` | `(str \| None) -> int \| None` | Lowest required years, or `None` (biased toward `None` = keep). |
| `discovery.rules.evaluate` | `(CanonicalPosting, Ruleset) -> RelevanceVerdict` | `matched`, `strength` (`strong`/`weak`), `reasons[]`, `signals{}`, `ruleset_version`. Function match required; seniority checked in the title only; keep-on-ambiguity. |
| `db.repositories.CompanyRepository.get_or_create` | `(*, normalized_name, name, domain=None) -> Company` | SELECT, else INSERT inside a SAVEPOINT so a lost race falls back to a re-SELECT. |
| `db.repositories.SourcePostingRepository.upsert` | `(...) -> UpsertOutcome` | `INSERT ... ON CONFLICT (source_id, dedup_key) DO UPDATE`; `INSERTED`/`UPDATED`/`UNCHANGED` from `xmax = 0` + prior-`content_hash` compare. |
| `db.repositories.FilteredPostingRepository.upsert` | `(...) -> None` | Same idempotency for the reject ledger. |
| `db.repositories.{SourceRepository, JobRepository}` | small | `get_by_slug`/`list_all`; `add`/`get`. Search lands day 8. |

Repositories take a `Session` in their constructor and hold no other state. They are the
only code that runs queries (import-linter enforces this).

### `sources/` (day 5)

Adapters do exactly two things — fetch a board's feed, parse it into `CanonicalPosting` —
and import only `schemas/canonical` + `core/`. No DB, no relevance, no dedup, no run logic
(ADR-0004; `import-linter` enforces it).

| Symbol | Signature | Notes |
|---|---|---|
| `sources.base.JobSource` | `Protocol` | `slug: ClassVar[str]`; `fetch(SourceQuery) -> AsyncIterator[RawPosting]`; `parse(RawPosting) -> CanonicalPosting`; `async aclose()` (the caller that built the adapter owns its lifecycle — day 7). `runtime_checkable`. |
| `sources.base.SourceQuery` | pydantic model | `targets: list[str]` — per-adapter identifiers: Greenhouse board tokens, Lever account slugs, Ashby board names, Workday `tenant:shard:site`. `wanted_title: Callable[[str], bool] \| None` — a hint from the runner (`discovery.rules.title_could_match`): an adapter may skip an extra per-posting call for a title that is already a reject, but must still yield the posting. `since: datetime \| None` — only newer postings are needed; a newest-first pager (Workday) may stop early, whole-board adapters ignore it. `is_known: Callable[[str], bool] \| None` — whether a posting (keyed by the adapter's `seen_key_fields`, joined with `|`) is already stored; a pager may stop at the first page with nothing new. |
| `sources.base.BaseSource` | class | Shared HTTP lifecycle: `__init__(http=None)`, `_make_http()` (override for per-source rate limit / base URL), `aclose()`, async context manager. |
| `sources.http.HttpClient` | `(*, base_url, rate_limit=None, timeout=20, user_agent=UA, retry_attempts=4, retry_backoff=0.5)` | One `httpx.AsyncClient`; honest UA + `Accept-Language: en-US`; per-source `TokenBucket`; `tenacity` retry on `SourceUnavailable`; `Retry-After` ≤ 30 s honoured once. `get_json(url, *, params=None)` and `post_json(url, *, json_body, params=None)` — both through the same retry / status-mapping path. |
| `sources.errors.SourceError` | `TortoiseError` | Base. `SourceUnavailable` (5xx/timeout — retry), `SourceRateLimited(*, retry_after)` (429), `SourceAuthError` (401/403 — abort run), `SourcePayloadError` (unparseable — skip one). The runner maps each to a pipeline stage (day 6). |
| `sources.registry.available` | `() -> list[str]` | Sorted registered slugs (`["ashby", "greenhouse", "lever", "workday"]`). |
| `sources.registry.get_source` | `(slug: str) -> JobSource` | Factory lookup; unknown slug → `SourceError`. The only path from slug to adapter. |
| `sources.greenhouse.GreenhouseSource` | `slug="greenhouse"` | `boards-api.greenhouse.io/v1/boards/{token}` (+ `/jobs?content=true`). Entity-decodes `content`, derives `remote`/`department` best-effort. |
| `sources.lever.LeverSource` | `slug="lever"` | `api.lever.co/v0/postings/{account}?mode=json`. Uses `descriptionPlain`/`additionalPlain` directly; `workplaceType` → `remote`. |
| `sources.ashby.AshbySource` | `slug="ashby"` | `api.ashbyhq.com/posting-api/job-board/{board}` — one GET, `{apiVersion, jobs:[…]}`. UUID `id`, both description formats, structured `address` → city/region/country. No company name in the feed → derived from the board token. |
| `sources.workday.WorkdaySource` | `slug="workday"` | Target `tenant:shard:site` (or a `wday/cxs` URL). `POST {base}/jobs` (paged, `limit ≤ 20`) for the list, then one `GET {base}{externalPath}` per posting for the description + real `startDate`. A failed detail GET is isolated (posting kept, list-only); the detail GET is skipped when `wanted_title` says no. With `since` / `is_known`, paging stops after the first page on which every posting is already stored (key `tenant|site|externalPath`) or older by `postedOn`. `postedOn` is whole days and some tenants leave it blank, so the stored-posting test is what keeps a high-volume tenant to its genuinely new postings. Only the first page's `total` is real. Capped at 2,000 postings/target. |
| `sources.simplify.SimplifySource` | `slug="simplify"` | Target = a SimplifyJobs repo name (or a full `listings.json` URL). One GET per list; yields only active, visible postings whose link is **not** ATS-hosted (`boards.is_ats_hosted`) — the board adapters fetch those. No description; the list's `sponsorship` label goes to `source_metadata` (ADR-0015). |

### `ingestion/` (day 6)

`app/ingestion/` is the orchestration core and never imports a session (ADR-0011); the
repository-backed port implementations are in `app/services/ingestion.py`.

| Symbol | Signature | Notes |
|---|---|---|
| `ingestion.pipeline.prepare` | `(RawPosting, JobSource, Ruleset) -> PreparedPosting` | `parse → derive identity → evaluate relevance → content_hash`. Raises `PipelineError(stage, ...)` on any stage that can't complete. Pure. |
| `ingestion.pipeline.PreparedPosting` | frozen dataclass | `posting`, `identity`, `verdict`, `content_hash`. |
| `ingestion.runner.IngestionRunner` | `dataclass(source, ruleset, posting_sink, filtered_sink, run_store, trigger="scheduled", fetch_retry_attempts=3, fetch_retry_backoff=1.0, target_concurrency=8, incremental=True, since_margin=1h, clock)` | `await run(SourceQuery) -> IngestionRunResult`. Skips (no run row) if the advisory lock is held. Fetches **each target on its own** (`target_concurrency` at a time, each with its own retry on `SourceUnavailable`) and handles its postings as it finishes; a target that fails is one `fetch` row in `ingestion_errors` (`source_ref` = the target). Routes each posting to a sink; isolates a per-posting failure the same way. Finishes `partial` on any target or posting failure, `failed` only when every target failed. **Incremental:** each target's last successful fetch (`target_scans`) is its own watermark; it is fetched with `SourceQuery.since = watermark − since_margin` and, when the adapter declares `seen_key_fields`, `SourceQuery.is_known` (one `known_keys` read per run). Only a target never fetched successfully gets a full scan — no periodic re-scan, and a new ruleset judges new postings only (`incremental=False` / `--full` re-reads everything). A target that fails, or whose postings didn't all process, keeps its old watermark. |
| `ingestion.results.IngestionRunResult` | dataclass | Per-run tally (`fetched/matched/filtered_out/inserted/updated/unchanged/failed`) + `status` + `errors[]`. `as_stats()` is the `ingestion_runs.stats` JSONB blob. |
| `ingestion.ports.SourcePostingSink` | `Protocol.persist(*, identity, posting, raw_payload, content_hash, run_id) -> PersistOutcome` | May write `companies`/`jobs`/`source_postings`. |
| `ingestion.ports.FilteredPostingSink` | `Protocol.record(*, identity, posting, verdict, raw_payload) -> None` | Writes `filtered_postings` only. |
| `ingestion.ports.RunStore` | `Protocol`: `source_lock(slug) -> ContextManager[bool]`, `start(...)`, `record_error(...)`, `finish(...)`, `target_watermarks(slug) -> dict[str, TargetWatermark]`, `known_keys(slug, fields) -> set[str]` (raw-payload fields of every kept + rejected posting), `record_target(slug, target, *, started_at, ok, full, ruleset_version, error)` | Owns `ingestion_runs` / `ingestion_errors` / `target_scans` + the `pg_try_advisory_xact_lock` per source. |
| `services.ingestion.Repository{SourcePostingSink,FilteredPostingSink,RunStore}` | `(Session, *, source_id)` / `(Session)` | The ORM implementations. Per-posting `SAVEPOINT` for isolation; `content_hash` gate decides whether the `jobs` row is rewritten; the filtered sink skips a reject whose ledger row already has the same ruleset version + reasons. |

### `services/` (day 7)

The entry points the API, CLI, and scheduled job all call. They own the transaction and
return schema DTOs — an ORM object never leaves this layer.

| Symbol | Signature | Notes |
|---|---|---|
| `services.ingestion.IngestionService` | `(*, settings=None, session_factory=session_scope, source_factory=get_source, ruleset=None)` | Composes one run. `session_factory` / `source_factory` are injectable seams for tests. |
| `IngestionService.run_source` | `async (slug, *, targets, trigger="scheduled") -> SourceRunResult` | Resolves the adapter, opens one transaction, wires the repository sinks, runs, maps to a DTO. `session_scope` commits a finished run (incl. `partial`); a runner crash rolls back. `aclose()`s the adapter in a `finally`. Raises `SourceError` (unknown slug) / `IngestionSetupError` (slug not in `sources`). |
| `IngestionService.run_all` | `async (*, plan: Mapping[str, Sequence[str]], trigger=...) -> IngestionReport` | One `run_source` per entry, **all side by side** (each its own transaction and rate limit); a source that fails outright becomes a `failed` result rather than aborting the batch. Results keep the plan's order. |
| `services.jobs.JobService` | `(session)` | Read-side. |
| `JobService.search` | `(JobFilters) -> JobSearchResult` | Filters: `q` (title), `company`, `source` slug, `remote`, `status`; `limit` (1–200) / `offset`. Order: `posted_at desc nulls last`, then `first_seen_at desc`. One count query + one page query + one batch query for source links (no N+1). |
| `JobService.get` | `(uuid) -> JobSummary \| None` | Single job + its company name + source links. |

### `api/` (day 8)

Routes parse a request, call a service, return a DTO. No DB / sources / ingestion imports
(import-linter). See §7 for the endpoint table.

| Symbol | Notes |
|---|---|
| `api.deps.require_token` | `HTTPBearer(auto_error=False)` + `secrets.compare_digest` vs `settings.api_token` → `ProblemException(401)`. Attached router-level on protected groups. |
| `api.deps.get_job_service` / `get_ingestion_service` | Providers; overridden in tests to inject a rolled-back session / fake adapter. |
| `api.deps.job_filters` | Query params → `JobFilters` (bounds enforced by `Query(ge=…, le=…)`). |
| `api.errors.ProblemException` | `(status, title, detail?, type?)` — what a route raises for a deliberate 4xx. |
| `api.errors.install_error_handlers(app)` | Handlers for `ProblemException`, `RequestValidationError` (422), `HTTPException`, `TortoiseError` (uses `exc.http_status`/`http_title`), and `Exception` (500, logged, no leak). |
| `app.main.create_app` | Mounts `health` + `jobs` + `applications` + `ingestion` + `exports` and installs the handlers. |

### `eligibility/` (roadmap 2.1)

| Symbol | Notes |
|---|---|
| `eligibility.find_mentions` | `(text) -> list[Mention]` — the first sentence of each `Family` found, quoted verbatim (whitespace collapsed). Families: `citizenship`, `us_person`, `export_license`, `clearance_active`, `clearance_obtainable`, `no_sponsorship`, `sponsorship_offered`. Regexes over sentences; "U.S." doesn't end a sentence, a short `Label:` line is joined with its value, a "Nice if you have:" list doesn't count for the blocking families. EEO boilerplate, conditional wording ("certain positions", "may require"), other countries' rules and clearance explanations are not requirements. |
| `eligibility.check` | `(description, WorkAuthorization) -> Eligibility(status, findings, rules_version)`. `blocked` when a **blocking** family (`citizenship`, `us_person`, `clearance_active`) is `not_met` by the profile; `unverified` when the profile doesn't answer it; `unchecked` with no description. `no_sponsorship` never blocks (decided 2026-11-26: apply anyway), nor does `clearance_obtainable` (decided 2026-11-27: only a clearance already held blocks); `export_license` and `sponsorship_offered` are notes. Each `Finding` names the profile field it was compared with, never the value. `RULES_VERSION` is bumped with any phrase change. |

### `resume_choice/` (roadmap 2.2)

| Symbol | Notes |
|---|---|
| `resume_choice.title_signals` / `description_signals` | `(text) -> list[Signal]` — each `Signal` has the resume it points at, the rule's name, where it was found, and the matched text verbatim. Title rules carry a `Tier`; description groups count once each and are *strong* (a tool or technique: PyTorch, model training, object detection, SLAM, sensor calibration, publications) or *weak* (only the topic: machine learning, computer vision, robotics — what a company blurb says too). |
| `resume_choice.choose` | `(title, description) -> Choice(resume, basis, signals, shortlist, rules_version, note)`. `basis = title` when the title names an area — the highest tier wins: data science / quant research (ml) > research role: scientist, researcher, research intern (research) > **research engineer (research — only if the description says "research" ≥ `RESEARCH_MIN` = 3 times and the job isn't shipping / production work (≥ `SHIPPING_MIN` = 4 mentions make it engineering); otherwise the title signal is dropped and the other title words and the description decide)** > applied-ML role: applied scientist, robot learning (ml) > vision / robotics / autonomy / graphics (cv) > ML / AI / LLM / inference (ml) > a specific software word (sde). The role beats the topic. **A vision-type word (vision, perception, imaging, 3D, sensors, video understanding) in a title that also says software / C++ / developer → `basis = software role`, sde, unless the description has ≥ `VISION_STRONG_MIN` = 2 strong vision groups.** **A research role (scientist, researcher, research engineer) whose title says vision / 3D goes to cv — the CV Research resume — when the description has ≥ `RESEARCH_VISION_STRONG_MIN` = 1 strong vision group.** `basis = description` for a generic title whose description has ≥ 3 groups of one area, at least one strong, and at least as many as sde. Otherwise `basis = default` → sde. `reason` is one checkable line (+ `note` when the description overrode or confirmed the title). `shortlist` is the pick, then the runners-up with evidence, sde always on it; a research-like description (≥ 3 mentions) puts research on it. `RULES_VERSION` (now `2026-12-02.c`) is bumped with any signal change, and `prepare --refresh` rebuilds packets built under older rules. Tuned 2026-12-02 against my 72 hand labels (`labelled.jsonl`, set `labels_2026_12`, with `also_ok` for the one-file `sde` / `ml`; `read_2026_12` are old rows Claude re-read from the descriptions, not my labels; `pending` has one row no resume fits). |

`scripts/resume_choice_report.py` (`make resume-report`, `a=--spread` / `a=--misses`) reports accuracy and a confusion table on the labelled fixtures (`tests/fixtures/resume_choice/labelled.jsonl` — real public postings: a `tuning` set picked per area incl. the borderline families, and a random `held_out` set never tuned on), and with `--spread` how the chooser divides the jobs table (read-only).

### `fit/` (roadmap 2.3)

| Symbol | Notes |
|---|---|
| `fit.FitProfile` | What the score reads from `profile.yml`: `skills` as terms (`profile_terms`: "C/C++" → c, c++; "PostgreSQL" → postgres via the vocabulary's own patterns; unknown entries matched literally) and the highest `education[].degree`. `from_profile(Profile)`; `of(skills, degrees)` for tests. |
| `fit.posting_mentions` | `(text, terms) -> list[Mention(term, quote, preferred, group)]` — each term once, quoted verbatim. Terms first named in one sentence that offers alternatives ("PyTorch, TensorFlow, or JAX", "such as", "e.g.") share a `group` (any one meets it). `preferred` when every mention is under a "Preferred / Nice to have / Bonus" header or in a sentence that says "a plus" / "familiarity with". Short names need context ("C" only beside C++, "R" / "Swift" / "Julia" only in a list, "Go" not in "go-to-market"). |
| `fit.title_level` / `required_degree` | `title_level(title) -> (Level, quote)`: entry (intern, co-op, new grad, junior, associate, "Engineer I") > unstated > mid ("II", "Mid-level") > above ("III", "4", "Experienced"); the most junior level offered wins. `required_degree(title, description) -> (Degree, quote)`: a PhD in the title, or a sentence with "required / must / currently pursuing" naming a degree — the lowest degree the sentence names; "preferred" / "or equivalent" sentences don't count. |
| `fit.score` | `(title, description, FitProfile, choice=None) -> Fit(total, band, dimensions, have, missing, rules_version, method="rules")`. **skills** 40 % = 100 × (met + ½) / (requirements + 1), nice-to-haves at half weight, 50 when there's nothing to compare; **level** 40 % = min(title level 100/85/60/35, required years (`required_years`; preferred ones don't count) 0→100 … 3→50, required degree above the profile's → 40 / 25); **function** 20 % = the title names the area 100, generic 90, read from the description 80, not a software / ML / research title 40. `reason` names every dimension's points and why. Bands: strong 75+, good 60–74, moderate 45–59, weak 30–44, poor < 30. Never a filter. |
| `fit.rank` | `(Iterable[(key, Fit)]) -> list` best first; ties → level, skills, function, then the key — independent of input order. |

`scripts/fit_report.py` (`make fit-report`) scores every stored job against the private profile and prints bands, per-dimension spread, the top and bottom titles, and whether ranking shuffled input gives the same order. It prints titles, points and counts only — never a skill name, since matched skills reveal what the profile lists; a job's full reasons belong in the local review queue (2.7).

### `packets/` + `services/prepare` (roadmap 2.4)

| Symbol | Notes |
|---|---|
| `packets.build_packet` | `(title, description, PacketProfile) -> PacketDraft(status, resume, shortlist, fit_score, fit_band, eligibility, skip_reasons, reasons, versions)`. Status, in order: **blocked** (the eligibility gate blocks) > **skipped** (`skip_reasons`) > **review** (eligibility unverified) > **ready**. `reasons` is JSON: the resume signals + reason, the fit dimensions + have / missing skills, the eligibility findings (quotes, the profile field compared — never its value), the skip reasons. |
| `packets.skip_reasons` | `(title, description) -> tuple[str, ...]` — decided 2026-11-27, "no point applying there": a title above entry level (`fit.title_level` mid / above: "II", "III", "4", "Mid-level"), or more than `MAX_REQUIRED_YEARS` (3) years **required** (`fit.required_years`: preferred sentences and sections don't count; company history, pay tables, other levels of the posting, alternative paths and "up to" are not the requirement; across sentences the highest bar wins). An entry-level title is never skipped on years. |
| `services.prepare.PrepareService` | `prepare(*, refresh=False, limit=None) -> PrepareReport`. Jobs with no packet, oldest first, in batches committed one by one; `INSERT … ON CONFLICT (job_id) DO NOTHING`, so it's idempotent and safe against a concurrent run. `refresh` rebuilds packets whose four rule versions differ from the current ones while their status is still one prepare sets. Logs counts only. |
| `db.repositories.application_packets` | `without_packet` · `stale` · `insert(rows) -> job ids added` · `rebuild(row)` · `counts()`. Takes plain `PacketRow`s — the repository layer never imports `packets/` (layers contract). |

`scripts/prepare.py` (`make prepare`, `a=--refresh` / `a=--limit N` / `a=--json`) loads the private profile and runs the service; it prints counts only. Not yet on the launchd schedule — see the roadmap follow-ups.

### `drafting/` + `services/drafting` + `sources/{greenhouse,lever}.fetch_form` (roadmap 2.6, 3.3a)

| Piece | Contract |
|---|---|
| `sources.greenhouse` | `GreenhouseSource.fetch_form(token, job_id)` → `list[FormQuestion]` from `…/jobs/{id}?questions=true` (public; Greenhouse is the one ATS that publishes its form ahead). `parse_form(payload)`: one question per entry, keyed by its first field's name, help text as plain text, select options. |
| `drafting.questions` | `classify(FormQuestion) -> Classified(kind, max_words, max_chars)`. Precedence: human check ("to prevent automated applications, solve for X", attestations — always the user's, ADR-0014) > cover letter > resume / file > eligibility, legal, demographic (verbatim from the profile or review — never a model) > follow-up ("If yes…") > select > note ("Additional information") > profile facts phrased as questions ("How did you hear…", address, salary) > essay phrasings ("Why…", "Describe…", "Tell us…") > other profile facts > a textarea is an essay, short text is other. `to_draft(questions, optional_cover_letters=False)`: essays, plus cover letters when required or switched on. Measured on 150 Greenhouse forms: 32 have something to draft by default (49 questions); 96 have a cover-letter field, 2 required. `CLASSIFIER_VERSION`. |
| `drafting.answers` | `draft_request(Posting, questions, resume, notes)` (Sonnet 5.5: instructions + the judge's resume — contact header removed — + the applicant's notes, `about-me.md` (2026-11-30), as the cached `system`; posting excerpt and questions in tags; one answer per `Q1…Qn` in a strict schema) · `check_request` (Sonnet, fresh context: every factual claim with source `resume` / `notes` / `posting` / `question` / `none` and an exact quote; a reason, motive, feeling, goal or lesson is a claim only the notes can support) · `revise_request` (same cached system; only the flagged answers with exactly what was flagged) · `ground(answer, question, claims, resume, posting, notes) -> Grounded(status, claims, unsupported, problems)`: a claim counts only if its quote is really in that source (squashed text), a number must appear in a source, plus empty / over-limit / contact-placeholder problems → `ok` or `review`. `with_name()` fills a cover letter's "[name]" at fill time. `DRAFT_VERSION`, `CHECK_VERSION`. |
| `services.drafting.DraftService` | `reclassify()` (stored forms made by an older classifier are re-classified from their stored text - no network, no model; `make draft` does it first) ·  `fetch_forms(limit)` (Greenhouse *and Lever* packets, per ATS, that may still be applied to, without a form, in the queue's order; 4 at a time; a failed read is retried next run) · `DraftService(resumes, client, notes=…)` (notes that fail the contact check raise) · `plan(limit)` · `run(limit, retry_failed=False, redraft=False) -> DraftReport` · `drafts(job_ids=None)` · `counts()`. Per posting: the judge's resume (else the rules' pick when the judge failed; waits when not judged; never a resume that failed its contact check) → draft → fact-check → ground → one revision + second fact-check for unsupported or over-long answers → store each answer `ok` / `review` / `failed` with claims, first-round findings and problems. A drafted question isn't redrafted (`retry_failed` redoes failed ones; `redraft` redoes answers whose `draft_version` — the prompt versions plus a digest of the notes, `version(notes)` — isn't current). A spend cap stops the run (an unchecked draft is stored as `review`); so do 3 failed drafts in a row. |
| `sources.ashby` | `AshbySource.fetch_form(board, posting_id)` (3.5) posts the hosted job page's own `ApiJobPosting` query to `jobs.ashbyhq.com/api/non-user-graphql` (nothing sent but the board and posting id) and `parse_form` turns the form into questions keyed by the field's `path` - the id of its input on the page (`_systemfield_name`, `_systemfield_resume`, `_systemfield_location`, `_systemfield_education_history`, or a uuid). A Boolean is a Yes / No question; a date and a place carry a `date` / `location` marker beside `input_text`; hidden and deactivated fields are left out. |
| `sources.lever` | `LeverSource.fetch_form(account, posting_id)` reads the plain-HTML apply page `jobs.lever.co/<account>/<id>/apply` (3.3a): custom questions from each card's hidden `baseTemplate` JSON (question, type, required, options; key `cards[<id>][field<n>]` = the input's `name`), the fixed fields (name, email, phone, location, org, `urls[...]`, resume, comments) and the `eeo[...]` self-identification selects as plain controls with plain labels; plumbing inputs (captcha response, storage ids) are skipped. `parse_form(html)` is pure. |
| `db.repositories.drafts` | `without_form(slug)` (`greenhouse_without_form` is its Greenhouse case; the board key is `_board_token` / `_account` / `_board`) · `forms_not_at(version)` · `store_form` (upsert) · `with_forms` · `save` (upsert per question) · `drafts` · `counts`. |

`scripts/draft.py` (`make draft`, `a="--fetch N"` (100) / `--limit N` (10 postings) / `--plan` / `--retry-failed` / `--redraft` / `--show` / `--read` / `--json`) prints counts, cost and posting titles; answers only with `--show` (this run's) or `--read` (all stored) — they come from the resume.


### `applying/` + `browser/` + `services/apply` (roadmap 3.1, 3.2)

The apply worker's browser harness: a dedicated, visible Chrome driven over CDP, one tab per job, every field written and read back. Fill-and-stop (ADR-0014 §5): it never submits.

| Piece | Interface |
|---|---|
| `applying.types` (pure) | `AttemptStatus` (queued · filled · needs_review · submitted · failed · skipped, mirrored by `models.enums`) with `can_move` (a submitted attempt stays submitted; failed / skipped can be retried) · `PlanField(key, label, selector, kind, source, value)` — `value` is in memory only, left out of `repr` · `FieldAudit` (key, label, kind, source, written, verified, length, problem) — **no field for a value** · `verify(plan, got)` (text ignores whitespace folding, select is case-insensitive, checkbox true / false, file compares the name). |
| `applying.fill.fill_form(page, plan)` | per field: write (pausing `settle` seconds when a page reacts to it), read back, verify, then a **second look at every field at the end** (a value the page rewrote later is "changed after it was written", not verified); one broken field is recorded (the exception's *type*, never a message) and the rest still tried. |
| `applying.ports` | `FormPage` (`goto`, `fill`, `read_back`, `wait`, `empty_required`, `new_questions`, `signals`, `bring_to_front`, `screenshot`, `close`), `Browser` (`new_page`) and `Notifier` (`notify(title, message)`). |
| `applying.challenge` (pure) | `detect(PageSignals) -> Challenge \| None` — a *visible* frame from reCAPTCHA / hCaptcha / Turnstile / Arkose / DataDome, a "just a moment" interstitial, or a phrase that asks ("verify you are human", "press and hold"). **Not** a check: the invisible reCAPTCHA's badge and its hidden challenge frame, or the footer line "protected by reCAPTCHA". A `Challenge` carries a kind, never page text. |
| `applying.submission` (pure, 3.6) | `detect_confirmation(PageSignals)` (the "your application was received" page, by its words or address - never a pressed button), `Verdict` (clean / edited / wrong), `SubmitPolicy(clean_needed=20, daily_cap=120)`, `SubmitStats` and `refusal(policy, stats, ats)` (why a submit may not go ahead, or None). |
| `applying.posting` (pure, 2026-12-07) | `posting_gone(asked_url, PageSignals) -> str \| None` — the posting was taken down: its link now leads to another site (the company's careers home) or the ATS shows its own "job not found" page. The `Driver` checks it right after loading: the attempt fails with `posting_gone: ...` (nothing filled, nothing left for me) and `ApplyService` closes the job. |
| `applying.driver.Driver` | `run(specs, on_done)` (an `AttemptSpec` with `submit=True` presses Submit once the form filled and verified, then waits for the confirmation page; a check on the way pauses it, and so does an emailed-code step unless a `Mailbox` is given - then the code is read, typed and Submit pressed again (`applying/mail.py`: sender, freshness, company, the code after a colon); tabs are named `tah:<attempt key>`) — one tab per job; a check on load or after filling **pauses that job** (tab to the front, a notification) while the others carry on; paused tabs are polled and a cleared job is *re-filled* (a check can reload the page) and continues; unanswered for `HumanCheckPolicy.wait` (20 min) → `needs_review`, error `human_check: <kind>`, tab left open on the form. An `AttemptSpec` with `follow_up` (Ashby) also answers, after the first fill, the questions the page shows only after earlier answers (`FormPage.new_questions`, up to 3 rounds): the same mapper rules decide, a required one nothing answers is audited as needing me. Jobs are generators scheduled round-robin, so no threads. It only looks, notifies and waits — never clicks. |
| `browser.chrome.ChromeLauncher` | `command()` — its own `--user-data-dir`, `--remote-debugging-port` on 127.0.0.1, no stealth flag (a test pins that); `running()` · `start()` (leaves an already-running browser alone; the profile folder is created mode 700) · `find_chrome()` = `chrome_for_testing()`: the newest **Chrome for Testing** Playwright installed (`playwright install chromium`), a separate app from the everyday Google Chrome, never a fallback to it; missing → `ChromeError` saying how to install it. |
| `browser.playwright_browser.PlaywrightBrowser` | `connect(endpoint)` attaches over CDP to a running Chrome (it doesn't own it; `close()` detaches) · `new_page()` opens a tab in the profile's own context · writes like a person (type, choose by label then value, tick, attach) and reads back from the element. |
| `browser.gmail.GmailMailbox` | the `Mailbox` port over a Gmail tab in the dedicated browser: `recent()` searches by the ATS's sender only and drops any other address; `body(row)` opens only a row it listed; not signed in / markup changed → `MailUnavailable`, and the job falls back to me. No credentials held; text never kept. |
| `services.apply.ApplyService` | `run_batch(jobs)` (and `run` for one) hands the jobs to the `Driver` and saves each outcome as it's known; `waiting_on_me()` lists `needs_review` attempts with the reason (a human check, or the fields that didn't verify — never a value). Per job — the attempt row first (`queued`, committed), load + screenshot, fill + screenshot, then `filled` / `needs_review` (an unverified field, or an empty plan: nothing mapped) / `failed` (the browser) · `record_submission(attempt_id)` — the one path to `submitted` and to `write_application(via="autoapply")` (it also records who submitted and the verdict: clean / edited) · `collect_confirmations()` (3.6: open tabs named `tah:<id>` that are now confirmation pages are captured and submitted) · `flag_wrong(job_id)` · `clean_runs()` · `earned(ats)` / `submit_refusal(ats, job_id, batch)` (the gate and the caps) · `attempts(job_id)` · `counts()`. Screenshots under `<private folder>/apply/<attempt id>/`. |
| `db.repositories.apply_attempts` | `create` · `get` · `save` · `for_job` · `counts` · `needing_me`. |
| `browser.notify.MacNotifier` | one `osascript` call, the title and message passed as *arguments* to an AppleScript handler (never spliced into the script, so a job title can't inject). `browser.fixture_server.FixtureServer` — a 127.0.0.1-only static server for `tests/fixtures/forms/` (the human-check fixture embeds a frame that needs a URL). |

`scripts/apply.py` (`make apply`; `a=--chrome` / `--lever [--limit N] [--include-incomplete] [--job ID]` / `--fixture` / `--fixture --challenge` / `--record --job ID` / `--status` / `--headless`): `--chrome` starts the dedicated Chrome (profile `~/Library/Application Support/TortoiseAndHire/chrome-profile`, port 9333); `--fixture` fills `tests/fixtures/forms/greenhouse_like.html` with my details and prints the audit and a screenshot path (a dry run, no database, unless `--record`). Import contracts: `applying/` is pure (not even Playwright); `browser/` has no DB and no services.

Form reading (3.7 follow-up, 2026-12-05): `sources.greenhouse.parse_form` also reads the
`demographic_questions` section (an employer can ask anything there; the page's input id is the
question's numeric id). `application_forms.reader_version` (migration 0011) records which
reader version read a form; `DraftService.fetch_forms` reads new forms, then
`DraftRepository.stale_forms` - forms an older reader read (`READER_VERSIONS`), best-ranked
first - so a reader that learns to see more of a page re-reads what it read short.

### `cover/` + `services/cover_letters` + the AI port's web search (roadmap 3.9a)

| Name | Behaviour |
|---|---|
| `cover.templates` | the engine for the applicant's approved sentences with blanks: `TemplateSet` (`domain_new`, `domain_same`, `tech`, `fit` per `Track`, `skills`, `close`, `past`), `parse_templates` / `load_templates(private dir)` (validated: unknown or missing `{blank}` is named), `EXAMPLE` (a fictional applicant), `Slots`, `compose(slots, templates, employer, track, seed)` -> `Letter`; `track_for`, `past_sector`, `employer_name`, `role_name`. The real sentences are in the private folder, never in the repo. Pure. |
| `cover.letter` | `Letter`, `Header`, `render_text` / `render_html`. |
| `cover.style.lint(letter, company, posting, voice, aliases, templated)` | the wording check (dashes, stock words, contractions, "not just X but Y", documents, copying the posting, repeats, the company named); `templated=True` skips the rhythm and length rules that police free prose. |
| `cover.brief` | `Fact` (a sentence + the page + the page's own words), `CompanyBrief`, `facts_from(segments)` (cited https sentences only). |
| `cover.prompts` | `research_request` (Haiku + `web_search_20250305`, max 5), `fill_request` (Sonnet, JSON schema of the blanks, no resume / notes / name), `parse_slots`, `check_slots` (the optional `respect` phrase: its quote really in the evidence, the passage around it supports it, a noun phrase of at most 8 words; short plain blanks), `common_skills(resume, posting)`. |
| `services.cover_letters.CoverLetterService` | `pending()` (ranked jobs with a cover letter box and no letter), `run(limit, redraft, retry_review, job_id)`: research (cached in `company_research`) -> fill -> check -> compose -> lint, up to `MAX_ROUNDS`=3; stores `cover_letters` (`ok` / `review` / `failed`; never over a letter I wrote); `render` / `finished` add the letterhead from the profile. |
| `llm` | `LLMRequest.tools`, `Citation` / `Segment`, `Usage.web_searches` ($0.01 each, in `cost` and the cap `estimate`), `Purpose.RESEARCH` (Haiku) / `COVER` (Sonnet); tool requests are never served from the text cache; the Anthropic adapter resumes `pause_turn`. |

### `keystore/` + `applying/workday` + `workday_accounts` (roadmap 3.8a)

| Name | Behaviour |
|---|---|
| `keystore.Keychain` | the `SecretStore` port over macOS's `security`: `set` (the secret goes in over `security -i`'s stdin, `-U` replaces), `get` (None when missing), `has`, `delete`; an error carries the exit code, never the secret; quotes / backslashes / line breaks are refused. A leaf package (import-linter). Service name "TortoiseAndHire", account `<tenant>/<site>`. |
| `applying.workday.account_key(url)` | `<tenant>/<site>` from a `myworkdayjobs.com` or `myworkdaysite.com` link; None for anything else. |
| `applying.workday.generate_password()` | 24 random characters, at least two each of upper, lower, digits and `!#%*+-=?@^_` (nothing that needs quoting). |
| `services.workday_fill.WorkdayFillService` + `browser.workday_wizard.PlaywrightWorkdayWizard` (3.8c) | `run(wizard, ctx)` fills the wizard's known steps (My Information, My Experience - its work-history and school panels via `fill_entries` and `fillers.workday_entries`, Application Questions, Voluntary Disclosures, Self Identify, up to Review) from where the tab is: each `formField-<key>` is decided by the mapper (`ats="workday"`), written, read back and audited (no values); the first problem stops it (`needs_review`, tab left open); a clean step is followed by "Save and Continue". Never presses Submit. Port: `WorkdayWizard`. |
| `workday_accounts` / `WorkdayAccountRepository` | site + `pending` / `verified` / `failed` + a note; no password, no email. |
| `services.workday_accounts.WorkdayAccountService` | `ensure(tab, url)` -> `AccountResult(key, READY \| BLOCKED, reason, created)`: the account steps above; a failed sign-up or a refused stored password goes to "Forgot your password?" (`request_reset`, the emailed link, `set_password`); reasons are kinds (`human_check`, `unknown_page`, `password_rules`, `verify_by_hand`, `no_verification_email`, `still_unverified`, `unknown_result`, `reset_by_hand`, `reset_unknown`, `no_reset_email`), never a value. Depends on the ports `SecretStore`, `WorkdaySession`, `Mailbox`. |
| `browser.workday.PlaywrightWorkdaySession` | the `WorkdaySession` port over one tab: `open` (popup -> Apply Manually -> where it ended: `SIGN_IN` / `SIGNED_IN` / `CHECK` / `UNKNOWN`), `sign_in`, `create_account` (-> `Result`), `visit`; clicks the `click_filter` overlay; never Google sign-in, never `beecatcher`. |
| `Mailbox.links(row)` / `GmailMailbox(senders=WORKDAY_SENDERS)` | the links of one message from Workday's own sender; `applying.workday.verification_link(links, key)` takes only an https activation link on a Workday domain naming this employer. |
| `services.workday_liveness.WorkdayLiveness` | `check(job_id) -> Liveness`: one un-redirected question to the posting's own address (`WorkdaySource.probe`), read by `applying.workday.classify_posting`: LIVE / CLOSED (closes the job) / UNAVAILABLE (Workday's maintenance page) / UNKNOWN (assumes nothing, never closes). |
| `services.workday_schedule.WorkdayScheduledService` + `db.repositories.workday_queue.WorkdayQueueRepository` (3.8d) | `run(limit)`: the best-ranked Workday jobs (the queue's order; ready packet, still wanted, no attempt but plain failures, under 2 failures) one by one - liveness, account (`WorkdayAccountService.ensure`), then `WorkdayFillService`; **fill-and-stop**: a form at Review is left open and tagged `tah:<attempt>` (the confirmation pass then finds it), one stopped on a question is recorded and its tab stays open and tagged (counted toward the forms waiting), a human check stays open; a job that raises or an account that can't be settled is a `failed` attempt. Stops on Workday's maintenance page or after a wall-clock budget. Called by `ScheduledApplyService` after the other ATSs (`workday_per_run`, 5). |

### `services/scheduled_apply` + `scripts/scheduled_apply` + `scripts/schedule` (roadmap 3.7)

| Name | Behaviour |
|---|---|
| `workday_submit.WorkdaySubmitter` | `refusal(run, chosen)` (a drafted free-text answer is mine to read first; else `ApplyService.submit_refusal("workday")`: the clean runs and the day's cap) and `press(tab, attempt)` (never while the Review page shows errors; `submit()` presses the footer button only when it says Submit; waits for the confirmation page, screenshots it, `record_auto_submission`; otherwise `hold_for_me`). Called by `WorkdayScheduledService` for a form that reached Review (3.8e). |
| `scheduled_apply.ScheduledApplyService` | `run(atses, notify)` → `Outcome`: `collect_confirmations()`, then the preparation `steps` in order (`prepare_step`: score new postings; `draft_step`: read forms and draft, the AI's own $5 / $50 caps bound the spend - a failing step is a problem line, not a stop), then `close_stale(stale_hours=24)` (a waiting tab older than that is closed and its attempt cleared to be retried, after the confirmations are collected), then `open_forms(within_hours)` against `SchedulePolicy.max_open` (50) - at or above it the run only collects - then one `AutoApplyService.run_ranked(atses, limit=min(per_run=20, room), submit=True)`; one `Notifier` summary unless `Outcome.quiet`. Pure counts, behind small Protocols (unit-tested with fakes). |
| `autoapply.AutoApplyService(…, pdf, letters_dir)` | a cover letter *file* box (a plan field whose source is `cover:letter`) gets the job's letter printed to a one-page PDF (`browser.pdf.print_pdf`, headless Chrome for Testing, throw-away profile) in `<private>/cover-letters/<job id>/<Name> Cover Letter.pdf`; not one page or no printer → the box is left unanswered with the reason. `fillers.mapper._cover`: every cover letter box (kind `cover_letter`, or Greenhouse's `cover_letter` key) is filled with the letter's text, **waits** (`review`: "waiting for its cover letter") until one exists, and is blank/review (never sent) when the letter failed. `FillService` reads the letters (`JobPlan.cover`), `ReviewService` shows them (`Card.cover`). |
| `autoapply.AutoApplyService.run_ranked(atses, limit, submit)` | the `limit` best-ranked complete forms **across** ATSs as one batch (ranking = the queue's fit x freshness); Submit only where the ATS earned it and today's cap allows, otherwise filled and left for me. |
| `ApplyService.open_forms(hours)` | forms `filled` since then (repository `filled_since`) - those waiting for my Submit. |
| `browser.chrome.ChromeLauncher.start_background()` | `open -g -n -a <the .app> --args ...`: the window opens without taking focus; leaves a running browser alone. |
| `scripts/scheduled_apply.py` | the entry point: profile → background browser → services → run; `--check` fills nothing and notifies nobody. |
| `scripts/scheduled_apply.sh` + `schedule_common.sh` | launchd's wrapper: Docker / Postgres (shared with `scheduled_ingest.sh`), `caffeinate -d -u -i -s` (display on: with it off Chrome paints nothing and screenshots time out), a log per run, failure notification. |
| `scripts/schedule.py` | `install|remove|status|run-now --agent ingest\|apply`, `--hours 0-23 --every 4` (→ `StartCalendarInterval`, no `RunAtLoad`), and `check`: one `--check` pass in a temporary agent. |

The private folder is `~/.local/share/TortoiseAndHire-private` (not `~/Documents`, which macOS blocks launchd from).

### `fillers/` + `services/filling` + `services/autoapply` (roadmap 3.3b, 3.3c)

For every question of a stored form: a value, or nothing, and why. Pure (`app/fillers/`); `services/filling.py` supplies the stored forms, the resume chosen for the job and the usable drafted answers.

| Piece | Interface |
|---|---|
| `fillers.decide(question, context)` | → `Decision(key, outcome, source, values, reason)`. **Order**: the form's fixed fields by input name (`name`, `email`, `phone`, `resume`, `urls[...]`, `comments`) → **standing answers** (my own `profile.yml` entries, matched as a substring of the question's label; a choice must have an option that fits, several answers separated by `;` tick a multi-select) → human-check questions (always review) → drafted answers for essays and cover letters → self-identification from `profile.eeo` → the label rules → otherwise *blank* if optional, *review* if required. The first label rule that names the topic owns the question: no looser rule may guess after it. |
| Label rules | attestation / consent (review unless a standing answer; an *optional* consent stays unchecked) · sponsorship (with "without" flipping polarity) · embargoed-country ties · US person / export · clearance · citizenship · work authorization (another country's → review) · relocation · on-site · salary · availability for the whole internship (yes) · start date (internship vs full-time) · degree · graduation (month / season / year options) · "currently enrolled" · school (the profile's dropdown labels) · major · GPA · how you heard (the profile's `how_heard`, else the nearest neutral option, never a referral) · referral (no) · previous employer · state residency (against the address) · preferred name · pronouns · links · address · current company / title. |
| `fillers.ashby` (pure, 3.5) | `education_fields(profile)` → `(selector, Extra)` for the page's Education History: the two most recent schools, entry by entry (`.ashby-application-form-input-education-entry >> nth=n`): school search (with the profile's other names to search for next), degree, field, start / end month and year (native selects), "still a student" for a degree in progress; entries past the first are made by "+ Add Education" (`reveal`), and only where the form has that box (`base`). |
| `fillers.options` | `choose` (equal, then starts-with whole words, normalised), `choose_containing`, `yes_no`, `decline_option`, `year_month`, `date_option`, `first_day_from` (of options that are days, the earliest on or after my date). Never a guess: no fit → `None`. |
| `services.filling.FillService` | `plans(ats, limit)` / `plan(job_id)` → `JobPlan` per job with a stored form I may still apply to, in the queue's order; `summary`, `reasons` (the employer's question text behind each review, never a value). A cover letter's `[name]` is filled in here. |
| `services.filling.plan_fields(plan)` | (3.3c) the `PlanField`s to write, in form order (selector `[name="<key>"]`, kind `file` / `choices` / `choice` / `textarea` / `text`; the resume gets a 4 s settle) and the `FieldAudit`s for the questions the plan couldn't answer ("needs an answer: …", not written). Blank questions are not touched. |
| `services.autoapply.AutoApplyService` | `run(ats, limit, include_incomplete, job_id)` — plans of one ATS in the queue's order, minus jobs that already have an attempt (`attempted_jobs`: anything but a plain failure) and, by default, minus plans with a question nothing can answer; up to `limit` go to `ApplyService.run_batch` with `leave_open`. Fill-and-stop by default: it does not submit. `submit=True` (`--auto-submit`) raises `SubmitRefused` unless the ATS has its 20 clean runs, then presses Submit only on forms where every field verified and only within the day's caps. |
| `db.repositories.drafts.usable_answers` | job → question → the answer to write: **mine** when I edited or approved it, else the drafted one that passed the fact-check (`ok`). |

Profile additions (all optional): `standing_answers: [{matches, answer}]`, `work_authorization.embargoed_country_ties`, `logistics.how_heard`. `make fill-report` (`a="--ats lever --top 40"`) prints the counts and the review reasons without writing anything.

### `services/judge_eval` + `resume_choice/evaluation` (roadmap 2.8)

| Piece | Interface |
|---|---|
| `resume_choice.evaluation` | pure: `canonical(texts)` (keys with the same text are one resume) · `Run(winner, scores)` · `Case(choice, rules_pick, runs by model)` · `score(cases, model) -> ModelScore(agreement, majority_agreement, consistency, failures, with_margin{N})` over *answerable* cases (my pick among the resumes the judge saw) · `shortlist_recall` / `misses` (picks the shortlist left out — the rules', not the judge's, miss) · `NO_RESUME` (`data_science` / `quant` / `robotics` / `other`: a resume not made yet — left out of scoring, counted by `needing_new`, which also reads "either" on a title `looks_like` data science / quant as one, `inferred`) · `suspects` (a real pick on a data science / quant title - not robotics, where cv or ml can fit) · `rules_agreement` · `verdict(haiku, sonnet)` (within 5 points and ≥ 90 % consistent) · `disagreements`. |
| `services.judge_eval.JudgeEvalService` | `sample(n)` (packets with 2+ shortlisted resumes, judged or same-file `single`, round-robin over resume groups, md5 order; idempotent) · `resample(n)` (only while nothing is labelled) · `cards()` / `label(job_id, choice)` / `notes()` for the review page's Label tab (all four resumes on every card, in a fixed order — my pick may be outside the shortlist; one note when two are one file today) · `progress()` · `plan(runs, everything)` · `run(runs, models)` — the judge's own request (`judge_request`) per labelled posting, re-pointed at each model at the judge's effort, `use_cache=False`, 4 at a time; a spend cap stops it and what was done is scored. `EvalReport.as_dict()` (with the judge's reasons) goes to the private folder only. |
| `db.repositories.judge_eval` | `candidates` · `add` · `items` · `options` · `set_choice`. |

`scripts/judge_eval.py` (`make judge-eval`; `a="--sample N"` / `--plan` / `--run` / `--runs N`). The review page gains `GET /label` and `POST /api/labels/{job_id}` (`{choice}`), present when `make review` could read the resumes.

### `review/` + `services/review` (roadmap 2.7)

The review queue and daily digest, as a page served on the laptop only (decided 2026-12-01: a local page over a static file or Excel, so answers can be edited and approved in place).

| Piece | Interface |
|---|---|
| `services.review.ReviewService` | `queue(page, per_page) -> (cards, pages)` — packets that may still be applied to (`ready` / `review`), job not closed, not applied, not skipped, ranked by `fit_score × 0.5^(age_days / 30)` (age from `posted_at`, else `first_seen_at`), capped at the best 1,000 · `digest()` — queue size, new today (first seen since local midnight), answers to approve, applied today / in all, the last discovery run, the best new jobs · `applied()` · `skipped()` · `save_answer(draft_id, text, approve)` (saving without approving unapproves) · `revert_answer` · `mark_applied(job_id, applied)` → `write_application(via="review")` · `skip(job_id, reason)` / `unskip`. A `Card` carries the resume to use (`judged_resume` when the judge compared resumes, else the rules' pick) and the judge's reason, the eligibility findings, the apply link (the employer's ATS first — Greenhouse, Lever, Ashby, Workday — else the list's link), the posting excerpt and the drafts in form order. |
| `db.repositories.queue_order` | the queue's order, shared: `rank(now, points_per_day)` = `fit_score − 5 × age_days` and `still_wanted()` (not closed, not applied, not skipped) — the judge (`to_judge`), the form reader (`greenhouse_without_form`) and the drafter (`with_forms`) use both, so AI work lands on the top of the queue first and never on a job I'm done with (2026-12-01). |
| `db.repositories.review` | the ranked queue query, sizes, links, drafts, `set_answer`, skips, applied counts, the last discovery run. |
| `review.server.create_app(service, token, port)` | `GET /ping` (no token; how `make review` recognises a page already running) · `GET /` (digest on page 1 + 25 cards a page) · `GET /applied` · `GET /skipped` · `POST /api/answers/{id}` (`{text, approve}`) · `POST /api/answers/{id}/revert` · `POST /api/jobs/{id}/applied` (`{applied}`) · `POST /api/jobs/{id}/skip` (`{skip, reason}`). Guards: a `Host` other than `127.0.0.1:<port>` / `localhost:<port>` → 403 (DNS rebinding); every POST needs `X-Review-Token` (random, made once and kept in the private folder's `.review-token`, mode 600, so a restart keeps open tabs working; in the page's `<meta>`) → else 403; `Cache-Control: no-store`, `Referrer-Policy: no-referrer`, a CSP allowing only the per-response script nonce. No docs / OpenAPI routes. |
| `review.page` | pure: cards → HTML, every value escaped; CSS and JS from `review/static/`, inlined (nothing is fetched). |

`scripts/review.py` (`make review`; `a="--port N"` / `--no-open` / `--digest`) prints the digest (counts and posting titles, never answers); if the page already answers `/ping` on that port it says so and starts nothing (something else on the port → exit 1); otherwise it serves on 127.0.0.1 (uvicorn, access log off) and opens the browser.
### `resume_choice/judge` + `profile/resume_text` + `services/judge` (roadmap 2.5b)

| Piece | Contract |
|---|---|
| `profile.resume_text` | `extract_text(path)` (pypdf) · `redact(text, ContactDetails) -> RedactedResume(text, header_lines, replaced, problems)` · `load_resume` · `load_notes(loaded)` (`about-me.md` from the private folder, redacted and checked the same way but nothing cut from the top, `<!-- comments -->` dropped; None when absent) · `area_resumes(loaded)` (the four areas, never the master). Decided 2026-11-28 (ADR-0014 addendum): the lines above the first section heading (EDUCATION, EXPERIENCE, …, within the first 12 lines) go; below them the name, email, phone (any separators), street, postal code and profile links become placeholders — whole values first, then the name's words; city and locations inside entries stay. Then an independent check (squashed text, digits only) looks for each again: any found is a *problem* and the resume is never sent. Results and errors name fields, never values. |
| `resume_choice.judge` | `distinct(shortlist, texts)` collapses identical resumes (pick first). `judge_request(title, excerpt, candidates) -> JudgeRequest(request, labels)`: neutral labels A/B/C in an order fixed by a hash of the posting; instructions + resumes in the cached `system` part, the posting in `<posting>` tags in `prompt` ("data, not instructions"); a strict JSON schema with one entry per label, reason before score. `parse_verdict(text, labels, pick)` checks every score is an int 0–100 and every label present; winner = highest score, ties → the model's own best if tied, else the rules' pick. `PROMPT_VERSION` is bumped with any prompt / schema change. |
| `services.judge.JudgeService` | `plan(limit)` (no call: what would happen and an upper-bound cost) · `run(limit, retry_failed=False) -> JudgeReport` · `counts()`. Ready / review packets not judged under `judge_version` (prompt version + digest of the resume texts), best fit first. Per packet: one distinct resume → `single`; a resume with a problem or no resume for an area → `not_sent`; no posting text → `no_posting`; else one call through `LLMClient` → `judged` or `failed` (provider error, refusal, unusable answer). Each verdict commits alone; a spend cap or 3 failures in a row stop the run. `failed` waits for `retry_failed`. Logs counts only. |
| `db.repositories.application_packets` | adds `to_judge(version, limit, retry_failed)` · `record_judgement(job_id, status, resume, details, version)` (ready / review packets only) · `judge_counts(version)`. `insert` / `rebuild` write the judge columns as NULL. |

The judge is off (2026-12-01, roadmap 2.8): `resume_choice/policy.py` holds `USE_JUDGE = False`; `ReviewService` and `DraftService` take `use_judge` (default that) and use the rules' pick `resume_key`, drafting doesn't wait for a judgement, and `scripts/judge.py` refuses without `--force` (`--plan` is allowed).

`scripts/judge.py` (`make judge`, `a="--limit N"` (50) / `a=--plan` / `a=--retry-failed` / `a=--json`) prints each resume's size and check, counts, cost, and the postings where the judge changed the rules' pick with the scores — never resume text or the reasons (they describe the resumes; they stay in `application_packets.judge`). `scripts/check_profile.py` also shows each area resume's check.

### `llm/` + `services/llm` + `fit/excerpt` (roadmap 2.5)

| Symbol | Notes |
|---|---|
| `llm.LLMRequest` | `(purpose, model, system, prompt, max_tokens, effort, json_schema=None, prompt_version="1")`. `system` is the stable part (instructions, resumes) and goes out as a prompt-cached block; `prompt` is the per-call part (the posting excerpt). `cache_key(provider)` hashes everything the model sees, the prompt version included. |
| `llm.route` | `(Purpose) -> Route(model, effort)` — decided 2026-11-27: judge → `claude-haiku-5-5` (effort low), draft / factcheck → `claude-sonnet-5-5` (medium). A purpose without a route (tailoring) raises until it's chosen. |
| `llm.pricing` | `PRICES` per model with `PRICES_AS_OF`; `cost(model, usage, batch)` exact (cache write / read rates, Haiku's >100K-prompt tier, batch −50 %); `estimate(request, batch)` an upper bound (all input at the cache-write rate, all of `max_tokens` as output). An unknown model raises — a call that can't be priced can't be capped. |
| `llm.LLMClient` | `complete(request, job_id=None)` · `submit_batch([BatchItem])` · `collect_batch(batch_id)` · `spent()`. Order: a cached successful answer to the identical request comes back free → the estimate plus today's / this month's spend (in `TORTOISEANDHIRE_TIMEZONE`, pending batch reservations included) must fit the caps or `SpendCapReached` is raised and nothing is sent → the call → a ledger record (tokens, exact cost, outcome; failures at zero cost, then `ProviderError`). Batch items are reserved at their estimate and settled at their real half-price cost. Refusals and errors are never cached. |
| `llm.anthropic_provider.AnthropicProvider` | The SDK adapter: `system` as one `cache_control: ephemeral` block, `output_config.effort` (+ `format: json_schema`), adaptive thinking at the model default, no sampling parameters. Live Sonnet 5.5 calls send `fallbacks: "default"` (beta `server-side-fallback-2026-07-01`); Haiku 5.5 and batch requests can't. `stop_reason: "refusal"` → `Outcome.REFUSED`. SDK errors → `ProviderError` after the SDK's own retries. |
| `services.llm` | `RepositoryLedger` (each write its own short transaction, so money spent is on the books even if the caller fails after) and `build_llm_client(settings)` — Anthropic with `TORTOISEANDHIRE_ANTHROPIC_API_KEY` only (read from `.env` at process start; missing → `MissingAPIKeyError`, never a fall back to the SDK's `ANTHROPIC_API_KEY`, an auth token, an `ant` profile; the API address is pinned against `ANTHROPIC_BASE_URL` — this machine also runs Claude Code under another account), `TORTOISEANDHIRE_LLM_DAILY_CAP_USD` (5) / `_MONTHLY_CAP_USD` (50). `spend(settings)` reads today's / this month's spend from the ledger without a key. |
| `fit.excerpt.relevant_excerpt` | `(description) -> Excerpt(text, kept, dropped, sentences_removed, original_chars, fallback)` — what a model is sent instead of the whole posting (suggested 2026-11-27): the role and the company (decided 2026-11-28: what a company works on — "robotics and AI" — tells tailoring what to bring forward): sections under keep headers (what you'll do, responsibilities, about the role / team, basic / preferred qualifications, nice to have, who you are, about us / about <company>, our mission, why join) and the intro; not legal and benefits text — benefits, pay, perks, what we offer, EEO / affirmative action, clearance / ITAR / export / visa / citizenship — nor logistics (location, travel, how to apply). An unrecognised header continues its section; legal / pay / benefits sentences are removed from kept text (a company fact with a number — "raised $450M" — stays); under 25 % or 400 characters left → the whole posting minus those sentences. Measured on 5,046 ready postings: 74 % of the text kept, 35 fallbacks (0.7 %), every skill term kept in 96 %, and none of the excerpts still contains EEO, ITAR / clearance, visa / authorization, pay or benefits text. |

`scripts/llm_smoke.py`: `make llm-smoke` sends one tiny made-up Haiku request through the whole guarded path; `make llm-spend` prints today's / this month's spend against the caps without calling.

### `applications/` + `exports/` (day 9)

| Symbol | Notes |
|---|---|
| `services.applications.write_application` | `(session, job_id, ApplicationPatch, *, via) -> (Application, changed)`. The **only** create/mutate path for `applications` (ADR-0011); the API `PATCH` and the Excel import both call it. New row → `revision 1`; each later change → `+1`, `updated_via = via`, auto-stamp `applied_at` when `applied` flips true and no date was given. |
| `services.applications.ApplicationService` | `get(job_id) -> ApplicationView` (404 until first patch) · `patch(job_id, ApplicationPatch) -> ApplicationView` (404 on unknown job). Own `session_factory`. |
| `schemas.applications.ApplicationPatch` | `extra="forbid"`, every field optional, `Literal` enum aliases, rejects an empty body. Carries only user-owned fields. |
| `exports.layout` | `COLUMNS` (9 visible + `job_id`/`revision` hidden), each tagged `editable` and (for `Title`/`Company`/`URL`) `canonical=True` (ADR-0013). `APPLICATION_FIELDS` / `CANONICAL_FIELDS` split the two write targets; `EDITABLE_COLUMNS` is still the full round-tripping set. |
| `exports.excel.write_workbook` / `read_workbook` | `list[ExportRow] -> bytes` / `bytes -> list[ParsedRow]`. Pure; `read_workbook` coerces cells (incl. `_as_url` for the URL column) and puts a bad cell on `ParsedRow.parse_error` rather than raising. A structurally broken file raises `WorkbookError` (→ 422). |
| `services.exports.ExportService` | `export_xlsx() -> (filename, bytes)` snapshot · `import_xlsx(filename, data, *, commit=False) -> ImportReport`. Reconciles two independent diffs per row: `changes` against `applications` (via `write_application`, `revision`-guarded) and `canonical_changes` against `jobs`/`companies`/`source_postings` (via `_apply_canonical`, no revision lock — ADR-0013). `action` reflects only the `applications` outcome. |
| `db.repositories.source_postings.SourcePostingRepository.list_for_job` | Every posting for a job, ordered by source slug — same order as `JobRepository.source_links_for`, so "the first posting" means the same thing at export and import (ADR-0013). |

## 5. Schema & ERD

The schema, ERD, and load-bearing constraints are in **[`docs/data-model.md`](data-model.md)**
(day 3). ORM models live in `app/models/`; `app/db/base.py` holds the `Base` + constraint
naming convention; `app/db/session.py` owns the engine and `session_scope()`. Migrations are
in `migrations/`: `0001` (initial schema), `0002` (`target_scans`, per-board scan state for incremental runs). Rationale for the key decisions:
ADR-0002 (idempotency anchor), ADR-0003 (canonical vs. source-posting split), ADR-0011
(write-ownership: FK `RESTRICT`, no triggers).

## 6. Ingestion, relevance & idempotency

Pipeline: `fetch → parse → identify → relevance filter → idempotent persist → run log`.
`IngestionRunner.run()` (day 6) drives it; per-posting steps are `ingestion/pipeline.prepare()`;
persistence crosses the port seam into `services/ingestion.py`. See §4 for the interfaces.

- **Idempotency anchor (ADR-0002):** `source_postings.dedup_key = coalesce(source_job_id, canonical_url)`, `NOT NULL`, `UNIQUE (source_id, dedup_key)`, plus a partial unique index on `(source_id, source_job_id) WHERE source_job_id IS NOT NULL`. `INSERT … ON CONFLICT … DO UPDATE` classifies inserted / updated / unchanged via `xmax = 0` + `content_hash` comparison.
- **Relevance filter (ADR-0009):** a core pipeline stage, not an AI-layer add-on. Deterministic `evaluate(posting, ruleset)` combining title function-match + title-only seniority tokens + parsed minimum experience — never a body substring scan. Rejects go to `filtered_postings` (its own `(source_id, dedup_key)` uniqueness, no FK into `jobs`) and never reach the `jobs` table. Bias: keep on ambiguity, marked `weak`.
- **Write-ownership invariant (ADR-0011):** ingestion may insert/update `companies`, `jobs`, `source_postings`, `filtered_postings`, `ingestion_*` — and must never create, update, or delete an `applications` row. `app/ingestion/` cannot even import `app/db` (import-linter); it writes through ports whose only ORM implementations (`services/ingestion.py`) touch canonical tables. Also enforced by FK `ON DELETE RESTRICT`, zero database triggers, and an integration test that double-runs ingestion over a job with an `applications` row and asserts the row is unchanged.
- **Reliability:** per-source `pg_try_advisory_xact_lock` (a run that doesn't get it finishes `skipped`, no run row), `tenacity` retry around each target's `fetch()` on `SourceUnavailable` (the `HttpClient` also retries individual requests and honours a small `Retry-After`), per-target failure isolation (a dead board is one error row, never a failed source), per-source token-bucket rate limiting inside the adapter, per-posting failure isolation via a `SAVEPOINT` per posting → `ingestion_errors` row, run finishes `partial`.

## 7. API design

REST under `/api/v1`. Auth (ADR-0008): a single static bearer token, **server-side only** —
never shipped to any client. Errors are RFC 7807 `application/problem+json` (`app/api/errors.py`),
including reshaped validation errors and a leak-free catch-all 500.

| Method + path | Auth | Handler | Notes |
|---|---|---|---|
| `GET /health`, `GET /health/ready` | public | `services.health` | 503 if the DB is unreachable |
| `GET /jobs` | public | `JobService.search` | query params → `JobFilters` (`q`, `company`, `source`, `remote`, `status`, `limit` 1–200, `offset`); redacted (`JobSummary` has no private fields) |
| `GET /jobs/{id}` | public | `JobService.get` | 404 problem if missing; redacted |
| `POST /ingestion/runs` | **token** | `IngestionService.run_source` / `run_all` | body `{source, targets}` **or** `{plan}` (exactly one); runs synchronously, returns `IngestionReport`; unknown slug → 400, unseeded slug → 409 |
| `GET /ingestion/runs` | **token** | `IngestionService.recent_runs` | `limit` 1–100, newest first |
| `GET /ingestion/runs/{id}` | **token** | `IngestionService.get_run` | 404 problem if missing |
| `GET /jobs/{id}/application` | **token** | `ApplicationService.get` | my private record; 404 problem until the first PATCH |
| `PATCH /jobs/{id}/application` | **token** | `ApplicationService.patch` | body `ApplicationPatch` (user-owned fields only, `extra="forbid"`); creates on first call, bumps `revision` after; empty body → 422 |
| `GET /exports/xlsx` | **token** | `ExportService.export_xlsx` | streams the snapshot as an `.xlsx` attachment |
| `POST /exports/import` | **token** | `ExportService.import_xlsx` | `.xlsx` as the **raw body**; `?commit=false` (default) = dry run → `ImportReport`; `?commit=true` applies + audits. Report separates ordinary `changes` from canonical `Title`/`Company`/`URL` `canonical_changes` (+ `canonical_change_count`) — ADR-0013 |
| `GET /metrics` | **token** | `observability.metrics.render_prometheus` | in-process counters + timing, Prometheus text |

Later (post-MVP): `GET /sources`.
The bearer check is a router-level dependency on the protected groups, so it can't be
forgotten on a new route. Redaction is structural — private data is a separate protected
endpoint, not an authenticated view of a public one.

## 8. Excel export & import

PostgreSQL is the single source of truth (ADR-0005 revised). Excel is a *view + batch-edit
form* for the fields I own, applied through a reviewed import (ADR-0010) — never a live sync.
Two kinds of column round-trip, reconciled and reported independently (ADR-0013):

**Layout** (`app/exports/layout.py`) — one row per job:

| Application (writes `applications`) | Canonical (writes `jobs`/`companies`/`source_postings`) | Hidden |
|---|---|---|
| `Applied` · `Applied At` · `Networking` · `Outcome` · `Application URL` · `Notes` | `Title` · `Company` · `URL` | `job_id` (reconcile key) · `revision` (application-field stale-write guard only) |

**Export** — `ExportService.export_xlsx()` snapshots every job + its application state (defaults
for jobs with no record yet, `revision = 0`). `app/exports/excel.py` does `.xlsx ↔ rows` with
openpyxl and nothing else.

**Import** — `ExportService.import_xlsx(filename, data, *, commit=False)`:

- keyed on hidden `job_id`. **Application fields** write through `ApplicationPatch`
  (`extra="forbid"`, ADR-0011) — the same `write_application` helper the API `PATCH` uses,
  revision-guarded, reported as `changes`. **Canonical fields** write directly to
  `jobs`/`companies`/`source_postings` — no revision lock, reported separately as
  `canonical_changes` (+ a report-level `canonical_change_count`) so a job-record correction is
  never mistaken for routine status housekeeping (ADR-0013). `action` describes only the
  `applications` row's fate; a row can be `"unchanged"` there while still carrying a
  `canonical_changes` entry that gets applied.
- **dry-run unless `commit=True`** — returns an `ImportReport`: per row `action`
  (`created`/`updated`/`unchanged`/`conflict`/`error`), `changes`, `canonical_changes`, `counts`.
- **revision guard (application fields only)** — sheet `revision` ≠ live `applications.revision`
  → `conflict`, the whole row skipped even on commit, both numbers reported. Canonical fields have
  no such lock — the diff is always against whatever's live at import time (a known, documented
  gap, not a silent one).
- **Company reassigns, never renames** — `CompanyRepository.get_or_create` by the new name,
  `jobs.company_id` repointed; the shared `companies` row is never edited in place.
- **URL applies only with exactly one linked `source_posting`** — otherwise ignored with a
  `message`, not an error. Writes `canonical_url` only; `dedup_key` is never touched (ADR-0002).
- unknown `job_id` / bad enum / unparseable or invalid-URL cell → an `error` *row*; a non-`.xlsx`
  or a sheet missing `job_id` → 422 for the whole request.
- a commit is atomic and writes one `application_import_runs` audit row (`filename`, `counts`,
  full per-row report as JSONB) covering both kinds of change.

## 9. Deployment

**Same codebase, two independent environments** (ADR-0006 + its addendum), never sharing a
database or a secret:

- **Personal** — the real instance. Local PostgreSQL on my laptop, `DATABASE_URL` from a
  gitignored `.env`. Ingestion runs from a `launchd` agent every 4 h + at login
  (`scripts/scheduled_ingest.sh`, installed by `scripts/schedule.py`; ADR-0014) or by hand
  (`make ingest`) — never GitHub Actions. Holds my real applications/notes/statuses.
- **Demo** — the public portfolio instance: **Neon (Postgres) + one Render Docker `web` service +
  a GitHub Actions cron**. 12-factor: all config from env, the container stateless, DB reached only
  via `DATABASE_URL` (scheme `postgresql+psycopg://`). `render.yaml` is a Render Blueprint;
  `autoDeploy` on push to `main` after CI. Health check is `/api/v1/health/ready` (503 → deploy
  held). Reads `config/sources.demo.yml` (a fixed, curated board list, deliberately not
  `config/sources.yml`) — its ingested postings are public data and safe to show, since ingestion
  can never write `applications` (ADR-0011).

`Settings.deployment` (`TORTOISEANDHIRE_DEPLOYMENT`, `"personal"` default / `"demo"`) labels which
one a process is, and a `Settings` validator refuses to start when `deployment == "demo"` and
`DATABASE_URL` resolves to `localhost`/`127.0.0.1` — fail closed rather than a demo silently running
against (or a personal instance being pointed at) the wrong database.

- **Migrations run out of band, never on container start** — `render.yaml`'s `preDeployCommand`
  (`alembic upgrade head && python -m scripts.seed_sources`) on paid instances; by hand on free.
  The `Dockerfile` `CMD` is only `uvicorn`. The same migrations apply to both databases unchanged.
- **Personal scheduled ingestion is `launchd` on the laptop** — `scripts/scheduled_ingest.sh`
  starts Docker + Postgres if needed, runs `run_ingestion --trigger scheduled` (incremental, ~12
  min), logs to `~/Library/Logs/TortoiseAndHire/`, and raises a macOS notification on failure.
- **Demo scheduled ingestion is `.github/workflows/ingest.yml`** — once a day it runs
  `python -m scripts.run_ingestion --trigger scheduled` against Neon *directly* (no dependency on
  the web service being awake). Exits non-zero on any `failed` source, so a broken run is a red
  workflow, not a silent no-op. `nightly-live.yml` runs the `@live` adapter tests daily.
- **Scripts** (`scripts/`, mypy-strict + ruff like `app/`): `seed_sources` (idempotent),
  `run_ingestion` (defaults to `trigger=cli` for manual/personal use; `make ingest` calls it
  unchanged), `discover_boards` (finds Greenhouse / Lever / Ashby / Workday boards in public
  apply-link lists and HN "Who is hiring?" threads, checks each answers, merges the live ones into `config/sources.yml`).

Operational detail — first-time setup for both instances, routine ops, incident playbook — is in
[`docs/runbook.md`](runbook.md).

## 10. CI/CD & testing

`.github/workflows/ci.yml` (push to `main` + every PR): **`lint`** (ruff + ruff-format +
mypy `--strict` over `app/` **and `scripts/`** + import-linter + advisory pip-audit) and
**`test`** (a `postgres:16` service, `alembic upgrade head` / `downgrade base` round-trip,
`alembic check` so models can't drift from the migration, `pytest --cov`, and a ≥ 95% gate on
`deduplication/` + `discovery/` + `ingestion/`). Integration tests under `tests/integration/`
skip themselves when `DATABASE_URL` isn't a reachable `postgresql://` URL. `@pytest.mark.live`
tests are excluded by `-m 'not live'` and run in **`nightly-live.yml`** instead. Image build +
deploy is Render's; scheduled discovery is **`ingest.yml`** (§9). See §10 of the design blueprint
(linked from ADR-0001) for the full testing-boundaries table.

**`pip-audit` is visible, not blocking** (`continue-on-error: true` in the `lint` job). It scans
against a CVE database that changes independently of this repo's commits — a hard-fail gate on it
means CI can turn red on a day with no code changes at all (this happened for real on Day 1: a
fresh dependency install already carried unrelated transitive-dependency advisories). It still
runs on every push so findings are visible in the Actions log; remediation is a deliberate,
separate decision (bump a pin, or accept and move on), not a merge-blocker tied to someone else's
database.

## 11. Not used (deliberately)

Celery/Redis, Kafka/RabbitMQ, Kubernetes, Airflow/Dagster/Prefect, Ray/Spark/Dask,
Elasticsearch, a dedicated vector DB, GraphQL, MongoDB, Playwright (for now), managed
auth platforms, Terraform, database triggers, live Excel sync, and per-posting LLM
classification. Each has a one-line reason and a "reconsider when" trigger in the design
blueprint referenced from ADR-0001 — repeating the full table here would drift out of sync
with it, so it isn't duplicated in this file.
