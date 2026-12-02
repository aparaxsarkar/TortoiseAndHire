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

import datetime as dt
import time
import uuid
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from app.applying import (
    AttemptSpec,
    AttemptStatus,
    Browser,
    Driver,
    DriveResult,
    FieldAudit,
    HumanCheckPolicy,
    Notifier,
    PlanField,
    can_move,
)
from app.core.errors import TortoiseError
from app.core.logging import get_logger
from app.db.repositories.apply_attempts import ApplyAttemptRepository
from app.db.repositories.review import ReviewRepository
from app.db.session import session_scope
from app.models.enums import AttemptStatus as DbStatus
from app.models.enums import UpdatedVia
from app.schemas.applications import ApplicationPatch
from app.services.applications import write_application

SessionFactory = Callable[[], AbstractContextManager[Session]]

log = get_logger(__name__)

SCREENSHOT_DIR = "apply"  # under the private folder: apply/<attempt id>/01-loaded.png ...


class ApplyError(TortoiseError):
    """An attempt can't do what was asked."""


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
    ) -> None:
        self._browser = browser
        self._private_dir = private_dir
        self._session_factory = session_factory
        self._clock = clock
        self._notifier = notifier
        self._human_check = human_check
        self._sleep = sleep
        self._leave_open = leave_open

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
                specs.append(AttemptSpec(key, label, job.url, job.plan, folder, job.unanswered))
        job_of = {str(i): j for i, j in zip(attempt_ids.values(), jobs, strict=True)}
        try:
            browser = self._browser()
        except Exception as exc:  # Chrome isn't running / can't be reached: every job failed
            reason = f"{type(exc).__name__}: {str(exc).splitlines()[0][:200] if str(exc) else ''}"
            results = [DriveResult(s.key, AttemptStatus.FAILED, (), (), reason) for s in specs]
            return [self._save(r, job_of[r.key]) for r in results]
        driver = Driver(
            browser,
            notifier=self._notifier,
            policy=self._human_check,
            sleep=self._sleep,
            leave_open=self._leave_open,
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
            ApplyAttemptRepository(session).save(
                attempt_id,
                status=DbStatus(result.status.value),
                fields=[a.as_dict() for a in result.fields],
                screenshots=shots,
                error=result.error,
                finished_at=self._clock(),
            )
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

    def record_submission(self, attempt_id: uuid.UUID) -> None:
        """The confirmation page was captured: the attempt is `submitted`, the job is applied."""
        with self._session_factory() as session:
            repo = ApplyAttemptRepository(session)
            attempt = repo.get(attempt_id)
            if attempt is None:
                raise ApplyError("no such attempt")
            if not can_move(AttemptStatus(attempt.status), AttemptStatus.SUBMITTED):
                raise ApplyError(f"a {attempt.status} attempt can't become submitted")
            repo.save(
                attempt_id,
                status=DbStatus.SUBMITTED,
                fields=attempt.fields,
                screenshots=attempt.screenshots,
                error=None,
                finished_at=self._clock(),
            )
            write_application(
                session,
                attempt.job_id,
                ApplicationPatch(applied=True),
                via=UpdatedVia.AUTOAPPLY.value,
            )
        log.info("apply.submitted", attempt_id=str(attempt_id))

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


def _reason(error: str | None, fields: list[dict[str, object]]) -> str:
    """Why an attempt needs me, in words: the human check, or the fields that didn't verify."""
    if error:
        return error
    bad = [str(f.get("key")) for f in fields if not f.get("verified")]
    if bad:
        return "didn't verify: " + ", ".join(bad)
    return "nothing was mapped" if not fields else "needs a look"
