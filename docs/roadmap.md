# Roadmap: from discovery to auto-apply

**Status:** agreed 2026-11-26. The *why* behind the locked choices is
[ADR-0014](adr/0014-auto-apply-scope-topology-and-limits.md); this file is the
*what and in which order*. Tick a step off in the same commit that finishes it.

## Where we are *(update this block whenever a step finishes)*

- **Done:** Phase 0 and Phase 1 (2026-11-26). Both are merged into local `main`,
  which is **not pushed** — pushing `main` redeploys the public demo, so it waits
  for an explicit go-ahead. Discovery now runs on its own every 4 hours (≈12 min
  per run).
- **Phase 2 — done** (2026-12-02; branch `phase-2` is pushed and merged into local
  `main`, which is still not pushed). 2.1–2.5b: every stored
  job has a packet (`make prepare`: 6,601 ready, 977 skipped, 1,146 blocked),
  the AI port is in place (Claude Sonnet 5.5 + Haiku 5.5, $50 a month cap), and
  the resume judge has run on the top 300 packets (`make judge`; 1,137 of the
  6,601 ready packets need a call, ≈ $0.45 for all of them).
- **2.6 done** (2026-11-28): 200 Greenhouse forms read; 5 postings drafted
  (6 answers ok, 3 for review — `make draft a=--read`). 38 more postings with
  questions are ready to draft (≈ $2.20; `make draft a="--fetch 0 --limit 40"`).
- **2.6 follow-on** (2026-11-30): all 43 postings drafted (44 answers ok, 24
  review); most review flags are motives and lessons the model made up.
  **2.6b done** (2026-12-01): my notes (`about-me.md`, ≈ 6,200 tokens) go to the
  drafter and the fact-check; all 43 postings redrafted with them: 55 answers
  ok, 13 review (was 44 / 24), $2.44 ≈ $0.057 a posting. The stored drafts are
  prompt version .e; .f (past "firsts" allowed again) is picked up by the next
  `make draft a="--fetch 0 --redraft"`.
- **2.7 done** (2026-12-01): `make review` — the review page on this laptop:
  digest, the best 1,000 jobs by fit × freshness, answers to edit / approve,
  apply links, applied / skip.
- Since 2026-12-01 the judge, the form reader and the drafter work in the
  queue's order (fit × freshness) and skip jobs I applied to or skipped, or
  that closed. When the pipeline is built, applying starts from freshly
  fetched jobs rather than this backlog (my plan, 2026-12-01).
