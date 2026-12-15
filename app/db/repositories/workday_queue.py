"""Which Workday jobs the scheduled worker takes next (roadmap 3.8d).

The queue's own order (fit x freshness), over the jobs whose posting came from Workday, that I
may still apply to (`still_wanted`), whose packet is ready, with no attempt of any kind except
plain failures - and no more than `max_failed` of those: a job that keeps failing is left alone
until I look at it. Expressions from `queue_order`; this module only reads.
"""

from __future__ import annotations

import uuid

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from app.db.repositories.application_packets import JUDGEABLE
from app.db.repositories.queue_order import rank, still_wanted
from app.models import ApplicationPacket, ApplyAttempt, Job, Source, SourcePosting
from app.models.enums import AttemptStatus

CLEARED = "not submitted: reset by me"  # (an attempt's error when I cleared it to be retried)


class WorkdayQueueRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def candidates(self, limit: int, *, max_failed: int = 2) -> list[uuid.UUID]:
        failed = (
            select(func.count())
            .select_from(ApplyAttempt)
            .where(
                ApplyAttempt.job_id == Job.id,
                ApplyAttempt.status == AttemptStatus.FAILED.value,
                # an attempt I cleared myself to be tried again is no failure of the job's: the
                # fillers were not good enough yet (said 2026-12-15), so it does not count against
                # the two tries
                or_(ApplyAttempt.error.is_(None), ~ApplyAttempt.error.like(CLEARED + "%")),
            )
            .scalar_subquery()
        )
        other = exists(
            select(ApplyAttempt.id).where(
                ApplyAttempt.job_id == Job.id,
                ApplyAttempt.status != AttemptStatus.FAILED.value,
            )
        )
        rows = self.session.execute(
            select(Job.id)
            .join(ApplicationPacket, ApplicationPacket.job_id == Job.id)
            .join(SourcePosting, SourcePosting.job_id == Job.id)
            .join(Source, Source.id == SourcePosting.source_id)
            .where(
                Source.slug == "workday",
                ApplicationPacket.status.in_(JUDGEABLE),
                still_wanted(),
                ~other,
                failed < max_failed,
            )
            .order_by(rank().desc(), Job.id)
            .limit(limit * 3)  # (a job with several postings appears more than once)
        ).scalars()
        seen: dict[uuid.UUID, None] = {}
        for job_id in rows:
            seen.setdefault(job_id)
        return list(seen)[:limit]
