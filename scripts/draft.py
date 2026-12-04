"""Read application forms ahead and draft their open questions (roadmap 2.6).

    python -m scripts.draft                    # read up to 100 new forms, draft up to 10 postings
    python -m scripts.draft --plan             # read forms, then what drafting would do and cost
    python -m scripts.draft --fetch 0          # don't read new forms this run
    python -m scripts.draft --limit 25
    python -m scripts.draft --cover-letters    # also draft optional cover letters
    python -m scripts.draft --retry-failed
    python -m scripts.draft --redraft          # redo answers made with older prompts or notes
    python -m scripts.draft --show             # print this run's answers for you to read
    python -m scripts.draft --read             # print every stored draft; no forms, no AI
    python -m scripts.draft --json

Forms come from Greenhouse's public API (the one ATS that publishes them).
Answers are drafted from the resume the judge chose - contact header removed,
never the master resume or profile.yml (ADR-0014 addendum) - and your own notes,
about-me.md, when you've written them (addendum of 2026-11-30), then fact-checked,
and every answer is stored as ok / review / failed. Run `make judge` first:
a posting the judge hasn't seen waits for it.

Prints counts, costs and posting titles. The answers themselves come from your
resume, so they are printed only with --show - for you to read, not for logs.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from typing import Any

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.llm import MissingAPIKeyError
from app.profile import ProfileError, load_profile
from app.profile.resume_text import area_resumes, load_notes
from app.services.drafting import DraftPlan, DraftReport, DraftService, FetchReport
from app.services.llm import build_llm_client
from app.sources.ashby import AshbySource
from app.sources.greenhouse import GreenhouseSource
from app.sources.lever import LeverSource


def _counts(counts: Mapping[str, int]) -> str:
    return "  ".join(f"{k} {v}" for k, v in sorted(counts.items())) or "none"


def format_fetch(report: FetchReport) -> str:
    return (
        f"forms: read {report.fetched} ({report.with_drafts} with a question to draft), "
        f"{report.failed} could not be read"
    )


def _waiting(waiting: int, not_sent: int) -> list[str]:
    lines = []
    if waiting:
        lines.append(f"  {waiting} posting(s) wait for the judge - run `make judge` first")
    if not_sent:
        lines.append(f"  {not_sent} posting(s) skipped: their resume failed the contact check")
    return lines


def format_plan(plan: DraftPlan) -> str:
    return "\n".join(
        [
            f"drafting would cover {plan.jobs} posting(s), {plan.questions} question(s), "
            f"at most ${plan.upper_bound_usd:.2f} (2 calls each)",
            *_waiting(plan.waiting_for_judge, plan.not_sent),
        ]
    )


def format_report(report: DraftReport, totals: Mapping[str, int]) -> str:
    lines = [
        f"drafted {len(report.jobs)} posting(s): answers {_counts(report.answers)}",
        f"  cost ${report.cost_usd:.4f}; {report.cached} call(s) answered from the cache",
    ]
    for job in report.jobs:
        lines.append(f"    {job.company[:30]} - {job.title[:60]}: {_counts(job.statuses)}")
    lines += _waiting(report.waiting_for_judge, report.not_sent)
    if report.stopped:
        lines.append(f"  stopped early: {report.stopped}")
    lines.append(f"all drafts: {_counts(totals)}")
    return "\n".join(lines)


def format_drafts(drafts: Sequence[Mapping[str, Any]]) -> str:
    out = []
    job = None
    for d in drafts:
        if d["job_id"] != job:
            job = d["job_id"]
            out.append(f"\n=== {d['company']} - {d['title']}")
        out.append(f"\n[{d['status']}] {d['label']}\n{d['answer'] or '(no draft)'}")
        for claim in d["unsupported"]:
            out.append(f"  ! not found in the resume, notes or posting: {claim}")
        for problem in d["problems"]:
            out.append(f"  ! {problem}")
    return "\n".join(out)


def run(args: argparse.Namespace) -> int:  # pragma: no cover - profile, DB, network, API
    settings = get_settings()
    try:
        loaded = load_profile(settings.private_dir)
    except ProfileError as exc:
        print(f"profile: NOT OK\n{exc}", file=sys.stderr)
        return 1
    resumes = area_resumes(loaded)
    if args.read:
        print(format_drafts(DraftService(resumes).drafts()) or "no drafts yet")
        return 0
    client = None
    if not args.plan:
        try:
            client = build_llm_client(settings)
        except MissingAPIKeyError as exc:
            print(f"draft: {exc}", file=sys.stderr)
            return 1
    try:
        service = DraftService(
            resumes,
            client,
            form_sources={
                "greenhouse": GreenhouseSource,
                "lever": LeverSource,
                "ashby": AshbySource,
            },
            notes=load_notes(loaded),
            optional_cover_letters=args.cover_letters,
        )
    except ValueError as exc:  # notes that failed the contact check
        print(f"draft: {exc}", file=sys.stderr)
        return 1
    reclassified = service.reclassify()
    if reclassified:
        print(f"re-classified {reclassified} stored form(s) with the current rules")
    reclassified = service.reclassify()
    if reclassified:
        print(f"re-classified {reclassified} stored form(s) with the current rules")
    fetched = service.fetch_forms(limit=args.fetch) if args.fetch > 0 else FetchReport()
    if args.plan:
        plan = service.plan(limit=args.limit, retry_failed=args.retry_failed, redraft=args.redraft)
        if args.as_json:
            print(json.dumps({"forms_read": fetched.fetched, **plan.__dict__}, default=str))
        else:
            print(format_fetch(fetched))
            print(format_plan(plan))
        return 0
    report = service.run(limit=args.limit, retry_failed=args.retry_failed, redraft=args.redraft)
    totals = service.counts()
    if args.as_json:
        print(json.dumps({"forms_read": fetched.fetched, **report.as_dict(), "totals": totals}))
    else:
        print(format_fetch(fetched))
        print(format_report(report, totals))
    if args.show:
        print(format_drafts(service.drafts([job.job_id for job in report.jobs])))
    return 0


def main() -> None:  # pragma: no cover - argument plumbing
    parser = argparse.ArgumentParser(description="Draft answers to application questions.")
    parser.add_argument(
        "--fetch",
        type=int,
        default=100,
        help="read at most this many new forms per ATS (Greenhouse, Lever, Ashby)",
    )
    parser.add_argument("--limit", type=int, default=10, help="draft at most this many postings")
    parser.add_argument("--plan", action="store_true", help="say what drafting would do; no AI")
    parser.add_argument(
        "--cover-letters", action="store_true", help="also draft optional cover letters"
    )
    parser.add_argument("--retry-failed", action="store_true", help="redo failed drafts")
    parser.add_argument(
        "--redraft", action="store_true", help="redo answers made with older prompts or notes"
    )
    parser.add_argument("--show", action="store_true", help="print this run's answers")
    parser.add_argument("--read", action="store_true", help="print every stored draft; no AI")
    parser.add_argument("--json", action="store_true", dest="as_json", help="print a JSON report")
    args = parser.parse_args()
    configure_logging(get_settings())
    raise SystemExit(run(args))


if __name__ == "__main__":
    main()
