"""Free-text answers for Workday forms (3.8): "In a few sentences, please share why you are
interested in this role" is a question no profile field answers. It is drafted while the form is
filled, by the same pipeline as a Greenhouse essay - the resume chosen for the job (contact details
removed), my notes, the posting, then a fact-check against those sources - and stored with the
other drafts, where I can read it. Only an answer that passed the fact-check (or one I wrote or
approved) is written; anything else leaves the question for me, as before."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager

from sqlalchemy.orm import Session

from app.applying.submission import CLEAN_RUNS_NEEDED
from app.core.config import Settings
from app.core.logging import get_logger
from app.db.repositories.apply_attempts import ApplyAttemptRepository
from app.db.repositories.drafts import DraftRepository
from app.db.session import session_scope
from app.drafting.answers import AnswerStatus
from app.llm import MissingAPIKeyError
from app.profile import LoadedProfile
from app.profile.resume_text import area_resumes, load_notes
from app.schemas.forms import FormQuestion
from app.services.drafting import DraftService
from app.services.llm import build_llm_client

log = get_logger(__name__)

SessionFactory = Callable[[], AbstractContextManager[Session]]
WORKDAY = "workday"

# What a form's code asks for: the answer to write, or None (leave the question for me).
Drafter = Callable[[uuid.UUID, FormQuestion], str | None]


class WorkdayDrafter:
    """`drafter(job_id, question)`: a stored answer is used again (no second call); otherwise one
    is drafted and fact-checked, stored, and written only if it passed."""

    def __init__(
        self, drafting: DraftService, *, session_factory: SessionFactory = session_scope
    ) -> None:
        self._drafting = drafting
        self._session_factory = session_factory

    def __call__(self, job_id: uuid.UUID, question: FormQuestion) -> str | None:
        with self._session_factory() as session:
            usable, status = DraftRepository(session).stored_answer(job_id, question.key)
        if usable:
            return usable
        if status is not None and status != AnswerStatus.FAILED.value:
            return None  # drafted before and not passed: a person reads it, no second spend
        row = self._drafting.draft_one(job_id, question, ats=WORKDAY)
        answer = getattr(row, "answer", None)
        status = getattr(row, "status", None)
        log.info("workday.drafted", status=status, words=len((answer or "").split()))
        return answer if answer and status == AnswerStatus.OK.value else None


def drafting_earned(
    session_factory: SessionFactory = session_scope, needed: int = CLEAN_RUNS_NEEDED
) -> tuple[bool, int]:
    """(is drafting on Workday forms earned, clean Workday submissions so far): said 2026-12-20 -
    not before 20 Workday forms have gone through with no edit from me, because a Workday tab
    that times out is money spent on a form nobody submits."""
    with session_factory() as session:
        clean = ApplyAttemptRepository(session).clean_runs().get(WORKDAY, 0)
    return clean >= needed, clean


def build_drafter(
    loaded: LoadedProfile, settings: Settings
) -> WorkdayDrafter | None:  # pragma: no cover - the API key, the notes file
    """The drafter, when `workday_draft` is on in the settings; None otherwise (or when there is
    no key for the pipeline's own Anthropic account: the forms then stop for me as before)."""
    if not settings.workday_draft:
        return None
    earned, clean = drafting_earned()
    if not earned:
        log.info("workday.drafter_waiting", clean=clean, needed=CLEAN_RUNS_NEEDED)
        return None
    try:
        client = build_llm_client(settings)
        drafting = DraftService(area_resumes(loaded), client, notes=load_notes(loaded))
    except (MissingAPIKeyError, ValueError) as exc:  # (no key; notes that failed the contact check)
        log.warning("workday.drafter_off", reason=str(exc)[:160])
        return None
    return WorkdayDrafter(drafting)
