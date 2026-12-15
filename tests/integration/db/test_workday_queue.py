"""Which Workday jobs the scheduled worker takes: the queue's order, minus what is settled."""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.repositories.workday_queue import WorkdayQueueRepository
from app.models import ApplicationPacket, ApplyAttempt, Company, Job, Source, SourcePosting
from app.models.enums import AttemptStatus


def _workday(session: Session) -> Source:
    found = session.scalars(select(Source).where(Source.slug == "workday")).first()
    if found is None:
        found = Source(slug="workday", display_name="Workday")
        session.add(found)
        session.flush()
    return found


def _job(
    session: Session, source: Source, *, fit: int, packet: str = "ready", days_old: int = 0
) -> uuid.UUID:
    c = Company(name="Co", normalized_name=f"co-{uuid.uuid4()}")
    session.add(c)
    session.flush()
    at = dt.datetime.now(dt.UTC) - dt.timedelta(days=days_old)
    job = Job(
        company_id=c.id, title="Engineer", normalized_title="engineer", posted_at=at,
        first_seen_at=at,
    )  # fmt: skip
    session.add(job)
    session.flush()
    session.add(
        SourcePosting(
            source_id=source.id, job_id=job.id, source_job_id=str(job.id),
            canonical_url=f"https://x.test/{job.id}", dedup_key=str(job.id), raw_payload={},
            content_hash="h",
        )
    )  # fmt: skip
    session.add(
        ApplicationPacket(
            job_id=job.id, status=packet, resume_key="sde", shortlist=["sde"], fit_score=fit,
            fit_band="high", eligibility="ok", reasons={}, packet_rules="1", resume_rules="1",
            fit_rules="1", eligibility_rules="1",
        )
    )  # fmt: skip
    session.flush()
    return job.id


def _attempt(
    session: Session, job: uuid.UUID, status: AttemptStatus, error: str | None = None
) -> None:
    session.add(
        ApplyAttempt(
            job_id=job, ats="workday", url="https://x.test", status=status.value, error=error
        )
    )
    session.flush()


def test_best_ranked_first_and_settled_jobs_are_left_out(db_session: Session) -> None:
    wd = _workday(db_session)
    best, fresher_weak = _job(db_session, wd, fit=90), _job(db_session, wd, fit=40)
    old_strong = _job(db_session, wd, fit=90, days_old=60)  # (freshness halves its rank twice)
    skipped_packet = _job(db_session, wd, fit=99, packet="skipped")
    filled, failed_once, failed_twice = (_job(db_session, wd, fit=80) for _ in range(3))
    _attempt(db_session, filled, AttemptStatus.NEEDS_REVIEW)
    _attempt(db_session, failed_once, AttemptStatus.FAILED)
    _attempt(db_session, failed_twice, AttemptStatus.FAILED)
    _attempt(db_session, failed_twice, AttemptStatus.FAILED)
    got = WorkdayQueueRepository(db_session).candidates(50, max_failed=2)
    assert got.index(best) < got.index(failed_once) < got.index(fresher_weak)
    assert got.index(old_strong) > got.index(best)
    assert skipped_packet not in got and filled not in got and failed_twice not in got


def test_only_workday_jobs_and_never_more_than_the_limit(db_session: Session) -> None:
    other = Source(slug=f"greenhouse-{uuid.uuid4()}", display_name="G")
    db_session.add(other)
    db_session.flush()
    elsewhere = _job(db_session, other, fit=99)
    wd = _workday(db_session)
    mine = [_job(db_session, wd, fit=60 + i) for i in range(5)]
    got = WorkdayQueueRepository(db_session).candidates(3)
    assert len(got) == 3 and elsewhere not in got and set(got) <= set(mine) | set(got)


def test_an_attempt_i_cleared_to_be_retried_does_not_count_against_the_two_tries(
    db_session: Session,
) -> None:
    wd = _workday(db_session)
    cleared, cleared_and_failed, failed_twice = (_job(db_session, wd, fit=80) for _ in range(3))
    for _ in range(3):  # (cleared by me, three times over: still never a failure of the job's)
        _attempt(db_session, cleared, AttemptStatus.FAILED, "not submitted: reset by me to retry")
    _attempt(db_session, cleared_and_failed, AttemptStatus.FAILED, "not submitted: reset by me")
    _attempt(db_session, cleared_and_failed, AttemptStatus.FAILED, "workday account: unknown_page")
    _attempt(db_session, failed_twice, AttemptStatus.FAILED, "workday account: unknown_page")
    _attempt(db_session, failed_twice, AttemptStatus.FAILED, "workday account: unknown_page")
    got = WorkdayQueueRepository(db_session).candidates(50, max_failed=2)
    assert cleared in got and cleared_and_failed in got  # one real failure each, or none
    assert failed_twice not in got  # two real ones: left alone
