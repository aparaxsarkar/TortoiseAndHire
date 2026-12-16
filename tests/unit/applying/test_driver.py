"""The driver pauses a job at a human check and carries on (roadmap 3.2), with fake pages.

The "human" is a `sleep` that solves the check - the driver itself only looks and waits.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from app.applying import (
    AttemptSpec,
    AttemptStatus,
    Driver,
    DriveResult,
    FieldAudit,
    HumanCheckPolicy,
    LiveQuestion,
    PlanField,
)
from tests.unit.applying.fakes import FakeBrowser, FakeNotifier, FakePage

BFRAME = "https://www.google.com/recaptcha/api2/bframe?hl=en&k=KEY"
PLAN = [PlanField("email", "Email", "#email", "text", "profile:email", "ada@mail.test")]


class Clock:
    """A clock that only moves when the driver sleeps."""

    def __init__(self, humans: Callable[[int], None] | None = None) -> None:
        self.now = 0.0
        self.sleeps = 0
        self.humans = humans

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps += 1
        self.now += seconds
        if self.humans is not None:
            self.humans(self.sleeps)


def _spec(tmp_path: Path, key: str = "a", plan: list[PlanField] | None = None) -> AttemptSpec:
    return AttemptSpec(
        key, f"Acme {key} - Engineer", "file:///form.html", plan or PLAN, tmp_path / key
    )


def _driver(
    pages: list[FakePage], clock: Clock, notifier: FakeNotifier | None = None, wait: float = 60.0
) -> Driver:
    return Driver(
        FakeBrowser(pages=pages),
        notifier=notifier,
        policy=HumanCheckPolicy(wait=wait, poll=5.0),
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )


def test_a_job_with_no_check_is_filled_without_waiting(tmp_path: Path) -> None:
    clock = Clock()
    [result] = _driver([FakePage()], clock).run([_spec(tmp_path)])
    assert result.status is AttemptStatus.FILLED and result.human_checks == 0
    assert clock.sleeps == 0
    assert [p.name for p in result.screenshots] == ["01-loaded.png", "02-filled.png"]


def test_a_check_on_load_pauses_the_job_tells_me_and_resumes_when_it_clears(
    tmp_path: Path,
) -> None:
    page = FakePage(blocked=BFRAME)
    notes = FakeNotifier()
    clock = Clock(lambda n: page.solve() if n == 3 else None)  # I solve it on the third look
    [result] = _driver([page], clock, notes).run([_spec(tmp_path)])
    assert result.status is AttemptStatus.FILLED and result.human_checks == 1
    assert clock.sleeps == 3
    assert page.in_front == 1  # brought to the front, once
    assert len(notes.sent) == 1 and "Acme a - Engineer" in notes.sent[0][1]
    assert "recaptcha" in notes.sent[0][1]
    assert page.closed  # a finished job's tab is closed


def test_the_form_is_filled_again_when_solving_the_check_reloaded_it(tmp_path: Path) -> None:
    page = FakePage(blocked=BFRAME)
    page.reload_on_solve = True
    clock = Clock(lambda n: page.solve())
    [result] = _driver([page], clock).run([_spec(tmp_path)])
    assert result.status is AttemptStatus.FILLED
    assert page.values == {"#email": "ada@mail.test"}


def test_a_check_that_appears_after_filling_pauses_and_the_plan_is_written_again(
    tmp_path: Path,
) -> None:
    page = FakePage(blocked_after_fill=BFRAME)
    page.reload_on_solve = True
    clock = Clock(lambda n: page.solve())
    [result] = _driver([page], clock).run([_spec(tmp_path)])
    assert result.status is AttemptStatus.FILLED and result.human_checks == 1
    assert page.values == {"#email": "ada@mail.test"}  # re-filled after the reload


def test_an_unanswered_check_sends_the_job_to_review_and_leaves_its_tab_open(
    tmp_path: Path,
) -> None:
    page = FakePage(blocked=BFRAME)
    clock = Clock()  # nobody ever solves it
    [result] = _driver([page], clock, wait=60.0).run([_spec(tmp_path)])
    assert result.status is AttemptStatus.NEEDS_REVIEW
    assert result.error == "human_check: recaptcha" and result.human_checks == 1
    assert result.fields == ()  # nothing was filled behind a check
    assert not page.closed  # left open on the form for me
    assert clock.now >= 60.0


def test_a_form_left_to_me_always_says_why(tmp_path: Path) -> None:
    clock = Clock()
    [unheld] = _driver([FakePage(mangled={"#email": "x"})], clock).run([_spec(tmp_path)])
    assert unheld.status is AttemptStatus.NEEDS_REVIEW
    assert unheld.error == "not verified: Email (read back differs)"
    spec = replace(_spec(tmp_path, "b"), left="filled: not earned yet")
    [held] = _driver([FakePage()], clock).run([spec])
    assert (held.status, held.error) == (AttemptStatus.FILLED, "filled: not earned yet")


def test_other_jobs_carry_on_while_one_waits(tmp_path: Path) -> None:
    stuck, free = FakePage(blocked=BFRAME), FakePage()
    order: list[str] = []
    clock = Clock(lambda n: stuck.solve() if n == 2 else None)
    driver = _driver([stuck, free], clock)
    results = driver.run(
        [_spec(tmp_path, "stuck"), _spec(tmp_path, "free")],
        on_done=lambda r: order.append(r.key),
    )
    assert [r.status for r in results] == [AttemptStatus.FILLED, AttemptStatus.FILLED]
    assert order == ["free", "stuck"]  # the free job finished first, without waiting for the other
    assert [r.key for r in results] == ["stuck", "free"]  # results come back in input order


def test_a_failed_notification_does_not_fail_the_job(tmp_path: Path) -> None:
    page = FakePage(blocked=BFRAME)
    clock = Clock(lambda n: page.solve())
    [result] = _driver([page], clock, FakeNotifier(broken=True)).run([_spec(tmp_path)])
    assert result.status is AttemptStatus.FILLED


def test_a_check_that_keeps_coming_back_gives_up(tmp_path: Path) -> None:
    class Sticky(FakePage):
        def solve(self) -> None:
            super().solve()
            self.blocked = BFRAME  # a new one right away, every time

    page = Sticky(blocked=BFRAME)
    clock = Clock(lambda n: page.solve())
    [result] = _driver([page], clock).run([_spec(tmp_path)])
    assert result.status is AttemptStatus.NEEDS_REVIEW
    assert (result.error or "").startswith("human_check")
    assert result.human_checks <= 3
    assert not page.closed


def test_a_browser_failure_is_a_failed_attempt_not_an_exception(tmp_path: Path) -> None:
    driver = Driver(FakeBrowser(broken=True), sleep=lambda s: None)
    [result] = driver.run([_spec(tmp_path)])
    assert result.status is AttemptStatus.FAILED and "ConnectionError" in (result.error or "")


def test_a_page_that_fails_to_load_is_failed_and_its_tab_is_closed(tmp_path: Path) -> None:
    page = FakePage(broken_goto=True)
    [result] = _driver([page], Clock()).run([_spec(tmp_path)])
    assert result.status is AttemptStatus.FAILED and page.closed


def test_results_never_carry_the_values_written(tmp_path: Path) -> None:
    page = FakePage()
    [result] = _driver([page], Clock()).run([_spec(tmp_path)])
    assert isinstance(result, DriveResult)
    assert "ada@mail.test" not in repr(result)


# --- questions the page shows only after earlier answers (Ashby) ------------------------------


def _live() -> list[LiveQuestion]:
    return [
        LiveQuestion("k1", "Describe your status", True, "textarea"),
        LiveQuestion("k2", "Anything we can't read", True, "other"),
    ]


def test_a_question_that_appears_after_an_answer_is_answered_or_left_for_me(
    tmp_path: Path,
) -> None:
    page = FakePage()
    page.live = _live()  # type: ignore[attr-defined]

    def follow_up(q: LiveQuestion) -> tuple[list[PlanField], FieldAudit | None]:
        if q.control == "other":
            return [], FieldAudit(
                q.key, q.label, "text", "-", written=False, verified=False, problem="unreadable"
            )
        return [PlanField(q.key, q.label, f"#{q.key}", "textarea", "profile:note", "x")], None

    spec = AttemptSpec(
        "a", "Acme - Engineer", "file:///f.html", PLAN, tmp_path / "a",
        known=frozenset({"email"}), follow_up=follow_up,
    )  # fmt: skip
    [result] = _driver([page], Clock()).run([spec])
    assert page.values["#k1"] == "x"  # the revealed question was written
    assert result.status is AttemptStatus.NEEDS_REVIEW  # the one it could not read is mine
    assert any(a.key == "k2" and not a.verified for a in result.fields)
    assert not any(a.key == "k1" and not a.verified for a in result.fields)


def test_a_form_with_no_new_questions_is_filled_as_before(tmp_path: Path) -> None:
    page = FakePage()
    spec = AttemptSpec(
        "a", "Acme - Engineer", "file:///f.html", PLAN, tmp_path / "a",
        follow_up=lambda q: ([], None),
    )  # fmt: skip
    [result] = _driver([page], Clock()).run([spec])
    assert result.status is AttemptStatus.FILLED
