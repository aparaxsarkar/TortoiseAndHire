"""Pressing Submit on a Workday form that earned it (roadmap 3.8e). All made up."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from pathlib import Path

from app.applying.challenge import PageSignals
from app.services.workday_submit import WorkdaySubmitter

ATTEMPT = uuid.uuid4()
CONFIRMED = PageSignals(
    "https://t.wd1.myworkdayjobs.com/en-US/T/jobTasks/completed/application", "Congratulations", ""
)
STILL_REVIEW = PageSignals("https://t.wd1.myworkdayjobs.com/T/apply/review", "Review", "Review")


class _Apply:
    def __init__(self, refusal: str | None = None) -> None:
        self.refused = refusal
        self.asked: list[tuple[str, int]] = []
        self.submitted: list[tuple[uuid.UUID, str | None]] = []
        self.held: list[tuple[uuid.UUID, str]] = []

    def submit_refusal(self, ats: str, *, chosen: int = 0) -> str | None:
        self.asked.append((ats, chosen))
        return self.refused

    def record_auto_submission(self, attempt_id: uuid.UUID, *, shot: str | None = None) -> None:
        self.submitted.append((attempt_id, shot))

    def hold_for_me(self, attempt_id: uuid.UUID, why: str) -> None:
        self.held.append((attempt_id, why))


@dataclass
class _Tab:
    label: str = "Submit"
    complaints: list[str] = field(default_factory=list)
    after: list[PageSignals] = field(default_factory=lambda: [STILL_REVIEW, CONFIRMED])
    pressed: int = 0
    shots: list[Path] = field(default_factory=list)

    def errors(self) -> list[str]:
        return self.complaints

    def submit_label(self) -> str:
        return self.label

    def submit(self) -> None:
        self.pressed += 1

    def signals(self) -> PageSignals:
        return self.after.pop(0) if len(self.after) > 1 else self.after[0]

    def screenshot(self, path: Path) -> None:
        self.shots.append(path)


@dataclass
class _Run:
    drafted: bool = False


def _submitter(apply: _Apply, tmp_path: Path, **kw: bool) -> WorkdaySubmitter:
    return WorkdaySubmitter(apply, private_dir=tmp_path, sleep=lambda s: None, wait=10.0, **kw)


def test_a_form_that_reaches_the_confirmation_page_is_recorded_as_submitted_by_the_worker(
    tmp_path: Path,
) -> None:
    apply, tab = _Apply(), _Tab()
    assert _submitter(apply, tmp_path).press(tab, ATTEMPT) is None
    assert tab.pressed == 1
    [(attempt, shot)] = apply.submitted
    assert attempt == ATTEMPT and shot == f"apply/{ATTEMPT}/03-confirmation.png"
    assert tab.shots == [tmp_path / "apply" / str(ATTEMPT) / "03-confirmation.png"]
    assert apply.held == []


def test_a_page_that_confirms_nothing_is_not_a_submission_it_is_left_for_me(
    tmp_path: Path,
) -> None:
    apply, tab = _Apply(), _Tab(after=[STILL_REVIEW], complaints=[])
    why = _submitter(apply, tmp_path).press(tab, ATTEMPT)
    assert why == "no confirmation page after Submit" and tab.pressed == 1
    assert apply.submitted == [] and apply.held == [(ATTEMPT, why)]


def test_a_review_page_that_shows_errors_is_never_pressed(tmp_path: Path) -> None:
    apply, tab = _Apply(), _Tab(complaints=["The field Phone is required"])
    why = _submitter(apply, tmp_path).press(tab, ATTEMPT)
    assert tab.pressed == 0 and why is not None and "Phone is required" in why
    assert apply.held == [(ATTEMPT, why)] and apply.submitted == []


def test_only_a_button_that_says_submit_is_pressed(tmp_path: Path) -> None:
    apply, tab = _Apply(), _Tab(label="Save and Continue")
    why = _submitter(apply, tmp_path).press(tab, ATTEMPT)
    assert tab.pressed == 0 and why == "no Submit button on the page"


def test_a_form_with_a_drafted_answer_is_left_for_me_until_i_turn_that_off(tmp_path: Path) -> None:
    apply = _Apply()
    assert _submitter(apply, tmp_path).refusal(_Run(drafted=True)) == "drafted"
    assert apply.asked == []  # (not even the clean-run check: it is mine to read)
    allowed = _submitter(apply, tmp_path, drafted_ok=True)
    assert allowed.refusal(_Run(drafted=True)) is None and apply.asked == [("workday", 0)]


def test_the_clean_runs_and_the_day_cap_decide_for_a_form_without_a_drafted_answer(
    tmp_path: Path,
) -> None:
    apply = _Apply("workday: 3 of 20 clean runs - auto-submit isn't earned yet")
    assert "3 of 20" in str(_submitter(apply, tmp_path).refusal(_Run(), chosen=2))
    assert apply.asked == [("workday", 2)]  # (the forms this run sent count toward the cap)
