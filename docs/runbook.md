# TortoiseAndHire — Runbook

Operational guide for both deployments. Design rationale is in
[ADR-0006](adr/0006-deployment.md) (including its 2026-09-13 addendum); this is
the "how do I actually do X" doc.

**Same codebase, independent environments and databases.** There are two
instances, and they never share a database, a secret, or a backup:

| | Personal (private, real) | Demo (public, disposable) |
|---|---|---|
| Purpose | The real tool — my job search | Portfolio showcase |
| Database | Local PostgreSQL, my laptop | Neon (managed) |
| API | `uvicorn` on my machine, if I run it | Render, one Docker `web` service |
| Ingestion | **Every 4 hours on the laptop** (`launchd`), plus `make ingest` by hand | GitHub Actions `ingest.yml`, **once a day** + on-demand |
| Source list | `config/sources.yml` (I edit this over time) | `config/sources.demo.yml` (fixed, curated) |
| `TORTOISEANDHIRE_DEPLOYMENT` | `personal` (default) | `demo` |
| Holds | My real applications, notes, statuses | Sample data only — never my real tracking data |

## What runs where

| Piece | Personal | Demo |
|---|---|---|
| PostgreSQL | local docker-compose (or a native install) | Neon, always on |
| API | `make run` on my laptop, on demand | Render, one Docker `web` service; free plan spins down when idle |
| Ingestion | `launchd` every 4 h + at login (`scripts/scheduled_ingest.sh`), or by hand: `make ingest` | GitHub Actions `ingest.yml`, daily cron + manual `workflow_dispatch` |
| Live adapter smoke tests | n/a | GitHub Actions `nightly-live.yml`, cron daily 08:00 UTC |
| Build + deploy | n/a (just run it) | Render `autoDeploy` on push to `main` (after CI passes) |

The demo's cron talks to Neon **directly** (`scripts.run_ingestion`), not
through the API — so it works even when Render has spun the service down.
Personal ingestion talks to local Postgres directly, the same way — scheduled
or by hand, it never touches Render, Neon or GitHub Actions.

## Environment variables

| Var | Personal (`.env`) | Demo (Render env / GitHub secret) | Notes |
|---|---|---|---|
| `DATABASE_URL` | local Postgres, e.g. `postgresql+psycopg://tortoiseandhire:tortoiseandhire@localhost:5432/tortoiseandhire` | Neon **pooled** string | scheme must be `postgresql+psycopg://`, not bare `postgresql://`. **Never copy one instance's value into the other's config.** |
| `TORTOISEANDHIRE_API_TOKEN` | any local value | long random string, Render env only | never shipped to a client (ADR-0008); use a **different** token per instance |
| `TORTOISEANDHIRE_ENV` | `development` | `production` | picks console vs. JSON log rendering only |
| `TORTOISEANDHIRE_DEPLOYMENT` | `personal` (default) | `demo` | ADR-0006 addendum; `demo` + a localhost-shaped `DATABASE_URL` refuses to start |
| `TORTOISEANDHIRE_LOG_LEVEL` | `INFO` | `INFO` | |
| `TORTOISEANDHIRE_SOURCES_CONFIG_PATH` | default `config/sources.yml` | `config/sources.demo.yml` (set in `render.yaml` + `ingest.yml`) | which board list ingestion reads |
| `TORTOISEANDHIRE_DISCOVERY_RULESET_PATH` | default `config/discovery.yml` | default `config/discovery.yml` | shared — it's a relevance ruleset, not target companies; no personal data in it |