- **2.8 done — and the judge failed it** (2026-12-01; 72 labelled postings, 59
  judged, 47 where my pick was a resume that exists and was on the shortlist;
  Haiku and Sonnet 3 runs each, cache off, $1.34): **Haiku agrees with me 55 %
  (consistent on 52 %), Sonnet 48 % (consistent on 86 %); the rules' own pick
  agrees 84 % on the same postings.** Neither passes (Haiku needs ≥ 90 % consistency), and Sonnet is
  worse than the rules, so "move to Sonnet" is no fix. Cause: the judge scores
  keyword overlap — its two scores on a software role were 62 and 65 — and
  leans to the resume that covers a few more skills (`cv`: it picked `cv` for 49
  of the 54 Sonnet runs where I'd send `sde`), while I choose by the kind of
  role. Keeping the rules' pick unless the judge leads by ≥ 10 points scores 86–87 %
  vs the rules' 84 %: it changes the pick in only 8–10 of 132 runs, fixing 6 and breaking
  2–4 — a hint, on a handful of postings, that a high-confidence override might help,
  too few to act on. Counting "Either" as always right moves all three up together
  (Haiku 65 %, Sonnet 60 %, rules 88 %): it doesn't explain the gap. The shortlist held my
  pick on 52 of 56 (93 %). **Decided 2026-12-01: use the rules' pick; the judge is
  off** (`app/resume_choice/policy.py`, `USE_JUDGE = False`) — the review page and
  drafting use the rules' pick (it had differed on 90 judged packets), drafting
  no longer waits for a judgement, `make judge` needs `--force`. Full results with the judge's
  reasons: `~/Documents/TortoiseAndHire-private/evals/`. The 13 `sde`+`ml`
  postings count once the files differ (re-run, no relabelling).
- **2.2 rules retuned** (2026-12-02, `2026-12-02.c`): research engineer,
  "software … vision" and "research … vision" titles go by the job description;
  on my labels the pick is right 100 % (was 80 %; tuned on them, so optimistic).
  Research engineers stay hard to call by keywords (follow-ups).
  (Whether Haiku was a good enough judge: measured in **2.8** — no.)
- **Phase 3 in progress** (branch `phase-3`): **3.1 done** (2026-12-02) — the
  browser harness: `make apply a=--chrome` starts a dedicated, visible Chrome
  (its own profile, debugging port on 127.0.0.1); `a=--fixture` fills a saved
  Greenhouse-style form with my details, reads every field back and saves
  screenshots, never submitting. **Next: 3.2**, human-check handling.
- **Deferred:** per-application tailoring (4.2), as likely too expensive.
- **Then:** the remaining open decisions are needed only at the step named
  next to each — don't ask them all up front.
- Small leftovers that don't block anything are under *Follow-ups* at the end.

**Goal:** the personal instance finds relevant postings every 4 hours, picks the
right resume, drafts answers, and fills + submits applications from a browser on
my laptop — around 60+ a day — with my own time limited to the occasional
"I'm not a robot" click and a short review queue. Every application is logged
with what was sent, so callback rates can be measured per resume / source.

## How the work is delivered

- **One branch per phase** (`phase-0`, `phase-1`, …), **one commit per step**.
  A branch is merged to `main` only when the whole phase is done.
- **Every commit passes every check:** `ruff` + `ruff format --check`, `mypy`
  (strict), `lint-imports`, and `pytest -m 'not live'` — with Postgres up, so
  the integration tests run instead of skipping.
- New code follows the existing layer rules (`docs/architecture.md` §3); each new
  package gets an import-linter contract in the same commit that creates it.
- Tests never contain real personal data — fixtures are made up.
- `docs/architecture.md` is updated in the commit that changes the shape it
  describes (ADR-0001 practice).

## Where things run (ADR-0014)

| Piece | Where |
|---|---|
| Postgres (jobs, applications, attempts) | Laptop only — never a cloud database |
| Discovery, every 4h | Laptop, macOS `launchd` (catches up after sleep) |
| Preparing applications (resume choice, AI-drafted answers) | Laptop |
| Filling + submitting | Laptop, a dedicated visible Chrome profile driven over CDP |
| Profile + resumes | `~/Documents/TortoiseAndHire-private/` — outside the repo and OneDrive |
| GitHub Actions | CI + the public demo only (unchanged) |

## Phase 0 — groundwork *(branch `phase-0`)*

| # | Step | Done when |
|---|---|---|
| 0.1 ✓ | Commit the pending personal/demo environment split | committed, all checks green |
| 0.2 ✓ | Personal-data guard: `.gitignore` + `no-personal-data` pre-commit hook | a test file under `resumes/`, a `profile.yml`, a `.pdf` are all rejected |
| 0.3 ✓ | This roadmap + ADR-0014 | committed |
| 0.4 ✓ | `app/profile/`: typed loader for `profile.yml` (pure, import-linter contract), `TORTOISEANDHIRE_PRIVATE_DIR` setting, `scripts/check_profile.py` that reports unknown (`___`) fields and missing resume files **without printing any values** | unit tests on a made-up profile; `check_profile` passes on the real one |

**Needs from me:** nothing further — profile and resumes are in place.

## Phase 1 — discovery in production on the laptop *(branch `phase-1`)*

| # | Step | Done when |
|---|---|---|
| 1.1 ✓ | Local Postgres that's always up: Docker Desktop, `restart: unless-stopped`, `make migrate && make seed`; tests forced onto a `*_test` database (auto-created) so they can never touch the personal one | integration tests run (not skip) and pass; personal DB untouched |
| 1.2 ✓ | Relevance ruleset `2026-11-26.a`: CV / research / missing engineering titles; US locations recognised without the country name (`match_us_states`); "Member of Technical Staff" no longer read as seniority. Measured on 769 live postings: 5 → 40 kept (ADR-0009 addendum). **No start-date rule, ever.** | unit tests for every new title / location case; version bumped |
| 1.3 ✓ | Board expansion: `scripts/discover_boards.py` (`make discover-boards`) takes the board out of every apply link in the public SimplifyJobs new-grad + internship lists, checks each against its adapter's endpoint, merges the live ones into `config/sources.yml`. Workday tenants come out of the same links — no hand curation. Result: 5 → 3,425 boards (787 Greenhouse, 301 Lever, 713 Ashby, 1,623 Workday), every one answering | hundreds of boards, every one returning 200 |
| 1.4 ✓ | Ingestion at that scale: **one board failing never fails the source** — each board is fetched on its own (own retries, 8 at a time) and a dead one is a single `fetch` error row, the run `partial`; `failed` only if every board failed. The four sources run side by side. Workday skips the detail call for titles the ruleset already rejects; per-tenant cap 300 → 2,000. Rejected postings store their payload once (ADR-0009 addendum b). Logs go to stderr so `--json` stays parseable. Measured on the laptop: a full run is 40 min (Workday is the long pole at its 5 req/s politeness limit; the other three finish in under 8), 243k postings fetched → 5,081 jobs; a second run inserts nothing (0 new, 1 updated) | a full run finishes well inside 4h |
| 1.5a ✓ | **Startups via Hacker News**: `discover_boards` also reads the last 6 "Ask HN: Who is hiring?" threads (HN's public Algolia API) — +107 boards, 3,531 total. Wellfound (no API, scraping forbidden) and LinkedIn (scraping forbidden, risks my account) are deliberately not sources | new boards merged, all answering |
| 1.5b ✓ | **Postings off the four ATSs** (Google, Meta, Apple, Amazon, Microsoft, TikTok, Tesla, Waymo, Qualcomm, and smaller companies on SmartRecruiters / Workable / iCIMS / Oracle …): a `simplify` source that reads the SimplifyJobs lists and keeps only active postings whose link is *not* a Greenhouse / Lever / Ashby / Workday board — those arrive from the boards directly, so one job is never ingested twice. Title + location only (the lists carry no description). They get prepared packets but no autofill (their own sites and accounts) → review queue with the link. Google counts at most 3 applications per 30 days, so its jobs need ranking, not volume. Measured: 1,341 jobs (TikTok/ByteDance, Meta, Tesla, Amazon, Microsoft, Apple, …) in 10 s; a re-run inserts 0 (ADR-0015) | each off-ATS posting lands exactly once; re-runs insert nothing new |
| 1.5b+ ✓ | Ruleset `2026-11-26.b`: research / data-science / AI-ML internships, robotics software, application-developer titles; 675 ledger rejects now pass the title gate (ADR-0009 addendum c) | tests for the new keeps and the near-misses |
| 1.5c ✓ | **"New since the last successful run"** per board instead of a fixed time window (a window loses everything posted while the laptop is off; Greenhouse / Lever / Ashby can't filter by date anyway). `target_scans` keeps each board's last success; Workday reads newest-first and stops at the first page with nothing new — every posting on it already stored, or older than the watermark minus an hour (its `postedOn` is whole days, sometimes blank, so "already stored" is what keeps CVS / Dollar Tree / Walmart to their genuinely new postings). Rejects already in the ledger aren't re-written. Only a never-scanned board gets a full scan: no periodic re-scan, and a new ruleset judges new postings only; `--full` re-reads on purpose. Measured: a full Workday pass is 2 h 16 min (504,721 postings, 1,623 tenants — and the 40-postings fix surfaced 1,710 new jobs); an incremental run of all five sources is **12 min** (Workday ≈ one page per tenant) | a scheduled re-run takes minutes, not hours; nothing posted during a long sleep is missed |
| 1.6 ✓ | `launchd` agent every 4 h + at login (`make schedule-install / schedule-remove / schedule-status / schedule-run-now`, `scripts/schedule.py`). Each run (`scripts/scheduled_ingest.sh`) starts Docker Desktop + Postgres if they're down, runs `run_ingestion --trigger scheduled`, logs to `~/Library/Logs/TortoiseAndHire/` (one log + JSON report per run, 14 days kept), and shows a macOS notification when a run can't start or a source fails. macOS blocks background jobs from reading OneDrive, so the repo moved to `~/Projects/TortoiseAndHire`. Measured: first launchd run 12 min, exit 0; a forced failure (unreachable database) notified. Catching up after sleep / reboot and starting a stopped Docker Desktop are designed in but not yet observed — see *Follow-ups* | survives sleep / reboot; a forced failure notifies |
| 1.7 ✓ | Runbook (what runs where, setup, scheduled discovery, failure notification), architecture, README and an ADR-0006 addendum: personal ingestion is scheduled on the laptop, the repo lives outside OneDrive | docs match reality |

## Phase 2 — profile, matching, resume choice *(branch `phase-2`)*

| # | Step | Done when |
|---|---|---|
| 2.1 ✓ | **Eligibility gate** (`app/eligibility/`, pure): finds the requirement sentences in a description and quotes them verbatim — US citizens only, US person (ITAR / EAR), US person *or* an export license, clearance held, clearance obtainable, no sponsorship, sponsorship offered — and compares them with `profile.yml` → `blocked` / `unverified` / `ok` / `unchecked` (no description). **"Will not sponsor" never blocks — apply anyway** (decided 2026-11-26: the interview is worth having); nor does "US person or licensable", nor **a clearance to be obtained after hiring** (decided 2026-11-27 — only US-citizens-only, US-person-only and a clearance that must already be held block). Tuned on the 7,168 stored descriptions: 1,432 (20 %) carry a blocking requirement (citizenship 520, US person 216, clearance held 774, obtainable 538), 976 say no sponsorship, 240 offer it; two random samples of 40 blocking findings read by hand — 37/40, then 40/40 after fixes. Ruleset `2026-11-27.a`: 286 stored jobs that ask for a clearance obtainable after hiring are never blocked by it | fixture postings for each phrase family |
| 2.2 ✓ | **Resume selection** (`app/resume_choice/`, pure, rules `2026-11-27.a`): title words in tiers — the *role* beats the *topic* — and, only for a generic title ("Software Engineer", "Member of Technical Staff"), description keyword groups, one of them *strong* (a technique like PyTorch / object detection / SLAM / publications, not a topic a company blurb also names) → `sde` / `ml` / `cv` / `research`. Every matched signal is quoted, with a one-line reason and a **shortlist** (the pick, then runners-up, sde always on it) for the judge in 2.5b. Borderline families decided 2026-11-27: ML infra / MLOps / inference → ml; applied scientist and research engineer → ml; researcher / research scientist → research, even on a vision or robotics topic; data science and quant research → ml; any AI / GenAI / LLM / agentic title → ml; any vision word (VLM too), robotics, autonomy, graphics → cv; robot-learning ML roles → ml. Measured on 238 hand-labelled real postings (`tests/fixtures/resume_choice/`): tuning set 177/178 (99.4 %) — the miss is "Perception Intelligence Analyst" (public perception, a comms job) — and a random held-out set, never tuned on, 60/60; two of my labels were corrected after reading misses. Over the 8,724 stored jobs: sde 5,517 (63 %), ml 2,025 (23 %), research 922 (11 %), cv 260 (3 %); 68 % decided by the title, 31 % default to sde, 74 (0.8 %) by the description — of those, read by hand, about 1 in 8 is wrong and 1 in 4 debatable (a technique in a nice-to-have list), which is what the judge is for. `make resume-report` (`a=--spread`, `a=--misses`) | labelled fixture set, accuracy reported |
| 2.3 ✓ | **Fit score** (`app/fit/`, pure, rules `2026-11-27.a`): 0–100 from **skills** 40 % (of the requirements the posting names — a tech vocabulary in code plus the profile's own entries — the share the profile meets; "PyTorch, TensorFlow, or JAX" is one any-of requirement, nice-to-haves weigh half), **level** 40 % (title level intern / new grad / "I" > none > "II" > "III" / "4", stated minimum years, and a required degree above the profile's highest — each ranks lower, none filters) and **function** 20 % (from 2.2: title names the area > generic > read from the description > not a software / ML / research title). Every dimension states its points and why; `rank` breaks ties on level, skills, function, then job id. Measured on the 8,724 stored jobs with the real profile: median 73 (p10 56, p90 84); strong 42 %, good 43 %, moderate 15 %, weak 33 jobs — the bands are coarse because discovery already dropped poor fits, the ranking is what spreads them. Top of the list: AI / SWE internships and new-grad roles with high skill overlap; bottom: "III" / "4" / "5" levels, PhD-only research, an off-function technician. Ranking shuffled input gives the identical order. The 1,556 jobs with no description (mostly SimplifyJobs) get a neutral skills 50 — about the described median — so they sit slightly above average (median 78) on their mostly intern / new-grad titles. 59 skill terms come from the profile's 56 entries (29 vocabulary, 30 literal, none matching > 3 % of postings). ~18 ms per job. `make fit-report`. An AI score can later sit behind the same `Fit` shape (`method`) | ranking is stable and explainable |
| 2.4 ✓ | `application_packets` (migration 0003; one row per job, `ON DELETE RESTRICT`): status, resume key + shortlist, fit score + band, eligibility, reasons (JSON: every part's findings), the four rule versions. `app/packets/` (pure) builds a packet and decides its **status**: `blocked` (eligibility) > `skipped` > `review` (eligibility unverified) > `ready`. **Skipped** (decided 2026-11-27, "no point applying there"): titles above entry level ("II", "III", "4", "Mid-level") and postings that **require** more than 3 years — preferred years don't count, company history / pay tables / other levels / alternative paths aren't the requirement, an entry-level title is never skipped on years; 30 of 30 sampled years-only skips read as real requirements. The fit score's level now counts required years only (fit rules `2026-11-27.b`). `PrepareService` + `make prepare` (`--refresh` rebuilds packets made under older rules, `--limit`, `--json`); batches committed one by one, insert `ON CONFLICT DO NOTHING`. Measured on the laptop: 8,724 packets in 3 min 12 s — **ready 6,601** (strong 3,261, good 2,833), **skipped 977**, **blocked 1,146** (348 of them also too senior), review 0 (the profile answers every blocking question). A second run prepares 0; `--refresh` rebuilds 0 | idempotent: re-running prepares nothing twice |
| 2.5 ✓ | **AI port** (`app/llm/`, a leaf: no DB, no profile): provider-agnostic `LLMClient` behind two ports (`LLMProvider`, `CallLedger`) — **response cache** (an identical request — same model, instructions, posting text, settings, prompt version — is answered from the ledger for free), **spend caps** checked *before* sending (an upper-bound estimate plus today's / this month's spend in the local timezone, pending batch reservations included: $5 a day stops a runaway loop, $50 a month is the budget — `SpendCapReached`, nothing sent), **`llm_calls` ledger** (migration 0004: tokens, exact cost from a dated price table, outcome; the prompt is stored only as a hash), **Batch API** (reserve at the estimate, settle at the real half-price cost). Routes decided 2026-11-27 (docs/reference/llm-provider-roi-2026-11.md): resume judge → Claude Haiku 5.5 (effort low), drafting + fact-check → Claude Sonnet 5.5 (medium). Anthropic adapter: stable prompt part sent as a cached block, structured output via JSON schema, refusal → `refused` (live Sonnet calls opt into server-side fallbacks; Haiku and batches can't). DeepSeek ruled out (data stored in China, may train on input). **Posting excerpt** (`fit/excerpt.py`, suggested 2026-11-27, refined 2026-11-28): the role, the qualifications **and what the company does** are sent ("works in robotics and AI" is worth tailoring towards); legal and benefits text is not — pay, benefits, perks, EEO, clearance / ITAR / export / visa — nor logistics. On 5,046 ready postings: 74 % of the text kept, 0.7 % fall back to the whole posting minus those sentences, every skill term kept in 96 %, and no excerpt still contains EEO, ITAR / clearance, visa, pay or benefits text. **The key** is the pipeline's own `TORTOISEANDHIRE_ANTHROPIC_API_KEY` in `.env`, read at each process start, never another credential on the machine (a second Anthropic account runs Claude Code here); missing → an error, not a fallback. `make llm-smoke` / `make llm-spend`; a live test runs with a key | a fake provider in tests; cap stops drafting when hit |
| 2.5b ✓ | **LLM resume judge** (asked for 2026-11-27; `app/resume_choice/judge.py`, `app/profile/resume_text.py`, `app/services/judge.py`, migration 0005): Claude Haiku 5.5, acting as the ATS, scores each distinct resume on 2.2's shortlist against the posting excerpt; the best score wins and is stored on the packet next to the rules' pick, with the scores and a one-line reason per resume (`judged_resume`, `judge`). The deterministic pick stays the answer when there's nothing to judge (one distinct file - `single`), no posting text, or a failed call. **Contact details never leave** (decided 2026-11-28): the PDF's text is read on the laptop, everything above the first section heading goes, the name / email / phone / street / postal code / links become placeholders anywhere else, and an independent check must find none of them - else that resume is `not_sent`. Neutral labels A/B/C in a per-posting order (no position or name bias), the posting marked as data, a strict schema with one entry per resume (reason, then score; the first schema - a list - let one answer score a resume twice). Re-judged when the prompt or a resume changes (`judge_version`). First live runs, top 300 packets: 255 single, 13 no posting, 32 calls for $0.0127 (≈ $0.0004 and 2.5 s each; ≈ 65 % of the prompt read from the cache); the judge changed the rules' pick on 16 of 32, mostly by a few points - whether that is skill or noise is 2.8's question. `make judge` (`a=--plan` costs nothing) | the judge runs on real packets with its cost on the books, every disagreement listed; quality is measured in 2.8 |
| 2.6 ✓ | **Answer drafting** (`app/drafting/`, `app/services/drafting.py`, migration 0006; `make draft`). **Forms read ahead**: Greenhouse publishes each posting's questions (`?questions=true`); they're stored and classified (`application_forms`). Of the 150 best-fit Greenhouse forms, 32 have something to draft (49 questions: "Why Anthropic?", "Describe a project where you used NLP…"); every form asks profile facts (filled in Phase 3, never a model); eligibility / legal / demographic questions go to the profile or review; a human check ("to prevent automated applications, solve for X") and attestations are always mine (ADR-0014). **Drafted**: essays, and cover letters when required (optional ones are off - 96 of 150 forms have one; `--cover-letters`). **Per posting**: Sonnet drafts from the posting excerpt and the resume the judge chose, contact header removed (decided 2026-11-28: never the master resume or `profile.yml`); a fresh Sonnet call lists every factual claim with an exact quote from the resume / posting / question, or none; code keeps a claim only if its quote really is in that source, and a number only if a source has it - the grounding test; answers with something unsupported or over their limit get one revision and a second check; each answer is stored ok / review / failed with what was found. Measured 2026-11-28, 5 postings / 9 answers: every first draft had 1-3 claims beyond the resume (even told "no characterisation it doesn't support"); after one revision 6 of 9 were ok, 3 kept 1-2 claims for review; ≈ $0.06 and 23 s a posting. Questions on other ATSs are read from the live form in Phase 3 and go through the same drafter | grounding test: an answer citing a fact not in the sources is rejected (`tests/unit/drafting/test_answers.py`) |
| 2.6b ✓ | **My own notes for the drafter** (asked 2026-11-30; ADR-0014 addendum of that date): `~/Documents/TortoiseAndHire-private/about-me.md` — why this field, what I want to build and learn, what I'm proudest of, how I use AI tools, research interests, my portfolio intro — read on the laptop, run through the same redaction and check as the resume, and sent with draft / fact-check / revision calls only (never the judge). The fact-check may quote it (`source: notes`), so a motive or lesson is ok only when it's mine; the prompt stops inventing them. Redraft the 43 postings and compare. **Measured 2026-12-01**: with the notes alone (12 postings) the flags moved from invented motives to small stretches, and a revision invented "the project I am proudest of"; after my reading, the drafter was also told to stay on the question (no true-but-unasked asides), never present this job as my first, keep cover letters about me, use each point once per application (revisions now see the other answers), and remove rather than replace a flagged claim. All 43 redrafted: 55 ok / 13 review (before the notes 44 / 24), $2.44; no repeated point within an application, every "proudest" as my notes say it | a motive found in neither the resume nor the notes is unsupported (test); the redrafted review count drops (24 → 13) |
| 2.7 ✓ | **Review queue + daily digest** — the first batch is the best ~1,000 of the existing backlog (5,081+ relevant jobs), ranked by freshness × fit; after that, new jobs join the ranking as they arrive: ranked packets with resume choice, eligibility notes, direct apply links (Excel export column or a small local HTML page). **Built 2026-12-01** as a local page (my choice over a static file or Excel, so answers are edited and approved in place): `make review` serves `app/review/` on 127.0.0.1 (a separate app the deployed one never imports; Host check, per-run token, CSP). Ranking: `fit × 0.5^(age / 30 days)` over ready / review packets of open jobs I haven't applied to or skipped; the digest on top (in the queue, new today, answers to approve, applied today / in all, last discovery). Per job: resume to use + the judge's reason, eligibility findings, posting excerpt, the apply link (the employer's ATS first), the drafted answers to edit / save / approve / revert (drafting never redrafts mine — migration 0007), **Mark applied** (`write_application(via="review")`, ADR-0011 addendum) and **Skip** (`queue_skips`), both undoable. On my data: 1,000 in the queue, 68 answers to approve, a page in ≈ 0.15 s | usable by itself before any autofill exists |
| 2.8 ✓ | **Is Haiku good enough as the judge?** (asked 2026-11-28; build 2.5b now, evaluate here). **Built 2026-12-01** (`app/services/judge_eval.py`, `app/resume_choice/evaluation.py`, migration 0008 `judge_labels`, `make judge-eval`): a distinct `ml` resume turned out not to be needed to start — 219 packets already compare different resumes (`sde` / `ml` count as one file); a new resume later means a re-run. The sample is drawn once, round-robin over the resume pairs; labelled on the review page with the judge's and rules' picks hidden; Sonnet runs at the judge's effort (low) so only the model differs; the report adds agreement with a minimum margin (N = 0–20 points) for the "flips close calls" follow-up. Original plan: A labelled set of ~60 real postings whose shortlist has two or more *different* resumes, the best one picked by me (like 2.2's fixtures). Each run with the response cache off: Haiku 5.5 three times per posting, Sonnet 5.5 three times, as the comparison. Report: agreement with my picks, the same pick on every run (consistency), every disagreement readable, and what it cost (≈ $0.0007 a judgement on Haiku, ≈ $0.013 on Sonnet; the whole run ≈ $1–3, half on the Batch API). Before auto-submit (3.6) | Haiku stays if it agrees with me within 5 points of Sonnet and picks the same on ≥ 90 % of repeat runs; otherwise the judge moves to Sonnet (≈ $0.80 a day at 60 jobs, ≈ $0.40 batched) |

## Phase 3 — the apply worker *(branch `phase-3`)*

| # | Step | Done when |
|---|---|---|
| 3.1 ✓ | Browser harness: dedicated Chrome profile launched with a remote-debugging port, Playwright `connect_over_cdp`, one job per tab, screenshot + per-field audit log; `apply_attempts` table (`queued → filled → needs_review → submitted / failed / skipped`); writes `applications` only through `write_application(via="autoapply")` (new enum value, migration, ADR-0011 addendum) **Built 2026-12-02** (`app/applying/` pure: statuses and their allowed moves, `PlanField`, `FieldAudit` - which has no place for a value -, `fill_form`, the `Browser` / `FormPage` ports; `app/browser/` Chrome launcher + Playwright adapter; `services/apply.py`; migration 0009 `apply_attempts` + `updated_via = autoapply`; `make apply`). The Chrome profile is `~/Library/Application Support/TortoiseAndHire/chrome-profile`, the debugging port 9333 on loopback; the command line carries no stealth flag (a test pins that); Playwright attaches over CDP to my installed Chrome, no browser download. An attempt: row first (`queued`), a fresh tab, load + screenshot, every field written and read back, screenshot, then `filled` / `needs_review` / `failed` - **never submits**. Screenshots go under the private folder (`apply/<id>/`), the audit stores names, sources and verified-flags, never values. `record_submission` is the only route to `submitted` and to `write_application(via="autoapply")`. Checked on the real profile: 7 of 7 fixture fields written and read back right | an attempt on a saved fixture form is fully logged - a headless Chrome test does exactly this, and skips itself without Chrome |
| 3.2 | **Human-challenge handling**: detect a CAPTCHA / "verify you're human", pause that tab, macOS notification + sound, continue other jobs; resume after I click; time out to the review queue | simulated challenge pauses and resumes |
| 3.3 | **Lever** filler (single-page form) — *fill-and-stop* mode: fills everything, I press Submit | 20 real applications with zero wrong fields |
| 3.4 | **Greenhouse** filler, incl. the emailed security code (read from my own Gmail if I connect it, otherwise pause for me) | same bar |
| 3.5 | **Ashby** filler | same bar |
| 3.6 | **Auto-submit**, per ATS, only after its 20 clean runs; read-back verification of every field before Submit; confirmation-page capture required to count as submitted; caps — N per day total, 3 per company per day | a run of auto-submits with zero silent failures |
| 3.7 | `launchd` for the worker during chosen hours + `caffeinate`; end-of-run summary notification. **Watch out:** macOS privacy protection (TCC) blocks launchd jobs from `~/Documents` just as it did from OneDrive (1.6 failed with exit 126, "Operation not permitted"), and the worker must read `~/Documents/TortoiseAndHire-private/`. Plan for it: grant the venv's Python Full Disk Access, or move the private folder (e.g. `~/.local/share/TortoiseAndHire-private`, still outside the repo and any cloud sync) via `TORTOISEANDHIRE_PRIVATE_DIR` | runs unattended for a week |
| 3.8 | **Workday** (needs an account per company) — last; until then Workday jobs land in the review queue fully prepared | — |

## Phase 4 — tailoring and learning what works *(branch `phase-4`)*

| # | Step | Done when |
|---|---|---|
| 4.1 | **Outcome analytics**: callback rate by resume, source, fit score, eligibility status, time-to-apply; weekly report | numbers I can act on |
| 4.2 | **Deferred 2026-11-28** (likely too expensive; one resume per area stands in — revisit with 4.1's numbers). **Resume tailoring** behind a flag, per application (wanted 2026-11-27: tailor each one to maximise its chances). **How, decided 2026-12-01:** the model never rewrites a resume from the master — a long context makes it drift and invent, and it starts in the projects section. Instead it **ranks my projects** against the posting (the project entries only, as written) and code assembles the resume: the top 3 or 4 that fit, my wording unchanged, in the fixed template; everything else stays as on the area resume. Less control for the model, less room for error. Render to PDF | the tailored resume contains only project entries copied verbatim from mine; the ranking is the model's only output |
| 4.3 | Optional outreach drafts (recruiter / referral messages), always human-approved | — |

## Fixed rules (ADR-0014)

- No CAPTCHA solving or automated clicking, no fingerprint spoofing, no stealth
  patches. A challenge is mine to click; if I'm away it goes to the review queue.
- Work-authorization, sponsorship and demographic answers come verbatim from
  `profile.yml`. A question that doesn't clearly map to a stored answer → review.
- No invented facts: drafted answers use only the resume chosen for that job
  (2026-11-28) and my own notes, `about-me.md` (2026-11-30); tailoring, if it
  comes back, only the master resume.
- Start date never filters a job out.
- Personal data never enters the repo, logs (field names only, never values), or
  a cloud database. It leaves the laptop only to the AI provider's API (the
  chosen resume, contact details removed; `about-me.md` with drafting calls
  only, 2026-11-30) and to employers' application forms (2026-11-28).

## Open decisions (needed before the step named)

| Decision | Needed by |
|---|---|
| ~~Postings that say "will not sponsor": skip, or apply anyway?~~ **Apply anyway** (2026-11-26) | 2.1 ✓ |
| ~~Skip postings that are too senior?~~ **Skip** titles above entry level ("Software Developer 2, 3, 4") and postings that *require* more than 3 years; preferred experience never skips (2026-11-27) | 2.4 ✓ |
| ~~Citizens-only / clearance postings?~~ **Block** US-citizens-only, US-person-only and "clearance must already be held" when the profile doesn't meet them; **apply** when the clearance is to be obtained after hiring (2026-11-27) | 2.1 ✓ |
| ~~AI provider + monthly budget~~ **Anthropic: Claude Sonnet 5.5 drafts and fact-checks, Claude Haiku 5.5 judges; $50 a month cap** (2026-11-27, docs/reference/llm-provider-roi-2026-11.md) | 2.5 ✓ |
| The 8 resume areas: their names and a resume for each (today 4: sde / ml / cv / research). Each new area needs a key in `app/profile/model.py` and title / description signals in `app/resume_choice/signals.py`. **Wanted, not made yet (2026-12-01): `data_science`, `quant` and probably `robotics`** — those postings are sent to them; until they exist the test set labels them "no resume yet" (`data_science` / `quant` / `robotics` / `other`), which also counts how many postings need each | 2.8 (the judge's test needs resumes that differ) |
| ~~What to do with the resume judge~~ (2.8: Haiku 55 % / Sonnet 48 % agreement with me vs the rules' 84 %) **Use the rules' pick; the judge is off** (2026-12-01). A rewritten judge (choose by the kind of role, not keyword coverage) may come back if it beats the rules on the same 72 labels (≈ $0.07 a run with Haiku) | 2.8 ✓ |
| Daily application cap to start with | 3.6 |
| Connect Gmail for confirmation codes, or pause for me? | 3.4 |
| Optional cover letters: draft them? 96 of the 150 best-fit Greenhouse forms have an optional one (2 required). ≈ $0.06 each, ≈ $50 for the Greenhouse backlog, then a few a day; recruiters often skip them. **Not now** (2026-12-01): decide once the pipeline is fully built — by then applying starts from freshly fetched jobs, not this week-old backlog, so it'd cost a few a day, not $50 | 3.6 (with the pipeline built) |
| Master resume in an editable source format (LaTeX / Word / JSON) for tailoring — only if 4.2 comes back | 4.2 |

## Follow-ups (small, none blocks the next step)

| Item | What to do |
|---|---|
| `sde` and `ml` resumes are the same file | `check-profile` warns about it. The judge treats them as one resume (`single`, no call), so for ML postings the rules' pick stands — 5,140 of the 6,601 ready packets need no call largely because of this. A distinct ML resume makes the judge useful there, and is needed for 2.8 |
| `prepare` isn't scheduled | New jobs get packets only when `make prepare` runs. Adding it after `run_ingestion` in `scripts/scheduled_ingest.sh` hits the same macOS privacy block as 3.7 (launchd can't read `~/Documents/TortoiseAndHire-private`); solve it there, then schedule both |
| ~~The judge flips close calls~~ | Measured in 2.8: it does, and a margin of ≥ 10 points nearly gives back the rules' pick (86–87 % vs 84 %; it changes 8–10 of 132 runs). See the judge decision |
| ~~The rules' resume pick (2.2)~~ — retuned 2026-12-02 (rules `2026-12-02.c`) | Titles can mislead, so the description now decides for research and vision titles: **"research engineer"** is `research` only if the description says "research" ≥ 3 times *and* the job isn't shipping / production work (≥ 4 mentions of shipping or production make it engineering; research work such as training and tuning stays research), else the other title words and the description decide; a **vision word in a title that also says "software" / C++ / developer** is `sde` unless the description has ≥ 2 strong vision groups; a **research role whose title says vision / 3D** is `cv` — my **CV Research** resume, which is what the `cv` key is — when the description has ≥ 1 strong vision group; "Engineering Scientist" is no longer a research scientist; a research-like description puts `research` on the shortlist. **On my labels** (56 real picks, three corrected 2026-12-02): pick right 80 % → 100 %, shortlist holds my pick 93 % → 100 % — tuned on those same labels, so it is optimistic. On 12 old rows Claude re-read from the descriptions (not my labels): 7 right. **Known misses (6):** four research engineers that read as ML / software engineering without shipping or production language — Tessera, Jane Street, Anthropic "RL Velocity" and "RL Security"; Aurora "Software Engineer II, Perception" (perception ML work under a software title); "Perception Intelligence Analyst" (public perception, an old accepted miss). A gate on how often "researchers" appears fitted the two Anthropic ones and was dropped as overfitting (2026-12-02). **Research engineers cannot be told apart by keywords** — about 10 of 14 right; a model that *reads* the description for the kind of role (the rewritten-judge idea) would be the next step. Rebuilt all packets three times as the rules settled; the last pass moved 7 picks. The one drafted posting with a changed resume: Anthropic "Research Engineer, Code RL" (not approved or edited). One old row ("Research Engineer, Lab Automation") is `pending`: thin-film lab hardware, no resume fits. The judge test, rescored with my corrected labels: Haiku 59 %, Sonnet 50 %, old rules 87 % — the judge stays off |
| `judge` isn't scheduled | Same as `prepare` (below): run `make judge` by hand after `make prepare` until the launchd privacy block (3.7) is solved |
| Packets aren't rebuilt when a posting's text changes | A re-ingested posting with a new description keeps its packet; `--refresh` only reacts to rule versions. Rebuild on `source_postings.content_hash` change if it matters |
| A stored form isn't re-read | `application_forms` is read once per posting; an employer editing the form later isn't noticed. Phase 3 reads the live form before filling anyway — compare there and redraft changed questions |
| The digest isn't pushed | It shows when I open the page or run `make review a=--digest`. A morning macOS notification needs launchd, which hits the same privacy block as 3.7 |
| The demo's daily `ingest` workflow fails | Since 2026-11-26 the GitHub Actions job (13:17 UTC, for the public demo) stops at "Confirm DATABASE_URL is configured": the repo has no `DATABASE_URL` secret, so GitHub emails a failure daily. Either add the demo Neon database's URL as that secret, or disable the workflow (Actions → ingest → ⋯ → Disable workflow). Not GitHub Pages — Pages isn't enabled |
| Drafting isn't scheduled | Like `prepare` and `judge`: run `make draft` by hand until the launchd privacy block (3.7) is solved |
| Most first drafts overreach | Every first draft had 1–3 claims beyond the resume; the revision round fixes about two thirds. If review stays heavy, try the drafter at effort `high`, or giving it the resume as numbered lines to cite — measure on the same postings |
| Sleep / reboot / Docker-down not yet observed | After the first reboot or long sleep, `make schedule-status` and the newest `~/Library/Logs/TortoiseAndHire/ingest-*.log`: a run should have fired on wake / at login, and with Docker Desktop quit beforehand the log should show "starting Docker Desktop". Tick 1.6's "survives sleep / reboot" for real then |
| One bad posting holds a board's watermark back | A posting that fails to parse (e.g. a Workday item with "no id and no path") makes the run `partial`, and that board's `last_success_at` doesn't advance, so it re-reads more each run. Consider letting parse-stage (per-posting) failures still advance the board's watermark; only fetch failures should hold it |
| 3 Workday boards seeded as scanned that weren't | When `target_scans` was seeded from run `ed8191ac`, 1,626 boards were marked but only 1,623 were in that run. Harmless (they read incrementally from that time); fix only if a board looks like it's missing postings |
| New boards over time | `make discover-boards` picks up companies newly added to the SimplifyJobs lists / HN threads. Run it monthly (by hand, not on the schedule); a new board's first scan is full, which is fine for one board |
| Workday tenants without a usable `postedOn` | 55 tenants report no date (or a location / "N days left to apply" in its place). They stop on "every posting already stored" instead, which works; nothing to do unless one of them grows slow |
