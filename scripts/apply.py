"""The apply worker's browser harness (roadmap 3.1).

    python -m scripts.apply --chrome        # start the dedicated Chrome (or say it's up)
    python -m scripts.apply --fixture       # dry run: fill the saved fixture, print the audit
    python -m scripts.apply --fixture --record --job JOB_ID   # ... and log it as an attempt
    python -m scripts.apply --fixture --challenge   # ... on a page with a (made-up) human check
    python -m scripts.apply --lever [--limit 3]   # fill Lever forms for real (fill-and-stop)
    python -m scripts.apply --greenhouse [--limit 3]   # ... and Greenhouse's (roadmap 3.4)
    python -m scripts.apply --ashby [--limit 3]        # ... and Ashby's (roadmap 3.5)
    python -m scripts.apply --greenhouse --with-cover-letter   # only forms with a cover letter box
    python -m scripts.apply --status        # attempts so far, by status; clean runs per ATS
    python -m scripts.apply --confirm       # capture the confirmation pages of forms you submitted
    python -m scripts.apply --flag JOB_ID   # a submitted job had a wrong field: not a clean run
    python -m scripts.apply --workday-account JOB_ID   # Workday: this job's employer account
    python -m scripts.apply --skip JOB_ID [--reason "..."]   # closed, not applying: skip it
    python -m scripts.apply --lever --auto-submit   # (refused until Lever has 20 clean runs)

The dedicated browser is Chrome for Testing (`playwright install chromium`): a separate app
from your everyday Chrome. It has its own profile (`~/Library/Application Support/
TortoiseAndHire/browser-profile`, outside the repo and any cloud sync) and a debugging port on
127.0.0.1 only; sign in to anything you need (Gmail, for emailed codes) *in that window*. It is
an ordinary visible browser - nothing is done to hide that it's automated (ADR-0014).
`--fixture` fills a saved, made-up Greenhouse-style page
(`tests/fixtures/forms/greenhouse_like.html`) with your name, email,
phone and resume, reads every field back, and takes screenshots into the private folder
(`apply/<id>/`). It never submits: fill-and-stop. The printout names fields, sources and
verified-flags - never a value.

`--lever` fills the forms of the top-ranked Lever jobs whose every question is answered
(roadmap 3.3c): one tab per job in the dedicated Chrome, every field read back, the tab left
open on the filled form. **It never submits** - you read it and press Submit (hCaptcha
included). A job with a question nothing can answer yet is skipped (`make fill-report` lists
them; `--include-incomplete` fills the rest of such a form anyway and marks it needs_review).
`--job ID` does one job; `--redo` (with `--job`) fills it again after an earlier
attempt. Uploading the resume lets Lever read it into the form's fields
within a few seconds - that is the employer's own form, and nothing is sent until you submit.

`--challenge` tries the pause-and-resume (roadmap 3.2) by hand: the fixture shows a made-up
"human check"; the tab comes to the front, a macOS notification fires, and the job waits
until you press the button on the page (or `--wait-minutes` pass: then it ends needs_review).
Nothing is clicked for you - the worker only looks, notifies and waits.
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
import uuid
from collections.abc import Sequence
from pathlib import Path

from app.applying import (
    AttemptSpec,
    Driver,
    FieldAudit,
    FieldKind,
    HumanCheckPolicy,
    PlanField,
    fill_form,
)
from app.applying.submission import SubmitPolicy
from app.browser import ChromeError, ChromeLauncher, MacNotifier, PlaywrightBrowser
from app.browser.chrome import DEFAULT_PORT
from app.browser.fixture_server import FixtureServer
from app.browser.pdf import print_pdf
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.profile import LoadedProfile, ProfileError, load_profile

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "forms" / "greenhouse_like.html"
SUPPORT = Path.home() / "Library" / "Application Support" / "TortoiseAndHire"
LETTERS_DIR = "cover-letters"  # in the private folder: the printed letters (PDFs)
PROFILE_DIR = SUPPORT / "browser-profile"  # (the old Google Chrome one was "chrome-profile")


def _field(
    key: str, label: str, selector: str, kind: FieldKind, source: str, value: str
) -> PlanField:
    return PlanField(key, label, selector, kind, source, value)


def fixture_plan(loaded: LoadedProfile) -> list[PlanField]:
    """What goes where on the fixture form, from the profile. Facts only the profile holds;
    eligibility questions are not part of this fixture (they come verbatim from the profile in
    the real fillers, or the job goes to review)."""
    who = loaded.profile.personal
    mine = "profile:personal."
    resume = str(loaded.resume_path("sde"))
    return [
        _field(
            "first_name", "First Name", "#first_name", "text", mine + "first_name", who.first_name
        ),
        _field("last_name", "Last Name", "#last_name", "text", mine + "last_name", who.last_name),
        _field("email", "Email", "#email", "text", mine + "email", who.email),
        _field("phone", "Phone", "#phone", "text", mine + "phone", who.phone),
        _field("resume", "Resume/CV", "#resume", "file", "resume:sde", resume),
        _field("source", "How did you hear", "#source", "select", "constant", "Job board"),
        _field("q_why", "Why Acme?", "#question_why", "textarea", "constant", "A fixture answer."),
    ]


def format_audit(audits: Sequence[FieldAudit]) -> str:
    lines = [f"{'field':<14}{'kind':<10}{'source':<34}{'written':<9}{'verified':<9}problem"]
    for a in audits:
        written = "yes" if a.written else "NO"
        verified = "yes" if a.verified else "NO"
        lines.append(
            f"{a.key:<14}{a.kind:<10}{a.source:<34}{written:<9}{verified:<9}{a.problem or ''}"
        )
    lines.append(
        f"{sum(a.verified for a in audits)} of {len(audits)} field(s) written and read back right"
    )
    return "\n".join(lines)


def challenge_plan(loaded: LoadedProfile) -> list[PlanField]:
    who = loaded.profile.personal
    mine = "profile:personal."
    return [
        _field(
            "first_name", "First Name", "#first_name", "text", mine + "first_name", who.first_name
        ),
        _field("email", "Email", "#email", "text", mine + "email", who.email),
    ]


def try_challenge(loaded: LoadedProfile, browser: PlaywrightBrowser, minutes: float) -> int:
    """Dry run on the human-check fixture: pause, notify, wait for me, resume. No database."""
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    folder = Path(get_settings().private_dir).expanduser() / "apply" / f"dry-run-{stamp}"
    with FixtureServer(FIXTURE.parent) as server:
        spec = AttemptSpec(
            "dry-run",
            "Acme Robotics - Software Engineer Intern (fixture)",
            server.url("human_check.html", "mode=visible"),
            challenge_plan(loaded),
            folder,
        )
        policy = HumanCheckPolicy(wait=minutes * 60.0, poll=1.0)
        print(f"waiting up to {minutes:g} min for the check: press the button on the page")
        [result] = Driver(browser, notifier=MacNotifier(), policy=policy).run([spec])
    print(format_audit(result.fields))
    print(f"{result.status.value}" + (f" ({result.error})" if result.error else ""))
    print("human checks:", result.human_checks)
    return 0 if result.status.value == "filled" else 2


def run_lever(
    args: argparse.Namespace, launcher: ChromeLauncher, private: Path, ats: str = "lever"
) -> int:
    """Fill the top forms of one ATS that are fully answered, leave their tabs open."""
    from app.services.apply import ApplyService, SubmitRefused
    from app.services.autoapply import AutoApplyService
    from app.services.filling import FillService

    settings = get_settings()
    try:
        loaded = load_profile(settings.private_dir)
    except ProfileError as exc:
        print(f"profile: NOT OK\n{exc}", file=sys.stderr)
        return 1
    policy = HumanCheckPolicy(wait=args.wait_minutes * 60.0)
    with PlaywrightBrowser.connect(launcher.endpoint) as browser:
        apply = ApplyService(
            lambda: browser,
            private_dir=private,
            notifier=MacNotifier(),
            human_check=policy,
            leave_open=True,
            submit_policy=SubmitPolicy(daily_cap=settings.autosubmit_daily_cap),
            timezone=settings.timezone,
            mailbox=browser.mailbox(),
        )
        try:
            run = AutoApplyService(
                FillService(loaded),
                apply,
                pdf=print_pdf,
                letters_dir=private / LETTERS_DIR,
                letter_forms_to_check=settings.letter_forms_to_check,
            ).run(
                ats=ats,
                limit=args.limit,
                include_incomplete=args.include_incomplete,
                job_id=uuid.UUID(args.job) if args.job else None,
                redo=args.redo,
                submit=args.auto_submit,
                with_cover_letter=args.with_cover_letter,
            )
        except SubmitRefused as exc:
            print(f"apply: auto-submit refused - {exc}", file=sys.stderr)
            return 1
    print(
        f"considered {run.considered}: {run.already_attempted} already attempted, "
        f"{run.incomplete} waiting on an answer, {run.no_link} without a link, "
        f"{len(run.attempts)} filled in the browser"
    )
    for plan, result in run.attempts:
        good = sum(a.verified for a in result.fields)
        note = f" ({result.error})" if result.error else ""
        print(
            f"  {plan.company} - {plan.title}: {result.status.value}{note}; "
            f"{good} of {len(result.fields)} field(s) written and read back right"
        )
        for audit in result.fields:
            if not audit.verified:
                print(f"      not done: {audit.label} - {audit.problem}")
    if run.held_for_letter:
        print(
            f"{run.held_for_letter} left for you to read and submit: the first "
            f"{settings.letter_forms_to_check} forms with a cover letter are checked by you first"
        )
    if run.capped:
        print(f"{run.capped} left for you to submit: today's caps would have been passed")
    if any(r.status.value != "submitted" for _, r in run.attempts):
        print(
            "The tabs still open are in the dedicated Chrome: read each form and press Submit "
            "yourself, then run `make apply a=--confirm` to capture the confirmation pages."
        )
    return 0


def run_workday_account(
    job_id: uuid.UUID, launcher: ChromeLauncher, private: Path, *, fill: bool = False
) -> int:  # pragma: no cover - Chrome, the Keychain, the mailbox, the DB
    """Open one Workday job's apply page in the dedicated browser and settle the account there
    (roadmap 3.8b): sign in, or create the account and verify it from Workday's email. The tab
    is left open - signed in for the wizard, or on whatever stopped it for me. Prints statuses
    only: never the password, never the email."""
    from app.applying.workday import Liveness
    from app.db.repositories.drafts import DraftRepository
    from app.db.session import session_scope
    from app.keystore import Keychain
    from app.services.workday_accounts import Status, WorkdayAccountService
    from app.services.workday_liveness import WorkdayLiveness

    settings = get_settings()
    try:
        loaded = load_profile(settings.private_dir)
    except ProfileError as exc:
        print(f"profile: NOT OK\n{exc}", file=sys.stderr)
        return 1
    with session_scope() as session:
        url = DraftRepository(session).canonical_url(job_id, "workday")
    if url is None:
        print("apply: that job has no Workday posting", file=sys.stderr)
        return 1
    # one question to the posting's own address first: a closed job is closed in the database
    # (and nothing is made for it); Workday in maintenance is "try later" - no browser needed
    live = WorkdayLiveness().check(job_id)
    if live is Liveness.CLOSED:
        print("That posting is closed (now closed in the database): pick another job.")
        return 4
    if live is Liveness.UNAVAILABLE:
        print("Workday is down for maintenance (usually a weekend window): try again later.")
        return 3
    try:
        started = launcher.start()
    except ChromeError as exc:
        print(f"apply: {exc}", file=sys.stderr)
        return 1
    print(f"Browser: {launcher.endpoint} - {'started' if started else 'already running'}")
    with PlaywrightBrowser.connect(launcher.endpoint) as browser:
        service = WorkdayAccountService(
            Keychain(),
            email=loaded.profile.personal.email,
            mailbox=browser.workday_mailbox(),
            shots=private / "apply" / "workday",
        )
        tab = browser.workday_wizard() if fill else browser.workday_session()
        result = service.ensure(tab, url)
        outcome = None
        if fill and result.status is Status.READY:
            from app.services.workday_drafting import build_drafter
            from app.services.workday_fill import WorkdayFillService

            filler = WorkdayFillService(loaded, drafter=build_drafter(loaded, settings))
            outcome = filler.run(tab, filler.context(job_id))  # type: ignore[arg-type]
            filler.record(job_id, url, outcome)
    print(
        f"account {result.key}: {result.status.value}"
        + (f" ({result.reason})" if result.reason else "")
    )
    if result.reason == "workday_unavailable":
        print("Workday is down for maintenance (usually a weekend window): try again later.")
        return 3
    if fill and outcome is not None:
        done = sum(a.verified for a in outcome.audits)
        print(
            f"steps filled: {', '.join(outcome.steps) or 'none'}; "
            f"{done} of {len(outcome.audits)} fields written and read back right"
        )
        print(f"stopped: {outcome.stopped}")
    print("created now" if result.created else "no new account was made")
    print(
        "The tab is left open" + (" - signed in." if result.status is Status.READY else " for you.")
    )
    if result.status is not Status.READY:
        MacNotifier().notify(
            "TortoiseAndHire: a Workday account needs you", f"{result.key}: {result.reason}"
        )
    return 0 if result.status is Status.READY else 2


def run(args: argparse.Namespace) -> int:  # pragma: no cover - Chrome, the profile, the DB
    settings = get_settings()
    private = Path(settings.private_dir).expanduser()
    launcher = ChromeLauncher(PROFILE_DIR, port=args.port, headless=args.headless)
    if args.status:
        from app.services.apply import ApplyService

        service = ApplyService(
            lambda: PlaywrightBrowser.connect(launcher.endpoint), private_dir=private
        )
        print("attempts:", service.counts() or "none yet")
        clean = service.clean_runs()
        needed = SubmitPolicy().clean_needed
        for ats in ("lever", "greenhouse", "ashby"):
            have = clean.get(ats, 0)
            note = "auto-submit earned" if have >= needed else "not earned"
            print(f"  clean runs, {ats}: {have} of {needed} ({note})")
        for waiting in service.waiting_on_me():
            print(f"  needs you: {waiting.label} - {waiting.reason}\n    {waiting.url}")
        return 0
    if args.flag:
        from app.services.apply import ApplyError, ApplyService

        try:
            ApplyService(
                lambda: PlaywrightBrowser.connect(launcher.endpoint), private_dir=private
            ).flag_wrong(uuid.UUID(args.flag))
        except ApplyError as exc:
            print(f"apply: {exc}", file=sys.stderr)
            return 1
        print("flagged: that run no longer counts as clean")
        return 0
    if args.workday_account:
        return run_workday_account(uuid.UUID(args.workday_account), launcher, private)
    if args.workday:
        return run_workday_account(uuid.UUID(args.workday), launcher, private, fill=True)
    if args.skip:
        from app.services.apply import ApplyError, ApplyService

        try:
            done = ApplyService(
                lambda: PlaywrightBrowser.connect(launcher.endpoint), private_dir=private
            ).skip_job(uuid.UUID(args.skip), reason=args.reason)
        except ApplyError as exc:
            print(f"apply: {exc}", file=sys.stderr)
            return 1
        print(f"skipped: out of the queue for good; {done} waiting attempt(s) settled")
        print("(undo it on the review page's skipped list with unskip)")
        return 0
    try:
        started = launcher.start()
    except ChromeError as exc:
        print(f"apply: {exc}", file=sys.stderr)
        return 1
    state = "started" if started else "already running"
    print(f"Browser: {launcher.endpoint}  (profile {PROFILE_DIR}) - {state}")
    if args.confirm:
        from app.services.apply import ApplyService

        with PlaywrightBrowser.connect(launcher.endpoint) as browser:
            found = ApplyService(
                lambda: browser,
                private_dir=private,
                receipts=lambda: browser.receipt_mailbox(newer_than="1d", max_rows=30),
            ).collect_confirmations()
        captured = [item for item in found if item.kind == "submitted"]
        duplicates = [item for item in found if item.kind == "duplicate"]
        for item in captured:
            print(f"  submitted: {item.label} ({item.verdict or 'auto'})")
        for item in duplicates:
            first = "the worker" if item.already_by == "auto" else "you"
            print(
                f"  duplicate, discarded: {item.label} - already submitted earlier (by {first});"
                " this tab was a second submission and is not counted"
            )
        print(
            f"{len(captured)} confirmation page(s) captured"
            + (f", {len(duplicates)} duplicate(s) discarded" if duplicates else "")
        )
        return 0
    if args.lever or args.greenhouse or args.ashby:
        if args.redo and not args.job:
            print("apply: --redo needs --job JOB_ID", file=sys.stderr)
            return 1
        return run_lever(
            args,
            launcher,
            private,
            "greenhouse" if args.greenhouse else "ashby" if args.ashby else "lever",
        )
    if not args.fixture:
        return 0
    try:
        loaded = load_profile(settings.private_dir)
    except ProfileError as exc:
        print(f"profile: NOT OK\n{exc}", file=sys.stderr)
        return 1
    plan, url = fixture_plan(loaded), FIXTURE.as_uri()
    with PlaywrightBrowser.connect(launcher.endpoint) as browser:
        if args.challenge:
            return try_challenge(loaded, browser, args.wait_minutes)
        if args.record:
            if not args.job:
                print("apply: --record needs --job JOB_ID", file=sys.stderr)
                return 1
            from app.services.apply import ApplyService

            result = ApplyService(lambda: browser, private_dir=private).run(
                uuid.UUID(args.job), ats="fixture", url=url, plan=plan, resume_key="sde"
            )
            print(format_audit(result.fields))
            error = f" ({result.error})" if result.error else ""
            print(f"attempt {result.id}: {result.status.value}{error}")
            print("screenshots:", ", ".join(result.screenshots))
            return 0
        page = browser.new_page()
        try:
            page.goto(url)
            audits = fill_form(page, plan)
            stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            shot = private / "apply" / f"dry-run-{stamp}" / "filled.png"
            page.screenshot(shot)
        finally:
            page.close()
    print(format_audit(audits))
    print("screenshot:", shot)
    return 0 if all(a.verified for a in audits) else 2


def main() -> None:  # pragma: no cover - argument plumbing
    parser = argparse.ArgumentParser(description="The apply worker's browser harness.")
    parser.add_argument("--chrome", action="store_true", help="start the dedicated Chrome")
    parser.add_argument("--fixture", action="store_true", help="fill the saved fixture form")
    parser.add_argument(
        "--challenge", action="store_true", help="with --fixture: a page with a made-up human check"
    )
    parser.add_argument(
        "--wait-minutes", type=float, default=20.0, help="how long a human check may wait for me"
    )
    parser.add_argument(
        "--lever", action="store_true", help="fill real Lever forms (fill-and-stop)"
    )
    parser.add_argument(
        "--greenhouse", action="store_true", help="fill real Greenhouse forms (fill-and-stop)"
    )
    parser.add_argument(
        "--ashby", action="store_true", help="fill real Ashby forms (fill-and-stop)"
    )
    parser.add_argument(
        "--limit", type=int, default=3, help="with --lever / --greenhouse / --ashby: how many"
    )
    parser.add_argument(
        "--include-incomplete", action="store_true", help="with --lever: also forms with a gap"
    )
    parser.add_argument(
        "--with-cover-letter",
        action="store_true",
        help="only forms that have a cover letter box (optional ones too): each carries a letter",
    )
    parser.add_argument(
        "--redo", action="store_true", help="with --lever --job ID: fill that job again"
    )
    parser.add_argument("--record", action="store_true", help="with --fixture: log an attempt")
    parser.add_argument("--job", default=None, help="the job an attempt belongs to (--record)")
    parser.add_argument("--status", action="store_true", help="attempts so far, by status")
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="capture the confirmation pages of forms you submitted (open tabs); counts clean runs",
    )
    parser.add_argument(
        "--flag", default=None, metavar="JOB_ID", help="a submitted job had a wrong field"
    )
    parser.add_argument(
        "--workday-account",
        default=None,
        metavar="JOB_ID",
        help="Workday: open this job's apply page and get signed in (creating the account)",
    )
    parser.add_argument(
        "--workday",
        default=None,
        metavar="JOB_ID",
        help="Workday: the account (as --workday-account), then fill the wizard (fill-and-stop)",
    )
    parser.add_argument(
        "--skip",
        default=None,
        metavar="JOB_ID",
        help="I closed this form without submitting: skip the job for good",
    )
    parser.add_argument("--reason", default=None, help="with --skip: why (kept on the skip)")
    parser.add_argument(
        "--auto-submit",
        action="store_true",
        help="with --lever / --greenhouse / --ashby: press Submit - only after 20 clean runs",
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--headless", action="store_true", help="no window (tests)")
    args = parser.parse_args()
    configure_logging(get_settings())
    raise SystemExit(run(args))


if __name__ == "__main__":
    main()