Full list with local defaults: `.env.example`. **Never commit a real `.env`**
(it's gitignored) and never put either instance's real `DATABASE_URL` in a
fixture, example, or commit message.

## Personal setup (do this once, on your laptop)

1. Clone to `~/Projects/TortoiseAndHire` — **not** OneDrive / iCloud Drive: macOS
   won't let the scheduled job read `~/Library/CloudStorage`. Python 3.12 venv
   **outside the repo**: `uv venv --python 3.12 ~/.venvs/tortoiseandhire && make
   install`, then `~/.venvs/tortoiseandhire/bin/pre-commit install`. Every `make`
   target runs that venv's Python itself, so `make …` works in any terminal
   without activating it. Activate it (`source
   ~/.venvs/tortoiseandhire/bin/activate`) only before `git commit` — the mypy
   and import-linter hooks run from it.
2. `cp .env.example .env` — defaults already point at the docker-compose
   Postgres below; leave `TORTOISEANDHIRE_DEPLOYMENT=personal`.
3. `make up` — starts local Postgres (docker-compose, Docker Desktop). The
   container has `restart: unless-stopped`, so it comes back whenever Docker
   Desktop starts. Have Docker Desktop open at login: its own setting
   (Settings → General) — or, if macOS refuses that ("operation is not
   permitted when registering app service"), System Settings → General →
   Login Items & Extensions → **Open at Login** → `+` → Docker, and allow
   Docker under **Allow in the Background**. The scheduled discovery job
   also starts Docker and Postgres itself before each run.
4. `make migrate && make seed` — applies migrations, inserts the `sources` rows.
5. `make run` — API on `http://localhost:8000`. Optional; ingestion doesn't
   need it running.
6. **Edit `config/sources.yml`** to the companies you're actually
   tracking — commit it if you want, it's just public board identifiers, or
   keep it local-only if you'd rather not reveal your target list.
7. Ingest whenever you want: `make ingest` (all configured sources) or
   `make ingest s=greenhouse` (one source). See "Run ingestion manually" below.

Nothing here touches Render, Neon, GitHub-hosted Postgres, or any scheduled
Actions workflow — the personal instance doesn't need any of them.

**Tests never touch the personal database.** `tests/conftest.py` repoints the
whole test process at a database whose name ends in `_test` — `TEST_DATABASE_URL`
if set, otherwise `DATABASE_URL` with `_test` appended (`tortoiseandhire` →
`tortoiseandhire_test`) — and refuses to run otherwise. The integration
fixtures create that database on first use if the server is up, so `make test`
needs nothing beyond `make up`.

### Run ingestion manually

```bash
make ingest                      # every source in config/sources.yml
make ingest s=greenhouse         # just one
python -m scripts.run_ingestion --full    # ignore the per-board watermarks: rescan everything
python -m scripts.run_ingestion --json    # machine-readable report, same data
```

**Runs are incremental per board.** `target_scans` remembers each board's last
successful fetch. Workday boards (the slow ones — they page) are read newest
first and stop at the first page with nothing new: every posting on it is already
in the database, or older than the watermark minus an hour; Greenhouse / Lever / Ashby / SimplifyJobs return
a whole board per request, so they're always read in full but unchanged rejects
aren't re-written. Reading back to the board's *own* last success means jobs
posted while the laptop was off are never skipped. Only a board that has never
been fetched successfully gets a full scan — there is no periodic re-scan, and a
new ruleset judges new postings only. `--full` re-reads everything on purpose
(a full Workday pass is ~2¼ h: ~505k open postings, 20 per request, 5 req/s).
"New since the last run" for the
apply side is simply `source_postings.created_at` after that run started.

This is `scripts/run_ingestion.py`, run directly against whatever
`DATABASE_URL` your `.env` points at (local Postgres). It tags each run
`trigger=cli` in `ingestion_runs`. The scheduled job (below) and the demo's
`ingest.yml` call the same script with `--trigger scheduled`.

### Scheduled cycle: discovery, then apply (0, 4, 8, 12, 16, 20)

`make cycle-install` (2026-12-06) is the one scheduled job: launchd starts
`scripts/scheduled_cycle.sh` **on the clock** at 0:00, 4:00, 8:00, 12:00, 16:00 and 20:00, and it
runs discovery and, **as soon as discovery is done**, the apply run - so apply always has every
posting found in the last four hours however long discovery took. The whole cycle runs under
`caffeinate`; each half keeps its own log (`ingest-*.log`, `apply-*.log`) beside `cycle-*.log`; if
discovery fails the apply run still goes ahead on what is stored. Installing it **removes** the two
separate agents (they would run the same work twice); `make cycle-status` / `cycle-run-now` /
`cycle-remove`. macOS runs a clock-time job that came due while the Mac slept as soon as it wakes
(the Mac's regular background wakes start it within about 15 minutes); it cannot be forced to wake
a closed, battery-powered Mac without an administrator `pmset` wake schedule. The old separate
agents (`make schedule-install`, `make apply-schedule-install`) still exist but should not be
installed together with the cycle.

### Scheduled discovery alone (every 4 hours)

```bash
make schedule-install    # launchd agent: every 4 h + at login; first run starts now
make schedule-status     # loaded? last exit code, tail of the latest run's log
make schedule-run-now    # an extra run right away
make schedule-remove     # uninstall
```

`make` runs these with the venv's Python, and that path is written into the agent
(`~/Library/LaunchAgents/com.tortoiseandhire.ingest.plist`). Each run is
`scripts/scheduled_ingest.sh`: start Docker Desktop if it's down (waits up to
5 min), `docker compose up -d postgres` and wait for it, then
`run_ingestion --trigger scheduled`. launchd catches up after sleep (a run
missed with the lid closed fires on wake, once) and never starts a second copy
while one is still going. A normal run takes ~12 min.

- **Logs:** `~/Library/Logs/TortoiseAndHire/ingest-<time>.log` (+ `.json`
  report), one pair per run, deleted after 14 days. `launchd.log` there only
  gets errors from before the wrapper starts.
- **Failures:** Docker not starting, Postgres not ready, or a source ending
  `failed` → a macOS notification with the log's path. A few dead boards make
  a run `partial`, which is normal and doesn't notify.
- **Repo location:** macOS doesn't let a background job read
  `~/Library/CloudStorage` (OneDrive, iCloud Drive …) — the job fails with
  `Operation not permitted` / exit 126. Keep the repo elsewhere (it lives in
  `~/Projects/TortoiseAndHire`) and re-run `make schedule-install` after moving it.
- **After `git pull` with a new migration:** `make migrate` — the scheduled
  run doesn't migrate; until then it fails and notifies.

### Add boards

```bash
make discover-boards                         # default lists -> check -> merge
make discover-boards a=--dry-run             # report only
make discover-boards a="--from my-urls.txt"  # your own careers URLs, one per line
make discover-boards a=--prune               # also drop configured boards that now 404

# Re-run monthly: a new HN thread appears on the 1st.
```

It reads the public SimplifyJobs new-grad and internship `listings.json` and the
last 6 Hacker News "Ask HN: Who is hiring?" threads (`a="--hn-threads 12"` for
more; mostly startups — HN's public Algolia API, no account), keeps
only the *board* from each apply link (the adapters then scan every posting on
that board), checks each one against the adapter's own public endpoint, and
merges the ones that answer into `config/sources.yml`. Commit the result. A
timeout or 5xx is never treated as dead — re-run another day.

## Demo setup (Render + Neon + GitHub Actions)

1. **Neon** — create a project **for the demo, separate from any personal Neon
   project you might have**. Copy the *pooled* connection string; change
   `postgresql://` → `postgresql+psycopg://`.
2. **Migrate** — from a machine with the repo:
   ```bash
   DATABASE_URL='postgresql+psycopg://…neon…' python -m alembic upgrade head
   DATABASE_URL='postgresql+psycopg://…neon…' python -m scripts.seed_sources
   ```
3. **Render** — dashboard → New → Blueprint → this repo (`render.yaml`). In the
   service's Environment tab set `DATABASE_URL` (the demo Neon string) and
   `TORTOISEANDHIRE_API_TOKEN` (a token used **only** for the demo — both are
   `sync: false`, so Render won't overwrite them from the blueprint).
   `TORTOISEANDHIRE_DEPLOYMENT=demo` and
   `TORTOISEANDHIRE_SOURCES_CONFIG_PATH=config/sources.demo.yml` are already in
   `render.yaml` as plain values. First deploy runs the build; on a paid
   instance the `preDeployCommand` re-runs migrations + seed (idempotent), on
   free it's a no-op (step 2 already covered it).
4. **GitHub** — repo Settings → Secrets and variables → Actions → add
   `DATABASE_URL` (the same demo Neon string — **never** a personal one).
   `ingest.yml`'s `schedule` trigger is enabled (once daily); without this
   secret every run fails immediately and clearly at the "Confirm DATABASE_URL
   is configured" step (see Incident response below) — that's the intended
   behavior, not a bug, until the secret exists. Once it's set, run `ingest`
   once via Actions → "Run workflow" to confirm it seeds + ingests cleanly.
   `nightly-live.yml` needs no secret and already runs on schedule.
5. `config/sources.demo.yml` is a small, fixed, checked-in board list — edit it
   only if you want to change what the demo shows; it's intentionally not tied
   to `config/sources.yml`.

## Public demo data

The demo's `jobs`/`source_postings` rows are real public postings from the
handful of companies in `config/sources.demo.yml` — that's safe to show
publicly because ingestion can only ever write those tables plus `companies`
(ADR-0011); it can never create an `applications` row. The only way personal
data could ever reach the demo database is by hand — an Excel import or an API
`PATCH` against the demo instance carrying real content. **Never do that.**
Equivalently: never restore a personal backup/export into the demo DB, and
never point the demo's `TORTOISEANDHIRE_SOURCES_CONFIG_PATH` at
`config/sources.yml`.

## Routine operations

- **Deploy a change** — merge to `main`. CI runs; on green, Render builds and
  deploys the **demo**. Watch the Render "Events" tab. The personal instance
  isn't "deployed" — pull and re-run locally.
- **Apply a migration (demo)** — it does *not* happen automatically on Render's
  free plan. After the deploy that carries a new `migrations/versions/*.py`:
  ```bash
  DATABASE_URL='…neon…' python -m alembic upgrade head
  ```
  (or the Render Shell, if the instance has one). `alembic check` in CI already
  proved the models and the migration agree — the same migrations apply
  cleanly to either database.
- **Apply a migration (personal)** — `make migrate` against your local Postgres.
- **Trigger demo ingestion now** — Actions tab → `ingest` → "Run workflow"
  (optionally type a subset of slugs).
- **Trigger personal ingestion now** — `make ingest` / `make ingest s=greenhouse`
  (in your terminal, `trigger=cli`), or `make schedule-run-now` (the scheduled
  job, right away). A run started while another holds the same source is
  `skipped` — the per-source lock.
- **Trigger ingestion via the API** — `POST /api/v1/ingestion/runs` with
  `Authorization: Bearer <token>` and body `{"plan": {"greenhouse": ["vercel"]}}`,
  against whichever instance's API you're pointed at. Safe to run alongside
  a scheduled run (per-source advisory lock).
- **Check health** — `GET /api/v1/health` (liveness), `GET /api/v1/health/ready`
  (200 / 503 on DB reachability).
- **Read metrics** — `GET /api/v1/metrics` with that instance's bearer token →
  Prometheus text (`http_requests_total`, `http_request_duration_seconds_*`,
  and the ingestion counters). Each instance's metrics are its own — the demo's
  counters never include personal-instance activity.
- **Inspect recent runs** — `GET /api/v1/ingestion/runs` (token), or query
  `ingestion_runs` / `ingestion_errors` directly, against that instance's own
  database only.
- **Check the resume chooser** (roadmap 2.2) — `make resume-report` prints
  accuracy and a confusion table on the labelled fixtures; `a=--misses` lists
  each miss with its reason; `a=--spread` also tallies how the chooser divides
  the personal `jobs` table (read-only, ~20 s). Run it after any change to
  `app/resume_choice/signals.py` and bump `RULES_VERSION`.
- **Prepare application packets** (roadmap 2.4) — `make prepare` builds a packet
  (status, resume, fit score, eligibility, reasons) for every job that has none;
  run it after ingestion. Idempotent — re-running prepares nothing twice.
  `make prepare a=--refresh` also rebuilds packets made under older rule
  versions (after a change to `app/eligibility/`, `app/resume_choice/`,
  `app/fit/` or `app/packets/`; ~3 min for the whole table). Prints counts
  only. Needs migration 0003 (`make migrate`). Not on the launchd schedule yet
  (the private folder now lives where launchd can read it, `~/.local/share/TortoiseAndHire-private`, so it could be).
- **AI calls** (roadmap 2.5) — buy credits in the Claude Console
  (platform.claude.com → Settings → Billing; start with $10–20, auto-reload
  off; credits expire a year after purchase), create a key (API Keys), and put
  it in `.env` as `TORTOISEANDHIRE_ANTHROPIC_API_KEY=sk-ant-…`. That is the
  only key the pipeline uses: it never reads `ANTHROPIC_API_KEY`, an
  `ANTHROPIC_AUTH_TOKEN`, an `ant` login profile or `ANTHROPIC_BASE_URL`, so a
  second Anthropic account on this machine (Claude Code's) is never billed;
  with no key, AI calls fail with a message naming the setting. Then
  `make llm-smoke`: it prints the key's last four characters (check it's the
  API-credits account's) and makes one tiny made-up Claude Haiku 5.5 call
  through the response cache, the spend caps and the ledger (a fraction of a
  cent; run it twice — the second answer is from the cache, free).
  `make llm-spend` shows today's / this month's spend against the caps
  (`TORTOISEANDHIRE_LLM_DAILY_CAP_USD`, default 5; `_MONTHLY_CAP_USD`, 50) in
  `TORTOISEANDHIRE_TIMEZONE`, without calling. Every call is a row in
  `llm_calls` (tokens, exact cost, outcome); prompts aren't stored, only their
  hash. When a cap is reached, calls stop with `SpendCapReached` until the next
  day / month — raise the cap in `.env` if that's deliberate. Prices live in
  `app/llm/pricing.py` with their date; update both when Anthropic's change.
- **Judge the resumes** (roadmap 2.5b) — **OFF since 2026-12-01 (2.8): on 72
  postings you labelled, it agreed with you less often than the rules' own pick
  (Haiku 55 %, Sonnet 48 %, rules 84 %), so the resume to use is the rules'
  pick and nothing uses the judge's answer; `make judge` needs `--force`.**
  When on, `make judge` lets Claude Haiku 5.5 pick the best of each packet's
  shortlisted resumes, in the queue's order, 50 packets a run
  (`a="--limit 300"`), after `make prepare`.
  `make judge a=--plan` says how many packets need a call and the most it
  could cost, without calling. Each resume's text is read on the laptop and
  its contact header removed; `make check-profile` and the start of every
  judge run show the check per resume — "NOT SENT" means that resume never
  goes to the AI (packets that need it are marked `not_sent`). Measured
  2026-11-28: about $0.0004 and 2.5 s per call, prompt caching on; of the top
  300 packets 255 need no call (the shortlist has one distinct resume — today
  `sde` and `ml` are the same file). A failed judgement is retried only with
  `a=--retry-failed`. Changing a resume or the judge's prompt re-judges on the
  next runs. Needs migration 0005 (`make migrate`).
- **Draft answers** (roadmap 2.6) — `make draft` reads up to 100 new
  Greenhouse forms (public API, a few seconds) and drafts the open questions of
  up to 10 postings (`a="--limit 25"`), in the queue's order, with the resume the
  rules picked for the posting (no judge step). `a=--plan` reads forms and says what
  drafting would cover and the most it could cost, without calling the AI.
  Each answer is drafted, fact-checked claim by claim against the resume and
  the posting, revised once if something was unsupported or too long, and
  stored as **ok**, **review** (something still unsupported — read it) or
  **failed**. Read them with `make draft a=--read` (prints every stored
  answer and what was flagged — your resume's content, so on your screen
  only). Cover letters are not drafted here: `make cover` and the scheduled run write them (3.9b).
  **Your notes** (2026-11-30): `about-me.md` in the private folder — why you
  chose the field, what you want, what you're proudest of — goes with every
  drafting call (never the judge), so answers give your reasons, not made-up
  ones; a motive in neither the resume nor the notes is flagged. `make
  check-profile` checks it for contact details; `<!-- comments -->` in it are
  never sent. After editing the notes or the prompts, `a=--redraft` redoes the
  answers made with the older ones (`a="--plan --redraft"` prices it first).
  Measured 2026-11-28 on 5 postings (9 answers): ≈ $0.06 and 23 s a posting;
  every first draft had 1–3 claims beyond the resume, and after the revision
  6 of 9 were ok. Questions on other ATSs are read when Phase 3 opens the
  form. Needs migration 0006 (`make migrate`).
- **Review queue + daily digest** (roadmap 2.7) — `make review` prints today's
  digest, serves the review page on http://127.0.0.1:8765/ (this laptop only)
  and opens it; Ctrl-C stops it. The queue is the best 1,000 jobs that are
  ready, not closed, not applied and not skipped, ranked by fit × freshness (a
  posting's weight halves every 30 days). Each job shows the resume to use (and
  the judge's reason), eligibility notes, the posting and an **Apply** link;
  each drafted answer can be edited, **Saved**, **Approved** or **Reverted to
  draft** — `make draft` never redrafts an answer you edited or approved. Then
  **Mark applied** (recorded like an Excel / API edit, `updated_via=review`) or
  **Skip** (with an optional reason); both can be undone from the Applied /
  Skipped tabs. `make review a=--digest` prints the digest only. Needs
  migration 0007 (`make migrate`). Changes need a token, made once and kept in
  the private folder (`.review-token`, readable by you only), so restarting
  `make review` doesn't break an open tab. If the page is already running,
  `make review` says so and starts nothing - use the tab you have; if an older
  copy is still running in another terminal, it names its pid and terminal so
  you can stop it (Ctrl-C there, or `kill <pid>`). If you save
  while it isn't running, the page says "Not saved - the review page is not
  running"; start it and click again. `make judge`, `make draft` and the form
  reader work in the queue's order and skip what you applied to or skipped.
- **Evaluate the resume judge** (roadmap 2.8) — `make judge-eval a="--sample 60"`
  draws the test set once (no AI; `a="--resample N"` redraws it, only while
  nothing is labelled). Every card offers all four resumes - the one you'd
  send, even if the rules' shortlist missed it - and `sde` and `ml` are
  separate choices; roles that need a resume you haven't made yet (data
  science, quant, robotics, other) have "no resume yet" buttons, are left out of
  the scoring and are counted on their own - an "Either" on a plainly data
  science / quant / robotics title counts as that too, and a real pick on a data
  science / quant title is listed for a second look (`sde` and `ml` are one file today; postings with only those two wait until
  the files differ, then re-run - no relabelling); label it on the review page's **Label
  resumes** tab (the resume you'd send, or "Either"; every click saves; the
  judge's and the rules' picks are hidden). `make judge-eval` shows progress,
  `a=--plan` the cost, `a=--run` runs Haiku and Sonnet 3× each per labelled
  posting with the cache off (≈ $2.50 for 60; mind the $5 daily cap) and prints
  agreement (where the shortlist held your pick), consistency, cost, the margin
  table, how often the shortlist left your pick out (listed) and every
  disagreement; the
  judge's reasons go to `~/.local/share/TortoiseAndHire-private/evals/`. Haiku
  stays if it is within 5 points of Sonnet and consistent on ≥ 90 %.
- **The apply worker's browser** (roadmap 3.1, 3.2) — `make apply a=--chrome` starts a
  dedicated, visible **Chrome for Testing** (a separate app from your everyday Google Chrome,
  with its own icon; installed once with `playwright install chromium` in the venv;
  profile `~/Library/Application Support/TortoiseAndHire/browser-profile`, outside the repo
  and any cloud sync; debugging port 9333 on 127.0.0.1 only) or says it's already up. Sign in
  to anything you need *in that window* (Gmail, for emailed codes) - the sign-ins persist in
  that profile, never in your everyday Chrome. The first start makes macOS ask once to let
  "Chromium" use the Keychain (it protects the saved sign-ins): choose Always Allow. The old
  Google Chrome profile (`chrome-profile`) was deleted on 2026-12-04.
  `make apply a=--fixture` fills a saved, made-up Greenhouse-style page with your
  name, email, phone and resume, reads every field back, saves a screenshot under
  `~/.local/share/TortoiseAndHire-private/apply/` and prints the audit - field names,
  sources and yes / NO checks, never a value. `a="--fixture --record --job JOB_ID"`
  also logs it as an attempt (`make apply a=--status` counts them); `a=--headless`
  runs without a window. It never submits. Nothing is done to hide that the browser
  is automated, and no CAPTCHA is handled (ADR-0014). Any program on this laptop can
  drive a Chrome that has a debugging port open, so quit that window when you're not
  using it. Needs migration 0009 (`make migrate`) for `--record`. Screenshots show
  your details: they stay in the private folder, never in the repo.
  **Human checks** (3.2): when a form shows a CAPTCHA or "verify you are human", that
  job pauses - its tab comes to the front, the dedicated Chrome's window is raised above
  your other apps (macOS asks once whether the terminal may control System Events: say
  yes), and macOS notifies you (banner + sound; the banner opens Script Editor if
  clicked, which is a macOS limit - use the raised window) -
  while other jobs carry on. Solve it in the tab; the job re-fills the form (a check can
  reload the page) and continues. Unanswered for 20 minutes it ends `needs_review`
  ("human_check: recaptcha") with its tab left open; `make apply a=--status` lists
  what is waiting on you, with the form's URL. Nothing is ever clicked for you. Try it
  by hand: `make apply a="--fixture --challenge"` (a made-up check; press the button on
  the page; `--wait-minutes N`). Notifications need *System Settings → Notifications →
  Script Editor* to be allowed, or no banner appears.
- **Fill Lever applications** (roadmap 3.3c) — `make apply a="--lever --limit 3"` fills
  the forms of the top-ranked Lever jobs whose every question is answered (see
  `make fill-report` for what isn't): one tab per job in the dedicated Chrome, every field
  written and read back, a second look at the end, the resume attached first (Lever then
  reads it into its fields; the profile's values are written after, and re-checked).
  **It never submits**: the tabs stay open for you to read and press Submit (Lever's
  hCaptcha is then yours). `a="--greenhouse --with-cover-letter"` (any ATS flag) takes only
  forms that have a cover letter box, optional ones too, so every form you read carries a letter
  (a form still waiting for its letter is skipped: `make cover` writes them first). `make cover` and the scheduled run write letters first for the forms whose only open question is the letter (a letter for a form with other gaps cannot get it filled), then the rest in rank order.
  `a="--lever --job JOB_ID"` does one; `--include-incomplete`
  fills the rest of a form that has a gap and marks it needs_review (`make apply
  a=--status` says which question). If you closed every Chrome window, the next `make apply` opens a blank tab itself (a
  Chrome with no window refuses the connection). A job already attempted is not filled again, unless you name it: `a="--lever --job JOB_ID --redo"` (a new attempt; the first stays as history). A
  human check pauses only its own tab (3.2). The first real runs are the test: watch them.
  Lever's "Current location" keeps only a suggestion it offers (it empties on blur), so the
  filler types the city like a person and picks the suggestion that names it ("New
  Brunswick, NJ, USA"); a box that offers nothing is reported as not verified.
- **Fill Greenhouse applications** (roadmap 3.4) — `make apply a="--greenhouse --limit 3"`,
  the same as Lever's: the top-ranked forms Greenhouse hosts itself (`job-boards.greenhouse.io`)
  whose every question is answered, one tab each, every field read back, tabs left open, you
  press Submit. The page's own city and self-identification boxes are filled from the profile
  when the form has them, and so are its Employment and Education sections: all three jobs
  and the two most recent schools (more entries are made with the page's "add another").
  `--job ID [--redo]` and `--include-incomplete` work as for Lever.
  A Greenhouse form's **demographic-questions section** can hold any question - one posting
  asked "legally authorized to work in the United States?" and "require sponsorship?" (both
  required) there - and the page shows them, so the form reader reads that section too; a form
  read by an older reader (`application_forms.reader_version`, migration 0011) is read again,
  best-ranked first, by the same step that reads new forms (`make draft`, or a scheduled
  run). A dropdown option written "X & Y" is the same as "X and Y" when picking and checking.
  Greenhouse's reCAPTCHA and emailed code come at Submit: yours for now (the emailed code is
  read for the worker only under `--auto-submit`, see Submitting).
- **Run the apply worker on a schedule** (roadmap 3.7) — `make apply-schedule-install`
  (defaults `a="--hours 0-23 --every 4"`: six runs a day, at 0, 4, 8, 12, 16 and 20 by your
  Mac's clock; not at login; a slot missed while the Mac slept runs once on wake). Each run, under
  `caffeinate -d -u -i -s` (no idle sleep, and the display is switched on and kept on - with it off Chrome paints nothing and every screenshot times out, as at 4 AM on 2026-12-09; a closed lid still sleeps the Mac), in order:
  1. captures the confirmation pages of forms you submitted since (that counts clean runs);
  2. **prepares** - scores the postings discovery found since the last run (free; without this a
     better posting found this afternoon is never in the queue), reads the forms of new
     postings (free) and **drafts the open questions** of the best-ranked ones with the AI,
     20 postings a run at most. The spend stops at the AI client's own caps ($5 a day, $50 a
     month, `make llm-spend`), not at a number in the schedule; no API key -> drafting is
     skipped and the summary says so. You never need to run `make draft` yourself again;
  3. **closes the forms left open over 24 hours** (six runs back; `--stale-hours 24`, 0 turns it
     off): a form I never got to must not hold a place, or a few days away would stop the
     worker. First the confirmations are collected, so a form you did submit is recorded, never
     retried; every other waiting tab (filled, or needing you) older than that is closed and its
     attempt marked "not submitted: reset by me", so the job is tried again later and no failure
     is counted against it. The summary says how many were closed;
  4. then stops filling if 50 filled forms already wait for your Submit (each is a tab);
  5. fills the **20 best-ranked forms across all ATSs** (ranked by fit x freshness, forms still
     waiting on an answer are skipped) - **20 a run, six runs a day: 120 at most**. The day's
     budget is split, so an early run can't use it up on weaker forms before better postings
     are found later in the day (a run that finds fewer than 20 doesn't pass the rest on).
     There is no limit per company. Submit is pressed only for an ATS that has earned
     auto-submit (20 clean runs); every other form is filled and left open for you;
  6. sends **one notification** ("20 form(s) filled - press Submit; drafted 6 posting(s)
     ($0.41); ..."), none when nothing happened.
  The browser is started in the background (no focus stolen) and left running; a human check
  waits 10 minutes, then the job goes to review with its tab left open. A failing step (drafting,
  scoring) doesn't stop the run. `make apply-schedule-status` / `-run-now` / `-remove`;
  **`make apply-schedule-check`** runs one pass in a temporary launchd agent that fills nothing
  and spends nothing - use it after any change to prove launchd can still read the private folder
  and reach everything. Logs: `~/Library/Logs/TortoiseAndHire/apply-*.log` (counts and job
  labels only). Discovery has its own agent (every 4 h), so a posting is considered by the first
  apply run after it was found. `scripts.scheduled_apply --per-run 20 --max-open 50 --stale-hours 24` are the
  numbers; "chosen hours" and these are my defaults - change them by installing again.
  *Why the private folder moved:* macOS blocks scheduled jobs from `~/Documents` (3.7); it now
  lives at `~/.local/share/TortoiseAndHire-private` (still outside the repo and any cloud sync), and
  `~/Documents/TortoiseAndHire-private` is a symlink to it, so dropping a re-exported resume
  there still works. Giving Python Full Disk Access instead would have let any script run by
  that Python read everything.
- **Get signed in at a Workday employer** (roadmap 3.8b) — `make apply a="--workday-account JOB_ID"`:
  opens that job's apply page in the dedicated browser and settles the account there - signs in
  with the password in your Keychain, or creates the account with your profile email and a
  random password (saved in the Keychain *first*; service "TortoiseAndHire", account
  `<tenant>/<site>`), then verifies it from Workday's emailed link in the Gmail tab (Workday's own
  sender only; nothing else in the mailbox is read). It prints statuses only. The tab stays open:
  signed in, or on whatever stopped it (a human check, an account that already exists for that
  email - mine to sort out, a link it couldn't find): you get a notification. A password Workday
  refuses is never replaced. Read a password in the Keychain app (search "TortoiseAndHire").
- **Cover letters** (roadmap 3.9) — `make cover` writes a cover letter for the best-ranked jobs whose
  form has a cover letter box (3 by default; `a="--limit 20"`, `a="--job JOB_ID"`). The letter is
  your own approved sentences with blanks, in **`cover-letter.yml` in your private folder** (it says
  where you have worked, so it is never in the repo; `a=--init-template` starts one from a fictional
  example, and the file is checked when it is read). The model fills a few short blanks (what the
  company does, the sector, a product) after a web search about
  the company, and never sees your resume, notes, name or contact details. Code checks every blank and
  the finished letter, asking again with what was wrong (up to three tries); one that still fails is
  kept as `review` and is never sent. About 2-3 cents a letter. `a=--show` prints this run's
  finished letters (with your letterhead, added here on the laptop) for you to read, `a=--read`
  every usable letter, `a=--plan` what still needs one (no AI), `a=--redraft` redoes letters written
  under an older version (change `version` in your file after editing it), `a=--retry-review` tries
  again the ones that did not pass. The template, the voice and the checks:
  `docs/reference/cover-letter-template.md`.
  **In the forms (3.9b):** every cover letter box - required or optional, on every ATS - gets the
  job's letter: pasted as text where the box takes text, and **printed to a one-page PDF**
  (`<Your Name> Cover Letter.pdf`, in `cover-letters/<job id>/` in your private folder) where it is
  a file field. A form that has such a box **waits for its letter**: the scheduled run writes the
  letters of the 25 best-ranked waiting forms (after the drafts, before filling; the same $5/day
  cap) and `make apply` uses the ones already written (run `make cover` first). A letter that failed
  its checks is never sent: an optional box stays empty and the form is filled without it, a
  required box is left for you. If a PDF cannot be made (or is not one page) that box is left for you
  with the reason. The old answer drafter no longer writes cover letters (`make draft` has no
  `--cover-letters`). The review page shows each job's letter under its card.
  **Reading letters before they go out:** the first 10 forms that carry a letter (`TORTOISEANDHIRE_
  LETTER_FORMS_TO_CHECK`, 0 = no check) are filled and **left open for your Submit** even where
  auto-submit is earned; once you have submitted 10 such forms yourself (`make apply a=--confirm`
  records them) they go like any other. `make cover a=--waiting` prints the letters of the forms
  waiting for your Submit right now (with your letterhead), `a=--read` every usable letter; the same
  letter is the PDF in `cover-letters/<job id>/` and what the open tab shows as attached. `make
  apply` says how many it left for you for this reason.
  **Out-of-date letters:** a letter is redone only when a form is about to use it - the scheduled
  run first redoes the stale letters of the next 40 forms that are complete and carry one (a
  wording or research change makes older letters stale), then writes the missing ones;
  `make cover a=--ready` does the same by hand. Letters of forms that are not ready, or cancelled,
  are left alone.
  **AI spend cap:** `TORTOISEANDHIRE_LLM_DAILY_CAP_USD` ($5 a day) and the monthly one ($50) stop
  every AI call. For one day only, `TORTOISEANDHIRE_LLM_DAILY_CAP_EXTRA_USD` adds to the daily cap on
  the date in `TORTOISEANDHIRE_LLM_DAILY_CAP_EXTRA_FOR` (`2026-12-06`) and on no other day, so it
  expires by itself. Cover letters cost one small call per company (the company's blanks are
  answered once and reused by all its jobs), plus about a cent per web search the first time a
  company is looked up.
- **Fill Ashby applications** (roadmap 3.5) — `make apply a="--ashby --limit 3"`, the same
  as Greenhouse's: forms are read ahead by `make draft` (it reads Ashby's too; `a="--plan"`
  reads and plans without calling the AI), the top-ranked ones whose every question is
  answered are filled in the dedicated Chrome, one tab each, every field read back, tabs
  left open, you press Submit. Education History gets your two most recent schools. Ashby's
  invisible reCAPTCHA is checked at Submit: yours for now.
- **Submitting** (roadmap 3.6) — fill-and-stop stays the way until an ATS has **20 clean
  runs**. Press Submit on a filled tab yourself, then `make apply a=--confirm`: it finds the
  tabs that are now confirmation pages, screenshots them, marks the job applied and counts the
  run - *clean* if the form had filled and verified at once, *edited* if it had been waiting on
  you. Every confirmation page is accounted for, from any run: a tab whose attempt had failed
  (the worker could not press Submit, you did) is still recorded as yours; a tab for a job that
  had already gone out under another attempt is printed as **duplicate, discarded** - not
  counted, tab closed. **Workday** forms are also found when the tab has gone to the sign-in page (the session timed out
  while the form waited): the tab's address still says `jobTasks/completed/application`, and the employer's emailed
  receipt ("Thank you for applying", from Workday's own sender, the last day's) is matched to the job by its subject - the
  company and most of the title; a receipt that names no job or fits two is left alone. A Workday tab that **lost its name** when the page reloaded after Submit (it then carries no `tah:` tag) is matched by its page instead: on `jobTasks/completed/application`, with the job's requisition number or title in its "My Applications" list, and exactly one waiting job at that employer fits (2026-12-18); none or two is left alone. A scheduled run does this check at its **end**. The Gmail tab is never left changed: a message the worker opens (a code, a verification link) is marked unread again, and a message I had already read stays read. A run that fills a job again
  closes that job's earlier tab first, so only one copy of a form is ever open. If a submitted form had a wrong field although it verified, `make apply a="--flag
  JOB_ID"` takes it out of the count. A form you read and closed without submitting (not the
  role you want): `make apply a="--skip JOB_ID --reason ..."` - the job leaves the queue for
  good (undo with "unskip" on the review page's skipped list) and its waiting attempt becomes
  `skipped`, so it stops counting as a form waiting for your Submit. A closed tab with no
  `--skip` stays "filled" but no longer counts as waiting: "open forms waiting for you" (and
  the limit on how many a run leaves open) counts the tabs open in the dedicated Chrome, and
  falls back to the forms filled in the last 48 hours only when the browser can't be reached. `make apply a=--status` shows each ATS's clean runs.
  **A run that has nothing complete to fill says so** (2026-12-08): its summary and notification
  read "nothing ready to submit: N form(s) wait on a question I can't answer - most often '...'"
  and it fills the two best of those forms as far as they go, left open as needing you, so the
  questions that block the queue are in front of you. `make fill-report` lists them all.
  **A company not to apply to until a date** (a limit such as OpenAI's five applications per 180
  days): `python -m scripts.hold OpenAI --until 2027-02-01 --reason "..."` - every queue (judge,
  form reader, drafter, apply run) leaves that company's jobs alone until the day, new postings
  included; `python -m scripts.hold --list` shows the holds in force, `... OpenAI --release` lifts it.
  Once an ATS is at 20, `make apply a="--greenhouse --auto-submit --limit 3"` fills and
  presses Submit by itself on forms where every field verified (otherwise it only fills),
  waits for the confirmation page, and stops at today's cap (`AUTOSUBMIT_DAILY_CAP`, default
  120 = six scheduled runs of 20; no limit per company). Before that it refuses and says how far along the ATS is. A CAPTCHA
  pauses the job for you.

  **Discovery has a time limit** (`TORTOISEANDHIRE_DISCOVERY_MINUTES`, default 45; normal is 11-15):
  boards not started by then wait for the next run - their watermark is untouched, so nothing is
  lost - and the discovery log shows `not_reached=N`. Wall-clock, so a sleeping Mac counts. Why:
  on 2026-12-09 a cycle started on a battery dark wake, the Mac went back to sleep within seconds
  (`caffeinate -s` only holds on power) and discovery crawled through the 10-15 minute maintenance
  wakes for nine hours, so the 8 PM and 12 AM cycles never started. Plugged in, or with the display
  held on (`-u -d`), a run is awake throughout.

  **The emailed security code** (Greenhouse asks for one after Submit: eight boxes, then a
  second Submit): sign in to Gmail once, in the dedicated Chrome (the same window the worker
  fills in). After Submit the worker opens a Gmail tab there, searches **only the ATS's own
  sender** (`greenhouse-mail.io`, `greenhouse.io`) for the **new** email about **this company**
  (mail already there when Submit was pressed is never used), reads the code after the colon,
  types one character to a box and presses Submit again. It reads nothing else in the mailbox;
  the code and the text are not stored or logged. Not signed in, no email within two
  minutes, no code in it or a code the page refuses (tried once with a fresh email) -> the job
  pauses and notifies you, who type it. While it waits for an email the other jobs hold still.
- **What the filler would do with the forms already read** (roadmap 3.3b) — `make
  fill-report` (`a="--ats lever --top 40"`) runs the answer mapper over every stored
  form of a job you may still apply to and prints how many questions it would fill, leave
  blank, or can't answer, plus the *employer's question text* behind each "can't answer".
  Nothing is written or sent. Two ways to clear a reason: fill the profile field it names,
  or add a `standing_answers` entry to `profile.yml` — a recurring question and your answer
  in your own words, e.g. `- {matches: "ai notetaker", answer: "Yes, I consent"}` (matched
  as a substring of the question; for a choice the answer must equal or start an option;
  for "check all that apply" separate several with `;`). Consents are answered by rule
  where you've said how (processing your application data = yes; selling/sharing it or
  phone/text contact = no, or yes where the form has no "no"; "I certify my answers are
  true", "are you 18+" and "final internship?" (internships) = yes; optional = left unchecked) and otherwise only this way, never
  guessed. A standing answer may also carry a `choice` - the options that say it, best first,
  separated by `;` (a list takes the first one present, a multi-select every one present) -
  for a question whose options your sentence can't be. `work_authorization.require_h1b_petition` answers a question that asks the employer to *start
  an immigration case / file a petition (for example H-1B)* - "No" (what you need is the
  employer behind your OPT / CPT); a question that offers OPT / CPT, or asks about visa or
  employment-authorization sponsorship in general, is answered by the fields above; with no
  stored answer it goes to review, never inferred. `City and State` gets "City, ST", a plain
  City box just the city. "How did you hear about this job?" is **LinkedIn** whenever the form
  has it, else Indeed, Handshake, the generic job-board / careers-page wordings, "Other", and
  last any option that isn't a person or an occasion (never a referral, event or recruiter); a
  free-text box gets "LinkedIn"; `logistics.how_heard` in the profile overrides all of this.
  Greenhouse draws some multi-selects as a group of ticks (a fieldset) rather than a dropdown;
  the filler ticks exactly the wanted boxes there too. `work_authorization.status_note` is the sentence written into a box that asks you to
  explain your work authorization or sponsorship need. `embargoed_country_ties` answers the "national, citizen or permanent resident
  of Cuba, Iran, North Korea, Syria ..." question (yes only if it names your own country).
- **Check the fit score** (roadmap 2.3) — `make fit-report` scores every
  stored job against the private profile (~2.5 min, read-only) and prints bands,
  per-dimension spread, the top / bottom titles and a ranking-stability check.
  Titles, points and counts only — no skill names. Run it after changing
  `app/fit/` and bump its `RULES_VERSION`.
- **Rotate an API token** — change `TORTOISEANDHIRE_API_TOKEN` (Render env for
  the demo, `.env` for personal) → the demo redeploys; personal just needs a
  restart. No client holds the old one, so nothing else to update.

## How failure notification works

A failed **scheduled** GitHub Actions run (`ingest.yml`'s daily cron, or
`nightly-live.yml`) triggers GitHub's own default notification to whoever owns
or watches the repo (typically an email + the red X in the Actions tab) — no
extra webhook, paging service, or code is involved. `ingest.yml` exits
non-zero on any source ending `failed`, or immediately (via the "Confirm
DATABASE_URL is configured" step, and via the `Settings` startup guard on the
demo-vs-localhost combination) on a missing/misconfigured secret — either way
the run shows red, which is what drives the notification. That is the demo.

The **personal** scheduled run notifies on the laptop itself: a macOS
notification (with the log's path) when Docker or Postgres won't start, or a
source ends `failed`. Nothing is sent anywhere else. `make schedule-status`
shows the last exit code and the tail of the latest log.

## Incident response

| Symptom | First checks | Fix |
|---|---|---|
| Demo API returns 5xx / won't start | Render logs; `GET /health/ready` | Bad env var (usually `DATABASE_URL` scheme, or `TORTOISEANDHIRE_DEPLOYMENT=demo` pointed at a local-shaped URL — `Settings` now refuses to start in that case, with a named error) or a Neon outage → correct + redeploy. Bad deploy → redeploy the previous commit from Render, or `git revert` + push. |
| Demo `GET /health/ready` = 503 but process up | Neon status; the `DATABASE_URL` value | Neon paused/over quota, or a wrong string. Render keeps traffic off a 503 instance. |
| Demo `ingest` workflow red | the run's log — which step, which source, `status: failed` and `error_summary` | Adapter breakage (see `nightly-live`) → fix the adapter. Transient (`SourceUnavailable`) → it retried; re-run the workflow. `IngestionSetupError` → sources not seeded → run `scripts.seed_sources` against the demo DB. Fails in ~1s at "Confirm DATABASE_URL is configured" or as a `Settings` validation error → the `DATABASE_URL` secret is missing/wrong; see Demo setup step 4. This must always fail loudly, never silently succeed — if it's ever green without having actually ingested, that's a bug in the workflow, not expected behavior. |
| `nightly-live` red | which board, the assertion | A board changed its JSON shape → update the adapter + its fixtures; unit tests stay green until you do. |
| Ingestion silently doing nothing | the right `sources.yml`/`sources.demo.yml` has real tokens; `ingestion_runs` for recent rows | Empty/placeholder config, or every posting filtered (`filtered_out` high) → tune `config/discovery.yml` and bump its `version`. |
| Need to undo a migration | — | `DATABASE_URL='…' python -m alembic downgrade -1` against that instance's own database (same out-of-band path it went up). CI's `downgrade base`/`upgrade head` round-trip means every revision is reversible on either database. |
| Suspected bad data from one run | that run's `id` in `ingestion_runs`; `source_postings.last_run_id` | Jobs are never deleted (`status` → `closed`); re-run ingestion — it's idempotent (ADR-0002), so a clean re-scan converges. Applies independently per instance; there's no cross-instance cleanup because there's no cross-instance data. |

## Not monitored (deliberately)

No paging, no external uptime check, no log aggregator, no APM, on either
instance. It's a personal tool with a portfolio demo attached: the signals are
the two workflow badges, `GET /metrics`, and each instance's own
`ingestion_runs` table. Add more when it hurts, not before.

**Workday free-text drafting (2026-12-20):** on by default, but it spends nothing until 20 Workday forms have been submitted clean, and then only on a step whose free-text questions are the only thing left open (the log says `workday.drafter_waiting` while it is not earned). `TORTOISEANDHIRE_WORKDAY_DRAFT=false` switches it off. A drafted answer that declines or talks about its writer ("I cannot name one ... so I will not pretend") is never used: it waits for me.

**Workday auto-submit (3.8e, 2026-12-29):** a Workday form that reaches Review completely filled is submitted by the worker (Workday has its 20 clean runs; the day's cap still applies), and its tab is closed once the confirmation page came. A form that holds a **drafted free-text answer** is *not* sent: it is filled and left open, tagged, for me to read and press Submit - until I decide it works well and set `TORTOISEANDHIRE_WORKDAY_SUBMIT_DRAFTED=true`. `TORTOISEANDHIRE_WORKDAY_SUBMIT=false` goes back to fill-and-stop for every Workday form. A Submit that is followed by no confirmation page marks the form `needs_review` (tab left open, the page's complaint in the reason); `make apply a=--confirm` still finds it if it did go through. The summary says "N submitted" and, for the held ones, "hold a drafted answer to read first".
