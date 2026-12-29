"""Workday on the schedule: fill-and-stop, a few a run, a bad job never stops the others."""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from typing import Any

from app.applying.types import AttemptStatus as FillStatus
from app.applying.workday import Liveness
from app.services.workday_accounts import Status
from app.services.workday_schedule import WorkdayScheduledService

JOBS = [uuid.uuid4() for _ in range(6)]


@dataclass
class _Tab:
    marked: str | None = None
    closed: bool = False

    def mark(self, tag: str) -> None:
        self.marked = tag

    def close(self) -> None:
        self.closed = True


@dataclass
class _Account:
    status: Status = Status.READY
    reason: str | None = None


@dataclass
class _Run:
    status: FillStatus = FillStatus.FILLED
    stopped: str | None = None
    drafted: bool = False


class _Live:
    def __init__(self, verdicts: dict[uuid.UUID, Liveness] | None = None) -> None:
        self.verdicts = verdicts or {}

    def check(self, job_id: uuid.UUID) -> Liveness:
        return self.verdicts.get(job_id, Liveness.LIVE)


class _Accounts:
    def __init__(self, results: dict[str, _Account] | None = None) -> None:
        self.results = results or {}
        self.opened: list[str] = []

    def ensure(self, session: Any, url: str) -> _Account:
        self.opened.append(url)
        return self.results.get(url, _Account())


class _Filler:
    def __init__(self, runs: dict[str, Any] | None = None) -> None:
        self.runs = runs or {}
        self.recorded: list[uuid.UUID] = []

    def context(self, job_id: uuid.UUID) -> uuid.UUID:
        return job_id

    def run(self, wizard: Any, ctx: uuid.UUID) -> _Run:
        what = self.runs.get(str(ctx), _Run())
        if isinstance(what, Exception):
            raise what
        return what  # type: ignore[no-any-return]

    def record(self, job_id: uuid.UUID, url: str, out: Any) -> uuid.UUID:
        self.recorded.append(job_id)
        return uuid.uuid5(uuid.NAMESPACE_URL, str(job_id))


class _Submitter:
    """Says no for a form with a drafted answer (as the real one does), else presses."""

    def __init__(self, refuse: str | None = None, fail: str | None = None) -> None:
        self.refuse, self.fail = refuse, fail
        self.pressed: list[uuid.UUID] = []
        self.chosen: list[int] = []

    def refusal(self, run: Any, *, chosen: int = 0) -> str | None:
        self.chosen.append(chosen)
        return "drafted" if run.drafted else self.refuse

    def press(self, tab: Any, attempt_id: uuid.UUID) -> str | None:
        self.pressed.append(attempt_id)
        return self.fail


def _service(
    *,
    live: _Live | None = None,
    accounts: _Accounts | None = None,
    filler: _Filler | None = None,
    clock: Any = None,
    budget: dt.timedelta = dt.timedelta(minutes=30),
    submitter: _Submitter | None = None,
) -> tuple[WorkdayScheduledService, list[_Tab], list[tuple[uuid.UUID, str]]]:
    tabs: list[_Tab] = []
    failures: list[tuple[uuid.UUID, str]] = []

    def new_tab() -> _Tab:
        tabs.append(_Tab())
        return tabs[-1]

    svc = WorkdayScheduledService(
        candidates=lambda n: JOBS[:n],
        url=lambda j: f"https://t.wd1.myworkdayjobs.com/{j}",
        live=live or _Live(),
        accounts=accounts or _Accounts(),
        filler=filler or _Filler(),
        new_tab=new_tab,
        submitter=submitter,
        budget=budget,
        **({"clock": clock} if clock else {}),
    )
    svc._record_failure = lambda job, url, why: failures.append((job, why))  # type: ignore[method-assign]
    return svc, tabs, failures


def test_a_form_that_reaches_review_is_left_open_and_tagged_never_submitted() -> None:
    svc, tabs, _ = _service()
    out = svc.run(2)
    assert (out.tried, out.filled) == (2, 2)
    assert all(t.marked and t.marked.startswith("tah:") and not t.closed for t in tabs)
    assert out.note() == "workday: 2 tried (2 filled - press Submit)"


def test_a_form_that_stopped_is_recorded_and_its_tab_stays_open_and_tagged() -> None:
    filler = _Filler(
        {str(JOBS[0]): _Run(FillStatus.NEEDS_REVIEW, "Application Questions: Why us?")}
    )
    svc, tabs, _ = _service(filler=filler)
    out = svc.run(1)
    assert (out.filled, out.stopped, out.open_tabs) == (0, 1, 1)
    assert not tabs[0].closed and tabs[0].marked and tabs[0].marked.startswith("tah:")
    assert out.reasons == {"Application Questions": 1} and filler.recorded == [JOBS[0]]


