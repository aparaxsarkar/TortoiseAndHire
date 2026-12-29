"""Workday on the schedule (roadmap 3.8d): a few of the best-ranked Workday jobs per run.

For each job, best first: ask the posting's own address whether it is still there (a closed one
is closed in the database), get signed in at that employer (an account is made and verified from
Workday's email when there is none), then fill the wizard as far as it goes. **Fill-and-stop
by default**: a form that reaches Review is left open, tagged with its attempt so the next run's
confirmation pass finds it once I have pressed Submit. Once Workday has earned auto-submit
(3.8e, 2026-12-29) a completely filled form is submitted by the worker instead, and its tab is
closed when the confirmation page came; a form that holds a free-text answer the AI wrote stays
for me to read first. One that stopped on a question is recorded (the step and the question's
words, never a value) and its tab left open and tagged too - I can answer it, check it and press
Submit (said 2026-12-15) - and a human check is left open for me. A job that raises, or whose
account could not be settled, is a failed attempt - retried next time, at most twice.

Stops early when Workday is down for maintenance or the run's wall-clock budget is spent.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import uuid
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import Any, Protocol

import structlog
from sqlalchemy.orm import Session

from app.applying.driver import TAG_PREFIX
from app.applying.types import AttemptStatus as FillStatus
from app.applying.workday import Liveness
from app.db.repositories.apply_attempts import ApplyAttemptRepository
from app.db.session import session_scope
from app.models.enums import AttemptStatus as DbStatus
from app.services.workday_accounts import Status

log = structlog.get_logger(__name__)

SessionFactory = Callable[[], AbstractContextManager[Session]]


@dataclass
class WorkdayOutcome:
    tried: int = 0
    filled: int = 0  # reached Review: waiting for my Submit
    submitted: int = 0  # reached Review and was submitted by the worker (3.8e)
    held_drafted: int = 0  # ... of the filled: left for me to read a drafted free-text answer
    stopped: int = 0  # stopped on a question or a page it doesn't know (its tab stays open)
    blocked: int = 0  # the account could not be settled
    closed: int = 0  # the posting was gone
    failed: int = 0  # raised
    unavailable: bool = False  # Workday in maintenance: the rest was left for the next run
    out_of_time: bool = False
    reasons: dict[str, int] = field(default_factory=dict)  # why jobs stopped, by kind
    checks_left_open: int = 0  # a human check: its tab is mine to pass

    @property
    def open_tabs(self) -> int:
        """Tabs this run left open for me: they count toward the forms waiting."""
        return self.filled + self.stopped + self.checks_left_open

    def note(self) -> str | None:
        if not (self.tried or self.closed or self.unavailable):
            return None
        parts = []
        if self.submitted:
            parts.append(f"{self.submitted} submitted")
        if self.filled:
            parts.append(f"{self.filled} filled - press Submit")
        if self.held_drafted:
            parts.append(f"{self.held_drafted} of them hold a drafted answer to read first")
        if self.stopped:
            parts.append(f"{self.stopped} stopped on a question - tab open")
        if self.blocked:
            parts.append(f"{self.blocked} account(s) not settled")
        if self.failed:
            parts.append(f"{self.failed} failed")
        if self.closed:
            parts.append(f"{self.closed} posting(s) gone")
        if self.unavailable:
            parts.append("Workday is down for maintenance - the rest next run")
        if self.out_of_time:
            parts.append("out of time - the rest next run")
        head = f"workday: {self.tried} tried"
        return head + (f" ({', '.join(parts)})" if parts else "")


class _Live(Protocol):
    def check(self, job_id: uuid.UUID) -> Liveness: ...


class _Result(Protocol):
    @property
    def status(self) -> Status: ...

    @property
    def reason(self) -> str | None: ...


class _Accounts(Protocol):
    def ensure(self, session: Any, url: str) -> _Result: ...


class _Run(Protocol):
    @property
    def status(self) -> FillStatus: ...

    @property
    def stopped(self) -> str | None: ...


class _Submitter(Protocol):
    def refusal(self, run: Any, *, chosen: int = 0) -> str | None: ...

    def press(self, tab: Any, attempt_id: uuid.UUID) -> str | None: ...


class _Filler(Protocol):
    def context(self, job_id: uuid.UUID) -> Any: ...

    def run(self, wizard: Any, ctx: Any) -> Any: ...

    def record(self, job_id: uuid.UUID, url: str, out: Any) -> uuid.UUID: ...


class WorkdayScheduledService:
    def __init__(
        self,
        *,
        candidates: Callable[[int], Sequence[uuid.UUID]],
        url: Callable[[uuid.UUID], str | None],
        live: _Live,
        accounts: _Accounts,
        filler: _Filler,
        new_tab: Callable[[], Any],
        submitter: _Submitter | None = None,
        budget: dt.timedelta = dt.timedelta(minutes=30),
        clock: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC),
        session_factory: SessionFactory = session_scope,
    ) -> None:
        self._candidates = candidates
        self._url = url
        self._live = live
        self._accounts = accounts
        self._filler = filler
        self._new_tab = new_tab
        self._submitter = submitter
        self._budget = budget
        self._clock = clock
        self._session_factory = session_factory

    def run(self, limit: int) -> WorkdayOutcome:
        out = WorkdayOutcome()
        if limit <= 0:
            return out
        deadline = self._clock() + self._budget  # wall clock: a sleeping Mac counts
        for job_id in self._candidates(limit):
            if self._clock() >= deadline:
                out.out_of_time = True
                break
            url = self._url(job_id)
            if url is None:
                continue
            verdict = self._live.check(job_id)
            if verdict is Liveness.CLOSED:
                out.closed += 1
                continue
            if verdict is Liveness.UNAVAILABLE:
                out.unavailable = True
                break
            out.tried += 1
            try:
                self._work(job_id, url, out)
            except Exception as exc:  # one job failing never stops the others
                out.failed += 1
                self._count(out, type(exc).__name__)
                self._record_failure(job_id, url, f"{type(exc).__name__}")
                log.warning(
                    "workday.schedule.job_failed", job_id=str(job_id), kind=type(exc).__name__
                )
        return out

    def _work(self, job_id: uuid.UUID, url: str, out: WorkdayOutcome) -> None:
        tab = self._new_tab()
        keep_open = False
        try:
            account = self._accounts.ensure(tab, url)
            if account.status is not Status.READY:
                reason = account.reason or "account"
                if reason == "workday_unavailable":
                    out.unavailable = True
                    out.tried -= 1
                    return
                out.blocked += 1
                self._count(out, reason)
                self._record_failure(job_id, url, f"workday account: {reason}")
                keep_open = reason == "human_check"  # a check is mine to pass, in that tab
                out.checks_left_open += keep_open
                return
            run = self._filler.run(tab, self._filler.context(job_id))
            attempt = self._filler.record(job_id, url, run)
            if run.status.value == FillStatus.FILLED.value:  # (two enums: compare the word)
                tab.mark(f"{TAG_PREFIX}{attempt}")
                keep_open = True
                if self._submitter is not None:
                    why = self._submitter.refusal(run, chosen=out.submitted)
                    if why is None:
                        failure = self._submitter.press(tab, attempt)
                        if (
                            failure is None
                        ):  # sent, confirmed and recorded: nothing left to wait for
                            out.submitted += 1
                            keep_open = False
                            return
                        out.stopped += 1  # pressed, nothing confirmed: marked as needing me
                        self._count(out, "no confirmation")
                        return
                    out.held_drafted += why == "drafted"
                out.filled += 1
            else:
                out.stopped += 1
                self._count(out, (run.stopped or "stopped").split(":")[0])
                tab.mark(f"{TAG_PREFIX}{attempt}")  # (open for me: answer, check, Submit)
                keep_open = True
        finally:
            if not keep_open:
                with contextlib.suppress(Exception):  # (the tab may be gone already)
                    tab.close()

    def _count(self, out: WorkdayOutcome, kind: str) -> None:
        out.reasons[kind] = out.reasons.get(kind, 0) + 1

    def _record_failure(self, job_id: uuid.UUID, url: str, why: str) -> None:
        with self._session_factory() as session:
            repo = ApplyAttemptRepository(session)
            attempt = repo.create(job_id, ats="workday", url=url, resume_key=None)
            repo.save(
                attempt.id,
                status=DbStatus.FAILED,
                fields=[],
                screenshots=[],
                error=why,
                finished_at=self._clock(),
            )
