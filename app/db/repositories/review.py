"""What the review page reads and writes (roadmap 2.7). Persistence only - the
ranking's points a day and what counts as "today" come from the service.

The queue is every packet that may still be applied to (`ready` / `review`),
whose job isn't closed, that I haven't applied to or skipped, ranked by
fit minus freshness: `fit_score - points_per_day * age_days`, where the age runs
from the posting date (else when it was first seen). Ties break on the job id
so pages never overlap.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import ColumnElement, and_, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.db.repositories.application_packets import JUDGEABLE
from app.db.repositories.queue_order import posted, rank
from app.models import (
    AnswerDraft,
    Application,
    ApplicationForm,
    ApplicationPacket,
    Company,
    CoverLetter,
    IngestionRun,
    Job,
    QueueSkip,
    Source,
    SourcePosting,
)
from app.models.enums import JobStatus


@dataclass(frozen=True, slots=True)
class QueueRow:
    job_id: uuid.UUID
    company: str
    title: str
    location: str | None
    posted: dt.datetime  # posted_at, else first_seen_at
    first_seen: dt.datetime
    description: str | None
    fit_score: int
    fit_band: str
    resume_key: str
    judge_status: str | None
    judged_resume: str | None
    judge: dict[str, Any] | None
    eligibility: str
    reasons: dict[str, Any]
    packet_status: str
    rank: float
    applied_at: dt.datetime | None = None
    skipped_at: dt.datetime | None = None


@dataclass(frozen=True, slots=True)
class Link:
    source: str
    url: str


@dataclass(frozen=True, slots=True)
class DraftView:
    id: uuid.UUID
    job_id: uuid.UUID
    question_key: str
    label: str
    kind: str
    required: bool
    answer: str | None
    final_answer: str | None
    approved_at: dt.datetime | None
    status: str
    details: dict[str, Any]


@dataclass(frozen=True, slots=True)
class CoverView:
    """A job's cover letter as the review page shows it: the greeting and the three paragraphs
    (the letterhead and sign-off are added from the profile when the form is filled)."""

    status: str  # ok | review | failed
    salutation: str
    paragraphs: tuple[str, ...]
    edited: bool  # mine, not the pipeline's

    @property
    def sent(self) -> bool:
        """Will the form carry it? An edited letter always; a drafted one only when it is ok."""
        return self.edited or self.status == "ok"


def _posted() -> ColumnElement[dt.datetime]:
    return posted()


def _rank(now: dt.datetime, points_per_day: float) -> ColumnElement[float]:
    return rank(now, points_per_day)


class ReviewRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def _columns(self, now: dt.datetime, points_per_day: float) -> tuple[Any, ...]:
        return (
            Job.id,
            Company.name,
            Job.title,
            Job.location_raw,
            _posted(),
            Job.first_seen_at,
            Job.description_text,
            ApplicationPacket.fit_score,
            ApplicationPacket.fit_band,
            ApplicationPacket.resume_key,
            ApplicationPacket.judge_status,
            ApplicationPacket.judged_resume,
            ApplicationPacket.judge,
            ApplicationPacket.eligibility,
            ApplicationPacket.reasons,
            ApplicationPacket.status,
            _rank(now, points_per_day),
            Application.applied_at,
            QueueSkip.skipped_at,
        )

    def _base(self, now: dt.datetime, points_per_day: float) -> Any:
        return (
            select(*self._columns(now, points_per_day))
            .join(Job, Job.id == ApplicationPacket.job_id)
            .join(Company, Company.id == Job.company_id)
            .outerjoin(Application, Application.job_id == Job.id)
            .outerjoin(QueueSkip, QueueSkip.job_id == Job.id)
        )

    @staticmethod
    def _open() -> ColumnElement[bool]:
        return and_(
            ApplicationPacket.status.in_(JUDGEABLE),
            Job.status != JobStatus.CLOSED.value,
            func.coalesce(Application.applied, False).is_(False),
            QueueSkip.job_id.is_(None),
        )

    def queue(
        self,
        *,
        now: dt.datetime,
        points_per_day: float,
        limit: int,
        offset: int = 0,
        seen_since: dt.datetime | None = None,
    ) -> list[QueueRow]:
        """The queue, best first; `seen_since` keeps only jobs first seen since then."""
        stmt = self._base(now, points_per_day).where(self._open())
        if seen_since is not None:
            stmt = stmt.where(Job.first_seen_at >= seen_since)
        rank = _rank(now, points_per_day)
        rows = self.session.execute(
            stmt.order_by(rank.desc(), Job.id).limit(limit).offset(offset)
        ).all()
        return [QueueRow(*row) for row in rows]

    def queue_size(self, *, seen_since: dt.datetime | None = None) -> int:
        stmt = (
            select(func.count())
            .select_from(ApplicationPacket)
            .join(Job, Job.id == ApplicationPacket.job_id)
            .outerjoin(Application, Application.job_id == Job.id)
            .outerjoin(QueueSkip, QueueSkip.job_id == Job.id)
            .where(self._open())
        )
        if seen_since is not None:
            stmt = stmt.where(Job.first_seen_at >= seen_since)
        return int(self.session.scalar(stmt) or 0)

    def applied(self, *, now: dt.datetime, points_per_day: float, limit: int) -> list[QueueRow]:
        """Jobs I marked applied, most recent first."""
        rows = self.session.execute(
            self._base(now, points_per_day)
            .where(Application.applied.is_(True))
            .order_by(Application.applied_at.desc().nulls_last(), Job.id)
            .limit(limit)
        ).all()
        return [QueueRow(*row) for row in rows]

    def skipped(self, *, now: dt.datetime, points_per_day: float, limit: int) -> list[QueueRow]:
        rows = self.session.execute(
            self._base(now, points_per_day)
            .where(QueueSkip.job_id.is_not(None))
            .order_by(QueueSkip.skipped_at.desc(), Job.id)
            .limit(limit)
        ).all()
        return [QueueRow(*row) for row in rows]

    def links(self, job_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, list[Link]]:
        """Each job's posting links, oldest first (the service picks which to show)."""
        rows = self.session.execute(
            select(SourcePosting.job_id, Source.slug, SourcePosting.canonical_url)
            .join(Source, Source.id == SourcePosting.source_id)
            .where(SourcePosting.job_id.in_(job_ids))
            .order_by(SourcePosting.first_ingested_at, SourcePosting.id)
        ).all()
        out: dict[uuid.UUID, list[Link]] = {}
        for job_id, slug, url in rows:
            out.setdefault(job_id, []).append(Link(slug, url))
        return out

    def drafts(self, job_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, list[DraftView]]:
        """Each job's drafted answers, in the order its form asks them."""
        forms: dict[uuid.UUID, list[dict[str, Any]]] = dict(
            self.session.execute(
                select(ApplicationForm.job_id, ApplicationForm.questions).where(
                    ApplicationForm.job_id.in_(job_ids)
                )
            ).all()
        )
        out: dict[uuid.UUID, list[DraftView]] = {}
        for d in self.session.scalars(
            select(AnswerDraft)
            .where(AnswerDraft.job_id.in_(job_ids))
            .order_by(AnswerDraft.job_id, AnswerDraft.question_key)
        ):
            out.setdefault(d.job_id, []).append(
                DraftView(
                    d.id,
                    d.job_id,
                    d.question_key,
                    d.label,
                    d.kind,
                    d.required,
                    d.answer,
                    d.final_answer,
                    d.approved_at,
                    d.status,
                    d.details,
                )  # fmt: skip
            )
        for job_id, views in out.items():
            order = {q.get("key"): i for i, q in enumerate(forms.get(job_id) or [])}
            views.sort(key=lambda v: order.get(v.question_key, len(order)))
        return out

    def covers(self, job_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, CoverView]:
        """Each job's stored cover letter (the one I edited when there is one)."""
        out: dict[uuid.UUID, CoverView] = {}
        for row in self.session.scalars(select(CoverLetter).where(CoverLetter.job_id.in_(job_ids))):
            mine = row.final_paragraphs
            out[row.job_id] = CoverView(
                row.status, row.salutation, tuple(mine or row.paragraphs), bool(mine)
            )
        return out

    def set_answer(
        self, draft_id: uuid.UUID, *, text: str | None, approved_at: dt.datetime | None
    ) -> bool:
        """My text for a drafted answer and whether I approved it; None, None = the draft again."""
        result = self.session.execute(
            update(AnswerDraft)
            .where(AnswerDraft.id == draft_id)
            .values(final_answer=text, approved_at=approved_at, updated_at=func.now())
        )
        return bool(getattr(result, "rowcount", 0))

    def to_approve(self) -> int:
        """Drafted answers of jobs still in the queue that I haven't approved."""
        return int(
            self.session.scalar(
                select(func.count())
                .select_from(AnswerDraft)
                .join(ApplicationPacket, ApplicationPacket.job_id == AnswerDraft.job_id)
                .join(Job, Job.id == AnswerDraft.job_id)
                .outerjoin(Application, Application.job_id == AnswerDraft.job_id)
                .outerjoin(QueueSkip, QueueSkip.job_id == AnswerDraft.job_id)
                .where(self._open(), AnswerDraft.approved_at.is_(None))
            )
            or 0
        )

    def applied_count(self, *, since: dt.datetime | None = None) -> int:
        stmt = select(func.count()).select_from(Application).where(Application.applied.is_(True))
        if since is not None:
            stmt = stmt.where(Application.applied_at >= since)
        return int(self.session.scalar(stmt) or 0)

    def skip(self, job_id: uuid.UUID, reason: str | None) -> None:
        stmt = pg_insert(QueueSkip).values(job_id=job_id, reason=reason)
        self.session.execute(
            stmt.on_conflict_do_update(index_elements=["job_id"], set_={"reason": reason})
        )

    def unskip(self, job_id: uuid.UUID) -> None:
        self.session.execute(delete(QueueSkip).where(QueueSkip.job_id == job_id))

    def job_exists(self, job_id: uuid.UUID) -> bool:
        return self.session.scalar(select(Job.id).where(Job.id == job_id)) is not None

    def job_label(self, job_id: uuid.UUID) -> str | None:
        """ "Company - Title", or None when there is no such job."""
        row = self.session.execute(
            select(Company.name, Job.title)
            .join(Company, Company.id == Job.company_id)
            .where(Job.id == job_id)
        ).first()
        return None if row is None else f"{row[0]} - {row[1]}"

    def last_discovery(self) -> tuple[dt.datetime | None, str | None]:
        """When the newest discovery run finished, and how."""
        row = self.session.execute(
            select(IngestionRun.finished_at, IngestionRun.status)
            .where(IngestionRun.finished_at.is_not(None))
            .order_by(IngestionRun.finished_at.desc())
            .limit(1)
        ).first()
        return (row[0], row[1]) if row else (None, None)
