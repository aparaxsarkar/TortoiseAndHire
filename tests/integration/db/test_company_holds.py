"""A company on hold is left alone by every queue until the date (said 2026-12-07)."""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.repositories.company_holds import CompanyHoldRepository
from app.db.repositories.queue_order import still_wanted
from app.models import Company, Job


def _job(session: Session, company: str) -> uuid.UUID:
    c = Company(name=company, normalized_name=f"{company.lower()}-{uuid.uuid4()}")
    session.add(c)
    session.flush()
    job = Job(company_id=c.id, title="Engineer", normalized_title="engineer")
    session.add(job)
    session.flush()
    return job.id


def _wanted(session: Session) -> set[uuid.UUID]:
    return set(session.scalars(select(Job.id).where(still_wanted())))


def test_a_held_company_is_not_wanted_until_the_date_and_new_jobs_are_held_too(
    db_session: Session,
) -> None:
    held, other = _job(db_session, "Held Co."), _job(db_session, "Other")
    repo = CompanyHoldRepository(db_session)
    assert {held, other} <= _wanted(db_session)
    today = dt.date.today()
    assert repo.hold("held co", today + dt.timedelta(days=30), "limit per 180 days")  # (case, dot)
    assert held not in _wanted(db_session) and other in _wanted(db_session)
    newer = db_session.scalars(select(Job.company_id).where(Job.id == held)).one()
    db_session.add(Job(company_id=newer, title="New", normalized_title="new"))
    db_session.flush()
    assert held not in _wanted(db_session)
    assert repo.active(today)[0][0] == "Held Co."


def test_a_hold_that_has_passed_or_was_released_lets_the_jobs_back(db_session: Session) -> None:
    held = _job(db_session, "Held Co.")
    repo = CompanyHoldRepository(db_session)
    repo.hold("Held Co.", dt.date.today())  # until today = already over
    assert held in _wanted(db_session)
    repo.hold("Held Co.", dt.date.today() + dt.timedelta(days=5))
    assert held not in _wanted(db_session)
    assert repo.release("Held Co.") and held in _wanted(db_session)


def test_an_unknown_company_is_not_held(db_session: Session) -> None:
    repo = CompanyHoldRepository(db_session)
    assert not repo.hold("No Such Company", dt.date.today() + dt.timedelta(days=5))
    assert not repo.release("No Such Company")
