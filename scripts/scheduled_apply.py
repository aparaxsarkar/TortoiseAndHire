"""One unattended run of the apply worker (roadmap 3.7) - what the launchd agent starts.

    python -m scripts.scheduled_apply            # make apply-schedule-run-now runs it via launchd
    python -m scripts.scheduled_apply --check    # everything except filling: profile, database,
                                                 # browser, confirmations - for testing the setup

Starts the dedicated browser in the background if it isn't up (no focus stolen), captures the
confirmation pages of forms I submitted, scores the new postings, reads their forms and drafts
the answers (the AI spend stops at its own daily $5 / monthly caps), fills the 20 best-ranked
forms across all ATSs (fill-and-stop; Submit is pressed only for an ATS that earned it, 3.6)
and ends with one notification. A
human check waits 10 minutes (not 20: I'm not at the screen), then the job goes to review with
its tab left open. The wrapper `scripts/scheduled_apply.sh` adds Docker / Postgres and
`caffeinate`. Output is counts and job labels - never a personal value.
"""

from __future__ import annotations

import argparse
import sys
import uuid
from pathlib import Path

from app.applying import HumanCheckPolicy
from app.applying.submission import SubmitPolicy
from app.browser import ChromeError, ChromeLauncher, MacNotifier, PlaywrightBrowser
from app.browser.pdf import print_pdf
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.profile import LoadedProfile, ProfileError, load_profile
from app.services.apply import ApplyService
from app.services.autoapply import AutoApplyService
from app.services.filling import FillService
from app.services.scheduled_apply import (
    DraftSummary,
    ScheduledApplyService,
    SchedulePolicy,
    Step,
    cover_step,
    draft_step,
    prepare_step,
)
from scripts.apply import LETTERS_DIR, PROFILE_DIR

WAIT_MINUTES = 10.0
FETCH_FORMS = 100  # new postings per ATS whose form is read (no AI) each run
DRAFT_POSTINGS = 20  # postings drafted per run, best-ranked first (the AI caps bound the spend)
READY_LETTERS = 40  # the next forms to be filled whose letter is redone if it is out of date
LETTER_POSTINGS = 25  # cover letters written per run, best-ranked first (a few spare for failures)


def preparation(loaded: LoadedProfile, settings: Settings) -> list[Step]:  # pragma: no cover
    """Scoring and drafting, as steps that may fail without stopping the run."""
    from app.cover.templates import TemplateError, load_templates
    from app.llm import MissingAPIKeyError
    from app.packets import PacketProfile
    from app.profile.resume_text import area_resumes, load_notes
    from app.services.cover_letters import CoverLetterService
    from app.services.drafting import DraftService
    from app.services.llm import build_llm_client
    from app.services.prepare import PrepareService
    from app.sources.ashby import AshbySource
    from app.sources.greenhouse import GreenhouseSource
    from app.sources.lever import LeverSource

    def prepare() -> int:
        return PrepareService(PacketProfile.from_profile(loaded.profile)).prepare().prepared

    def draft() -> DraftSummary:
        try:
            client = build_llm_client(settings)
        except MissingAPIKeyError:
            return DraftSummary(stopped="no AI key is set")
        service = DraftService(
            area_resumes(loaded),
            client,
            form_sources={
                "greenhouse": GreenhouseSource,
                "lever": LeverSource,
                "ashby": AshbySource,
            },
            notes=load_notes(loaded),
        )
        service.reclassify()
        service.fetch_forms(limit=FETCH_FORMS)
        report = service.run(limit=DRAFT_POSTINGS)
        return DraftSummary(len(report.jobs), float(report.cost_usd), report.stopped)

    def letters() -> DraftSummary:
        try:
            client = build_llm_client(settings)
        except MissingAPIKeyError:
            return DraftSummary(stopped="no AI key is set")
        try:
            templates = load_templates(loaded.base_dir)
        except TemplateError as exc:
            return DraftSummary(stopped=str(exc))
        service = CoverLetterService(
            area_resumes(loaded), client, templates, notes=load_notes(loaded)
        )
        fill = FillService(loaded)
        # first, the letters of forms that are ready to be filled but were written to an older
        # wording: a letter is redone only when a form is waiting to use it
        stale = service.run(limit=READY_LETTERS, redraft=True, only=fill.ready(READY_LETTERS))
        report = service.run(limit=LETTER_POSTINGS, first=fill.letter_only())
        written = len(report.letters) + len(stale.letters)
        return DraftSummary(
            written, float(report.cost_usd + stale.cost_usd), report.stopped or stale.stopped
        )

    return [prepare_step(prepare), draft_step(draft), cover_step(letters)]


