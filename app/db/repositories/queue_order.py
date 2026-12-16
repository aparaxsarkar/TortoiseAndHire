"""The queue's order, shared by everything that works through the backlog (roadmap 2.7).

The review page, the resume judge, the form reader and the drafter all take jobs
in the same order - fit minus freshness, `fit_score - POINTS_PER_DAY * age_days`,
age from the posting date (else when it was first seen) - so the AI work lands
on the jobs at the top of the queue first (asked 2026-12-01; the decay became five
points a day on 2026-12-15, from a 30-day half-life).

Why points a day: what counts is being on the first few pages of the candidates a
posting gets - fifty or a hundred pages of them - and each day a posting is open,
more pages are ahead of me. A better fit for a three-day-old posting is less
promising than a worse fit for one posted today. Fit 100 is 95 tomorrow and 90 the
day after; fit 80 is 75 and then 70 (a fixed number of points, not a percentage of
what is left). The rank goes below zero after 20 days at fit 100; it is only an order.

None of them
spends anything on a job I can't or won't apply to: closed, applied, or skipped.

Expressions only; each caller has `Job` and `ApplicationPacket` in its query.
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import ColumnElement, Float, and_, cast, exists, func, select

from app.models import Application, ApplicationPacket, CompanyHold, Job, QueueSkip
from app.models.enums import JobStatus

POINTS_PER_DAY = 5.0  # each day a posting is old takes five points off its fit


def posted() -> ColumnElement[dt.datetime]:
    return func.coalesce(Job.posted_at, Job.first_seen_at)


def rank(
    now: dt.datetime | ColumnElement[dt.datetime] | None = None,
    points_per_day: float = POINTS_PER_DAY,
) -> ColumnElement[float]:
    """Fit minus freshness; `now` defaults to the database's clock."""
    at = func.now() if now is None else now
    age_days = func.greatest(0.0, func.extract("epoch", at - posted()) / 86_400.0)
    return cast(ApplicationPacket.fit_score, Float) - points_per_day * age_days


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
