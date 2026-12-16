"""Roadmap 3.2's bar: a simulated human check pauses a job and it resumes - in a real Chrome.

The fixture (`tests/fixtures/forms/human_check.html`) embeds a frame that looks like
reCAPTCHA's challenge frame and shows it, hides it three ways, or removes it by itself after a
while (as if I had solved it). Skipped when Google Chrome isn't installed. Nothing here clicks
a check: the page clears itself, the way a person would.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from app.applying import AttemptStatus, ChallengeKind, HumanCheckPolicy, PlanField, detect
from app.browser import ChromeLauncher, PlaywrightBrowser
from app.browser.fixture_server import FixtureServer
from app.models import ApplyAttempt
from app.services.apply import ApplyService
from tests.integration.browser.test_fixture_attempt import chrome as chrome  # noqa: F401
from tests.integration.conftest import SessionFactory
from tests.integration.services.test_review_service import _job
from tests.unit.applying.fakes import FakeNotifier

pytestmark = pytest.mark.browser

FORMS = Path(__file__).resolve().parents[2] / "fixtures" / "forms"
PLAN = [
    PlanField("first_name", "First Name", "#first_name", "text", "profile:first_name", "Ada"),
    PlanField("email", "Email", "#email", "text", "profile:email", "ada.example@mail.test"),
]


@pytest.fixture
def forms() -> Iterator[FixtureServer]:
    with FixtureServer(FORMS) as server:
        yield server


def _service(
    chrome: ChromeLauncher,  # noqa: F811
    session_factory: SessionFactory,
    tmp_path: Path,
    notifier: FakeNotifier,
    wait: float,
) -> tuple[ApplyService, PlaywrightBrowser]:
    browser = PlaywrightBrowser.connect(chrome.endpoint)
    service = ApplyService(
        lambda: browser,
        private_dir=tmp_path / "private",
        session_factory=session_factory,
        notifier=notifier,
        human_check=HumanCheckPolicy(wait=wait, poll=0.2),
    )
    return service, browser


@pytest.mark.parametrize(
    ("mode", "is_check"),
    [
        ("visible", True),
        ("hidden", False),
        ("transparent", False),
        ("offscreen", False),
        ("none", False),
    ],
)
def test_only_a_frame_a_person_can_see_counts_as_a_check(
    chrome: ChromeLauncher,
    forms: FixtureServer,
    mode: str,
    is_check: bool,  # noqa: F811
) -> None:
    with PlaywrightBrowser.connect(chrome.endpoint) as browser:
        page = browser.new_page()
        try:
            page.goto(forms.url("human_check.html", f"mode={mode}"))
            found = detect(page.signals())
            assert (found is not None) is is_check
            if found is not None:
                assert found.kind is ChallengeKind.RECAPTCHA
            page.bring_to_front()  # doesn't raise
        finally:
            page.close()


def test_a_check_pauses_the_job_and_it_resumes_and_fills_when_the_check_clears(
    db_session: Session,
    session_factory: SessionFactory,
    chrome: ChromeLauncher,  # noqa: F811
    forms: FixtureServer,
    tmp_path: Path,
) -> None:
    job = _job(db_session, fit=90, age_days=0)
    notes = FakeNotifier()
    service, browser = _service(chrome, session_factory, tmp_path, notes, wait=30.0)
    with browser:
        result = service.run(
            job,
            ats="fixture",
            url=forms.url("human_check.html", "mode=visible&clears_after=1500"),
            plan=PLAN,
        )
    assert result.status is AttemptStatus.FILLED, result.error
    assert [(a.key, a.verified) for a in result.fields] == [("first_name", True), ("email", True)]
    assert len(notes.sent) == 1 and "recaptcha" in notes.sent[0][1]
    row = db_session.get(ApplyAttempt, result.id, populate_existing=True)
    assert row is not None and row.status == "filled"


def test_an_unanswered_check_ends_in_needs_review_with_the_reason(
    db_session: Session,
    session_factory: SessionFactory,
    chrome: ChromeLauncher,  # noqa: F811
    forms: FixtureServer,
    tmp_path: Path,
) -> None:
    job = _job(db_session, fit=90, age_days=0)
    notes = FakeNotifier()
    service, browser = _service(chrome, session_factory, tmp_path, notes, wait=1.0)
    with browser:
        result = service.run(
            job, ats="fixture", url=forms.url("human_check.html", "mode=visible"), plan=PLAN
        )
    assert result.status is AttemptStatus.NEEDS_REVIEW
    assert result.error == "human_check: recaptcha"
    assert len(notes.sent) == 1
    row = db_session.get(ApplyAttempt, result.id, populate_existing=True)
    assert row is not None and (row.status, row.error) == ("needs_review", "human_check: recaptcha")


def test_a_pop_up_far_down_a_long_page_is_read_by_signals(
    chrome: ChromeLauncher,  # noqa: F811
) -> None:
    from app.applying.submission import detect_confirmation

    with PlaywrightBrowser.connect(chrome.endpoint) as browser:
        page = browser.new_page()
        try:
            listings = "".join(f"<p>Job number {i} somewhere, Posted Today</p>" for i in range(900))
            page._page.set_content(
                "<title>Congratulations</title>"
                + listings
                + '<div data-automation-id="popUpDialog">Congratulations! Your application has '
                "been successfully submitted. Thank you!</div>"
            )
            signals = page.signals()
            assert "successfully submitted" in signals.text[:200]  # (the pop-up comes first)
            assert detect_confirmation(signals)
        finally:
            page.close()
