"""One unattended run (roadmap 3.7): captures first, holds back when too many forms wait for me,
presses Submit only for an ATS that earned it, survives one ATS failing, and says so once."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

import pytest

from app.services.scheduled_apply import ScheduledApplyService, SchedulePolicy
from tests.unit.applying.fakes import FakeNotifier


@dataclass
class _Status:
    value: str


@dataclass
class _Result:
    status: _Status


@dataclass
class _Run:
    attempts: list[tuple[object, _Result]] = field(default_factory=list)


class _Auto:
    def __init__(self, per_ats: dict[str, list[str]], broken: set[str] | None = None) -> None:
        self.per_ats = per_ats  # the statuses each ATS's run would end in
        self.broken = broken or set()
        self.calls: list[tuple[str, int, bool]] = []

    def run(self, *, ats: str, limit: int, submit: bool) -> _Run:
        self.calls.append((ats, limit, submit))
        if ats in self.broken:
            raise ConnectionError("the browser went away")
        statuses = self.per_ats.get(ats, [])[:limit]
        return _Run([(object(), _Result(_Status(s))) for s in statuses])


class _Apply:
    def __init__(
        self, *, captured: int = 0, open_forms: int = 0, earned: set[str] | None = None
    ) -> None:
        self.captured = captured
        self._open = open_forms
        self._earned = earned or set()
        self.broken_browser = False

    def collect_confirmations(self) -> Sequence[object]:
        if self.broken_browser:
            raise ConnectionError("no browser")
        return [object()] * self.captured

    def open_forms(self, within_hours: float) -> int:
        return self._open

    def earned(self, ats: str) -> str | None:
        return None if ats in self._earned else f"{ats}: 0 of 20 clean runs - not earned yet"


def _service(
    auto: _Auto, apply: _Apply, notifier: FakeNotifier | None = None, **policy: int
) -> ScheduledApplyService:
    return ScheduledApplyService(auto, apply, SchedulePolicy(**policy), notifier)


def test_a_run_captures_my_submissions_fills_each_ats_and_sends_one_summary() -> None:
    auto = _Auto({"lever": ["filled", "filled"], "greenhouse": ["filled", "needs_review"]})
    notifier = FakeNotifier()
    out = _service(auto, _Apply(captured=1), notifier).run()
    assert [c[0] for c in auto.calls] == ["lever", "greenhouse", "ashby"]
    assert (out.captured, out.filled, out.needs_review, out.submitted) == (1, 3, 1, 0)
    [(title, message)] = notifier.sent
    assert "3 form(s) filled" in message and "1 need you" in message and "1 of your" in message
    assert "applications" in title


def test_submit_is_pressed_only_for_an_ats_that_earned_it() -> None:
    auto = _Auto({"lever": ["submitted"], "greenhouse": ["filled"]})
    out = _service(auto, _Apply(earned={"lever"})).run()
    assert {(ats, submit) for ats, _, submit in auto.calls} == {
        ("lever", True),
        ("greenhouse", False),
        ("ashby", False),
    }
    assert out.submitted == 1 and out.filled == 1


def test_too_many_forms_already_waiting_means_only_collecting_not_filling_more() -> None:
    auto = _Auto({"lever": ["filled"]})
    notifier = FakeNotifier()
    out = _service(auto, _Apply(captured=2, open_forms=12), notifier, max_open=12).run()
    assert auto.calls == [] and out.filled == 0
    assert out.skipped and "12 filled forms are waiting" in out.skipped
    assert notifier.sent and "2 of your" in notifier.sent[0][1]


def test_the_open_limit_also_trims_a_runs_own_batch() -> None:
    auto = _Auto({"lever": ["filled"] * 5, "greenhouse": ["filled"] * 5})
    out = _service(auto, _Apply(open_forms=9), per_ats=5, max_open=12).run()
    assert [limit for _, limit, _ in auto.calls] == [3]  # 12 - 9 open: room for 3, then full
    assert out.filled == 3 and out.skipped and "limit" in out.skipped


def test_one_ats_failing_does_not_stop_the_others() -> None:
    auto = _Auto({"greenhouse": ["filled"], "ashby": ["filled"]}, broken={"lever"})
    out = _service(auto, _Apply()).run()
    assert out.filled == 2 and out.problems == ["lever: ConnectionError"]


def test_an_unreachable_browser_is_reported_and_nothing_is_attempted() -> None:
    apply = _Apply()
    apply.broken_browser = True
    notifier = FakeNotifier()
    auto = _Auto({"lever": ["filled"]})
    out = _service(auto, apply, notifier).run()
    assert auto.calls == [] and out.problems == ["browser: ConnectionError"]
    assert notifier.sent and "browser" in notifier.sent[0][1]


def test_a_run_with_nothing_to_do_says_nothing() -> None:
    notifier = FakeNotifier()
    out = _service(_Auto({}), _Apply(), notifier).run()
    assert out.quiet and out.summary() == "nothing to do" and notifier.sent == []


def test_a_check_run_notifies_nobody() -> None:
    notifier = FakeNotifier()
    auto = _Auto({"lever": ["filled"]})
    _service(auto, _Apply(captured=1), notifier).run(notify=False)
    assert notifier.sent == []


def test_a_broken_notifier_does_not_fail_the_run() -> None:
    out = _service(_Auto({"lever": ["filled"]}), _Apply(), FakeNotifier(broken=True)).run()
    assert out.filled == 1


@pytest.mark.parametrize("per_ats", [0])
def test_a_limit_of_zero_fills_nothing(per_ats: int) -> None:
    auto = _Auto({"lever": ["filled"]})
    out = _service(auto, _Apply(), per_ats=per_ats).run()
    assert out.filled == 0 and auto.calls == [] and out.skipped is None
