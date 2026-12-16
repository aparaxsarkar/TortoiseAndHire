"""The review queue and daily digest behind the laptop's review page (roadmap 2.7).

Reads the ranked queue - fit minus freshness, five points off a posting's fit
for every day it is old (`POINTS_PER_DAY`) - with everything needed to apply by hand: the
resume to use (the judge's pick, else the rules'), why, the eligibility notes, the apply link
and the drafted answers. Writes only what is mine:

- an answer's text as I edited it, and my approval (`answer_drafts.final_answer`
  / `approved_at`) - drafting never touches those again;
- "applied", through `write_application(via="review")` - the one write path
  for `applications` (ADR-0011 addendum, 2026-12-01);
- "skipped" (`queue_skips`), which takes a job out of the queue until undone.

Everything here is the applicant's own data: it is shown on the laptop's page
and never logged (ids and counts only).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from app.core.errors import TortoiseError
from app.core.logging import get_logger
from app.db.repositories import queue_order
from app.db.repositories.review import CoverView as CoverView
from app.db.repositories.review import DraftView as DraftView
from app.db.repositories.review import Link, QueueRow, ReviewRepository
from app.db.session import session_scope
from app.fit.excerpt import relevant_excerpt
from app.models.enums import UpdatedVia
from app.resume_choice.policy import USE_JUDGE
from app.schemas.applications import ApplicationPatch
from app.services.applications import write_application

SessionFactory = Callable[[], AbstractContextManager[Session]]

log = get_logger(__name__)

POINTS_PER_DAY = queue_order.POINTS_PER_DAY  # 5: each day old takes five points off
QUEUE_SIZE = 1_000  # the batch the roadmap asks for; new jobs join it as they rank in
MAX_ANSWER_CHARS = 20_000
_ATS_FIRST = ("greenhouse", "lever", "ashby", "workday")  # the employer's own form, then lists


class ReviewError(TortoiseError):
    """Something the page asked for doesn't exist or can't be saved."""


@dataclass(frozen=True)
class Finding:
    family: str
    verdict: str
    quote: str


@dataclass(frozen=True)
class Card:
    """One job as the page shows it."""

    job_id: uuid.UUID
    rank: int  # 1-based position in the queue (0 outside it)
    company: str
    title: str
    location: str | None
    posted: dt.datetime
    first_seen: dt.datetime
    fit_score: int
    fit_band: str
    resume: str  # the one to use
    resume_basis: str  # "judge" / "rules"
    resume_reason: str | None
    eligibility: str
    findings: tuple[Finding, ...]
    apply_url: str | None
    apply_source: str | None
    excerpt: str
    drafts: tuple[DraftView, ...]
    applied_at: dt.datetime | None = None
    skipped_at: dt.datetime | None = None
    cover: CoverView | None = None  # the cover letter written for this job, if any (3.9b)

    @property
    def to_approve(self) -> int:
        return sum(1 for d in self.drafts if d.approved_at is None)


@dataclass(frozen=True)
class Digest:
    """The top of the page: what changed since yesterday and what's waiting."""

    now: dt.datetime
    queue_size: int
    new_today: int
    applied_today: int
    applied_total: int
    to_approve: int
    last_discovery: dt.datetime | None
    last_discovery_status: str | None
    new: list[Card] = field(default_factory=list)


def _apply_link(links: Sequence[Link]) -> Link | None:
    for source in _ATS_FIRST:
        for link in links:
            if link.source == source:
                return link
    return links[0] if links else None


def _findings(reasons: dict[str, Any]) -> tuple[Finding, ...]:
    raw = (reasons.get("eligibility") or {}).get("findings") or []
    return tuple(
        Finding(str(f.get("family", "")), str(f.get("verdict", "")), str(f.get("quote", "")))
        for f in raw
        if isinstance(f, dict)
    )


def _card(
    row: QueueRow,
    rank: int,
    links: dict[uuid.UUID, list[Link]],
    drafts: dict[uuid.UUID, list[DraftView]],
    use_judge: bool = USE_JUDGE,
    covers: dict[uuid.UUID, CoverView] | None = None,
) -> Card:
    judged = use_judge and row.judge_status == "judged" and row.judged_resume is not None
    resume = (row.judged_resume if use_judge else None) or row.resume_key
    reason = None
    if judged and row.judge:
        found = (row.judge.get("reasons") or {}).get(resume)
        reason = str(found) if found else None
    link = _apply_link(links.get(row.job_id, []))
    return Card(
        job_id=row.job_id,
        rank=rank,
        company=row.company,
        title=row.title,
        location=row.location,
        posted=row.posted,
        first_seen=row.first_seen,
        fit_score=row.fit_score,
        fit_band=row.fit_band,
        resume=resume,
        resume_basis="judge" if judged else "rules",
        resume_reason=reason,
        eligibility=row.eligibility,
        findings=_findings(row.reasons),
        apply_url=link.url if link else None,
        apply_source=link.source if link else None,
        excerpt=relevant_excerpt(row.description).text if row.description else "",
        drafts=tuple(drafts.get(row.job_id, [])),
        applied_at=row.applied_at,
        skipped_at=row.skipped_at,
        cover=(covers or {}).get(row.job_id),
    )


