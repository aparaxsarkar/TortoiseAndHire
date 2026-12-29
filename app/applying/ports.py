"""The browser as the apply worker sees it (roadmap 3.1): two small protocols.

`app/browser/` implements them over Playwright and a dedicated Chrome; tests use a fake. A
`FormPage` is one tab, for one job. Nothing here knows about a site: the fillers (3.3+) decide
what to put where, this only writes it, reads it back and takes a picture.
"""

from __future__ import annotations

from collections.abc import Collection
from pathlib import Path
from typing import Protocol

from app.applying.challenge import PageSignals
from app.applying.mail import MailRow
from app.applying.types import LiveQuestion, PlanField
from app.applying.workday import Result, Stage, WdField


class FormPage(Protocol):
    def goto(self, url: str) -> None: ...

    def fill(self, plan: PlanField) -> None:
        """Write the plan's value into its element (typing, choosing, ticking or attaching)."""

    def read_back(self, plan: PlanField) -> str | None:
        """What the element holds now: its text, the chosen option, "true" / "false", or the
        attached file's name; None when the element can't be found."""

    def present(self, plan: PlanField) -> bool:
        """Is the plan's element on the page? (For fields only some forms have.)"""

    def wait(self, seconds: float) -> None:
        """Let the page run for a moment (scripts that fire after an upload)."""

    def empty_required(self) -> list[str]:
        """Names of the form's required controls that hold nothing now - the page's own idea
        of "not done", which catches a question the stored form never showed."""

    def new_questions(self, known: Collection[str]) -> list[LiveQuestion]:
        """Questions on the page whose key isn't `known` (Ashby only: some appear after an
        earlier answer). Empty for a page that can't say."""

    def signals(self) -> PageSignals:
        """What `detect` needs to tell whether a human check is on the page (roadmap 3.2)."""

    def bring_to_front(self) -> None:
        """Make this tab the one on screen - so a check waiting for me is in front of me."""

    def mark(self, tag: str) -> None:
        """Name this tab, so a later run can tell which attempt it belongs to (the name survives
        the page navigating to its confirmation)."""

    def submit(self) -> None:
        """Press the form's Submit button (3.6) - only ever for an ATS whose auto-submit is
        earned. Fill-and-stop never calls it."""

    def code_boxes(self) -> int:
        """How many one-character security-code boxes the page is asking for now (0: none)."""

    def enter_code(self, code: str) -> bool:
        """Type the emailed code, one character to a box; True when every box reads back right.
        Never presses Submit."""

    def screenshot(self, path: Path) -> None: ...

    def close(self) -> None: ...


class Browser(Protocol):
    def new_page(self) -> FormPage:
        """A fresh tab - one per job."""

    def tabs(self) -> list[tuple[str, FormPage]]:
        """The open tabs that `mark` named, as (name, tab)."""

    def untagged_tabs(self) -> list[FormPage]:
        """Open Workday tabs that `mark` never named, or no longer carries a name: the page
        reloads after Submit and forgets it (CCC, 2026-12-18)."""


class Mailbox(Protocol):
    """The mail the worker may read: only the ATS's own sender (3.6, ADR-0014). Raises
    `MailUnavailable` when it can't be read."""

    def recent(self) -> list[MailRow]:
        """The newest messages from the allowed senders, newest first."""

    def body(self, row: MailRow) -> str:
        """The text of one of those messages."""

    def links(self, row: MailRow) -> list[str]:
        """The addresses of the links in one of those messages (3.8: a verification link).
        Opening a message replaces the list: use `body` or `links` once per `recent`."""


class SecretStore(Protocol):
    """Where the passwords the worker makes live (3.8): the macOS Keychain, nowhere else."""

    def set(self, account: str, secret: str) -> None: ...

    def get(self, account: str) -> str | None: ...

    def has(self, account: str) -> bool: ...

    def delete(self, account: str) -> None: ...


class WorkdaySession(Protocol):
    """One tab at an employer's Workday apply page (3.8b): the account steps, nothing else.
    It types only what it is given and never touches "Sign in with Google" or the page's
    hidden honeypot field."""

    def open(self, url: str) -> Stage:
        """Go to the job's apply flow and say where it ended up."""

    def sign_in(self, email: str, password: str) -> Result: ...

    def create_account(self, email: str, password: str) -> Result: ...

    def request_reset(self, email: str) -> Result:
        """ "Forgot your password?": ask Workday to email a link that sets a new one (SENT)."""

    def set_password(self, password: str) -> Result:
        """On the page the emailed reset link opened: type the new password, twice, and send it
        (OK when the page took it)."""

    def visit(self, url: str) -> None:
        """Open an address in this tab (the emailed verification or reset link)."""

    def screenshot(self, path: Path) -> None: ...

    def close(self) -> None: ...


class WorkdayWizard(WorkdaySession, Protocol):
    """The signed-in application wizard (3.8c): read a step's questions, write answers, go on.
    The last step it fills is Review; `submit` presses Submit there, and is called only for an
    ATS that has earned auto-submit (3.8e)."""

    def step(self) -> str:
        """The current step's name ("My Information")."""

    def fields(self) -> list[WdField]:
        """The questions on this step."""

    def options(self, item: WdField) -> tuple[str, ...]:
        """What a list offers (opened and closed again, nothing chosen)."""

    def add_skills(self, item: WdField, names: list[str], limit: int) -> list[str]:
        """Search the skills box for each name and pick the result that is that skill (exactly,
        or with a parenthetical - "Python (Programming Language)"); the names that were added,
        at most `limit`. A skill the list has no exact entry for is left out, never guessed."""

    def search_options(self, item: WdField) -> tuple[str, ...]:
        """Every option of a search list (scrolled through; nothing chosen)."""

    def write(self, item: WdField, value: str) -> str | None:
        """Write the control. What it chose instead, when the list had none of the wordings and
        another honest one was taken ("how did you hear"); else None."""

    def read(self, item: WdField) -> str:
        """What the control holds now."""

    def clear(self, item: WdField) -> None:
        """Take back whatever a list control holds (a row chosen late, by the page, after a
        search that found nothing)."""

    def has_section(self, section: str) -> bool:
        """Does the step show this entry section at all (some employers ask for the resume
        only)?"""

    def entry_count(self, section: str) -> int:
        """How many entry panels of a section ("workExperience", "education") the step shows."""

    def add_entry(self, section: str) -> int:
        """Press the section's "Add" (or "Add Another"); the number of panels it shows now."""

    def errors(self) -> list[str]:
        """The page's own complaints about this step (what is missing), the words only."""

    def clear_duplicates(self, errors: list[str]) -> bool:
        """The page says something is there twice ("You can't add duplicate website URLs",
        "You cannot enter duplicate skills"). Take every repeated chip away, and one website
        panel (a blank or repeated one first); True when anything was removed, so the caller can
        press again and ask again."""

    def next(self) -> bool:
        """Press "Save and Continue"; True when the page moved to another step."""

    def submit_label(self) -> str:
        """What the footer's button says now: "Submit" on the Review step."""

    def submit(self) -> None:
        """Press Submit on the Review step. Raises when the footer button is not Submit."""

    def signals(self) -> PageSignals:
        """The page's address, title and start of text, to tell a confirmation page."""


class Notifier(Protocol):
    def notify(self, title: str, message: str) -> None:
        """Tell me something on the desktop (a notification and a sound). Best effort."""
