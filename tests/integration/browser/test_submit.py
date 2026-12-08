"""Submitting in a real Chrome (roadmap 3.6), on a made-up page whose Submit shows a confirmation.

Two ways a job becomes submitted: the worker presses Submit (an ATS that earned it), or I do and
`collect_confirmations` finds the tab - by its name - on the confirmation page.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.applying import PlanField
from app.browser import ChromeLauncher, PlaywrightBrowser
from app.browser.fixture_server import FixtureServer
from app.models import ApplyAttempt
from app.services.apply import ApplyJob, ApplyService
from tests.integration.browser.test_fixture_attempt import chrome as chrome  # noqa: F401
from tests.integration.conftest import SessionFactory
from tests.integration.services.test_review_service import _job

pytestmark = pytest.mark.browser

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "forms"
PLAN = [PlanField("email", "Email", "#email", "text", "profile:email", "ada@mail.test")]


def test_the_worker_presses_submit_and_the_confirmation_page_is_what_counts(
    db_session: Session,
    session_factory: SessionFactory,
    chrome: ChromeLauncher,  # noqa: F811
    tmp_path: Path,
) -> None:
    job = _job(db_session, fit=90, age_days=0)
    with FixtureServer(FIXTURES) as server, PlaywrightBrowser.connect(chrome.endpoint) as browser:
        service = ApplyService(
            lambda: browser, private_dir=tmp_path, session_factory=session_factory
        )
        [result] = service.run_batch(
            [ApplyJob(job, "lever", server.url("submit_like.html"), PLAN, "sde", submit=True)]
        )
    assert result.status.value == "submitted" and result.error is None
    row = db_session.scalars(select(ApplyAttempt).where(ApplyAttempt.job_id == job)).one()
    assert (row.submitted_by, row.verdict) == ("auto", None)
    assert row.confirmation and (tmp_path / row.confirmation).stat().st_size > 0


def test_a_form_i_submit_myself_is_found_by_its_tab_name_and_captured(
    db_session: Session,
    session_factory: SessionFactory,
    chrome: ChromeLauncher,  # noqa: F811
    tmp_path: Path,
) -> None:
    job = _job(db_session, fit=90, age_days=0)
    with FixtureServer(FIXTURES) as server, PlaywrightBrowser.connect(chrome.endpoint) as browser:
        service = ApplyService(
            lambda: browser, private_dir=tmp_path, session_factory=session_factory, leave_open=True
        )
        [result] = service.run_batch(
            [ApplyJob(job, "lever", server.url("submit_like.html"), PLAN, "sde")]
        )
        assert result.status.value == "filled"
        assert service.collect_confirmations() == []  # still the form: nothing to capture
        [tab] = [
            p for ctx in browser._browser.contexts for p in ctx.pages if "submit_like" in p.url
        ]
        tab.locator("button[type=submit]").click()  # what I do
        tab.wait_for_selector("text=Thank you for applying")
        [done] = service.collect_confirmations()
    assert done.attempt_id == result.id and done.verdict == "clean"
    row = db_session.scalars(select(ApplyAttempt).where(ApplyAttempt.job_id == job)).one()
    assert row.status == "submitted" and row.submitted_by == "me"


def test_a_submit_button_whose_words_are_in_an_inner_span_is_found_and_pressed(
    chrome: ChromeLauncher,  # noqa: F811
) -> None:
    from app.browser.playwright_browser import PlaywrightFormPage

    with FixtureServer(FIXTURES) as server, PlaywrightBrowser.connect(chrome.endpoint) as browser:
        page = browser._context().new_page()
        try:
            page.goto(server.url("submit_span.html"))
            PlaywrightFormPage(page).submit()  # (Ashby: "<button><span>Submit Application</span>")
            page.wait_for_selector("text=Thank you for applying", timeout=5_000)
        finally:
            page.close()


def test_a_text_question_the_page_draws_as_a_university_list_picks_my_campus(
    chrome: ChromeLauncher,  # noqa: F811
) -> None:
    from app.browser.playwright_browser import PlaywrightFormPage

    plan = PlanField(
        "cards[c][field1]", "Which school do you attend?", '[name="cards[c][field1]"]', "text",
        "profile:education.school", "Example State University",
        alternatives=("Example State University - New Brunswick", "Example State"),
    )  # fmt: skip
    with FixtureServer(FIXTURES) as server, PlaywrightBrowser.connect(chrome.endpoint) as browser:
        page = browser._context().new_page()
        try:
            page.goto(server.url("lever_university.html"))
            form = PlaywrightFormPage(page)
            form.fill(plan)  # a hidden <select>: typing would fail; the campus named is chosen
            assert form.read_back(plan) == "Example State University - New Brunswick"
            assert page.locator("#shown").inner_text() == "Example State University - New Brunswick"
        finally:
            page.close()


def test_lever_survey_questions_show_for_the_country_picked_and_are_read_with_their_words(
    chrome: ChromeLauncher,  # noqa: F811
) -> None:
    from app.browser.playwright_browser import PlaywrightFormPage

    country = PlanField(
        "candidate-location", "What is your location?", "select.candidate-location", "select",
        "profile:personal.address.country", "United States", optional=True,
    )  # fmt: skip
    with FixtureServer(FIXTURES) as server, PlaywrightBrowser.connect(chrome.endpoint) as browser:
        page = browser._context().new_page()
        try:
            page.goto(server.url("lever_survey.html"))
            form = PlaywrightFormPage(page)
            assert form.new_questions(set()) == []  # no country yet: no survey
            form.fill(country)
            [gender] = form.new_questions(set())  # the US survey only, with its own words
            assert gender.label == "What best describes your gender?"
            assert gender.control == "single" and gender.options == ("Woman", "Man")
        finally:
            page.close()
