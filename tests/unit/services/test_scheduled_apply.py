"""One unattended run (roadmap 3.7): captures first, prepares and drafts, holds back when too many
forms wait for me, spends one budget on the best forms across all ATSs, survives a failing step,
and says so once."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from app.services.scheduled_apply import (
    DraftSummary,
    ScheduledApplyService,
    SchedulePolicy,
    Step,
    cover_step,
    draft_step,
    prepare_step,
)
from tests.unit.applying.fakes import FakeNotifier


@dataclass
class _Status:
    value: str


@dataclass
class _Result:
    status: _Status
    error: str | None = None


@dataclass
class _Run:
    attempts: list[tuple[object, _Result]] = field(default_factory=list)


class _Auto:
    def __init__(self, statuses: list[str] | None = None, broken: bool = False) -> None:
        self.statuses = statuses or []  # how the forms of this run would end, best first
        self.broken = broken
        self.calls: list[tuple[tuple[str, ...], int, bool]] = []

    def run_ranked(self, *, atses: Sequence[str], limit: int, submit: bool, stuck: int = 0) -> _Run:
        self.calls.append((tuple(atses), limit, submit))
        if self.broken:
            raise ConnectionError("the browser went away")
        return _Run(
            [
                (
                    object(),
                    _Result(_Status(s), "TimeoutError: Page.screenshot" if s == "failed" else None),
                )
                for s in self.statuses[:limit]
            ]
        )


class _Apply:
    def __init__(self, *, captured: int = 0, open_forms: int = 0) -> None:
        self.captured = captured
        self._open = open_forms
        self.broken_browser = False
        self.stale_calls: list[float] = []
        self.stale_closed = 0
        self.stale_frees = 0  # the places that closing the old forms gives back

    def check_browser(self) -> None:
        if self.broken_browser:
            raise ConnectionError("no browser")

    def collect_confirmations(self) -> Sequence[object]:
        self.check_browser()
        return [object()] * self.captured

    def open_forms(self, within_hours: float) -> int:
        return self._open - self.stale_frees

    def close_stale(self, older_than_hours: float) -> int:
        self.stale_calls.append(older_than_hours)
        self.check_browser()
        self.stale_frees = self.stale_closed
        return self.stale_closed


def _service(
    auto: _Auto,
    apply: _Apply,
    notifier: FakeNotifier | None = None,
    steps: Sequence[Step] = (),
    **policy: int,
) -> ScheduledApplyService:
    return ScheduledApplyService(auto, apply, SchedulePolicy(**policy), notifier, steps)


def test_a_run_spends_one_budget_of_20_on_the_best_forms_across_all_atss() -> None:
    auto = _Auto(["filled"] * 25)
    out = _service(auto, _Apply(captured=1)).run()
    assert auto.calls == [(("lever", "greenhouse", "ashby"), 20, True)]  # one ranked batch
    assert out.filled == 20 and out.captured == 1
    assert SchedulePolicy().per_run * 6 == 120  # six runs a day


def test_the_summary_says_what_happened_in_one_notification() -> None:
    auto = _Auto(["filled", "filled", "submitted", "needs_review"])
    notifier = FakeNotifier()
    steps = [("prepare", lambda: "3 new posting(s) scored")]
    _service(auto, _Apply(captured=2), notifier, steps).run()
    [(title, message)] = notifier.sent
    assert "applications" in title
    for part in ("2 form(s) filled", "1 submitted", "1 need you", "2 of your", "3 new posting"):
        assert part in message


def test_too_many_forms_already_waiting_means_only_collecting_not_filling_more() -> None:
    auto = _Auto(["filled"])
    notifier = FakeNotifier()
    out = _service(auto, _Apply(captured=2, open_forms=50), notifier).run()
    assert auto.calls == [] and out.filled == 0
    assert out.skipped and "50 filled forms are waiting" in out.skipped
    assert notifier.sent and "2 of your" in notifier.sent[0][1]


def test_the_open_limit_trims_a_runs_budget_to_the_room_left() -> None:
    auto = _Auto(["filled"] * 20)
    out = _service(auto, _Apply(open_forms=45)).run()  # room: 50 - 45
    assert [limit for _, limit, _ in auto.calls] == [5] and out.filled == 5


def test_preparation_runs_before_filling_and_a_failing_step_does_not_stop_the_run() -> None:
    order: list[str] = []

    def broken() -> str | None:
        order.append("prepare")
        raise OSError("the profile folder is unreadable")

    def drafts() -> str | None:
        order.append("drafts")
        return "drafted 6 posting(s) ($0.41)"

    auto = _Auto(["filled"])
    notifier = FakeNotifier()
    out = _service(auto, _Apply(), notifier, [("prepare", broken), ("drafts", drafts)]).run()
    assert order == ["prepare", "drafts"] and out.filled == 1
    assert out.problems == ["prepare: OSError"] and out.notes == ["drafted 6 posting(s) ($0.41)"]
    assert "drafted 6" in notifier.sent[0][1] and "prepare: OSError" in notifier.sent[0][1]


def test_an_unreachable_browser_still_prepares_but_fills_nothing() -> None:
    apply = _Apply()
    apply.broken_browser = True
    auto = _Auto(["filled"])
    notifier = FakeNotifier()
    out = _service(
        auto, apply, notifier, [("drafts", lambda: "drafted 2 posting(s) ($0.10)")]
    ).run()
    assert auto.calls == [] and out.notes == ["drafted 2 posting(s) ($0.10)"]
    assert out.problems == ["browser: ConnectionError"]


def test_a_run_where_every_form_failed_says_so_plainly() -> None:
    notifier = FakeNotifier()
    out = _service(_Auto(["failed", "failed", "failed"]), _Apply(), notifier).run()
    assert out.attempted == 3 and out.failed == 3
    assert out.problems == ["apply: 3 attempted, 3 failed (TimeoutError x3)"]
    assert not out.quiet and "3 attempted, 3 failed" in out.summary()
    assert len(notifier.sent) == 1


def test_some_forms_failing_is_counted_without_calling_the_run_a_failure() -> None:
    out = _service(_Auto(["filled", "failed"]), _Apply()).run()
    assert out.filled == 1 and out.problems == []
    assert "apply: 2 attempted, 1 failed (TimeoutError x1)" in out.summary()


def test_a_filling_failure_is_reported_not_raised() -> None:
    out = _service(_Auto(broken=True), _Apply()).run()
    assert out.problems == ["filling: ConnectionError"] and out.filled == 0


def test_a_run_with_nothing_to_do_says_nothing() -> None:
    notifier = FakeNotifier()
    out = _service(_Auto(), _Apply(), notifier).run()
    assert out.quiet and out.summary() == "nothing to do" and notifier.sent == []


def test_a_check_run_collects_only_and_notifies_nobody() -> None:
    notifier = FakeNotifier()
    auto = _Auto(["filled"])
    out = _service(auto, _Apply(captured=1, open_forms=7), notifier, per_run=0).run(notify=False)
    assert auto.calls == [] and out.filled == 0 and out.captured == 1 and notifier.sent == []
    assert out.open_forms == 7  # still counted: `--check` shows what is waiting for me


def test_a_broken_notifier_does_not_fail_the_run() -> None:
    out = _service(_Auto(["filled"]), _Apply(), FakeNotifier(broken=True)).run()
    assert out.filled == 1


def test_the_prepare_step_reports_only_when_something_was_scored() -> None:
    assert prepare_step(lambda: 4)[1]() == "4 new posting(s) scored"
    assert prepare_step(lambda: 0)[1]() is None


def test_the_draft_step_reports_what_was_drafted_and_why_it_stopped() -> None:
    assert draft_step(lambda: DraftSummary())[1]() is None
    assert draft_step(lambda: DraftSummary(6, 0.411))[1]() == "drafted 6 posting(s) ($0.41)"
    stopped = draft_step(lambda: DraftSummary(3, 4.98, "today's AI cap is reached"))[1]()
    assert stopped == "drafted 3 posting(s) ($4.98); drafting stopped: today's AI cap is reached"


def test_the_cover_step_reports_the_letters_written_and_why_it_stopped() -> None:
    name, run = cover_step(lambda: DraftSummary())
    assert name == "cover letters" and run() is None
    assert cover_step(lambda: DraftSummary(8, 0.2))[1]() == "wrote 8 cover letter(s) ($0.20)"
    stopped = cover_step(lambda: DraftSummary(2, 4.99, "today's AI cap is reached"))[1]()
    assert (
        stopped
        == "wrote 2 cover letter(s) ($4.99); cover letters stopped: today's AI cap is reached"
    )


def test_a_run_with_nothing_complete_says_so_and_what_stops_the_forms() -> None:
    import collections

    class Blocked(_Auto):
        def run_ranked(
            self, *, atses: Sequence[str], limit: int, submit: bool, stuck: int = 0
        ) -> _Run:
            self.calls.append((tuple(atses), limit, submit))
            run = _Run([(object(), _Result(_Status("needs_review")))] * stuck)
            run.blockers = collections.Counter({"Legal First Name": 10, "Seniority?": 3})
            run.stuck = stuck
            return run

    auto = Blocked([])
    out = ScheduledApplyService(auto, _Apply(), SchedulePolicy(per_run=20, max_open=10)).run(
        notify=False
    )
    assert "nothing ready to submit: 13 form(s)" in out.summary()
    assert "'Legal First Name' (10)" in out.summary()
    assert out.needs_review == 2  # the two best stuck forms, filled as far as they go


# --- Workday's turn (3.8d) ---------------------------------------------------------------


@dataclass
class _WdDone:
    filled: int = 0
    text: str | None = None
    stopped_open: int = 0
    submitted: int = 0

    @property
    def open_tabs(self) -> int:
        return self.filled + self.stopped_open

    def note(self) -> str | None:
        return self.text


class _Wd:
    def __init__(self, done: _WdDone | None = None, broken: bool = False) -> None:
        self.done = done or _WdDone()
        self.broken = broken
        self.limits: list[int] = []

    def run(self, limit: int) -> _WdDone:
        self.limits.append(limit)
        if self.broken:
            raise ConnectionError("no wizard")
        return self.done


def test_workday_goes_after_the_others_and_its_filled_forms_count_for_my_submit() -> None:
    wd = _Wd(_WdDone(2, "workday: 4 tried (2 filled - press Submit)", stopped_open=1))
    out = ScheduledApplyService(
        _Auto(["filled"]), _Apply(open_forms=4), SchedulePolicy(workday_per_run=5), None, (), wd
    ).run()
    assert wd.limits == [5] and out.filled == 3 and out.open_forms == 8  # (4 + 1 + 2 + 1 stopped)
    assert "workday: 4 tried (2 filled - press Submit)" in out.summary()


def test_the_forms_workday_submitted_are_counted_in_the_runs_submissions_and_take_no_place() -> (
    None
):
    wd = _Wd(_WdDone(1, "workday: 3 tried (2 submitted, 1 filled - press Submit)", submitted=2))
    out = ScheduledApplyService(
        _Auto([]), _Apply(open_forms=4), SchedulePolicy(), None, (), wd
    ).run()
    assert out.submitted == 2 and out.filled == 1 and out.open_forms == 5  # (4 + 1: none for 2)
    assert "2 submitted" in out.summary()


def test_workday_is_limited_by_the_room_left_for_forms_waiting_on_me() -> None:
    wd = _Wd()
    ScheduledApplyService(
        _Auto([]),
        _Apply(open_forms=28),
        SchedulePolicy(max_open=30, workday_per_run=5),
        None,
        (),
        wd,
    ).run()
    assert wd.limits == [2]


def test_workday_failing_is_a_problem_but_the_rest_of_the_run_stands() -> None:
    out = ScheduledApplyService(
        _Auto(["filled"]), _Apply(), SchedulePolicy(), None, (), _Wd(broken=True)
    ).run()
    assert out.filled == 1 and out.problems == ["workday: ConnectionError"]


def test_workday_does_not_run_when_nothing_may_be_filled() -> None:
    wd = _Wd()
    ScheduledApplyService(_Auto([]), _Apply(), SchedulePolicy(per_run=0), None, (), wd).run()
    assert wd.limits == []


def test_what_i_submitted_by_hand_is_recorded_at_the_end_of_the_run_not_the_start() -> None:
    order: list[str] = []

    class Apply(_Apply):
        def collect_confirmations(self) -> Sequence[object]:
            order.append("collect")
            return super().collect_confirmations()

    class Auto(_Auto):
        def run_ranked(self, **kw):  # type: ignore[no-untyped-def]
            order.append("fill")
            return super().run_ranked(**kw)

    out = _service(Auto(["filled"]), Apply(captured=1)).run()
    assert order == ["fill", "collect"] and out.captured == 1


def test_forms_left_open_over_a_day_are_closed_before_the_room_is_counted() -> None:
    auto = _Auto(["filled"] * 20)
    apply = _Apply(open_forms=50)  # the whole limit, all of it forgotten forms
    apply.stale_closed = 50
    notifier = FakeNotifier()
    out = _service(auto, apply, notifier).run()
    assert apply.stale_calls == [24.0]  # a day: six runs back at one every 4 hours
    assert out.closed_stale == 50 and out.skipped is None
    assert [limit for _, limit, _ in auto.calls] == [20] and out.filled == 20
    assert "50 form(s) open too long" in notifier.sent[0][1]


def test_a_run_that_only_closed_old_forms_still_says_so() -> None:
    apply = _Apply(open_forms=50)
    apply.stale_closed = 3
    out = _service(_Auto([]), apply).run()
    assert out.closed_stale == 3 and not out.quiet


def test_a_check_run_and_a_zero_limit_close_nothing() -> None:
    apply = _Apply()
    _service(_Auto([]), apply, per_run=0).run(notify=False)
    assert apply.stale_calls == []  # `--check` touches no tab
    _service(_Auto([]), apply, stale_hours=0).run(notify=False)
    assert apply.stale_calls == [0]  # the service is told 0, which turns the rule off


def test_closing_old_forms_failing_does_not_stop_the_run() -> None:
    class _Broken(_Apply):
        def close_stale(self, older_than_hours: float) -> int:
            raise RuntimeError("tab gone")

    auto = _Auto(["filled"])
    out = _service(auto, _Broken()).run()
    assert out.filled == 1 and "closing old forms: RuntimeError" in out.problems
