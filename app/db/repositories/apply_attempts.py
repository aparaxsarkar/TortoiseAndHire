"""Persistence for apply attempts (roadmap 3.1) - no business rules; `ApplyService` owns those."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import ApplyAttempt, Company, Job
from app.models.enums import AttemptStatus


class ApplyAttemptRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def create(
        self, job_id: uuid.UUID, *, ats: str, url: str, resume_key: str | None
    ) -> ApplyAttempt:
        attempt = ApplyAttempt(
            job_id=job_id,
            ats=ats,
            url=url,
            resume_key=resume_key,
            status=AttemptStatus.QUEUED.value,
            fields=[],
            screenshots=[],
        )
        self.session.add(attempt)
        self.session.flush()
        return attempt

    def get(self, attempt_id: uuid.UUID) -> ApplyAttempt | None:
        return self.session.get(ApplyAttempt, attempt_id)

    def save(
        self,
        attempt_id: uuid.UUID,
        *,
        status: AttemptStatus,
        fields: Sequence[dict[str, Any]],
        screenshots: Sequence[str],
        error: str | None,
        finished_at: dt.datetime | None,
    ) -> None:
        attempt = self.session.get(ApplyAttempt, attempt_id, populate_existing=True)
        assert attempt is not None
        attempt.status = status.value
        attempt.fields = list(fields)
        attempt.screenshots = list(screenshots)
        attempt.error = error
        attempt.finished_at = finished_at
        self.session.flush()

    def mark_submitted(
        self,
        attempt_id: uuid.UUID,
        *,
        by: str,
        verdict: str | None,
        confirmation: str | None,
        at: dt.datetime,
    ) -> None:
        attempt = self.session.get(ApplyAttempt, attempt_id, populate_existing=True)
        assert attempt is not None
        attempt.submitted_at = at
        attempt.submitted_by = by
        attempt.confirmation = confirmation
        attempt.verdict = verdict
        self.session.flush()

    def set_verdict(self, attempt_id: uuid.UUID, verdict: str) -> None:
        attempt = self.session.get(ApplyAttempt, attempt_id, populate_existing=True)
        assert attempt is not None
        attempt.verdict = verdict
        self.session.flush()

    def last_submitted(self, job_id: uuid.UUID) -> ApplyAttempt | None:
        return self.session.scalars(
            select(ApplyAttempt)
            .where(ApplyAttempt.job_id == job_id, ApplyAttempt.submitted_at.is_not(None))
            .order_by(ApplyAttempt.submitted_at.desc())
            .limit(1)
        ).first()

    def waiting_for(
        self, ats: str, since: dt.datetime
    ) -> list[tuple[uuid.UUID, uuid.UUID, str, str, dt.datetime]]:
        """Attempts at this ATS since then that were filled (or stopped on a question) and are
        not submitted: (attempt, job, company, title, started), newest first - the forms I may have
        submitted by hand, whose confirmation page was not caught."""
        rows = self.session.execute(
            select(
                ApplyAttempt.id,
                ApplyAttempt.job_id,
                Company.name,
                Job.title,
                ApplyAttempt.started_at,
            )
            .join(Job, Job.id == ApplyAttempt.job_id)
            .join(Company, Company.id == Job.company_id)
            .where(
                ApplyAttempt.ats == ats,
                ApplyAttempt.started_at >= since,
                ApplyAttempt.status.in_(
                    [AttemptStatus.FILLED.value, AttemptStatus.NEEDS_REVIEW.value]
                ),
            )
            .order_by(ApplyAttempt.started_at.desc())
        ).all()
        return [(a, j, str(c), str(t), at) for a, j, c, t, at in rows]

    def clean_runs(self) -> dict[str, int]:
        """ATS -> real runs that were submitted as filled and not flagged wrong (3.6)."""
        rows = self.session.execute(
            select(ApplyAttempt.ats, func.count())
            .where(ApplyAttempt.verdict == "clean")
            .group_by(ApplyAttempt.ats)
        ).all()
        return {ats: int(n) for ats, n in rows}

    def submitted_since(self, since: dt.datetime) -> int:
        return int(
            self.session.scalar(select(func.count()).where(ApplyAttempt.submitted_at >= since)) or 0
        )

    def for_job(self, job_id: uuid.UUID) -> list[ApplyAttempt]:
        return list(
            self.session.scalars(
                select(ApplyAttempt)
                .where(ApplyAttempt.job_id == job_id)
                .order_by(ApplyAttempt.started_at, ApplyAttempt.id)
            )
        )

    def counts(self) -> dict[str, int]:
        rows = self.session.execute(
            select(ApplyAttempt.status, func.count()).group_by(ApplyAttempt.status)
        ).all()
        return {status: int(n) for status, n in rows}

    def filled_since(self, since: dt.datetime) -> int:
        """Forms filled and left open for me to submit since then (3.7: not too many at once)."""
        return int(
            self.session.scalar(
                select(func.count()).where(
                    ApplyAttempt.status == AttemptStatus.FILLED.value,
                    ApplyAttempt.started_at >= since,
                )
            )
            or 0
        )

    def letter_forms_submitted_by_me(self) -> int:
        """Forms I pressed Submit on myself that carried a cover letter I could read first
        (3.9b: the first few letter forms are mine to check before any is sent for me)."""
        return int(
            self.session.scalar(
                select(func.count()).where(
                    ApplyAttempt.submitted_by == "me",
                    ApplyAttempt.fields.contains([{"source": "cover:letter", "written": True}]),
                )
            )
            or 0
        )

    def waiting_with_letter(self, since: dt.datetime) -> list[uuid.UUID]:
        """Jobs whose form was filled with a cover letter and still waits for my Submit."""
        return list(
            self.session.scalars(
                select(ApplyAttempt.job_id)
                .where(
                    ApplyAttempt.status.in_(
                        [AttemptStatus.FILLED.value, AttemptStatus.NEEDS_REVIEW.value]
                    ),
                    ApplyAttempt.started_at >= since,
                    ApplyAttempt.fields.contains([{"source": "cover:letter", "written": True}]),
                )
                .order_by(ApplyAttempt.started_at.desc())
            )
        )

    def needing_me(self, limit: int = 50) -> list[tuple[ApplyAttempt, str]]:
        """Attempts waiting on me - `needs_review`, newest first - with "Company - Title"."""
        rows = self.session.execute(
            select(ApplyAttempt, Company.name, Job.title)
            .join(Job, Job.id == ApplyAttempt.job_id)
            .join(Company, Company.id == Job.company_id)
            .where(ApplyAttempt.status == AttemptStatus.NEEDS_REVIEW.value)
            .order_by(ApplyAttempt.started_at.desc(), ApplyAttempt.id)
            .limit(limit)
        ).all()
        return [(attempt, f"{company} - {title}") for attempt, company, title in rows]

    def attempted_jobs(self) -> set[uuid.UUID]:
        """Jobs with an attempt that isn't a plain failure: filled, waiting on me, submitted,
        queued or skipped - not to be filled a second time. (A failed attempt may be retried.)"""
        rows = self.session.scalars(
            select(ApplyAttempt.job_id).where(ApplyAttempt.status != AttemptStatus.FAILED.value)
        )
        return set(rows)
