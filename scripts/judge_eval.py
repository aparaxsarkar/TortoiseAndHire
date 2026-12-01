"""Is Haiku good enough as the resume judge? (roadmap 2.8)

    python -m scripts.judge_eval                 # how many postings are labelled
    python -m scripts.judge_eval --sample 60     # draw the test set (no AI)
    python -m scripts.judge_eval --resample 72   # draw it again - only while nothing is labelled
    python -m scripts.judge_eval --plan          # what a run would cost (no AI)
    python -m scripts.judge_eval --run           # Haiku x3 and Sonnet x3 per labelled posting
    python -m scripts.judge_eval --run --runs 5

Label the test set on the review page's "Label resumes" tab (`make review`).
A run sends the judge's own request - resumes with contact details removed and
the posting excerpt - with the response cache off, and scores each model
against your picks. Prints scores, costs and posting titles; the judge's
reasons quote your resumes, so they go only to the private folder
(evals/judge-<time>.json).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.llm import MissingAPIKeyError
from app.llm.routes import HAIKU, SONNET
from app.profile import ProfileError, load_profile
from app.profile.resume_text import area_resumes
from app.resume_choice.evaluation import MARGINS
from app.services.judge_eval import EvalReport, JudgeEvalService, LabelError
from app.services.llm import build_llm_client

_SHORT = {HAIKU: "Haiku", SONNET: "Sonnet"}


def format_report(report: EvalReport) -> str:
    judged = sum(1 for c in report.cases if c.runs)
    lines = [f"{judged} labelled posting(s) judged"]
    if report.waiting:
        lines.append(
            f"{report.waiting} waiting: their shortlisted resumes are one file today "
            "(they count once the files differ)"
        )
    if report.skipped:
        lines.append(f"{report.skipped} skipped: a resume is unusable or the posting has no text")
    if report.stopped:
        lines.append(f"STOPPED EARLY: {report.stopped} - the scores cover what was done")
    hits, total = report.shortlist_hits, report.shortlist_total
    if total:
        lines.append(
            f"shortlist held the resume you'd send: {hits} of {total} ({hits / total:.0%})"
        )
    lines.append(
        f"rules' pick agrees with you (where the shortlist had yours): {report.rules_agreement:.0%}"
    )
    header = "model   agree  majority  consistent  failures  cost"
    lines += ["", header]
    for model, s in report.scores.items():
        cost = report.cost_usd.get(model, 0)
        lines.append(
            f"{_SHORT.get(model, model):<7} {s.agreement:>5.0%}  {s.majority_agreement:>8.0%}"
            f"  {s.consistency:>10.0%}  {s.failures:>8}  ${cost:.4f}"
        )
    lines += ["", "keep the rules' pick unless the judge leads it by N points:"]
    lines.append("model   " + "  ".join(f"N={m:<3}" for m in MARGINS))
    for model, s in report.scores.items():
        row = "  ".join(f"{s.with_margin[m]:>5.0%}" for m in MARGINS)
        lines.append(f"{_SHORT.get(model, model):<7} {row}")
    if report.passes is not None:
        lines += ["", f"Haiku stays the judge: {'YES' if report.passes else 'NO'}"]
        lines += [f"  {r}" for r in report.reasons]
    new = JudgeEvalService.needing_new(report)
    if new:
        total = sum(len(v) for v in new.values())
        inferred = sum(1 for v in new.values() for c in v if c.inferred)
        kinds = ", ".join(f"{k.replace('_', ' ')} {len(v)}" for k, v in sorted(new.items()))
        lines += ["", f"postings that need a resume you don't have yet: {total} ({kinds})"]
        if inferred:
            lines.append(
                f"  {inferred} of them from 'Either' on a data science / quant title - "
                "left out of the scoring"
            )
    odd = JudgeEvalService.suspects(report)
    if odd:
        lines += [
            "",
            f"labelled with a resume, but the title looks like data science / quant: {len(odd)}",
        ]
        lines += [
            f"  you {c.choice:<9} {c.company[:24]} - {c.title[:50]}  (relabel if a placeholder)"
            for c in odd
        ]
    left_out = JudgeEvalService.misses(report)
    if left_out:
        lines += [
            "",
            f"the shortlist left out your pick on {len(left_out)} (not the judge's miss):",
        ]
        for c in left_out:
            seen = "+".join(sorted(c.candidates or ()))
            lines.append(
                f"  you {c.choice:<9} shortlist {seen:<22} {c.company[:24]} - {c.title[:50]}"
            )
    for model in report.scores:
        missed = JudgeEvalService.disagreements(report, model)
        if missed:
            lines += ["", f"{_SHORT.get(model, model)} disagreed with you on {len(missed)}:"]
            for c in missed:
                picks = ", ".join(str(r.winner) for r in c.runs[model])
                lines.append(
                    f"  you {c.choice:<9} rules {c.rules_pick:<9} {_SHORT.get(model, model)} "
                    f"[{picks}]  {c.company[:24]} - {c.title[:50]}"
                )
    return "\n".join(lines)


def run(args: argparse.Namespace) -> int:  # pragma: no cover - profile, DB, API
    settings = get_settings()
    try:
        loaded = load_profile(settings.private_dir)
    except ProfileError as exc:
        print(f"profile: NOT OK\n{exc}", file=sys.stderr)
        return 1
    resumes = area_resumes(loaded)
    if args.sample:
        added = JudgeEvalService(resumes).sample(args.sample)
        print(f"added {added} posting(s) to the test set")
    if args.resample:
        try:
            size = JudgeEvalService(resumes).resample(args.resample)
        except LabelError as exc:
            print(f"judge-eval: {exc}", file=sys.stderr)
            return 1
        print(f"test set drawn again: {size} posting(s)")
    service = JudgeEvalService(resumes)
    done, total = service.progress()
    print(f"test set: {done} of {total} labelled (review page -> Label resumes)")
    if args.plan or args.run:
        jobs, bound = service.plan(runs=args.runs)
        print(f"a run: {jobs} posting(s) x {args.runs} runs x Haiku + Sonnet, at most ${bound:.2f}")
        if done < total:
            every, most = service.plan(runs=args.runs, everything=True)
            print(f"  (all {every} labelled: at most ${most:.2f})")
    if not args.run:
        return 0
    if done == 0:
        print("nothing labelled yet", file=sys.stderr)
        return 1
    try:
        client = build_llm_client(settings)
    except MissingAPIKeyError as exc:
        print(f"judge-eval: {exc}", file=sys.stderr)
        return 1
    report = JudgeEvalService(resumes, client).run(runs=args.runs)
    print(format_report(report))
    out = Path(settings.private_dir).expanduser() / "evals"
    out.mkdir(exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y-%m-%d-%H%M")
    path = out / f"judge-{stamp}.json"
    path.write_text(json.dumps(report.as_dict(), indent=1, default=str), encoding="utf-8")
    print(f"\nfull results, with the judge's reasons: {path}")
    return 0


def main() -> None:  # pragma: no cover - argument plumbing
    parser = argparse.ArgumentParser(description="Evaluate the resume judge (roadmap 2.8).")
    parser.add_argument("--sample", type=int, default=0, help="add N postings to the test set")
    parser.add_argument(
        "--resample", type=int, default=0, help="draw N again (only while nothing is labelled)"
    )
    parser.add_argument("--plan", action="store_true", help="what a run would cost; no AI")
    parser.add_argument("--run", action="store_true", help="run the evaluation")
    parser.add_argument("--runs", type=int, default=3, help="runs per model per posting")
    args = parser.parse_args()
    configure_logging(get_settings())
    raise SystemExit(run(args))


if __name__ == "__main__":
    main()
