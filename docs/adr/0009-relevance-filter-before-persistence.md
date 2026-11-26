# ADR-0009: Deterministic relevance filter, before persistence

## Status
Accepted — 2026-09-07

## Context
Ingesting every posting a board exposes fills the database with HR, sales, senior,
and 5-plus-years roles — thousands of rows to make the handful I care about harder
to find. Filtering has to happen, and the question is *where* and *how*: after
persistence (query-time), or before; with an LLM, or with rules.

## Decision
A **deterministic, rule-based** filter runs as a core pipeline stage, **between
identity derivation and persistence**. No LLM call on the ingest path.

- The ruleset lives in `config/discovery.yml` — checked in, version-stamped, loaded
  once per run (`app/discovery/ruleset.py`).
- `evaluate(posting, ruleset)` (`app/discovery/rules.py`) combines three signals:
  1. **title function match** — the title must contain one of `target_functions`;
  2. **seniority tokens in the *title only*** — `exclude_title_tokens` matched at a
     word boundary (so "you'll work with senior engineers" in the body does not
     reject);
  3. **parsed minimum experience** — `app/discovery/experience.py` pulls a required
     years-of-experience number out of the description; reject if it exceeds
     `max_experience_years`.
  Plus optional internship and location gates. The location gate is a dumb
  string/region match and never infers work authorisation, visa, or sponsorship.
- **Bias: keep on ambiguity.** A title that matches a function and trips no reject
  rule is kept. If nothing corroborates "early career" (no target-level word, no
  parsed-and-acceptable experience number, not remote) the verdict is `matched=True,
  strength="weak"` — kept, but a ranker should rank it lower. A false positive is
  one manual dismiss; a false negative is invisible.
- **Rejected postings go to `filtered_postings`**, not `jobs` — same
  `(source_id, dedup_key)` idempotency as `source_postings`, but no FK into `jobs`.
  `raw_payload` is retained so a newer ruleset can be replayed without re-fetching.
- Run stats gain `matched` and `filtered_out` counts, so a run reports e.g.
  "fetched 847 · matched 96 · new 17".

The LLM's role is *later* (Week 3–4): a re-score with an explanation
("titled Staff, but the body targets early career") that **refines, never replaces**
this gate, runs nightly over already-persisted jobs, and never per-posting on ingest.
See the reference note `docs/reference/relevance-and-fit-rubric.md`.

## Consequences
- The database stays useful — it holds roles I might apply to, plus an auditable
  ledger of what was screened out and why.
- The filter is pure and has a ≥ 95% coverage gate in CI (`app/discovery/*`), so the
  worked examples (and the "seniority word in the body doesn't reject" edge) are
  pinned.
- Tuning is a config edit + a version bump; `scripts/reevaluate_filtered.py` (later)
  replays a new ruleset over `filtered_postings` and promotes fresh matches.
- Experience parsing is heuristic and biased toward `None` (keep): a bare "5 years"
  with no qualifier and no "experience" nearby is treated as ambiguous, not a
  requirement.

## Addendum — 2026-11-26: ruleset `2026-11-26.a`, measured against live boards

Probing the configured boards (769 live postings, read-only) with ruleset
`2026-09-07.a` kept **5**. The location gate was the main culprit: ATS feeds
rarely spell out the country ("San Francisco, CA | New York City, NY",
"Hybrid - San Francisco"), so almost every US posting failed a substring match
on `united states` / `usa`. Two title gaps compounded it: whole role families
were missing (`machine learning …`, `research scientist`, `software development
engineer`, CV/perception, front/back/full-stack), and `staff` rejected "Member of
Technical Staff", a regular engineering title at several AI labs.

Changes, all config-driven and opt-in through two new `Ruleset` fields:

- `match_us_states: true` — a location also counts as US when it names a state
  (`, CA`, "Texas"), "US"/"U.S.", or a major US tech hub ("San Francisco").
  **In this mode "remote always passes" is narrowed**: a posting flagged remote
  whose location text names only a non-US place ("Hybrid (UK)") is excluded —
  the text decides; a remote posting with US or no location text still passes.
  With the flag off, behaviour is exactly as before.
- `seniority_exempt_phrases: [member of technical staff]` — removed from the
  title before the seniority-token check; "Staff Software Engineer" and "Senior
  Member of Technical Staff" are still excluded.
- `target_functions` gains the missing families; `platform engineer` was tried
  and dropped (it pulled in IT client-platform roles, and "Software Engineer,
  Platform" already matches).

Result on the same 769 postings: **40 kept**, spot-checked by hand. Known
limitation: a location string containing "remote" plus a non-US region
("Remote - Europe") still passes via the `remote` location entry; the Phase 2
eligibility/fit stages (`docs/roadmap.md`) are where that gets caught.

## Addendum (2026-11-26, b): the reject ledger at 3,400 boards

With `config/sources.yml` at ~3,400 boards (roadmap 1.3), one run fetches
~243k postings and rejects ~238k of them. Two consequences for this decision:

- **`filtered_postings.raw_payload` is written once**, when a reject is first
  seen (or filled in if it was missing), and never rewritten. Rewriting every
  reject's payload each run was ~700 MB of churn every 4 hours. Replay still
  works; the payload may be older than the latest fetch, and the latest fetch
  re-judges the current content anyway.
- **The title gate is also used *before* fetching.** `title_could_match()`
  exposes the title-only half of `evaluate` (target function + seniority).
  The runner passes it to adapters as `SourceQuery.wanted_title`; Workday skips
  its per-posting detail call for a title that is already a reject. The posting
  is still evaluated and recorded in full — the hint saves a request, it never
  decides what is kept.

## Addendum (2026-11-26, c): ruleset `2026-11-26.b`

Read against the off-ATS (`simplify`) postings and the ~218k title rejects in
the ledger: research internships, data-science / AI-ML internships, robotics
software, "Software Development" and application-developer titles were being
dropped. Added as specific phrases; the broad forms were tried and left out
because their samples were mostly wrong — bare "researcher" (quant, design,
grant writing), bare "ai/ml" ("AI/ML Data Contributor" gig work), bare "data
science" ("Professor of Data Science"), "systems engineer" (aerospace/defense),
"research assistant" (university posts). 675 ledger titles now pass the title
gate; tests pin both the new keeps and the near-misses.
