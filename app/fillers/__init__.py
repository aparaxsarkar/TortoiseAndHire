"""Deciding what goes into each question of an application form (roadmap 3.3b).

Pure: given a form's stored questions and the applicant's profile, say for every question
whether to *fill* it (and with what, and from where), leave it *blank* (optional, nothing
to say) or send it to *review* (required, and no answer the profile or a drafted answer
can give). No database, no browser, no model - `app/services` supplies the drafted answers
and `app/applying` writes the values.

The rules that never bend (ADR-0014 §4): work-authorization, sponsorship, clearance, export
and self-identification answers come verbatim from `profile.yml` and are never inferred -
unmapped means review - and an attestation (a consent, a certification) is only ever
answered by a *standing answer* I wrote in the profile.
"""

from app.fillers.mapper import (
    Decision,
    FillContext,
    Outcome,
    Question,
    decide,
    decide_all,
    question_from_stored,
)
from app.fillers.workday_entries import SCHOOL, WEBSITE, WORK, EntryAnswer, entry_answer, wanted

__all__ = [
    "SCHOOL",
    "WEBSITE",
    "WORK",
    "EntryAnswer",
    "entry_answer",
    "wanted",
    "Decision",
    "FillContext",
    "Outcome",
    "Question",
    "decide",
    "decide_all",
    "question_from_stored",
]
