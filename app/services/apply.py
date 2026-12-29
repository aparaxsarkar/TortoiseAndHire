"""Run application attempts in the browser and log them (roadmap 3.1, 3.2).

`run_batch` takes jobs - each with its form's URL and a fill plan (what to put in which field,
from where) - and, for every one:

1. records the attempt first (`queued`, committed), so a crash still leaves a row;
2. hands the lot to the `Driver` (`app.applying.driver`): a fresh tab per job, the form loaded
   and screenshotted, every field filled and read back, screenshotted again. A **human check**
   pauses that job (tab to the front, a desktop notification) while the others carry on; a
   check I don't clear within the policy's wait ends the job `needs_review` with the error
   `human_check: <kind>` and its tab left open on the filled form;
3. saves each outcome the moment it's known: `filled` when every field was written and read
   back right, `needs_review` when any wasn't (or the plan was empty - nothing mapped, or a
   human check went unanswered), `failed` when the browser itself failed. **It never submits** -
   fill-and-stop (ADR-0014 §5): I press Submit, or a later step captures the confirmation page
   and calls `record_submission`.

`run` is `run_batch` for one job. `record_submission` is the one place an attempt becomes
`submitted` and its job becomes applied - through `write_application(via="autoapply")`, the
existing single write path (ADR-0011 addendum, 2026-12-02).

The audit stores field names, sources and verified-flags, never values; screenshots (they
show my details) go under the private folder, never the repo. Logs carry ids, kinds and counts.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import time
import uuid
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.applying import (
    AttemptSpec,
    AttemptStatus,
    Browser,
    Driver,
    DriveResult,
    FieldAudit,
    HumanCheckPolicy,
    LiveQuestion,
    Mailbox,
    MailUnavailable,
    Notifier,
    PlanField,
    can_move,
)
from app.applying.mail import page_names_job, receipt_for
from app.applying.posting import GONE
from app.applying.submission import (
    SubmitPolicy,
    SubmitStats,
    Verdict,
    detect_confirmation,
    refusal,
)
from app.core.errors import TortoiseError
from app.core.logging import get_logger
from app.db.repositories.apply_attempts import ApplyAttemptRepository
from app.db.repositories.jobs import JobRepository
from app.db.repositories.review import ReviewRepository
from app.db.repositories.workday_queue import CLEARED
from app.db.session import session_scope
from app.models import ApplyAttempt
from app.models.enums import AttemptStatus as DbStatus
from app.models.enums import UpdatedVia
from app.schemas.applications import ApplicationPatch
from app.services.applications import write_application

SessionFactory = Callable[[], AbstractContextManager[Session]]

log = get_logger(__name__)

SCREENSHOT_DIR = "apply"  # under the private folder: apply/<attempt id>/01-loaded.png ...


class ApplyError(TortoiseError):
    """An attempt can't do what was asked."""


class SubmitRefused(ApplyError):
    """Auto-submit isn't allowed (yet, or for today): the reason is the message."""


RECEIPT_DAYS = 7  # how far back a form may be waiting for its emailed receipt


@dataclass(frozen=True)
class Confirmed:
    """An open tab that turned out to be a confirmation page: the attempt it was, whether it
    counts as a clean run, and its screenshot (relative to the private folder)."""

    attempt_id: uuid.UUID
    label: str
    verdict: str | None
    screenshot: str
    # "submitted": recorded now. "duplicate": the job had already gone out (another attempt
    # was submitted - by the worker or by me), so this tab's submission is not counted and
    # the tab is closed. Reported either way: a confirmation page is never passed over quietly
    kind: str = "submitted"
    already_by: str | None = None  # for a duplicate: who submitted the job first ("auto" | "me")


@dataclass(frozen=True)
class AttemptResult:
    id: uuid.UUID
    status: AttemptStatus
    fields: tuple[FieldAudit, ...]
    screenshots: tuple[str, ...]  # relative to the private folder
    error: str | None = None


@dataclass(frozen=True)
class WaitingOnMe:
    """An attempt that ended `needs_review`: which job, why (an error kind or a field name -
    never a value), and the form's URL to finish it by hand."""

    attempt_id: uuid.UUID
    job_id: uuid.UUID
    label: str
    reason: str
    url: str


