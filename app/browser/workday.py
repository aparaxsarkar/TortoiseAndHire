"""One tab at an employer's Workday apply page (roadmap 3.8b): the account steps.

Written from what a real tenant's page shows (read 2026-12-05, nothing typed): a job page with
`adventureButton` (Apply), a popup with `applyManually`, then a sign-in page (`signInContent`)
that may offer "Sign in with Google" (never touched) and `SignInWithEmailButton`, an email form
(`email`, `password`, `signInSubmitButton`, `createAccountLink`) and a create-account form (`email`,
`password`, `verifyPassword`, `createAccountCheckbox`, `createAccountSubmitButton`).

Two things on those pages are left alone on purpose: "Sign in with Google", and `beecatcher`, a
hidden input that only a robot fills. The submit buttons sit under a `click_filter` overlay that
takes the click, as it does for a person with a mouse; that is clicked. A human check
(Cloudflare's "Just a moment", a CAPTCHA) is reported, never worked around.

The class only types what it is given and returns what the page answered as a `Result`; it
keeps no password and writes none anywhere.
"""

from __future__ import annotations

import re
import time
from pathlib import Path

from playwright.sync_api import Locator, Page

from app.applying.challenge import detect
from app.applying.workday import Result, Stage, is_maintenance
from app.browser.playwright_browser import PlaywrightFormPage

OPEN_WAIT = 45.0  # seconds for a job page to reach its sign-in page
ANSWER_WAIT = 25.0  # seconds for a sign-in / sign-up to be answered
POLL = 0.5

_STEP = re.compile(r"step\s+(\d+)\s+of")
_ERRORS = '[data-automation-id="errorMessage"], [role="alert"]'
_UNVERIFIED = re.compile(r"verif|activat|confirm your (email|account)")
_BAD_PASSWORD = re.compile(r"incorrect|invalid|did not match|doesn.t match|wrong|not recogni[sz]ed")
_EXISTS = re.compile(r"already (exists?|have an account|registered|in use)|account with this email")
_RULES = re.compile(r"password.*(requirement|must|rules|at least|character|complex|symbol)")
_RESET_SENT = re.compile(
    r"check your (e-?mail|inbox)|link .*sent|sent .*(e-?mail|link)|instructions"
)
_RESET_DONE = re.compile(r"password .*(has been|was|successfully) ?(reset|changed|updated|set)")
_SUBMITS = (
    "resetPasswordSubmitButton",
    "setPasswordSubmitButton",
    "createAccountSubmitButton",
    "submitButton",
)
_SENT = re.compile(
    r"verif|check your (e-?mail|inbox)|confirmation (e-?mail|link)|link .*sent|sent .*e-?mail"
)


