# Working on TortoiseAndHire — start here

TortoiseAndHire finds new-grad / intern software, ML, CV and research postings
on Greenhouse, Lever, Ashby, Workday and the SimplifyJobs lists. It is being
extended into a personal auto-apply pipeline that runs **only on this laptop**.

**Before doing anything, read [`docs/roadmap.md`](docs/roadmap.md).** It is the
to-do list: what's done (✓), the next step, open decisions, and follow-ups.
The *why* behind the fixed choices is
[ADR-0014](docs/adr/0014-auto-apply-scope-topology-and-limits.md). How to operate
it is [`docs/runbook.md`](docs/runbook.md); the code's shape is
[`docs/architecture.md`](docs/architecture.md).

## Where things are

| What | Where |
|---|---|
| Repo | `~/Projects/TortoiseAndHire` — **not** OneDrive (macOS blocks launchd jobs from reading `~/Library/CloudStorage`) |
| Python | venv `~/.venvs/tortoiseandhire` (3.12, made by `uv`, **has no pip**). The system `python3` / `pip` are 3.9 — wrong. Reinstall: `uv pip install --python ~/.venvs/tortoiseandhire/bin/python --no-deps -e .` |
| Database | Docker Compose service `postgres`, data in the named volume `tortoiseandhire_tortoiseandhire-postgres-data` (not in the repo). `docker compose exec -T postgres psql -U tortoiseandhire -d tortoiseandhire` |
| Tests' database | always a `*_test` database, auto-created; tests can never touch the personal one |
| Personal data | `~/.local/share/TortoiseAndHire-private/` (`profile.yml`, `resumes/`, `cover-letter.yml`) — outside the repo. Moved out of `~/Documents` on 2026-12-04 because macOS blocks launchd jobs from reading it; `~/Documents/TortoiseAndHire-private` is a symlink to it. `make check-profile` validates it without printing values |
| Scheduled cycle | launchd agent `com.tortoiseandhire.cycle` (2026-12-06), **on the clock at 0, 4, 8, 12, 16, 20**: discovery first, then - when it is done - the apply run (3.7; Workday jobs after the others, 3.8d - submitted by the worker when completely filled, except a form with a drafted free-text answer, which is left for me, 3.8e (2026-12-29)); `make cycle-install` / `cycle-status` / `cycle-run-now` / `cycle-remove`; `make apply-schedule-check` tests the apply half; logs `cycle-*.log` (and `ingest-*`, `apply-*`) in `~/Library/Logs/TortoiseAndHire/`. It replaced the two separate agents (`.ingest`, `.apply`): an "every 4 h" timer does not count the time the Mac sleeps, so discovery went a whole day without firing |
| Secrets | `.env` (git-ignored — never commit it) |

**If the repo folder is ever moved or renamed:** re-run
`uv pip install --python ~/.venvs/tortoiseandhire/bin/python --no-deps -e .` and
`make cycle-install` from the new location (both store the absolute path),
then update the paths in this file, `README.md` and `docs/runbook.md`.

## How work is delivered

- One branch per roadmap phase (`phase-2`, …), **one commit per step**, the step
  ticked ✓ in `docs/roadmap.md` in the same commit. Merge to `main` (fast-forward)
  only when the whole phase is done.
- Every commit is green: `ruff check`, `ruff format --check`, `mypy` (strict),
  `lint-imports`, `pytest -m 'not live'` with Postgres up (so integration tests
  run, not skip). **Activate the venv before `git commit`** — the pre-commit
  mypy / import-linter hooks need it.
- Layer rules in `docs/architecture.md` §3 are enforced by import-linter; a new
  package gets its contract in the commit that creates it. Update
  `architecture.md` in the commit that changes the shape it describes.
- **Never push unless the user says so.** Pushing `main` redeploys the public
  demo on Render.

## Rules that don't change

- Personal data never goes into the repo, logs (field names only, never values),
  test fixtures, or any cloud service/database. **Two exceptions only:** the AI
  provider's API (Anthropic, the pipeline's own key) receives the resume chosen
  for that job with name / contact details removed first; and employers' own
  application forms receive what they ask for. Drafting calls (never the judge)
  may also send my own notes, `about-me.md` (2026-11-30). `profile.yml` is never sent to the AI. The `no-personal-data` hook
  guards the repo. (ADR-0014 addenda, 2026-11-28 and 2026-11-30.)
- No CAPTCHA solving or automated clicking, no fingerprint spoofing or stealth.
  A challenge pauses that job and notifies the user; timeout → review queue.
- Work-authorization / sponsorship / demographic answers come verbatim from
  `profile.yml`; anything that doesn't map clearly → review. Never inferred.
- No invented facts: drafted answers use only the resume chosen for that job
  (never the master resume — too long to send) and `about-me.md`; form facts
  only the profile. Cover letters (3.9) may state facts about a company only from the web pages a search cited for it (checked in code) or the posting; never the applicant's name or contact details in an AI call.
- **Start date never filters a job out.** Apply everywhere — big and small
  companies; no company or industry targeting.
- Discovery fetches only what's new since each board's last successful run.
  **No full re-scans, no long "safety check" runs** without asking first
  (a full Workday pass takes over 2 hours). A new ruleset judges new postings only.
- Wellfound and LinkedIn are deliberately not sources (scraping forbidden).