@dataclass(frozen=True)
class ApplyJob:
    """One job to attempt: its form and what to put in it."""

    job_id: uuid.UUID
    ats: str
    url: str
    plan: Sequence[PlanField]
    resume_key: str | None = None
    unanswered: tuple[FieldAudit, ...] = ()  # questions the plan couldn't answer (3.3c)
    submit: bool = False  # auto-submit this one (3.6): the caller checked the gate
    known: frozenset[str] = frozenset()  # the stored form's question keys
    follow_up: Callable[[LiveQuestion], tuple[list[PlanField], FieldAudit | None]] | None = None
    left: str | None = None  # why it is filled and left to me although Submit was wanted


class ApplyService:
    def __init__(
        self,
        browser: Callable[[], Browser],
        *,
        private_dir: Path,
        session_factory: SessionFactory = session_scope,
        clock: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC),
        notifier: Notifier | None = None,
        human_check: HumanCheckPolicy | None = None,
        sleep: Callable[[float], None] = time.sleep,
        leave_open: bool = False,
        submit_policy: SubmitPolicy | None = None,
        timezone: str | None = None,
        mailbox: Mailbox | None = None,
        receipts: Callable[[], Mailbox] | None = None,
    ) -> None:
        self._browser = browser
        self._receipts = receipts  # Workday's own mail, where an employer's receipt is read (3.8)
        self._mailbox = mailbox  # where an emailed security code is read from (3.6)
        self._private_dir = private_dir
        self._session_factory = session_factory
        self._clock = clock
        self._notifier = notifier
        self._human_check = human_check
        self._sleep = sleep
        self._leave_open = leave_open
        self._submit_policy = submit_policy or SubmitPolicy()
        self._timezone = timezone  # "today" for the daily caps; None: this machine's own

    def run(
        self,
        job_id: uuid.UUID,
        *,
        ats: str,
        url: str,
        plan: Sequence[PlanField],
        resume_key: str | None = None,
    ) -> AttemptResult:
        return self.run_batch([ApplyJob(job_id, ats, url, plan, resume_key)])[0]

    def run_batch(self, jobs: Sequence[ApplyJob]) -> list[AttemptResult]:
        """Attempt every job, in order; a job waiting on a human check doesn't hold up the rest."""
        specs: list[AttemptSpec] = []
        attempt_ids: dict[str, uuid.UUID] = {}
        with self._session_factory() as session:
            review, attempts = ReviewRepository(session), ApplyAttemptRepository(session)
            labels = [review.job_label(job.job_id) for job in jobs]
            if None in labels:  # check every job first: a bad one must leave no rows behind
                raise ApplyError("no such job")
            for job, label in zip(jobs, labels, strict=True):
                assert label is not None
                attempt = attempts.create(
                    job.job_id, ats=job.ats, url=job.url, resume_key=job.resume_key
                )
                key = str(attempt.id)
                attempt_ids[key] = attempt.id
                folder = self._private_dir / SCREENSHOT_DIR / key
                folder.mkdir(parents=True, exist_ok=True, mode=0o700)
                specs.append(
                    AttemptSpec(
                        key,
                        label,
                        job.url,
                        job.plan,
                        folder,
                        job.unanswered,
                        job.submit,
                        job.known,
                        job.follow_up,
                        job.left,
                    )  # fmt: skip
                )
        job_of = {str(i): j for i, j in zip(attempt_ids.values(), jobs, strict=True)}
        try:
            browser = self._browser()
        except Exception as exc:  # Chrome isn't running / can't be reached: every job failed
            reason = f"{type(exc).__name__}: {str(exc).splitlines()[0][:200] if str(exc) else ''}"
            results = [DriveResult(s.key, AttemptStatus.FAILED, (), (), reason) for s in specs]
            return [self._save(r, job_of[r.key]) for r in results]
        self._close_stale_tabs(browser, {job.job_id for job in jobs}, set(attempt_ids.values()))
        driver = Driver(
            browser,
            notifier=self._notifier,
            policy=self._human_check,
            sleep=self._sleep,
            leave_open=self._leave_open,
            mailbox=self._mailbox,
        )
        saved: dict[str, AttemptResult] = {}

        def done(result: DriveResult) -> None:
            saved[result.key] = self._save(result, job_of[result.key])

        driver.run(specs, on_done=done)
        return [saved[s.key] for s in specs]

    def _save(self, result: DriveResult, job: ApplyJob) -> AttemptResult:
        attempt_id = uuid.UUID(result.key)
        shots = tuple(str(p.relative_to(self._private_dir)) for p in result.screenshots)
        with self._session_factory() as session:
            repo = ApplyAttemptRepository(session)
            repo.save(
                attempt_id,
                status=DbStatus(result.status.value),
                fields=[a.as_dict() for a in result.fields],
                screenshots=shots,
                error=result.error,
                finished_at=self._clock(),
            )
            if (result.error or "").startswith(GONE):  # taken down: the job is closed
                JobRepository(session).close(job.job_id)
            if result.status is AttemptStatus.SUBMITTED:  # pressed by the worker, confirmed
                confirmation = (
                    str(result.confirmation.relative_to(self._private_dir))
                    if result.confirmation
                    else None
                )
                self._after_submit(session, attempt_id, by="auto", verdict=None, shot=confirmation)
        log.info(
            "apply.attempt",
            attempt_id=result.key,
            job_id=str(job.job_id),
            ats=job.ats,
            status=result.status.value,
            fields=len(result.fields),
            verified=sum(a.verified for a in result.fields),
            human_checks=result.human_checks,
            error_kind=(result.error or "").split(":")[0] or None,
        )
        return AttemptResult(attempt_id, result.status, result.fields, shots, result.error)

    def record_submission(
        self, attempt_id: uuid.UUID, *, shot: str | None = None, proven: bool = False
    ) -> str | None:
        """The confirmation page was captured: the attempt is `submitted` and the job applied.
        Returns how the run counts: *clean* when the form had been filled and verified at once
        (I pressed Submit on it as it was), *edited* when it was waiting on me."""
        with self._session_factory() as session:
            repo = ApplyAttemptRepository(session)
            attempt = repo.get(attempt_id)
            if attempt is None:
                raise ApplyError("no such attempt")
            before = AttemptStatus(attempt.status)
            # (`proven`: the confirmation page is on screen - a failed or skipped attempt whose
            # form I submitted anyway is still a submission)
            late = proven and before in (AttemptStatus.FAILED, AttemptStatus.SKIPPED)
            if not (late or can_move(before, AttemptStatus.SUBMITTED)):
                raise ApplyError(f"a {attempt.status} attempt can't become submitted")
            repo.save(
                attempt_id,
                status=DbStatus.SUBMITTED,
                fields=attempt.fields,
                screenshots=attempt.screenshots,
                error=None,
                finished_at=self._clock(),
            )
            verdict = (Verdict.CLEAN if before is AttemptStatus.FILLED else Verdict.EDITED).value
            self._after_submit(session, attempt_id, by="me", verdict=verdict, shot=shot)
        log.info("apply.submitted", attempt_id=str(attempt_id), by="me", verdict=verdict)
        return verdict

    def record_auto_submission(self, attempt_id: uuid.UUID, *, shot: str | None = None) -> None:
        """The worker pressed Submit on this attempt's form and the confirmation page came
        (Workday, 3.8e): the attempt is `submitted` by the worker and the job applied."""
        with self._session_factory() as session:
            repo = ApplyAttemptRepository(session)
            attempt = repo.get(attempt_id)
            if attempt is None:
                raise ApplyError("no such attempt")
            repo.save(
                attempt_id,
                status=DbStatus.SUBMITTED,
                fields=attempt.fields,
                screenshots=attempt.screenshots,
                error=None,
                finished_at=self._clock(),
            )
            self._after_submit(session, attempt_id, by="auto", verdict=None, shot=shot)
        log.info("apply.submitted", attempt_id=str(attempt_id), by="auto", verdict=None)

    def hold_for_me(self, attempt_id: uuid.UUID, why: str) -> None:
        """A form the worker pressed Submit on, with no confirmation page after it: it needs me
        (the tab stays open; if it did go through, collecting the confirmations finds out)."""
        with self._session_factory() as session:
            repo = ApplyAttemptRepository(session)
            attempt = repo.get(attempt_id)
            if attempt is None:
                raise ApplyError("no such attempt")
            repo.save(
                attempt_id,
                status=DbStatus.NEEDS_REVIEW,
                fields=attempt.fields,
                screenshots=attempt.screenshots,
                error=why[:900],
                finished_at=self._clock(),
            )

    def _after_submit(
        self,
        session: Session,
        attempt_id: uuid.UUID,
        *,
        by: str,
        verdict: str | None,
        shot: str | None,
    ) -> None:
        repo = ApplyAttemptRepository(session)
        repo.mark_submitted(attempt_id, by=by, verdict=verdict, confirmation=shot, at=self._clock())
        attempt = repo.get(attempt_id)
        assert attempt is not None
        write_application(
            session,
            attempt.job_id,
            ApplicationPatch(applied=True),
            via=UpdatedVia.AUTOAPPLY.value,
        )

    def collect_confirmations(self) -> list[Confirmed]:
        """Look at the tabs left open: each one whose page is now a confirmation page (I pressed
        Submit) is captured - screenshot - and its attempt becomes submitted (3.6). A tab that
        isn't one is left alone. Needs the dedicated Chrome.

        Every confirmation page is accounted for, whatever run its tab came from: a tab whose
        attempt had failed (a worker that could not press Submit, then me pressing it) is still
        my submission; a tab for a job that had already gone out under another attempt is a
        **duplicate** - reported, not counted, tab closed."""
        browser = self._browser()
        found: list[Confirmed] = []
        for tag, page in browser.tabs():
            try:
                attempt_id = uuid.UUID(tag.split(":", 1)[1])
            except (IndexError, ValueError):
                continue
            with self._session_factory() as session:
                repo = ApplyAttemptRepository(session)
                attempt = repo.get(attempt_id)
                label = ReviewRepository(session).job_label(attempt.job_id) if attempt else None
                status = attempt.status if attempt else None
                first = repo.last_submitted(attempt.job_id) if attempt else None
                earlier = (first.id, first.submitted_by) if first is not None else None
            if attempt is None or label is None or status == DbStatus.SUBMITTED.value:
                continue  # (this very attempt is recorded already)
            try:
                if not detect_confirmation(page.signals()):
                    continue
            except Exception:  # a tab that went away between looks
                continue
            if earlier is not None and earlier[0] != attempt_id:
                found.append(Confirmed(attempt_id, label, None, "", "duplicate", earlier[1]))
                self._note_duplicate(attempt_id)
                with contextlib.suppress(Exception):
                    page.close()
                continue
            try:
                shot = self._private_dir / SCREENSHOT_DIR / str(attempt_id) / "03-confirmation.png"
                page.screenshot(shot)
            except Exception:
                continue
            relative = str(shot.relative_to(self._private_dir))
            verdict = self.record_submission(attempt_id, shot=relative, proven=True)
            found.append(Confirmed(attempt_id, label, verdict, relative))
            with contextlib.suppress(Exception):
                page.close()
        return [*found, *self._collect_untagged(browser), *self._collect_receipts()]

    def _collect_untagged(self, browser: Browser) -> list[Confirmed]:
        """A Workday tab that lost its name when the page reloaded after Submit, now on the
        confirmation page: its job is the one waiting at the same employer whose requisition
        number or title the page lists. No job, or two, is left alone - never guessed."""
        try:
            pages = browser.untagged_tabs()
        except Exception:
            return []
        found: list[Confirmed] = []
        since = self._clock() - dt.timedelta(days=RECEIPT_DAYS)
        for page in pages:
            try:
                signals = page.signals()
                if not detect_confirmation(signals):
                    continue
            except Exception:  # a tab that went away between looks
                continue
            host = urlparse(signals.url).netloc.lower()
            with self._session_factory() as session:
                waiting = ApplyAttemptRepository(session).waiting_for("workday", since)
            matches = [
                w
                for w in waiting
                if urlparse(w[4]).netloc.lower() == host
                and page_names_job(signals.text, w[3], w[4])
            ]
            if len({w[1] for w in matches}) != 1:
                continue
            attempt_id, job_id = matches[0][0], matches[0][1]  # (the job's newest attempt)
            with self._session_factory() as session:
                already = ApplyAttemptRepository(session).last_submitted(job_id)
                label = ReviewRepository(session).job_label(job_id)
            if already is not None or label is None:
                continue
            try:
                shot = self._private_dir / SCREENSHOT_DIR / str(attempt_id) / "03-confirmation.png"
                page.screenshot(shot)
            except Exception:
                continue
            relative = str(shot.relative_to(self._private_dir))
            verdict = self.record_submission(attempt_id, shot=relative, proven=True)
            found.append(Confirmed(attempt_id, label, verdict, relative))
            log.info("apply.untagged_confirmation", attempt_id=str(attempt_id), verdict=verdict)
            with contextlib.suppress(Exception):
                page.close()
        return found

    def _collect_receipts(self) -> list[Confirmed]:
        """A Workday form I submitted whose tab is gone (or never showed the confirmation): the
        employer's emailed receipt ("Thank you for applying") says it went through. Only Workday's
        system mail is listed, and only the subject; a receipt that fits no job, or two jobs, is
        left alone - never guessed."""
        if self._receipts is None:
            return []
        since = self._clock() - dt.timedelta(days=RECEIPT_DAYS)
        with self._session_factory() as session:
            waiting = ApplyAttemptRepository(session).waiting_for("workday", since)
        if not waiting:
            return []
        try:
            rows = self._receipts().recent()  # (the mailbox looks back one day: said 2026-12-15)
        except MailUnavailable:
            return []  # (Gmail can't be read now: the next run looks again)
        found: list[Confirmed] = []
        done: set[uuid.UUID] = set()
        for row in rows:
            matches = [w for w in waiting if receipt_for(row.subject, w[3], w[2], row.sender, w[4])]
            jobs = {w[1] for w in matches}
            if len(jobs) != 1 or jobs & done:
                continue
            attempt_id, job_id = matches[0][0], matches[0][1]  # (the job's newest attempt)
            with self._session_factory() as session:
                already = ApplyAttemptRepository(session).last_submitted(job_id)
                label = ReviewRepository(session).job_label(job_id)
            if already is not None or label is None:
                continue
            verdict = self.record_submission(attempt_id, proven=True)
            done.add(job_id)
            found.append(Confirmed(attempt_id, label, verdict, ""))
            log.info("apply.receipt", attempt_id=str(attempt_id), verdict=verdict)
        return found

    def _close_stale_tabs(
        self, browser: Browser, job_ids: set[uuid.UUID], keep: set[uuid.UUID]
    ) -> None:
        """A job filled again leaves its earlier tab behind - a second copy of the same form
        that I might submit too (12 duplicates on 2026-12-07). Before the new tabs open, the
        earlier tabs of these jobs are closed (a confirmation page among them was captured at
        the start of the run, so nothing that went out is lost)."""
        try:
            tabs = browser.tabs()
        except Exception:
            return
        for tag, page in tabs:
            try:
                attempt_id = uuid.UUID(tag.split(":", 1)[1])
            except (IndexError, ValueError):
                continue
            if attempt_id in keep:
                continue
            with self._session_factory() as session:
                attempt = ApplyAttemptRepository(session).get(attempt_id)
                stale = attempt is not None and attempt.job_id in job_ids
            if stale:
                with contextlib.suppress(Exception):
                    page.close()

    def _note_duplicate(self, attempt_id: uuid.UUID) -> None:
        with self._session_factory() as session:
            repo = ApplyAttemptRepository(session)
            attempt = repo.get(attempt_id)
            if attempt is None:
                return
            repo.save(
                attempt_id,
                status=DbStatus(attempt.status),
                fields=attempt.fields,
                screenshots=attempt.screenshots,
                error="duplicate: submitted again after the job had already gone out",
                finished_at=attempt.finished_at or self._clock(),
            )

    def skip_job(self, job_id: uuid.UUID, *, reason: str | None = None) -> int:
        """I read the filled form and decided not to apply (a networks role, not software): the
        job leaves the queue for good (the review page's skip, undone there with "unskip"), and
        its attempts that were waiting on me become skipped - so they no longer count as forms
        waiting for my Submit. Returns how many attempts that was."""
        skipped = 0
        with self._session_factory() as session:
            review = ReviewRepository(session)
            if not review.job_exists(job_id):
                raise ApplyError("no such job")
            review.skip(job_id, (reason or "").strip()[:500] or None)
            repo = ApplyAttemptRepository(session)
            for attempt in repo.for_job(job_id):
                before = AttemptStatus(attempt.status)
                if before not in (AttemptStatus.FILLED, AttemptStatus.NEEDS_REVIEW):
                    continue  # submitted stays submitted; a failure or a skip is already settled
                repo.save(
                    attempt.id,
                    status=DbStatus.SKIPPED,
                    fields=attempt.fields,
                    screenshots=attempt.screenshots,
                    error=None,
                    finished_at=self._clock(),
                )
                skipped += 1
        log.info("apply.skipped", job_id=str(job_id), attempts=skipped)
        return skipped

    def flag_wrong(self, job_id: uuid.UUID) -> None:
        """A field was wrong in what I submitted although it verified: that run isn't clean."""
        with self._session_factory() as session:
            repo = ApplyAttemptRepository(session)
            attempt = repo.last_submitted(job_id)
            if attempt is None:
                raise ApplyError("that job has no submitted attempt")
            repo.set_verdict(attempt.id, Verdict.WRONG.value)

    def clean_runs(self) -> dict[str, int]:
        with self._session_factory() as session:
            return ApplyAttemptRepository(session).clean_runs()

    def submit_refusal(self, ats: str, *, chosen: int = 0) -> str | None:
        """Why a job of this ATS may not be auto-submitted now - or None when it may (3.6).
        `chosen` is how many jobs this run already set to be submitted: they count toward
        today's cap."""
        today = _start_of_day(self._clock(), self._timezone)
        with self._session_factory() as session:
            repo = ApplyAttemptRepository(session)
            stats = SubmitStats(
                clean_runs=repo.clean_runs().get(ats, 0),
                submitted_today=repo.submitted_since(today) + chosen,
            )
        return refusal(self._submit_policy, stats, ats)

    def earned(self, ats: str) -> str | None:
        """None when this ATS has its clean runs; else how far along it is."""
        have = self.clean_runs().get(ats, 0)
        need = self._submit_policy.clean_needed
        return None if have >= need else f"{ats}: {have} of {need} clean runs - not earned yet"

    def attempts(self, job_id: uuid.UUID) -> list[AttemptResult]:
        with self._session_factory() as session:
            return [
                AttemptResult(
                    a.id,
                    AttemptStatus(a.status),
                    tuple(FieldAudit(**f) for f in a.fields),
                    tuple(a.screenshots),
                    a.error,
                )
                for a in ApplyAttemptRepository(session).for_job(job_id)
            ]

    def waiting_on_me(self, limit: int = 50) -> list[WaitingOnMe]:
        with self._session_factory() as session:
            return [
                WaitingOnMe(a.id, a.job_id, label, _reason(a.error, a.fields), a.url)
                for a, label in ApplyAttemptRepository(session).needing_me(limit)
            ]

    def counts(self) -> dict[str, int]:
        with self._session_factory() as session:
            return ApplyAttemptRepository(session).counts()

    def check_browser(self) -> None:
        """Raises when the dedicated Chrome can't be reached (a run then fills nothing, rather
        than recording a failed attempt for every job)."""
        self._browser().tabs()

    def close_stale(self, older_than_hours: float) -> int:
        """Close the forms left open longer than `older_than_hours` (24: six runs back) and
        mark their attempts to be tried again - a form I never got to must not hold a place
        for ever, or a few days away would stop the whole worker (said 2026-12-26). Only a tab
        whose attempt is still filled or needs me is closed, and only after the confirmations
        are collected, so a form I did submit is recorded as submitted, never retried (a
        duplicate). Returns how many tabs were closed; 0 or less turns the rule off."""
        if older_than_hours <= 0:
            return 0
        browser = self._browser()
        cutoff = self._clock() - dt.timedelta(hours=older_than_hours)
        if not self._stale(browser, cutoff):
            return 0  # (nothing is old: no need to look at the mail either)
        self.collect_confirmations()
        closed = 0
        for tag, page in browser.tabs():
            try:
                attempt_id = uuid.UUID(tag.split(":", 1)[1])
            except (IndexError, ValueError):
                continue
            with self._session_factory() as session:
                repo = ApplyAttemptRepository(session)
                attempt = repo.get(attempt_id)
                if attempt is None or not _waiting_and_older(attempt, cutoff):
                    continue
                repo.save(
                    attempt_id,
                    status=DbStatus.FAILED,
                    fields=attempt.fields,
                    screenshots=attempt.screenshots,
                    error=f"{CLEARED}: open for over {older_than_hours:g} hours, closed to be "
                    f"tried again ({(attempt.error or '')[:900]})",
                    finished_at=self._clock(),
                )
            with contextlib.suppress(Exception):
                page.close()
            closed += 1
        return closed

    def _stale(self, browser: Browser, cutoff: dt.datetime) -> bool:
        """Is any open form tab older than the cutoff (and still waiting on me)?"""
        for tag, _ in browser.tabs():
            try:
                attempt_id = uuid.UUID(tag.split(":", 1)[1])
            except (IndexError, ValueError):
                continue
            with self._session_factory() as session:
                attempt = ApplyAttemptRepository(session).get(attempt_id)
                if attempt is not None and _waiting_and_older(attempt, cutoff):
                    return True
        return False

    def open_forms(self, within_hours: float) -> int:
        """Forms waiting for my Submit: the tabs open in the dedicated Chrome whose attempt is
        filled or needs me (a tab I closed is not waiting, whatever the database says - on
        2026-12-07 a count of 4 was shown with one tab open). Without the browser, the forms
        filled in the last `within_hours`."""
        try:
            tabs = self._browser().tabs()
        except Exception:
            tabs = None
        if tabs is None:
            since = self._clock() - dt.timedelta(hours=within_hours)
            with self._session_factory() as session:
                return ApplyAttemptRepository(session).filled_since(since)
        ids: list[uuid.UUID] = []
        for tag, _ in tabs:
            with contextlib.suppress(IndexError, ValueError):
                ids.append(uuid.UUID(tag.split(":", 1)[1]))
        with self._session_factory() as session:
            repo = ApplyAttemptRepository(session)
            waiting = (DbStatus.FILLED.value, DbStatus.NEEDS_REVIEW.value)
            return sum(1 for i in ids if (a := repo.get(i)) is not None and a.status in waiting)


def _waiting_and_older(attempt: ApplyAttempt, cutoff: dt.datetime) -> bool:
    """A form still waiting on me (filled, or stopped on a question) that was started before
    the cutoff."""
    waiting = (DbStatus.FILLED.value, DbStatus.NEEDS_REVIEW.value)
    return attempt.status in waiting and attempt.started_at < cutoff


def _start_of_day(now: dt.datetime, timezone: str | None = None) -> dt.datetime:
    """Midnight, my time, as a moment: "today" for the daily caps."""
    local = now.astimezone(ZoneInfo(timezone) if timezone else None)
    return local.replace(hour=0, minute=0, second=0, microsecond=0)


def _reason(error: str | None, fields: list[dict[str, object]]) -> str:
    """Why an attempt needs me, in words: the human check, or the fields that didn't verify."""
    if error:
        return error
    bad = [str(f.get("key")) for f in fields if not f.get("verified")]
    if bad:
        return "didn't verify: " + ", ".join(bad)
    return "nothing was mapped" if not fields else "needs a look"
