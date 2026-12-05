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

from app.applying.challenge import PageSignals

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
    "application has been received",
    "application submitted",
    "we have received your application",
    "we've received your application",
    "we received your application",
    "your application is in",
)
_CONFIRM_PATHS = ("/confirmation", "/thanks", "/thank-you", "/thank_you", "/submitted")


def detect_confirmation(signals: PageSignals) -> bool:
    """Is this the confirmation page of an application?"""
    url = signals.url.lower().split("?")[0].split("#")[0]
    if any(url.rstrip("/").endswith(path) for path in _CONFIRM_PATHS):
        return True
    text = signals.text.lower()
    return any(phrase in text or phrase in signals.title.lower() for phrase in _CONFIRMS)


@dataclass(frozen=True)
class SubmitPolicy:
    clean_needed: int = CLEAN_RUNS_NEEDED
    daily_cap: int = 100  # applications a day, all companies (100: in practice no limit)
    per_company_cap: int = 3  # applications a day to one company


@dataclass(frozen=True)
class SubmitStats:
    clean_runs: int  # this ATS's clean runs so far
    submitted_today: int  # applications submitted today, all ATSs
    company_today: int  # ... to this job's company


def refusal(policy: SubmitPolicy, stats: SubmitStats, ats: str) -> str | None:
    """Why this application may not be submitted by itself - or None when it may."""
    if stats.clean_runs < policy.clean_needed:
        return (
            f"{ats}: {stats.clean_runs} of {policy.clean_needed} clean runs - "
            "auto-submit isn't earned yet"
        )
    if stats.submitted_today >= policy.daily_cap:
        return f"today's cap of {policy.daily_cap} applications is reached"
    if stats.company_today >= policy.per_company_cap:
        return f"already {policy.per_company_cap} applications to this company today"
    return None