class PlaywrightWorkdaySession:
    def __init__(self, page: Page, port: int | None = None) -> None:
        self._page = page
        self._form = PlaywrightFormPage(page, port)  # for `signals` (the human-check look)

    # -- looking -------------------------------------------------------------------------

    def _aid(self, name: str) -> Locator:
        return self._page.locator(f'[data-automation-id="{name}"]')

    def _shown(self, name: str) -> bool:
        try:
            return self._aid(name).first.is_visible()
        except Exception:  # the page is navigating
            return False

    def _check(self) -> bool:
        try:
            return detect(self._form.signals()) is not None
        except Exception:
            return False

    def _maintenance(self) -> bool:
        try:
            return is_maintenance(self._page.url, self._page.title())
        except Exception:
            return False

    def _stage(self) -> Stage | None:
        """Where the page is now, or None while it is still loading."""
        if self._maintenance():
            return Stage.UNAVAILABLE
        if self._check():
            return Stage.CHECK
        if self._shown("signInContent"):
            return Stage.SIGN_IN
        # the frame and its progress bar are drawn before the sign-in form is: signed in means
        # the bar has moved past step 1 ("Create Account/Sign In"), nothing less
        if self._shown("applyFlowPage") and self._step() >= 2:
            return Stage.SIGNED_IN
        return None

    def _step(self) -> int:
        """The wizard's current step number (1 = Create Account / Sign In), 0 if not shown."""
        found = _STEP.search(self._text('[data-automation-id="progressBarActiveStep"]'))
        return int(found.group(1)) if found else 0

    def _text(self, selector: str) -> str:
        try:
            return " ".join(self._page.locator(selector).all_inner_texts()).lower()
        except Exception:
            return ""

    # -- the port ------------------------------------------------------------------------

    def open(self, url: str) -> Stage:
        self._page.goto(url, wait_until="load")
        declined = clicked = False
        deadline = time.monotonic() + OPEN_WAIT
        while time.monotonic() < deadline:
            stage = self._stage()
            if stage is not None:
                return stage
            if not declined and self._shown("legalNoticeDeclineButton"):
                self._aid("legalNoticeDeclineButton").first.click()  # optional cookies: no
                declined = True
            if self._shown("applyManually"):
                self._aid("applyManually").first.click()
            elif not clicked and self._shown("adventureButton"):
                self._aid("adventureButton").first.click()
                clicked = True
            time.sleep(POLL)
        return Stage.UNKNOWN

    def _show_email_form(self) -> None:
        """Some tenants offer "Sign in with Google" and "Sign in with email": the second."""
        if not self._shown("email") and self._shown("SignInWithEmailButton"):
            self._aid("SignInWithEmailButton").first.click()
            self._page.wait_for_selector('[data-automation-id="email"]', timeout=10_000)

    def _submit(self, button: str) -> None:
        if self._shown("click_filter"):
            self._aid("click_filter").first.click()  # the overlay over the button takes the click
        else:
            self._aid(button).first.click()

    def _show_sign_in_form(self) -> None:
        """Some tenants open on Create Account (no sign-in choice): "Sign In" is the link."""
        if self._shown("verifyPassword") and self._shown("signInLink"):
            self._aid("signInLink").first.click()
            self._page.wait_for_selector(
                '[data-automation-id="signInSubmitButton"]', timeout=10_000
            )
        else:
            self._show_email_form()

    def sign_in(self, email: str, password: str) -> Result:
        self._show_sign_in_form()
        self._aid("email").first.fill(email)
        self._aid("password").first.fill(password)
        self._submit("signInSubmitButton")
        deadline = time.monotonic() + ANSWER_WAIT
        while time.monotonic() < deadline:
            stage = self._stage()
            if stage is Stage.CHECK:
                return Result.CHECK
            if stage is Stage.SIGNED_IN:
                return Result.OK
            errors = self._text(_ERRORS)
            if errors:
                if _UNVERIFIED.search(errors):
                    return Result.UNVERIFIED
                if _BAD_PASSWORD.search(errors):
                    return Result.BAD_CREDENTIALS
                return Result.UNKNOWN
            time.sleep(POLL)
        return Result.UNKNOWN

    def request_reset(self, email: str) -> Result:
        self._show_email_form()
        if self._shown("forgotPasswordLink"):
            self._aid("forgotPasswordLink").first.click()
            self._page.wait_for_selector(
                '[data-automation-id="resetPasswordButton"]', timeout=10_000
            )
        elif not self._shown("resetPasswordButton"):
            return Result.UNKNOWN
        self._aid("email").first.fill(email)
        self._submit("resetPasswordButton")
        deadline = time.monotonic() + ANSWER_WAIT
        while time.monotonic() < deadline:
            if self._stage() is Stage.CHECK:
                return Result.CHECK
            errors = self._text(_ERRORS)
            # (Workday says it was sent in an alert box: "You will receive an email with
            # instructions ...", so the words decide, not whether it is an alert)
            if _RESET_SENT.search(errors) or _RESET_SENT.search(
                self._text('[data-automation-id="signInContent"]')
            ):
                return Result.SENT
            if errors:
                return Result.UNKNOWN
            if not self._shown("resetPasswordButton"):
                return Result.SENT
            time.sleep(POLL)
        return Result.UNKNOWN

    def set_password(self, password: str) -> Result:
        try:
            self._page.wait_for_selector('[data-automation-id="password"]', timeout=20_000)
        except Exception:
            return Result.UNKNOWN
        self._aid("password").first.fill(password)
        if self._shown("verifyPassword"):
            self._aid("verifyPassword").first.fill(password)
        if self._shown("click_filter"):
            self._aid("click_filter").first.click()
        else:
            button = next((b for b in _SUBMITS if self._shown(b)), None)
            if button is None:
                return Result.UNKNOWN
            self._aid(button).first.click()
        deadline = time.monotonic() + ANSWER_WAIT
        while time.monotonic() < deadline:
            if self._stage() is Stage.CHECK:
                return Result.CHECK
            errors = self._text(_ERRORS)
            if errors:
                return Result.RULES if _RULES.search(errors) else Result.UNKNOWN
            if not self._shown("password") or _RESET_DONE.search(self._text("body")):
                return Result.OK
            time.sleep(POLL)
        return Result.UNKNOWN

    def create_account(self, email: str, password: str) -> Result:
        self._show_email_form()
        if self._shown("createAccountLink"):
            self._aid("createAccountLink").first.click()
            self._page.wait_for_selector('[data-automation-id="verifyPassword"]', timeout=10_000)
        self._aid("email").first.fill(email)
        self._aid("password").first.fill(password)
        self._aid("verifyPassword").first.fill(password)
        if self._shown("createAccountCheckbox"):  # the employer's terms: part of making an account
            self._aid("createAccountCheckbox").first.set_checked(True)
        self._submit("createAccountSubmitButton")
        deadline = time.monotonic() + ANSWER_WAIT
        while time.monotonic() < deadline:
            stage = self._stage()
            if stage is Stage.CHECK:
                return Result.CHECK
            if stage is Stage.SIGNED_IN:
                return Result.OK
            errors = self._text(_ERRORS)
            if _EXISTS.search(errors):  # (only an error message: the page's own "Already have an
                return Result.EXISTS  # account? Sign in" is there before anything is sent)
            if errors and _RULES.search(errors):
                return Result.RULES
            if errors:
                return Result.UNKNOWN
            page_text = self._text('[data-automation-id="signInContent"]')
            if _SENT.search(page_text) and not self._shown("verifyPassword"):
                return Result.NEEDS_VERIFICATION
            time.sleep(POLL)
        return Result.UNKNOWN

    def visit(self, url: str) -> None:
        self._page.goto(url, wait_until="load")
        time.sleep(2.0)

    def screenshot(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._page.screenshot(path=str(path), full_page=True)

    def close(self) -> None:
        self._page.close()
