"""`application_forms` + `answer_drafts` (roadmap 2.6): written only by the drafting service."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.db.repositories.application_packets import JUDGEABLE
from app.db.repositories.queue_order import rank, still_wanted
from app.models import (
    AnswerDraft,
    ApplicationForm,
    ApplicationPacket,
    Company,
    Job,
    Source,
    SourcePosting,
)

BOARD_KEY = {
    "greenhouse": "_board_token",
    "lever": "_account",
    "ashby": "_board",
}  # where a source keeps its board


def _where(city: str | None, region: str | None, raw: str | None) -> str:
    """Where a posting is, as one would write it: "New York, NY"; else the posting's own text."""
    if city and region:
        return f"{city}, {region}"
    return (raw or city or "").strip()


@dataclass(frozen=True, slots=True)
class FormTarget:
    """A posting whose form hasn't been read yet."""

    job_id: uuid.UUID
    board_token: str
    source_job_id: str


@dataclass(frozen=True, slots=True)
class DraftWork:
    """A packet with a stored form: what drafting needs to know about it."""

    job_id: uuid.UUID
    company: str
    title: str
    description: str | None
    resume_key: str
    judged_resume: str | None
    judge_status: str | None
    questions: list[dict[str, Any]]
    drafted: dict[str, str]  # question key -> status of the stored draft
    ats: str = ""  # which ATS the form is from
    location: str = ""  # where the posting is: "New York, NY" (or the posting's own text)
    employment_type: str = ""
    versions: dict[str, str] = field(default_factory=dict)  # question key -> its draft_version
    kept: frozenset[str] = frozenset()  # question keys I edited or approved: never redrafted
    company_id: uuid.UUID | None = None
    lengths: dict[str, int] = field(default_factory=dict)  # question key -> characters drafted
    limits: dict[str, int] = field(default_factory=dict)  # ... -> the limit it was drafted under


@dataclass(frozen=True, slots=True)
class DraftRow:
    question_key: str
    label: str
    kind: str
    required: bool
    answer: str | None
    status: str
    details: dict[str, Any]
    resume_key: str
    draft_version: str


class DraftRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def greenhouse_without_form(self, *, limit: int) -> list[FormTarget]:
        return self.without_form("greenhouse", limit=limit)

    def without_form(self, slug: str, *, limit: int) -> list[FormTarget]:
        """Postings of one ATS I may still apply to that have no form, in the queue's order.

        The board token is whatever that source stored in its payload: Greenhouse's
        `_board_token`, Lever's `_account`.
        """
        token = SourcePosting.raw_payload[BOARD_KEY[slug]].astext
        order = rank()
        rows = self.session.execute(
            select(ApplicationPacket.job_id, token, SourcePosting.source_job_id)
            .join(SourcePosting, SourcePosting.job_id == ApplicationPacket.job_id)
            .join(Source, Source.id == SourcePosting.source_id)
            .outerjoin(ApplicationForm, ApplicationForm.job_id == ApplicationPacket.job_id)
            .where(
                Source.slug == slug,
                ApplicationPacket.status.in_(JUDGEABLE),
                ApplicationForm.id.is_(None),
                token.is_not(None),
                SourcePosting.source_job_id.is_not(None),
                still_wanted(),
            )
            .join(Job, Job.id == ApplicationPacket.job_id)
            .ext(distinct_on(order, ApplicationPacket.job_id))  # the same expression, so
            .order_by(order.desc(), ApplicationPacket.job_id)  # it matches the ORDER BY
            .limit(limit)
        ).all()
        return [FormTarget(job_id, str(tok), str(gid)) for job_id, tok, gid in rows]

    def payloads(self, job_ids: Sequence[uuid.UUID], slug: str) -> dict[uuid.UUID, dict[str, Any]]:
        """job -> the posting's stored source payload (where its apply link lives)."""
        rows = self.session.execute(
            select(SourcePosting.job_id, SourcePosting.raw_payload)
            .join(Source, Source.id == SourcePosting.source_id)
            .where(Source.slug == slug, SourcePosting.job_id.in_(job_ids))
        ).all()
        return {job_id: dict(payload) for job_id, payload in rows}

    def canonical_url(self, job_id: uuid.UUID, slug: str) -> str | None:
        """The posting's own page on this source (for Workday, the job page the Apply is on)."""
        return self.session.scalar(
            select(SourcePosting.canonical_url)
            .join(Source, Source.id == SourcePosting.source_id)
            .where(Source.slug == slug, SourcePosting.job_id == job_id)
            .limit(1)
        )

    def forms_not_at(self, version: str) -> list[tuple[uuid.UUID, list[dict[str, Any]]]]:
        """Stored forms whose questions were classified by an older classifier."""
        rows = self.session.execute(
            select(ApplicationForm.job_id, ApplicationForm.questions).where(
                ApplicationForm.classifier_version != version
            )
        ).all()
        return [(job_id, list(questions)) for job_id, questions in rows]

    def form_ats(self, job_id: uuid.UUID) -> str:
        return str(
            self.session.scalar(select(ApplicationForm.ats).where(ApplicationForm.job_id == job_id))
        )

    def stale_forms(self, slug: str, reader_version: str, *, limit: int) -> list[FormTarget]:
        """Postings of one ATS I may still apply to whose stored form was read by an older reader
        (it has since learned to see more of a form), best-ranked first."""
        token = SourcePosting.raw_payload[BOARD_KEY[slug]].astext
        order = rank()
        rows = self.session.execute(
            select(ApplicationPacket.job_id, token, SourcePosting.source_job_id)
            .join(SourcePosting, SourcePosting.job_id == ApplicationPacket.job_id)
            .join(Source, Source.id == SourcePosting.source_id)
            .join(ApplicationForm, ApplicationForm.job_id == ApplicationPacket.job_id)
            .where(
                Source.slug == slug,
                ApplicationForm.ats == slug,
                ApplicationForm.reader_version != reader_version,
                ApplicationPacket.status.in_(JUDGEABLE),
                token.is_not(None),
                SourcePosting.source_job_id.is_not(None),
                still_wanted(),
            )
            .join(Job, Job.id == ApplicationPacket.job_id)
            .ext(distinct_on(order, ApplicationPacket.job_id))
            .order_by(order.desc(), ApplicationPacket.job_id)
            .limit(limit)
        ).all()
        return [FormTarget(job_id, str(tok), str(gid)) for job_id, tok, gid in rows]

    def store_form(
        self,
        job_id: uuid.UUID,
        *,
        ats: str,
        questions: list[dict[str, Any]],
        version: str,
        reader_version: str = "1",
    ) -> None:
        values = {
            "ats": ats,
            "questions": questions,
            "classifier_version": version,
            "reader_version": reader_version,
        }
        stmt = pg_insert(ApplicationForm).values(job_id=job_id, **values)
        self.session.execute(
            stmt.on_conflict_do_update(
                index_elements=["job_id"], set_={**values, "fetched_at": func.now()}
            )
        )

    def with_forms(self) -> list[DraftWork]:
        """Every packet I may still apply to that has a stored form, in the queue's order."""
        rows = self.session.execute(
            select(
                Job.id,
                Company.name,
                Job.title,
                Job.description_text,
                ApplicationPacket.resume_key,
                ApplicationPacket.judged_resume,
                ApplicationPacket.judge_status,
                ApplicationForm.questions,
                ApplicationForm.ats,
                Job.location_city,
                Job.location_region,
                Job.location_raw,
                Job.employment_type,
                Job.company_id,
            )
            .join(Company, Company.id == Job.company_id)
            .join(ApplicationPacket, ApplicationPacket.job_id == Job.id)
            .join(ApplicationForm, ApplicationForm.job_id == Job.id)
            .where(ApplicationPacket.status.in_(JUDGEABLE), still_wanted())
            .order_by(rank().desc(), Job.id)
        ).all()
        drafted: dict[uuid.UUID, dict[str, str]] = {}
        versions: dict[uuid.UUID, dict[str, str]] = {}
        kept: dict[uuid.UUID, set[str]] = {}
        lengths: dict[uuid.UUID, dict[str, int]] = {}
        limits: dict[uuid.UUID, dict[str, int]] = {}
        for job_id, key, status, version, mine, length, limit in self.session.execute(
            select(
                AnswerDraft.job_id,
                AnswerDraft.question_key,
                AnswerDraft.status,
                AnswerDraft.draft_version,
                AnswerDraft.final_answer.is_not(None) | AnswerDraft.approved_at.is_not(None),
                func.length(AnswerDraft.answer),
                AnswerDraft.details["max_chars"].as_integer(),
            )
        ).all():
            lengths.setdefault(job_id, {})[key] = length or 0
            if limit is not None:
                limits.setdefault(job_id, {})[key] = limit
            drafted.setdefault(job_id, {})[key] = status
            versions.setdefault(job_id, {})[key] = version
            if mine:
                kept.setdefault(job_id, set()).add(key)
        return [
            DraftWork(
                job_id=row[0],
                company=row[1],
                title=row[2],
                description=row[3],
                resume_key=row[4],
                judged_resume=row[5],
                judge_status=row[6],
                questions=row[7],
                ats=row[8],
                location=_where(row[9], row[10], row[11]),
                employment_type=row[12] or "",
                company_id=row[13],
                drafted=drafted.get(row[0], {}),
                versions=versions.get(row[0], {}),
                kept=frozenset(kept.get(row[0], ())),
                lengths=lengths.get(row[0], {}),
                limits=limits.get(row[0], {}),
            )
            for row in rows
        ]

    def work_for(self, job_id: uuid.UUID) -> DraftWork | None:
        """One posting's drafting facts without a stored form (Workday's form is read from the
        page while it is filled, so there is none): None when it has no packet."""
        row = self.session.execute(
            select(
                Company.name,
                Job.title,
                Job.description_text,
                ApplicationPacket.resume_key,
                ApplicationPacket.judged_resume,
                ApplicationPacket.judge_status,
                Job.location_city,
                Job.location_region,
                Job.location_raw,
                Job.employment_type,
                Job.company_id,
            )
            .join(Company, Company.id == Job.company_id)
            .join(ApplicationPacket, ApplicationPacket.job_id == Job.id)
            .where(Job.id == job_id)
        ).first()
        if row is None:
            return None
        return DraftWork(
            job_id=job_id,
            company=row[0],
            title=row[1],
            description=row[2],
            resume_key=row[3],
            judged_resume=row[4],
            judge_status=row[5],
            questions=[],
            drafted={},
            ats="workday",
            location=_where(row[6], row[7], row[8]),
            employment_type=row[9] or "",
            company_id=row[10],
        )

    def stored_answer(self, job_id: uuid.UUID, key: str) -> tuple[str | None, str | None]:
        """(the answer to write - mine when I edited or approved it, else a drafted one that
        passed the fact-check - and the stored draft's status) for one question."""
        row = self.session.execute(
            select(AnswerDraft.final_answer, AnswerDraft.answer, AnswerDraft.status).where(
                AnswerDraft.job_id == job_id, AnswerDraft.question_key == key
            )
        ).first()
        if row is None:
            return None, None
        mine, answer, status = row
        return (mine or (answer if status == "ok" else None)), status

    def usable_answers(self) -> dict[uuid.UUID, dict[str, str]]:
        """job -> question key -> the answer to write: mine when I edited or approved it, else
        the drafted one when it passed the fact-check (`ok`). Anything else is not usable."""
        out: dict[uuid.UUID, dict[str, str]] = {}
        for job_id, key, mine, answer, status in self.session.execute(
            select(
                AnswerDraft.job_id,
                AnswerDraft.question_key,
                AnswerDraft.final_answer,
                AnswerDraft.answer,
                AnswerDraft.status,
            )
        ).all():
            text = mine or (answer if status == "ok" else None)
            if text:
                out.setdefault(job_id, {})[key] = text
        return out

    def save(self, job_id: uuid.UUID, rows: Sequence[DraftRow]) -> None:
        """Insert or replace each question's draft - never one I edited or approved."""
        for row in rows:
            values = {
                "label": row.label,
                "kind": row.kind,
                "required": row.required,
                "answer": row.answer,
                "status": row.status,
                "details": row.details,
                "resume_key": row.resume_key,
                "draft_version": row.draft_version,
            }
            stmt = pg_insert(AnswerDraft).values(
                job_id=job_id, question_key=row.question_key, **values
            )
            self.session.execute(
                stmt.on_conflict_do_update(
                    index_elements=["job_id", "question_key"],
                    set_={**values, "updated_at": func.now()},
                    where=AnswerDraft.final_answer.is_(None) & AnswerDraft.approved_at.is_(None),
                )
            )

    def drafts(
        self, job_ids: Sequence[uuid.UUID] | None = None
    ) -> list[tuple[AnswerDraft, str, str]]:
        """(draft, company, title) for these jobs - or every job with a draft - best fit first."""
        query = (
            select(AnswerDraft, Company.name, Job.title)
            .join(Job, Job.id == AnswerDraft.job_id)
            .join(Company, Company.id == Job.company_id)
            .join(ApplicationPacket, ApplicationPacket.job_id == Job.id)
            .order_by(ApplicationPacket.fit_score.desc(), Job.id, AnswerDraft.created_at)
        )
        if job_ids is not None:
            query = query.where(AnswerDraft.job_id.in_(job_ids))
        return [(d, company, title) for d, company, title in self.session.execute(query).all()]

    def counts(self) -> dict[str, int]:
        rows = self.session.execute(
            select(AnswerDraft.status, func.count()).group_by(AnswerDraft.status)
        ).all()
        counts = {row[0]: row[1] for row in rows}
        counts["forms"] = self.session.scalar(select(func.count(ApplicationForm.id))) or 0
        return counts
