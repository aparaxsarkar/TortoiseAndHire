"""A stored Workday posting is closed only when its own address clearly says it is gone."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from sqlalchemy.orm import Session

from app.applying.workday import Liveness
from app.models import Job, Source, SourcePosting
from app.models.enums import JobStatus
from app.services.workday_liveness import WorkdayLiveness
from app.sources.workday import Probe
from tests.integration.conftest import SessionFactory
from tests.integration.services.test_review_service import _job

PAYLOAD = {"_tenant": "acme", "_shard": "wd5", "_site": "External", "externalPath": "/job/NY/x_R1"}


def _workday_job(db: Session) -> uuid.UUID:
    job = _job(db, fit=90, age_days=0, links=("workday",))
    for posting in db.query(SourcePosting).filter(SourcePosting.job_id == job):
        posting.raw_payload = dict(PAYLOAD)
    db.flush()
    return job


def _check(session_factory: SessionFactory, job: uuid.UUID, probe: Probe) -> Liveness:
    asked: list[Mapping[str, Any]] = []

    async def fake(payload: Mapping[str, Any]) -> Probe:
        asked.append(payload)
        return probe

    verdict = WorkdayLiveness(fake, session_factory=session_factory).check(job)
    assert len(asked) == 1 and asked[0]["_tenant"] == "acme"  # one question, about this posting
    return verdict


def _status(db: Session, job: uuid.UUID) -> str:
    db.expire_all()
    found = db.get(Job, job)
    assert found is not None
    return found.status


def test_a_posting_that_is_gone_closes_the_job(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _workday_job(db_session)
    assert _check(session_factory, job, Probe(404)) is Liveness.CLOSED
    assert _status(db_session, job) == JobStatus.CLOSED.value


def test_a_live_posting_leaves_the_job_open(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _workday_job(db_session)
    live = Probe(200, None, {"jobPostingInfo": {"canApply": True}})
    assert _check(session_factory, job, live) is Liveness.LIVE
    assert _status(db_session, job) == JobStatus.OPEN.value


def test_nothing_unclear_ever_closes_a_job(
    db_session: Session, session_factory: SessionFactory
) -> None:
    for probe in (
        Probe(429),
        Probe(500),
        Probe(None),
        Probe(303, "https://www.acme.edu/"),
        Probe(303, "https://static.community.workday.com/maintenance-page.html"),
    ):
        job = _workday_job(db_session)
        assert _check(session_factory, job, probe) in (Liveness.UNKNOWN, Liveness.UNAVAILABLE)
        assert _status(db_session, job) == JobStatus.OPEN.value


def test_a_job_with_no_workday_posting_is_unknown(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _job(db_session, fit=90, age_days=0, links=("greenhouse",))

    async def never(payload: Mapping[str, Any]) -> Probe:
        raise AssertionError("nothing to ask")

    assert WorkdayLiveness(never, session_factory=session_factory).check(job) is Liveness.UNKNOWN
    _ = Source  # (the greenhouse source row exists; no workday one is needed)
