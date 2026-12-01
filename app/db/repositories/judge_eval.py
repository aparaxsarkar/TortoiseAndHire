"""The resume judge's test set (roadmap 2.8): persistence only.

The sample comes from packets the judge actually judged (`judge_status =
judged`: two or more different resumes on the shortlist), in a fixed
pseudo-random order (md5 of the job id) so drawing it twice gives the same jobs.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import Text, cast, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models import ApplicationPacket, Company, Job, JudgeLabel
from app.models.enums import JudgeStatus


@dataclass(frozen=True, slots=True)
class Candidate:
    job_id: uuid.UUID
    options: list[str]  # the distinct resumes the judge compared


@dataclass(frozen=True, slots=True)
class LabelItem:
    job_id: uuid.UUID
    company: str
    title: str
    location: str | None
    description: str | None
    options: list[str]
    choice: str | None
    labelled_at: dt.datetime | None
    rules_pick: str  # the packet's resume_key
    shortlist: list[str]


class JudgeEvalRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def candidates(self) -> list[Candidate]:
        """Judged packets not in the sample yet, in the fixed order."""
        distinct = ApplicationPacket.judge["distinct"]
        sampled = select(JudgeLabel.job_id)
        rows = self.session.execute(
            select(ApplicationPacket.job_id, distinct)
            .where(
                ApplicationPacket.judge_status == JudgeStatus.JUDGED.value,
                ApplicationPacket.job_id.not_in(sampled),
            )
            .order_by(func.md5(cast(ApplicationPacket.job_id, Text)))
        ).all()
        return [
            Candidate(job_id, [str(k) for k in keys])
            for job_id, keys in rows
            if isinstance(keys, list) and len(keys) >= 2
        ]

    def add(self, sample: Sequence[Candidate]) -> int:
        if not sample:
            return 0
        stmt = pg_insert(JudgeLabel).values(
            [{"job_id": c.job_id, "options": c.options} for c in sample]
        )
        added = self.session.scalars(
            stmt.on_conflict_do_nothing(index_elements=["job_id"]).returning(JudgeLabel.job_id)
        ).all()
        return len(added)

    def items(self) -> list[LabelItem]:
        rows = self.session.execute(
            select(
                JudgeLabel.job_id,
                Company.name,
                Job.title,
                Job.location_raw,
                Job.description_text,
                JudgeLabel.options,
                JudgeLabel.choice,
                JudgeLabel.labelled_at,
                ApplicationPacket.resume_key,
                ApplicationPacket.shortlist,
            )
            .join(Job, Job.id == JudgeLabel.job_id)
            .join(Company, Company.id == Job.company_id)
            .join(ApplicationPacket, ApplicationPacket.job_id == JudgeLabel.job_id)
            .order_by(func.md5(cast(JudgeLabel.job_id, Text)))
        ).all()
        return [LabelItem(*tuple(row)[:10]) for row in rows]

    def options(self, job_id: uuid.UUID) -> list[str] | None:
        found = self.session.scalar(select(JudgeLabel.options).where(JudgeLabel.job_id == job_id))
        return list(found) if found is not None else None

    def set_choice(self, job_id: uuid.UUID, choice: str | None, at: dt.datetime | None) -> None:
        self.session.execute(
            update(JudgeLabel)
            .where(JudgeLabel.job_id == job_id)
            .values(choice=choice, labelled_at=at)
        )
