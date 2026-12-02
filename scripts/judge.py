"""Let the resume judge pick among each packet's shortlisted resumes (roadmap 2.5b).

    python -m scripts.judge                  # up to 50 packets, in the queue's order
    python -m scripts.judge --limit 200
    python -m scripts.judge --plan           # what a run would do, at most what it costs; no call
    python -m scripts.judge --retry-failed   # also retry packets whose judging failed
    python -m scripts.judge --json

Reads the private profile (the four area resumes - never the master), takes
the contact header off each one on the laptop, and sends only what passes
that check (ADR-0014 addendum). Every call goes through the AI port: response
cache, the daily / monthly spend caps, the cost ledger.

The judge is OFF (roadmap 2.8, 2026-12-01): on 72 postings I labelled it agreed
with me less often than the rules' own pick, so nothing uses its answer. A run
needs --force (--plan is fine); see app/resume_choice/policy.py.

Prints counts, costs, posting titles and scores - never a profile value or a
resume's text. The judge's one-line reasons describe the resumes, so they stay
in the database (`application_packets.judge`). Exits 1 if the profile can't
be loaded or there is no API key.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.llm import MissingAPIKeyError
from app.profile import ProfileError, load_profile
from app.profile.resume_text import RedactedResume, area_resumes
from app.resume_choice.policy import USE_JUDGE
from app.services.judge import JudgePlan, JudgeReport, JudgeService
from app.services.llm import build_llm_client


def format_resumes(resumes: Mapping[str, RedactedResume]) -> str:
    lines = []
    for key, resume in resumes.items():
        if resume.safe:
            lines.append(f"resume {key}: ~{resume.approx_tokens} tokens, contact header removed")
        else:
            lines.append(f"resume {key}: NOT SENT - {'; '.join(resume.problems)}")
    return "\n".join(lines)


def _statuses(statuses: Mapping[str, int]) -> str:
    return "  ".join(f"{k} {v}" for k, v in sorted(statuses.items())) or "nothing to do"


def format_plan(plan: JudgePlan, version: str) -> str:
    calls = plan.statuses.get("judged", 0)
    return "\n".join(
        [
            f"judge {version}: would handle {sum(plan.statuses.values())} packet(s)",
            f"  {_statuses(plan.statuses)}",
            f"  {calls} call(s), at most ${plan.upper_bound_usd:.4f} (cached answers are free)",
        ]
    )


def format_report(report: JudgeReport, totals: Mapping[str, int], version: str) -> str:
    judged = report.statuses.get("judged", 0)
    lines = [
        f"judge {version}: handled {report.total} packet(s)  ({_statuses(report.statuses)})",
        f"  cost ${report.cost_usd:.4f}; {report.cached} answer(s) from the cache",
    ]
    if judged:
        lines.append(f"  kept the rules' pick on {report.agreed} of {judged} judged")
    if report.changes:
        lines.append("  changed picks (rules -> judge, scores):")
        for change in report.changes:
            scores = ", ".join(f"{k} {v}" for k, v in sorted(change.scores.items()))
            lines.append(
                f"    {change.title[:70]}: {change.rules_pick} -> {change.judge_pick} ({scores})"
            )
    if report.stopped:
        lines.append(f"  stopped early: {report.stopped}")
    lines.append(f"all ready / review packets: {_statuses(totals)}")
    return "\n".join(lines)


def run(
    *, limit: int, plan_only: bool, retry_failed: bool, as_json: bool
) -> int:  # pragma: no cover - needs the profile, the DB and (unless --plan) the API
    settings = get_settings()
    try:
        loaded = load_profile(settings.private_dir)
    except ProfileError as exc:
        print(f"profile: NOT OK\n{exc}", file=sys.stderr)
        return 1
    resumes = area_resumes(loaded)
    if not as_json:
        print(format_resumes(resumes))

    if plan_only:
        planner = JudgeService(resumes)
        plan = planner.plan(limit=limit, retry_failed=retry_failed)
        if as_json:
            print(json.dumps({"plan": plan.statuses, "upper_bound_usd": str(plan.upper_bound_usd)}))
        else:
            print(format_plan(plan, planner.version))
        return 0

    try:
        client = build_llm_client(settings)
    except MissingAPIKeyError as exc:
        print(f"judge: {exc}", file=sys.stderr)
        return 1
    service = JudgeService(resumes, client)
    report = service.run(limit=limit, retry_failed=retry_failed)
    totals = service.counts()
    if as_json:
        print(json.dumps({**report.as_dict(), "totals": totals}))
    else:
        print(format_report(report, totals, service.version))
    return 0


def refusal(*, plan_only: bool, force: bool) -> str | None:
    """Why a run must not start: the judge is off (roadmap 2.8) and nobody forced it."""
    if plan_only or force or USE_JUDGE:
        return None
    return (
        "judge: the resume judge is off - on the 72 postings you labelled it agreed with you "
        "less often than the rules' pick (roadmap 2.8). Nothing uses its answer. "
        "Add --force to run it anyway."
    )


def main() -> None:  # pragma: no cover - argument plumbing
    parser = argparse.ArgumentParser(description="Judge the shortlisted resumes per packet.")
    parser.add_argument("--limit", type=int, default=50, help="at most this many packets")
    parser.add_argument("--plan", action="store_true", help="show what a run would do; no call")
    parser.add_argument(
        "--force", action="store_true", help="run although the judge is off (roadmap 2.8)"
    )
    parser.add_argument(
        "--retry-failed", action="store_true", help="also retry packets whose judging failed"
    )
    parser.add_argument("--json", action="store_true", dest="as_json", help="print a JSON report")
    args = parser.parse_args()
    if reason := refusal(plan_only=args.plan, force=args.force):
        print(reason, file=sys.stderr)
        raise SystemExit(1)
    configure_logging(get_settings())
    raise SystemExit(
        run(
            limit=args.limit,
            plan_only=args.plan,
            retry_failed=args.retry_failed,
            as_json=args.as_json,
        )
    )


if __name__ == "__main__":
    main()
