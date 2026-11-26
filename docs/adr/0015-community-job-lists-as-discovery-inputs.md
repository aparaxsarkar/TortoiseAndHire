# ADR-0015: Community job lists as discovery inputs — not aggregator scraping

## Status
Accepted — 2026-11-26

## Context
Auto-apply (ADR-0014) needs breadth: every company that might hire a new grad,
big (more likely to sponsor) and small (more likely to say yes). Five configured
boards gave ~770 postings. Three ways to get more were on the table:

1. Scrape aggregators — LinkedIn, Wellfound, Indeed, Glassdoor. Their terms
   forbid it; LinkedIn and Wellfound actively block it; the account at risk
   would be my own LinkedIn. ADR-0012 already ruled this category out.
2. Hand-curate board lists. Doesn't scale to thousands of companies.
3. Use public, community-maintained lists whose *apply links* name the ATS
   board: the SimplifyJobs new-grad / internship repos (one `listings.json`
   each, on GitHub) and the monthly HN "Ask HN: Who is hiring?" threads (HN's
   public Algolia API).

## Decision
Option 3, in two distinct roles:

- **Board discovery** (`scripts/discover_boards.py`): the lists are only a
  source of *board names*. Each board is checked against its adapter's own
  public endpoint and, if it answers, added to `config/sources.yml`. The board
  adapters then read the company's whole board directly — the lists never
  decide which postings exist.
- **Off-ATS postings** (`app/sources/simplify.py`, slug `simplify`): companies
  on their own career sites (Google, Meta, Apple, Amazon, Microsoft, TikTok,
  ...) or other ATSs have no board we can read. For those, the SimplifyJobs
  listing *is* the posting. The adapter keeps only active postings whose link
  is **not** ATS-hosted (`app/sources/boards.is_ats_hosted`, which also catches
  a Greenhouse job embedded on a company page via `?gh_jid=`), so a job never
  arrives through two sources.

Wellfound and LinkedIn are deliberately not sources.

## Consequences
- 5 → 3,531 boards, plus ~1,300 off-ATS jobs from the lists, at the cost of
  one GitHub raw download per list per run.
- A `simplify` posting has no description: it is judged on title + location
  only, and its list's `sponsorship` label is kept in `source_metadata` for the
  eligibility gate (roadmap 2.1). These jobs can't be autofilled (their own
  sites and accounts) — they reach me through the review queue.
- A list changing its format breaks only the `simplify` source (a `failed`
  run, per-target isolation from roadmap 1.4); the board sources are unaffected,
  and the boards already discovered stay in `config/sources.yml`.
- The Greenhouse jobs embedded on company pages whose board token isn't in the
  link are dropped from `simplify` rather than risking duplicates. Some of
  those boards are already scanned directly; the rest is a known, small gap.
