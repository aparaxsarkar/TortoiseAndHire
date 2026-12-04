"""What the filler would do with the forms already read (roadmap 3.3b) - nothing is written.

    python -m scripts.fill_report                 # counts, and what sends forms to review
    python -m scripts.fill_report --ats lever
    python -m scripts.fill_report --top 40        # more of the review reasons

Runs the answer mapper over every stored form of a job I may still apply to, with my profile
and the drafted answers, and prints counts plus the *employer's* question text behind each
review - never an answer. Fix a review by adding a `standing_answers` entry to `profile.yml`
(or filling the profile field it names).
"""

from __future__ import annotations

import argparse
import sys

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.profile import ProfileError, load_profile
from app.services.filling import FillService, reasons, summary


def main() -> None:  # pragma: no cover - profile and DB
    parser = argparse.ArgumentParser(description="What the filler would do with the stored forms.")
    parser.add_argument("--ats", default=None, help="only this ATS (lever, greenhouse, ashby)")
    parser.add_argument("--top", type=int, default=25, help="how many review reasons to list")
    args = parser.parse_args()
    configure_logging(get_settings())
    try:
        loaded = load_profile(get_settings().private_dir)
    except ProfileError as exc:
        print(f"profile: NOT OK\n{exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    plans = FillService(loaded).plans(ats=args.ats)
    counts = summary(plans)
    print(
        f"{counts.get('forms', 0)} form(s), {counts.get('forms_clean', 0)} with nothing for me; "
        f"questions: {counts.get('fill', 0)} filled, {counts.get('blank', 0)} left blank, "
        f"{counts.get('review', 0)} need an answer"
    )
    for label, why, n, forms in reasons(plans)[: args.top]:
        print(f"{n:4} q / {forms:3} forms  {label}   [{why}]")


if __name__ == "__main__":
    main()
