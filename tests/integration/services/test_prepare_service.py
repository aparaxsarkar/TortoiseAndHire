"""PrepareService against a real database: each job is prepared exactly once."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.repositories.application_packets import (
    ApplicationPacketRepository,
    PacketRow,
    RuleVersions,
)
from app.fit import FitProfile
from app.models import ApplicationPacket, Company, Job
from app.packets import CURRENT, PacketProfile
from app.profile.model import WorkAuthorization
from app.services.prepare import PrepareService
from tests.integration.conftest import SessionFactory

# A made-up profile.
PROFILE = PacketProfile(
    FitProfile.of(["Python", "SQL"], ["B.S."]), WorkAuthorization(us_citizen=False)
)

POSTINGS = [
    ("Software Engineer Intern", "Requirements:\n- Python\n- SQL"),
    ("Machine Learning Engineer", "PyTorch and Python."),
    ("Software Engineer II", "Python."),  # skipped: level
    ("Software Engineer", "Requirements:\n- 5+ years of software experience"),  # skipped: years
    ("Software Engineer", "You must be a U.S. citizen to apply."),  # blocked
    ("Research Scientist", None),
]


def _seed(session: Session) -> list[uuid.UUID]:
    company = Company(name="Acme", normalized_name=f"acme-{uuid.uuid4()}")
    session.add(company)
    session.flush()
    jobs = [
        Job(
            company_id=company.id,
            title=title,
            normalized_title=title.lower(),
            description_text=description,
        )
        for title, description in POSTINGS
    ]
    session.add_all(jobs)
    session.flush()
    return [job.id for job in jobs]


def _packets(session: Session, ids: list[uuid.UUID]) -> dict[uuid.UUID, ApplicationPacket]:
    rows = session.scalars(select(ApplicationPacket).where(ApplicationPacket.job_id.in_(ids)))
    return {row.job_id: row for row in rows}


def _service(session_factory: SessionFactory, batch_size: int = 500) -> PrepareService:
    return PrepareService(PROFILE, session_factory=session_factory, batch_size=batch_size)


def test_prepare_builds_one_packet_per_job_and_never_twice(
    db_session: Session, session_factory: SessionFactory
) -> None:
    ids = _seed(db_session)
    service = _service(session_factory, batch_size=4)  # more than one batch

    first = service.prepare()
    assert first.prepared >= len(ids)  # the test DB may hold other jobs too
    packets = _packets(db_session, ids)
    assert set(packets) == set(ids)
    assert [packets[i].status for i in ids] == [
        "ready", "ready", "skipped", "skipped", "blocked", "ready",
    ]  # fmt: skip
    assert [packets[i].resume_key for i in ids] == ["sde", "ml", "sde", "sde", "sde", "research"]

    second = service.prepare()
    assert (second.prepared, second.rebuilt) == (0, 0)
    assert _packets(db_session, ids) == packets

    refreshed = service.prepare(refresh=True)
    assert (refreshed.prepared, refreshed.rebuilt) == (0, 0)  # nothing stale


def test_a_packet_records_its_reasons_and_rule_versions(
    db_session: Session, session_factory: SessionFactory
) -> None:
    ids = _seed(db_session)
    _service(session_factory).prepare()
    packet = _packets(db_session, ids)[ids[3]]
    assert packet.reasons["skip"] == ['requires 5+ years: "- 5+ years of software experience"']
    assert packet.shortlist[0] == packet.resume_key
    assert 0 <= packet.fit_score <= 100
    versions = (
        packet.packet_rules,
        packet.resume_rules,
        packet.fit_rules,
        packet.eligibility_rules,
    )
    assert versions == (CURRENT.packet, CURRENT.resume, CURRENT.fit, CURRENT.eligibility)


def test_limit_caps_one_run(db_session: Session, session_factory: SessionFactory) -> None:
    _seed(db_session)
    service = _service(session_factory, batch_size=2)
    assert service.prepare(limit=3).prepared == 3
    assert service.prepare(limit=0).prepared == 0


def test_refresh_rebuilds_packets_made_under_older_rules(
    db_session: Session, session_factory: SessionFactory
) -> None:
    ids = _seed(db_session)
    service = _service(session_factory, batch_size=2)
    service.prepare()
    db_session.execute(
        update(ApplicationPacket)
        .where(ApplicationPacket.job_id.in_(ids[:3]))
        .values(fit_rules="2026-01-01.old", status="ready")
    )

    assert service.prepare().rebuilt == 0  # only --refresh rebuilds
    report = service.prepare(refresh=True)
    assert report.rebuilt == 3
    assert report.statuses == {"ready": 2, "skipped": 1}
    packets = _packets(db_session, ids)
    assert all(packets[i].fit_rules == CURRENT.fit for i in ids)
    assert packets[ids[2]].status == "skipped"  # rebuilt from the posting, not kept


def test_a_concurrent_insert_of_the_same_job_is_ignored(
    db_session: Session, session_factory: SessionFactory
) -> None:
    ids = _seed(db_session)
    _service(session_factory).prepare()
    repo = ApplicationPacketRepository(db_session)
    packet = _packets(db_session, ids)[ids[0]]
    again = PacketRow(
        job_id=ids[0], status="ready", resume_key="sde", shortlist=["sde"], fit_score=1,
        fit_band="poor", eligibility="ok", reasons={},
        versions=RuleVersions("x", "x", "x", "x"),
    )  # fmt: skip
    assert repo.insert([again]) == set()
    assert repo.insert([]) == set()
    db_session.refresh(packet)
    assert packet.fit_score != 1  # the first packet stands


def test_a_job_with_a_packet_cannot_be_deleted(
    db_session: Session, session_factory: SessionFactory
) -> None:
    ids = _seed(db_session)
    _service(session_factory).prepare()
    job = db_session.get(Job, ids[0])
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.delete(job)
        db_session.flush()


def test_counts_by_status(db_session: Session, session_factory: SessionFactory) -> None:
    _seed(db_session)
    service = _service(session_factory)
    service.prepare()
    counts = service.counts()
    assert counts["skipped"] >= 2 and counts["blocked"] >= 1 and counts["ready"] >= 3
