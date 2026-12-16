"""Roadmap 3.3c's bar, on a made-up Lever-shaped page in a real Chrome: the stored form, a
made-up applicant and a drafted answer go in through the real services, every field is read
back, the tab is left open and nothing is submitted. Skipped without Google Chrome.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.applying import AttemptStatus
from app.browser import ChromeLauncher, PlaywrightBrowser
from app.drafting.questions import classify
from app.models import AnswerDraft, ApplicationForm, ApplyAttempt, SourcePosting
from app.services import filling
from app.services.apply import ApplyService
from app.services.autoapply import AutoApplyService
from app.services.drafting import stored_question
from app.services.filling import FillService
from app.sources.lever import parse_form
from tests.integration.browser.test_fixture_attempt import chrome as chrome  # noqa: F401
from tests.integration.conftest import SessionFactory
from tests.integration.services.test_drafting_service import _seed
from tests.integration.services.test_filling_service import _loaded

pytestmark = pytest.mark.browser

PAGE = Path(__file__).resolve().parents[2] / "fixtures" / "forms" / "lever_like.html"
ESSAY_KEY = "cards[c2][field0]"


def _stored_job(session: Session, *, drafted: bool) -> uuid.UUID:
    job = _seed(session, ats="lever", token="acme")
    session.add(
        ApplicationForm(
            job_id=job,
            ats="lever",
            questions=[stored_question(classify(q)) for q in parse_form(PAGE.read_text())],
            classifier_version="v",
        )
    )
    session.execute(
        update(SourcePosting)
        .where(SourcePosting.job_id == job)
        .values(raw_payload={"_account": "acme", "applyUrl": PAGE.as_uri()})
    )
    if drafted:
        session.add(
            AnswerDraft(
                job_id=job,
                question_key=ESSAY_KEY,
                label="x",
                kind="essay",
                required=True,
                answer="I debugged a flaky Python service.\nIt taught me to measure first.",
                status="ok",
                details={},
                resume_key="sde",
                draft_version="v",
            )
        )
    session.flush()
    return job


def _services(
    chrome: ChromeLauncher,  # noqa: F811
    session_factory: SessionFactory,
    tmp_path: Path,
) -> tuple[AutoApplyService, PlaywrightBrowser]:
    browser = PlaywrightBrowser.connect(chrome.endpoint)
    apply = ApplyService(
        lambda: browser,
        private_dir=tmp_path / "private",
        session_factory=session_factory,
        leave_open=True,
    )
    fill = FillService(_loaded(tmp_path), session_factory=session_factory)
    return AutoApplyService(fill, apply, session_factory=session_factory), browser


def page_location(browser: PlaywrightBrowser) -> str:
    [page] = [p for ctx in browser._browser.contexts for p in ctx.pages if "lever_like" in p.url]
    return page.input_value('[name="location"]')


def test_a_complete_form_is_filled_read_back_and_left_open_for_me_to_submit(
    db_session: Session,
    session_factory: SessionFactory,
    chrome: ChromeLauncher,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(filling, "RESUME_SETTLE", 0.0)
    job = _stored_job(db_session, drafted=True)
    service, browser = _services(chrome, session_factory, tmp_path)
    with browser:
        run = service.run(job_id=job)
        assert run.considered == 1 and len(run.attempts) == 1
        plan, result = run.attempts[0]
        assert result.error is None, [a.as_dict() for a in result.fields if not a.verified]
        assert result.status is AttemptStatus.FILLED
        assert all(a.verified for a in result.fields)
        # every kind of control went in: text, file, radios, dropdowns, a textarea
        kinds = {a.kind for a in result.fields}
        assert {"text", "file", "choice", "textarea", "autocomplete"} <= kinds
        # the location box only keeps what was picked from its suggestions
        assert page_location(browser).endswith(", USA")
        # the tab is still open, on the filled form, nothing submitted
        [page] = [
            p for ctx in browser._browser.contexts for p in ctx.pages if "lever_like" in p.url
        ]
        assert page.input_value('[name="name"]') == "Ada Lovelace-Fixture"
        assert page.locator('input[name="cards[c1][field1]"][value="Yes"]').is_checked()
        assert page.input_value('[name="eeo[gender]"]') == "Female"
        assert page.input_value('[name="cards[c2][field1]"]') == "LinkedIn"  # how you heard
        assert page.input_value(f'[name="{ESSAY_KEY}"]').startswith("I debugged")
        assert page.input_value('[name="comments"]') == ""  # left empty, as designed
        page.close()
    row = db_session.scalars(select(ApplyAttempt).where(ApplyAttempt.job_id == job)).one()
    assert row.status == "filled" and row.ats == "lever"
    assert "Lovelace-Fixture" not in str(row.fields) and "ada.example" not in str(row.fields)
    # a second run doesn't fill the same job again
    service2, browser2 = _services(chrome, session_factory, tmp_path)
    with browser2:
        again = service2.run(job_id=job)
    assert again.already_attempted == 1 and again.attempts == []
    # ... unless I ask for exactly that job again: a second attempt, the first kept as history
    service3, browser3 = _services(chrome, session_factory, tmp_path)
    with browser3:
        redone = service3.run(job_id=job, redo=True)
        assert len(redone.attempts) == 1 and redone.already_attempted == 0
        for ctx in browser3._browser.contexts:
            for page in ctx.pages:
                if "lever_like" in page.url:
                    page.close()
    assert db_session.scalars(select(ApplyAttempt).where(ApplyAttempt.job_id == job)).all()[1:]
    with pytest.raises(ValueError):
        service3.run(redo=True)  # a sweep never redoes


def test_an_unanswerable_required_question_waits_unless_the_rest_is_wanted_anyway(
    db_session: Session,
    session_factory: SessionFactory,
    chrome: ChromeLauncher,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(filling, "RESUME_SETTLE", 0.0)
    job = _stored_job(db_session, drafted=False)  # the required essay has no answer
    service, browser = _services(chrome, session_factory, tmp_path)
    with browser:
        skipped = service.run(job_id=job)
        assert skipped.incomplete == 1 and skipped.attempts == []
        run = service.run(job_id=job, include_incomplete=True)
        _, result = run.attempts[0]
        assert result.status is AttemptStatus.NEEDS_REVIEW
        assert result.error == "unanswered: 1 question(s)"
        problems = [(a.key, a.problem) for a in result.fields if not a.verified]
        assert [k for k, _ in problems] == [ESSAY_KEY]
        assert "needs an answer" in (problems[0][1] or "")
        assert sum(a.verified for a in result.fields) >= 8  # everything else did go in
        for ctx in browser._browser.contexts:
            for p in ctx.pages:
                if "lever_like" in p.url:
                    p.close()


def test_a_place_only_typed_is_not_read_as_picked(
    chrome: ChromeLauncher,  # noqa: F811
) -> None:
    """Lever keeps the chosen suggestion in a hidden field: the words in the box are not it."""
    from app.applying import PlanField

    place = PlanField("location", "Location", '[name="location"]', "autocomplete", "p", "Testville")
    with PlaywrightBrowser.connect(chrome.endpoint) as browser:
        page = browser.new_page()
        try:
            page._page.set_content(
                '<input name="location" value="Testville, NJ">'
                '<input type="hidden" name="selectedLocation" value="">'
            )
            assert page.read_back(place) == ""
            page._page.eval_on_selector('[name="selectedLocation"]', "el => el.value = '{}'")
            assert page.read_back(place) == "Testville, NJ"
        finally:
            page.close()


def test_an_answer_longer_than_its_box_is_left_out(
    chrome: ChromeLauncher,  # noqa: F811
) -> None:
    from app.applying import PlanField
    from app.applying.types import ValueTooLong

    line = PlanField("why", "Why", "#why", "text", "drafted", "x" * 11)
    with PlaywrightBrowser.connect(chrome.endpoint) as browser:
        page = browser.new_page()
        try:
            page._page.set_content('<input id="why" maxlength="10">')
            with pytest.raises(ValueTooLong):
                page.fill(line)
            assert page.read_back(line) == ""  # no cut-off answer is left in the box
        finally:
            page.close()


def test_a_group_of_ticks_is_matched_whatever_the_letter_case(
    chrome: ChromeLauncher,  # noqa: F811
) -> None:
    """The profile says "She/Her", the page's box says "She/her": the same answer."""
    from app.applying import PlanField

    with PlaywrightBrowser.connect(chrome.endpoint) as browser:
        page = browser.new_page()
        try:
            page._page.set_content(
                '<label><input type="checkbox" name="pronouns" value="He/him"></label>'
                '<label><input type="checkbox" name="pronouns" value="She/her"></label>'
                '<input type="text" name="pronouns">'  # (the free-text box beside the ticks)
                '<label><input type="radio" name="s" value="Yes"></label>'
            )
            plan = PlanField("pronouns", "Pronouns", '[name="pronouns"]', "choices", "p", "She/Her")
            page.fill(plan)
            assert page.read_back(plan) == "She/her"
            pick = PlanField("s", "Sure", '[name="s"]', "choice", "p", "yes")
            page.fill(pick)
            assert page.read_back(pick) == "Yes"
        finally:
            page.close()