def workday_runner(loaded: LoadedProfile, browser: PlaywrightBrowser, private: Path, apply):  # type: ignore[no-untyped-def]  # pragma: no cover - the browser, the Keychain, the DB
    """Workday's share of a run (3.8d): its best-ranked jobs, filled - and, now that Workday has
    earned auto-submit (3.8e), submitted when completely filled (a drafted free-text answer is
    still left for me to read, unless `workday_submit_drafted` is on)."""
    from app.db.repositories.drafts import DraftRepository
    from app.db.repositories.workday_queue import WorkdayQueueRepository
    from app.db.session import session_scope
    from app.keystore import Keychain
    from app.services.workday_accounts import WorkdayAccountService
    from app.services.workday_drafting import build_drafter
    from app.services.workday_fill import WorkdayFillService
    from app.services.workday_liveness import WorkdayLiveness
    from app.services.workday_schedule import WorkdayScheduledService
    from app.services.workday_submit import WorkdaySubmitter

    def candidates(limit: int) -> list[uuid.UUID]:
        with session_scope() as session:
            return WorkdayQueueRepository(session).candidates(limit)

    def url(job_id: uuid.UUID) -> str | None:
        with session_scope() as session:
            return DraftRepository(session).canonical_url(job_id, "workday")

    settings = get_settings()
    accounts = WorkdayAccountService(
        Keychain(),
        email=loaded.profile.personal.email,
        mailbox=browser.workday_mailbox(),
        shots=private / "apply" / "workday",
    )
    return WorkdayScheduledService(
        candidates=candidates,
        url=url,
        live=WorkdayLiveness(),
        accounts=accounts,
        filler=WorkdayFillService(loaded, drafter=build_drafter(loaded, get_settings())),
        new_tab=browser.workday_wizard,
        submitter=(
            WorkdaySubmitter(apply, private_dir=private, drafted_ok=settings.workday_submit_drafted)
            if settings.workday_submit
            else None
        ),
    )


def run(args: argparse.Namespace) -> int:  # pragma: no cover - the browser, the profile, the DB
    settings = get_settings()
    notifier = MacNotifier()
    try:
        loaded = load_profile(settings.private_dir)
    except ProfileError as exc:
        print(f"profile: NOT OK\n{exc}", file=sys.stderr)
        notifier.notify("TortoiseAndHire: apply run failed", "The profile couldn't be read.")
        return 1
    launcher = ChromeLauncher(PROFILE_DIR)
    try:
        started = launcher.start_background()
    except ChromeError as exc:
        print(f"apply: {exc}", file=sys.stderr)
        notifier.notify("TortoiseAndHire: apply run failed", "The browser didn't start.")
        return 1
    print(f"browser: {'started' if started else 'already running'}")
    policy = SchedulePolicy(
        per_run=0 if args.check else args.per_run,
        max_open=args.max_open,
        stale_hours=args.stale_hours,
        workday_per_run=args.workday_per_run,
    )
    with PlaywrightBrowser.connect(launcher.endpoint) as browser:
        apply = ApplyService(
            lambda: browser,
            private_dir=Path(settings.private_dir).expanduser(),
            notifier=notifier,
            human_check=HumanCheckPolicy(wait=WAIT_MINUTES * 60.0),
            leave_open=True,
            submit_policy=SubmitPolicy(daily_cap=settings.autosubmit_daily_cap),
            timezone=settings.timezone,
            mailbox=browser.mailbox(),
            receipts=lambda: browser.receipt_mailbox(newer_than="1d", max_rows=30),
        )
        auto = AutoApplyService(
            FillService(loaded),
            apply,
            pdf=print_pdf,
            letters_dir=Path(settings.private_dir).expanduser() / LETTERS_DIR,
            letter_forms_to_check=settings.letter_forms_to_check,
        )
        steps = [] if args.check else preparation(loaded, settings)  # --check spends nothing
        workday = (
            None
            if args.check
            else workday_runner(loaded, browser, Path(settings.private_dir).expanduser(), apply)
        )
        service = ScheduledApplyService(auto, apply, policy, notifier, steps, workday)
        outcome = service.run(notify=not args.check)
    print(f"profile: ok; summary: {outcome.summary()}")
    print(f"open forms waiting for you: {outcome.open_forms}")
    return 1 if outcome.problems else 0


def main() -> None:  # pragma: no cover - argument plumbing
    parser = argparse.ArgumentParser(description="One unattended run of the apply worker.")
    parser.add_argument("--check", action="store_true", help="fill nothing: test the setup")
    parser.add_argument("--per-run", type=int, default=SchedulePolicy().per_run)
    parser.add_argument("--max-open", type=int, default=SchedulePolicy().max_open)
    parser.add_argument(
        "--stale-hours",
        type=float,
        default=SchedulePolicy().stale_hours,
        help="close forms left open longer than this, to be tried again (0: never)",
    )
    parser.add_argument(
        "--workday-per-run",
        type=int,
        default=SchedulePolicy().workday_per_run,
        help="Workday jobs a run takes after the others (0: none)",
    )
    args = parser.parse_args()
    configure_logging(get_settings())
    raise SystemExit(run(args))


if __name__ == "__main__":
    main()