def test_a_gone_posting_costs_no_account_and_a_maintenance_page_ends_the_run() -> None:
    accounts = _Accounts()
    live = _Live({JOBS[0]: Liveness.CLOSED, JOBS[2]: Liveness.UNAVAILABLE})
    svc, tabs, _ = _service(live=live, accounts=accounts)
    out = svc.run(5)
    assert out.closed == 1 and out.tried == 1 and out.unavailable
    assert len(accounts.opened) == 1 and "maintenance" in (out.note() or "")


def test_an_account_that_cannot_be_settled_is_a_failed_attempt_and_a_check_stays_open() -> None:
    first, second = (f"https://t.wd1.myworkdayjobs.com/{j}" for j in JOBS[:2])
    accounts = _Accounts({first: _Account(Status.BLOCKED, "human_check"),
                          second: _Account(Status.BLOCKED, "mail_unreadable")})  # fmt: skip
    svc, tabs, failures = _service(accounts=accounts)
    out = svc.run(2)
    assert out.blocked == 2 and not tabs[0].closed and tabs[1].closed and out.open_tabs == 1
    assert [why for _, why in failures] == [
        "workday account: human_check",
        "workday account: mail_unreadable",
    ]


def test_one_job_raising_never_stops_the_others() -> None:
    filler = _Filler({str(JOBS[0]): RuntimeError("boom")})
    svc, tabs, failures = _service(filler=filler)
    out = svc.run(2)
    assert (out.failed, out.filled) == (1, 1) and failures == [(JOBS[0], "RuntimeError")]
    assert tabs[0].closed


def test_the_run_stops_when_its_wall_clock_budget_is_spent() -> None:
    now = [dt.datetime(2026, 12, 15, 4, 0, tzinfo=dt.UTC)]

    def clock() -> dt.datetime:
        now[0] += dt.timedelta(minutes=20)  # every look at the clock is twenty minutes later
        return now[0]

    svc, _, _ = _service(clock=clock, budget=dt.timedelta(minutes=30))
    out = svc.run(5)
    assert out.out_of_time and out.tried < 5


def test_a_limit_of_zero_does_nothing() -> None:
    svc, tabs, _ = _service()
    assert svc.run(0).tried == 0 and tabs == []


def test_the_fill_services_own_status_enum_counts_as_filled_too() -> None:
    """The real fill service's run carries the database's AttemptStatus, not the applying
    package's: it is the word that counts (a filled form was reported as stopped, 2026-12-16)."""
    from app.models.enums import AttemptStatus as DbStatus

    filler = _Filler({str(JOBS[0]): _Run(DbStatus.FILLED)})  # type: ignore[arg-type]
    svc, _, _ = _service(filler=filler)
    out = svc.run(1)
    assert (out.filled, out.stopped) == (1, 0)


def test_a_completely_filled_form_is_submitted_and_its_tab_closed_when_the_worker_may() -> None:
    submitter = _Submitter()
    svc, tabs, _ = _service(submitter=submitter)
    out = svc.run(2)
    assert (out.submitted, out.filled, out.open_tabs) == (2, 0, 0)
    assert all(t.closed for t in tabs) and len(submitter.pressed) == 2
    assert submitter.chosen == [0, 1]  # (the first one sent counts toward the cap for the second)
    assert out.note() == "workday: 2 tried (2 submitted)"


def test_a_form_with_a_drafted_answer_is_filled_and_left_open_for_me_to_read() -> None:
    filler = _Filler({str(JOBS[0]): _Run(drafted=True)})
    submitter = _Submitter()
    svc, tabs, _ = _service(filler=filler, submitter=submitter)
    out = svc.run(2)
    assert (out.submitted, out.filled, out.held_drafted) == (1, 1, 1)
    assert not tabs[0].closed and tabs[0].marked and tabs[1].closed
    assert submitter.pressed == [uuid.uuid5(uuid.NAMESPACE_URL, str(JOBS[1]))]
    assert out.note() == (
        "workday: 2 tried (1 submitted, 1 filled - press Submit, 1 of them hold a drafted answer "
        "to read first)"
    )


def test_a_refused_form_is_left_open_filled_as_before() -> None:
    submitter = _Submitter(refuse="today's cap of 120 applications is reached")
    svc, tabs, _ = _service(submitter=submitter)
    out = svc.run(1)
    assert (out.submitted, out.filled, out.held_drafted, out.open_tabs) == (0, 1, 0, 1)
    assert not tabs[0].closed and submitter.pressed == []


def test_a_submit_with_no_confirmation_leaves_the_tab_open_as_one_that_needs_me() -> None:
    submitter = _Submitter(fail="no confirmation page after Submit")
    svc, tabs, _ = _service(submitter=submitter)
    out = svc.run(1)
    assert (out.submitted, out.filled, out.stopped, out.open_tabs) == (0, 0, 1, 1)
    assert not tabs[0].closed and tabs[0].marked and out.reasons == {"no confirmation": 1}
