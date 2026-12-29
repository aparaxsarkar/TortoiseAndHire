"""Submitting, and when it may be automatic (roadmap 3.6, ADR-0014 §5). Pure.

Three things live here:

- `detect_confirmation`: is this page the "your application was received" page? An application
  counts as submitted only once its confirmation page is captured - never because a button
  was pressed.
- `SubmitPolicy` / `refusal`: auto-submit is earned per ATS - only after `clean_needed` clean
  runs - and capped: a number a day in total and at most three per company per day. `refusal`
  says why a submit may not go ahead, or None when it may.
- `Verdict`: how a submitted run counts. *Clean* is a form that was filled and verified at
  once and submitted as it was; *edited* is one I had to change by hand; *wrong* is one I
  flagged because a field was wrong although it had verified. Only clean runs count.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import unquote

from app.applying.challenge import PageSignals, plain

CLEAN_RUNS_NEEDED = 20


class Verdict(StrEnum):
    CLEAN = "clean"
    EDITED = "edited"
    WRONG = "wrong"


# Phrases a confirmation page says, lower case. Specific on purpose: "thank you for your
# interest" can be anywhere, "your application was successfully submitted" can't.
_CONFIRMS = (
    "thank you for applying",
    "thanks for applying",
    "application has been submitted",
    "application was submitted",
    "application was successfully submitted",
    "application has been successfully submitted",  # Ashby (Mistral)
    "application has been successfully received",
    "thank you for submitting your application",  # Ashby (Skydio)
    "application has been received",
    "application submitted",
    "we have received your application",
    "we've received your application",
    "we received your application",
    "your application is in",
)
_CONFIRM_PATHS = ("/confirmation", "/thanks", "/thank-you", "/thank_you", "/submitted")
# Workday sends a submitted application to its "completed application" task page. When the
# session has timed out that page is the sign-in page, with the task page only in `redirect=`:
# the address still says the application went through (said 2026-12-15, ASML)
_WORKDAY_DONE = "/jobtasks/completed/application"


def detect_confirmation(signals: PageSignals) -> bool:
    """Is this the confirmation page of an application?"""
    if _WORKDAY_DONE in unquote(signals.url).lower():
        return True
    url = signals.url.lower().split("?")[0].split("#")[0]
    if any(url.rstrip("/").endswith(path) for path in _CONFIRM_PATHS):
        return True
    if signals.success:
        return True  # (Ashby's success block: the employer writes its words - 2026-12-29)
    if signals.title.strip().lower().startswith("congratulations"):
        return True  # (Workday's own title after a submit: Marmon, 2026-12-15 - its address stays)
    text, title = plain(signals.text), plain(signals.title)
    return any(phrase in text or phrase in title for phrase in _CONFIRMS)


@dataclass(frozen=True)
class SubmitPolicy:
    clean_needed: int = CLEAN_RUNS_NEEDED
    daily_cap: int = 120  # applications a day (6 scheduled runs x 20); no per-company limit


@dataclass(frozen=True)
class SubmitStats:
    clean_runs: int  # this ATS's clean runs so far
    submitted_today: int  # applications submitted today, all ATSs


def refusal(policy: SubmitPolicy, stats: SubmitStats, ats: str) -> str | None:
    """Why this application may not be submitted by itself - or None when it may."""
    if stats.clean_runs < policy.clean_needed:
        return (
            f"{ats}: {stats.clean_runs} of {policy.clean_needed} clean runs - "
            "auto-submit isn't earned yet"
        )
    if stats.submitted_today >= policy.daily_cap:
        return f"today's cap of {policy.daily_cap} applications is reached"
    return None
