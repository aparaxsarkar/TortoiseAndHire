"""Pressing Submit on a Workday form (roadmap 3.8e), for a form that earned it.

The other ATSs submit inside the driver; Workday's wizard is its own tab, so this does the same
three things beside it: say whether this form may be sent (the ATS's clean runs and the day's
cap are `ApplyService.submit_refusal`; a form that holds a free-text answer written by the AI is
left for me to read first, until I turn that off), press Submit on the Review step, and wait for
the confirmation page - **a page that confirms nothing is not a submission**: the form is left
open and marked as needing me, and the next confirmation pass finds out if it did go through.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

import structlog

from app.applying.submission import detect_confirmation
from app.core.config import Settings

log = structlog.get_logger(__name__)

ATS = "workday"
SCREENSHOT_DIR = "apply"
CONFIRM_WAIT = 60.0  # seconds for the confirmation page to come after Submit
POLL = 2.0


class _Apply(Protocol):
    def submit_refusal(self, ats: str, *, chosen: int = 0) -> str | None: ...

    def record_auto_submission(self, attempt_id: uuid.UUID, *, shot: str | None = None) -> None: ...

    def hold_for_me(self, attempt_id: uuid.UUID, why: str) -> None: ...


class WorkdaySubmitter:
    def __init__(
        self,
        apply: _Apply,
        *,
        private_dir: Path,
        drafted_ok: bool = False,
        sleep: Callable[[float], None] = time.sleep,
        wait: float = CONFIRM_WAIT,
    ) -> None:
        self._apply = apply
        self._private_dir = private_dir
        self._drafted_ok = drafted_ok
        self._sleep = sleep
        self._wait = wait

    def refusal(self, run: Any, *, chosen: int = 0) -> str | None:
        """Why this form is not sent by itself - None when it may be. `chosen`: forms this run
        already sent (they count toward the day's cap)."""
        if getattr(run, "drafted", False) and not self._drafted_ok:
            return "drafted"  # (a free-text answer the AI wrote: mine to read first)
        return self._apply.submit_refusal(ATS, chosen=chosen)

    def press(self, tab: Any, attempt_id: uuid.UUID) -> str | None:
        """Press Submit and wait for the confirmation page. None: it went through and is
        recorded; else why it did not (the form stays open, marked as needing me)."""
        complaints = tab.errors()
        if complaints:
            return self._hold(attempt_id, "the Review page shows: " + "; ".join(complaints[:3]))
        if tab.submit_label().lower() != "submit":
            return self._hold(attempt_id, "no Submit button on the page")
        tab.submit()
        waited = 0.0
        while waited < self._wait:
            self._sleep(POLL)
            waited += POLL
            try:
                confirmed = detect_confirmation(tab.signals())
            except Exception:  # the page is changing: look again
                continue
            if confirmed:
                self._apply.record_auto_submission(attempt_id, shot=self._shot(tab, attempt_id))
                return None
        shown = tab.errors()
        why = "no confirmation page after Submit" + (f": {'; '.join(shown[:3])}" if shown else "")
        return self._hold(attempt_id, why)

    def _shot(self, tab: Any, attempt_id: uuid.UUID) -> str | None:
        path = self._private_dir / SCREENSHOT_DIR / str(attempt_id) / "03-confirmation.png"
        try:
            tab.screenshot(path)
        except Exception:  # (the record matters more than the picture)
            log.warning("workday.submit.no_screenshot")
            return None
        return str(path.relative_to(self._private_dir))

    def _hold(self, attempt_id: uuid.UUID, why: str) -> str:
        self._apply.hold_for_me(attempt_id, why)
        return why


def wanted(settings: Settings) -> bool:
    """Is Workday auto-submit switched on?"""
    return bool(settings.workday_submit)
