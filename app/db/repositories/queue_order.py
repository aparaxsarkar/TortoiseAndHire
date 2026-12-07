"""The queue's order, shared by everything that works through the backlog (roadmap 2.7).

The review page, the resume judge, the form reader and the drafter all take jobs
in the same order - fit x freshness, `fit_score * 0.5 ^ (age_days / HALF_LIFE_DAYS)`,
age from the posting date (else when it was first seen) - so the AI work lands
on the jobs at the top of the queue first (asked 2026-12-01). And none of them
spends anything on a job I can't or won't apply to: closed, applied, or skipped.

Expressions only; each caller has `Job` and `ApplicationPacket` in its query.
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import ColumnElement, Float, and_, cast, exists, func, select

from app.models import Application, ApplicationPacket, CompanyHold, Job, QueueSkip
from app.models.enums import JobStatus

HALF_LIFE_DAYS = 30.0  # a 30-day-old posting counts half as much as a new one of the same fit


def posted() -> ColumnElement[dt.datetime]:
    return func.coalesce(Job.posted_at, Job.first_seen_at)


def rank(
    now: dt.datetime | ColumnElement[dt.datetime] | None = None,
    half_life_days: float = HALF_LIFE_DAYS,
) -> ColumnElement[float]:
    """Fit x freshness; `now` defaults to the database's clock."""
    at = func.now() if now is None else now
    age_days = func.greatest(0.0, func.extract("epoch", at - posted()) / 86_400.0)
    return cast(ApplicationPacket.fit_score, Float) * func.power(0.5, age_days / half_life_days)


def still_wanted() -> ColumnElement[bool]:
    """The job isn't closed, and I haven't applied to it or skipped it, and its company isn't on
    hold (`company_holds`: not until a date)."""
    applied = exists(
        select(Application.id).where(Application.job_id == Job.id, Application.applied.is_(True))
    )
    skipped = exists(select(QueueSkip.job_id).where(QueueSkip.job_id == Job.id))
    held = exists(
        select(CompanyHold.company_id).where(
            CompanyHold.company_id == Job.company_id, CompanyHold.until > func.current_date()
        )
    )
    return and_(Job.status != JobStatus.CLOSED.value, ~applied, ~skipped, ~held)
