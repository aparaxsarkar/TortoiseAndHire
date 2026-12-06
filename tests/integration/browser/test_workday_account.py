"""The Workday account steps in a real Chrome, on a made-up page shaped like what a real tenant's
page showed (roadmap 3.8b): the popup, the sign-in page with "Sign in with Google", the overlay
over the submit button, the honeypot, the unverified account and the emailed link."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.applying.workday import Result, Stage
from app.browser import ChromeLauncher, PlaywrightBrowser
from app.browser.fixture_server import FixtureServer
from tests.integration.browser.test_fixture_attempt import chrome as chrome  # noqa: F401

pytestmark = pytest.mark.browser


@pytest.fixture(autouse=True)
def _no_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.browser import workday

    monkeypatch.setattr(workday, "PRESS_DELAY", 0.0)  # (the made-up page answers at once)


FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "forms"
EMAIL, PASSWORD = "ada.example@mail.test", "Zq9!fixture-password_Q7"


def _session(browser: PlaywrightBrowser):  # type: ignore[no-untyped-def]
    return browser.workday_session()


def _honeypot_empty(tab) -> bool:  # type: ignore[no-untyped-def]
    value = tab._page.locator('[data-automation-id="beecatcher"]').first.input_value()
    return value == ""


def test_an_account_is_created_found_unverified_verified_by_the_link_and_signed_in(
    chrome: ChromeLauncher,  # noqa: F811
) -> None:
    with FixtureServer(FIXTURES) as server, PlaywrightBrowser.connect(chrome.endpoint) as browser:
        tab = _session(browser)
        try:
            url = server.url("workday_like.html", "mode=verify")
            assert tab.open(url) is Stage.SIGN_IN  # popup -> Apply Manually -> sign-in page
            assert tab.sign_in(EMAIL, PASSWORD) is Result.BAD_CREDENTIALS  # no account yet
            assert tab.create_account(EMAIL, PASSWORD) is Result.NEEDS_VERIFICATION
            assert tab.open(url) is Stage.SIGN_IN
            assert tab.sign_in(EMAIL, PASSWORD) is Result.UNVERIFIED
            assert _honeypot_empty(tab)  # the robot's field was never touched
            tab.visit(server.url("workday_like.html", "activate=1"))  # the emailed link
            assert tab.open(url) is Stage.SIGN_IN
            assert tab.sign_in(EMAIL, PASSWORD) is Result.OK
            assert tab.open(url) is Stage.SIGN_IN  # (a fresh page: the sign-in is the page's)
            assert tab.sign_in(EMAIL, PASSWORD + "x") is Result.BAD_CREDENTIALS
        finally:
            tab.close()


def test_a_tenant_that_signs_you_straight_in_after_sign_up(
    chrome: ChromeLauncher,  # noqa: F811
) -> None:
    with FixtureServer(FIXTURES) as server, PlaywrightBrowser.connect(chrome.endpoint) as browser:
        tab = _session(browser)
        try:
            assert tab.open(server.url("workday_like.html", "mode=direct")) is Stage.SIGN_IN
            assert tab.create_account(EMAIL, PASSWORD) is Result.OK
        finally:
            tab.close()


def test_an_email_that_already_has_an_account_is_reported(
    chrome: ChromeLauncher,  # noqa: F811
) -> None:
    with FixtureServer(FIXTURES) as server, PlaywrightBrowser.connect(chrome.endpoint) as browser:
        tab = _session(browser)
        try:
            assert tab.open(server.url("workday_like.html", "mode=exists")) is Stage.SIGN_IN
            assert tab.create_account(EMAIL, PASSWORD) is Result.EXISTS
        finally:
            tab.close()


def test_a_password_the_rules_refuse_is_reported_and_a_second_one_passes(
    chrome: ChromeLauncher,  # noqa: F811
) -> None:
    with FixtureServer(FIXTURES) as server, PlaywrightBrowser.connect(chrome.endpoint) as browser:
        tab = _session(browser)
        try:
            assert tab.open(server.url("workday_like.html", "mode=rules")) is Stage.SIGN_IN
            assert tab.create_account(EMAIL, PASSWORD) is Result.RULES
            assert tab.create_account(EMAIL, PASSWORD + "!") is Result.NEEDS_VERIFICATION
        finally:
            tab.close()


def test_a_human_check_is_reported_and_nothing_is_done(
    chrome: ChromeLauncher,  # noqa: F811
) -> None:
    with FixtureServer(FIXTURES) as server, PlaywrightBrowser.connect(chrome.endpoint) as browser:
        tab = _session(browser)
        try:
            assert tab.open(server.url("workday_like.html", "mode=check")) is Stage.CHECK
        finally:
            tab.close()


def test_a_page_whose_frame_is_drawn_before_its_form_is_not_taken_for_signed_in(
    chrome: ChromeLauncher,  # noqa: F811
) -> None:
    with FixtureServer(FIXTURES) as server, PlaywrightBrowser.connect(chrome.endpoint) as browser:
        tab = _session(browser)
        try:
            # the progress bar shows step 1 for 1.5 s before the form: that is not "signed in"
            assert tab.open(server.url("workday_like.html", "mode=slow")) is Stage.SIGN_IN
        finally:
            tab.close()


def test_a_tenant_that_opens_on_create_account_can_still_sign_in(
    chrome: ChromeLauncher,  # noqa: F811
) -> None:
    with FixtureServer(FIXTURES) as server, PlaywrightBrowser.connect(chrome.endpoint) as browser:
        tab = _session(browser)
        try:
            url = server.url("workday_like.html", "mode=createfirst")
            assert tab.open(url) is Stage.SIGN_IN
            assert tab.create_account(EMAIL, PASSWORD) is Result.NEEDS_VERIFICATION
            tab.visit(server.url("workday_like.html", "activate=1"))
            assert tab.open(url) is Stage.SIGN_IN  # opens on Create Account again
            assert tab.sign_in(EMAIL, PASSWORD) is Result.OK
        finally:
            tab.close()


def test_an_account_whose_password_is_lost_is_got_back_with_forgot_password(
    chrome: ChromeLauncher,  # noqa: F811
) -> None:
    with FixtureServer(FIXTURES) as server, PlaywrightBrowser.connect(chrome.endpoint) as browser:
        tab = _session(browser)
        try:
            url = server.url("workday_like.html", "mode=exists")
            assert tab.open(url) is Stage.SIGN_IN
            # the sign-up is answered by a real error, not by the page's own "Already have an
            # account? Sign In" line (which is there before anything is sent)
            assert tab.create_account(EMAIL, PASSWORD) is Result.EXISTS
            assert tab.request_reset(EMAIL) is Result.SENT
            tab.visit(server.url("workday_like.html", "reset=1"))  # the emailed link
            assert tab.set_password(PASSWORD) is Result.OK
            assert tab.open(url) is Stage.SIGN_IN
            assert tab.sign_in(EMAIL, PASSWORD) is Result.OK  # the new password works
        finally:
            tab.close()


def test_the_pages_own_already_have_an_account_line_is_not_an_answer(
    chrome: ChromeLauncher,  # noqa: F811
) -> None:
    with FixtureServer(FIXTURES) as server, PlaywrightBrowser.connect(chrome.endpoint) as browser:
        tab = _session(browser)
        try:
            # a fresh account: the form carries "Already have an account?" all along
            assert tab.open(server.url("workday_like.html", "mode=direct")) is Stage.SIGN_IN
            assert tab.create_account(EMAIL, PASSWORD) is Result.OK
        finally:
            tab.close()
