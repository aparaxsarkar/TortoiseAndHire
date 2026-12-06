"""Write cover letters for the jobs that have a place for one (roadmap 3.9).

    python -m scripts.cover --plan            # how many jobs need a letter; no AI
    python -m scripts.cover                   # write up to 3 (research, write, check, rewrite)
    python -m scripts.cover --limit 20
    python -m scripts.cover --job JOB_ID      # one job
    python -m scripts.cover --show            # print this run's finished letters to read
    python -m scripts.cover --read            # print every usable stored letter; no AI
    python -m scripts.cover --redraft         # redo letters made under an older prompt
    python -m scripts.cover --ready           # redo out-of-date letters of forms about to be filled
    python -m scripts.cover --waiting         # the letters of the forms waiting for your Submit
    python -m scripts.cover --retry-review    # try again the letters that did not pass
    python -m scripts.cover --init-template   # start your private cover-letter.yml (an example)

The letter is your own sentences with blanks, kept in your private folder (`cover-letter.yml`,
next to `profile.yml`: it says where you have worked, so it is never in the repo). Per job,
best-ranked first: the company is looked up on the web (once per company) and the model fills only
the blanks - what the company does, the sector, a product -
each checked in code. Your resume, notes, name and contact details are never sent: the
letterhead and sign-off are added here, on the laptop.

Prints counts and costs; the letters themselves only with --show / --read (they are for you to
read, not for logs). The spend stops at the AI client's own daily and monthly caps.
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
import uuid

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.cover.templates import EXAMPLE_YAML, TEMPLATE_FILE, TemplateError, load_templates
from app.llm import MissingAPIKeyError
from app.profile import ProfileError, load_profile
from app.profile.resume_text import area_resumes, load_notes
from app.services.cover_letters import CoverLetterService, CoverReport
from app.services.filling import FillService
from app.services.llm import build_llm_client


def format_report(report: CoverReport) -> str:
    counts = "  ".join(f"{k} {v}" for k, v in sorted(report.counts.items())) or "none"
    lines = [
        f"cover letters: {counts}",
        f"  cost ${report.cost_usd:.4f}; {report.searches} web search(es)",
    ]
    for company, title, status in report.letters:
        lines.append(f"    {company[:30]} - {title[:60]}: {status}")
    if report.not_sent:
        lines.append(f"  {report.not_sent} job(s) skipped: their resume failed the contact check")
    if report.stopped:
        lines.append(f"  stopped early: {report.stopped}")
    return "\n".join(lines)


def run(args: argparse.Namespace) -> int:  # pragma: no cover - profile, DB, network, API
    settings = get_settings()
    try:
        loaded = load_profile(settings.private_dir)
    except ProfileError as exc:
        print(f"profile: NOT OK\n{exc}", file=sys.stderr)
        return 1
    if args.init_template:
        target = loaded.base_dir / TEMPLATE_FILE
        if target.exists():
            print(f"{target} already exists: not overwritten", file=sys.stderr)
            return 1
        target.write_text(EXAMPLE_YAML, encoding="utf-8")
        target.chmod(0o600)
        print(f"wrote {target}: a fictional example. Replace it with your own experience.")
        return 0
    try:
        templates = load_templates(loaded.base_dir)
    except TemplateError as exc:
        print(f"cover: {exc}", file=sys.stderr)
        return 1
    client = None
    if not (args.plan or args.read):
        try:
            client = build_llm_client(settings)
        except MissingAPIKeyError as exc:
            print(f"cover: {exc}", file=sys.stderr)
            return 1
    try:
        service = CoverLetterService(
            area_resumes(loaded), client, templates, notes=load_notes(loaded)
        )
    except ValueError as exc:  # notes that failed the contact check
        print(f"cover: {exc}", file=sys.stderr)
        return 1
    if args.plan:
        pending = service.pending(redraft=args.redraft)
        print(f"{len(pending)} job(s) with a cover letter box and no letter yet")
        for work in pending[:10]:
            print(f"    {work.company[:30]} - {work.title[:60]}")
        return 0
    today = dt.date.today()
    if args.waiting:
        from datetime import timedelta

        from app.db.repositories.apply_attempts import ApplyAttemptRepository
        from app.db.session import session_scope

        since = dt.datetime.now(dt.UTC) - timedelta(hours=48)
        with session_scope() as session:
            ids = set(ApplyAttemptRepository(session).waiting_with_letter(since))
        shown = service.finished(loaded.profile, today, only=ids)
        for company, title, text in shown:
            print(f"\n=== {company} - {title}\n\n{text}")
        print(f"\n{len(shown)} filled form(s) with a cover letter are waiting for your Submit")
        return 0
    if args.read:
        done = service.finished(loaded.profile, today)
        for company, title, text in done:
            print(f"\n=== {company} - {title}\n\n{text}")
        print(f"\n{len(done)} letter(s)")
        return 0
    job = uuid.UUID(args.job) if args.job else None
    fill = FillService(loaded)
    report = service.run(
        limit=args.limit,
        redraft=args.redraft or args.ready,
        retry_review=args.retry_review,
        job_id=job,
        first=fill.letter_only(),  # forms that only need their letter go first
        only=fill.ready(args.limit) if args.ready else None,
    )
    print(format_report(report))
    if args.show:
        shown = service.finished(loaded.profile, today, only=set(report.job_ids))
        for company, title, text in shown:
            print(f"\n=== {company} - {title}\n\n{text}")
        missing = len(report.job_ids) - len(shown)
        if missing:
            print(f"\n{missing} letter(s) not usable (review or failed): they are not sent")
    return 0


def main() -> None:  # pragma: no cover - argument plumbing
    parser = argparse.ArgumentParser(description="Write cover letters.")
    parser.add_argument("--limit", type=int, default=3, help="write at most this many letters")
    parser.add_argument("--job", default=None, metavar="JOB_ID", help="just this job")
    parser.add_argument("--plan", action="store_true", help="what needs a letter; no AI")
    parser.add_argument("--show", action="store_true", help="print this run's letters")
    parser.add_argument("--read", action="store_true", help="print every usable letter; no AI")
    parser.add_argument(
        "--ready",
        action="store_true",
        help="redo the out-of-date letters of the next forms that are ready to be filled",
    )
    parser.add_argument(
        "--waiting",
        action="store_true",
        help="print the letters of the forms filled and waiting for your Submit; no AI",
    )
    parser.add_argument(
        "--init-template", action="store_true", help="create cover-letter.yml from the example"
    )
    parser.add_argument("--redraft", action="store_true", help="redo letters under an old prompt")
    parser.add_argument(
        "--retry-review", action="store_true", help="try again the letters that did not pass"
    )
    args = parser.parse_args()
    configure_logging(get_settings())
    raise SystemExit(run(args))


if __name__ == "__main__":
    main()