def start_of_day(now: dt.datetime) -> dt.datetime:
    """Local midnight of `now`'s day (the laptop's timezone, like the spend caps)."""
    local = now.astimezone()
    return local.replace(hour=0, minute=0, second=0, microsecond=0)


class ReviewService:
    def __init__(
        self,
        *,
        session_factory: SessionFactory = session_scope,
        clock: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC),
        points_per_day: float = POINTS_PER_DAY,
        queue_size: int = QUEUE_SIZE,
        use_judge: bool = USE_JUDGE,
    ) -> None:
        self._use_judge = use_judge
        self._session_factory = session_factory
        self._clock = clock
        self._points_per_day = points_per_day
        self._queue_size = queue_size

    def _cards(self, repo: ReviewRepository, rows: list[QueueRow], first_rank: int) -> list[Card]:
        ids = [r.job_id for r in rows]
        links, drafts, covers = repo.links(ids), repo.drafts(ids), repo.covers(ids)
        return [
            _card(row, first_rank + i if first_rank else 0, links, drafts, self._use_judge, covers)
            for i, row in enumerate(rows)
        ]

    # --- reading ---------------------------------------------------------------

    def queue(self, *, page: int = 1, per_page: int = 25) -> tuple[list[Card], int]:
        """One page of the queue and how many pages it has (the queue stops at `queue_size`)."""
        page = max(page, 1)
        offset = (page - 1) * per_page
        with self._session_factory() as session:
            repo = ReviewRepository(session)
            size = min(repo.queue_size(), self._queue_size)
            limit = max(0, min(per_page, size - offset))
            rows = (
                repo.queue(
                    now=self._clock(),
                    points_per_day=self._points_per_day,
                    limit=limit,
                    offset=offset,
                )
                if limit
                else []
            )
            cards = self._cards(repo, rows, offset + 1)
        pages = max(1, -(-size // per_page))
        return cards, pages

    def digest(self, *, new_limit: int = 10) -> Digest:
        now = self._clock()
        today = start_of_day(now)
        with self._session_factory() as session:
            repo = ReviewRepository(session)
            new_rows = repo.queue(
                now=now, points_per_day=self._points_per_day, limit=new_limit, seen_since=today
            )
            finished, status = repo.last_discovery()
            return Digest(
                now=now,
                queue_size=min(repo.queue_size(), self._queue_size),
                new_today=repo.queue_size(seen_since=today),
                applied_today=repo.applied_count(since=today),
                applied_total=repo.applied_count(),
                to_approve=repo.to_approve(),
                last_discovery=finished,
                last_discovery_status=status,
                new=self._cards(repo, new_rows, 0),
            )

    def applied(self, *, limit: int = 100) -> list[Card]:
        with self._session_factory() as session:
            repo = ReviewRepository(session)
            rows = repo.applied(now=self._clock(), points_per_day=self._points_per_day, limit=limit)
            return self._cards(repo, rows, 0)

    def skipped(self, *, limit: int = 100) -> list[Card]:
        with self._session_factory() as session:
            repo = ReviewRepository(session)
            rows = repo.skipped(now=self._clock(), points_per_day=self._points_per_day, limit=limit)
            return self._cards(repo, rows, 0)

    # --- my decisions ----------------------------------------------------------

    def save_answer(self, draft_id: uuid.UUID, text: str, *, approve: bool) -> None:
        """Keep my text for an answer; approve it, or (saving without approving) unapprove it."""
        text = text.strip()
        if not text:
            raise ReviewError("an answer can't be empty - revert to the draft instead")
        if len(text) > MAX_ANSWER_CHARS:
            raise ReviewError(f"an answer can't be longer than {MAX_ANSWER_CHARS} characters")
        with self._session_factory() as session:
            approved_at = self._clock() if approve else None
            if not ReviewRepository(session).set_answer(
                draft_id, text=text, approved_at=approved_at
            ):
                raise ReviewError("no such answer")
        log.info("review.answer", draft_id=str(draft_id), approved=approve)

    def revert_answer(self, draft_id: uuid.UUID) -> None:
        """Back to the drafted text, unapproved - drafting may redraft it again."""
        with self._session_factory() as session:
            if not ReviewRepository(session).set_answer(draft_id, text=None, approved_at=None):
                raise ReviewError("no such answer")
        log.info("review.revert", draft_id=str(draft_id))

    def mark_applied(self, job_id: uuid.UUID, *, applied: bool = True) -> None:
        with self._session_factory() as session:
            if not ReviewRepository(session).job_exists(job_id):
                raise ReviewError("no such job")
            patch = (
                ApplicationPatch(applied=True)
                if applied
                else ApplicationPatch(applied=False, applied_at=None)
            )
            write_application(session, job_id, patch, via=UpdatedVia.REVIEW.value)
        log.info("review.applied", job_id=str(job_id), applied=applied)

    def skip(self, job_id: uuid.UUID, *, reason: str | None = None) -> None:
        with self._session_factory() as session:
            repo = ReviewRepository(session)
            if not repo.job_exists(job_id):
                raise ReviewError("no such job")
            repo.skip(job_id, (reason or "").strip()[:500] or None)
        log.info("review.skip", job_id=str(job_id))

    def unskip(self, job_id: uuid.UUID) -> None:
        with self._session_factory() as session:
            ReviewRepository(session).unskip(job_id)
        log.info("review.unskip", job_id=str(job_id))
