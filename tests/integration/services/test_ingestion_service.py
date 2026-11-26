"""`IngestionService` against a real database, with a fake (no-network) adapter."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.discovery.ruleset import Ruleset
from app.models import IngestionRun, Job, Source
from app.services.ingestion import IngestionService, IngestionSetupError
from tests.unit.ingestion.fakes import RULESET_KW, FakeSource, sample_run_postings

RULESET = Ruleset(**RULESET_KW)


@contextmanager
def _use(session: Session) -> Iterator[Session]:
    """A session_factory that hands back the test's rolled-back session and
    neither commits nor closes it."""
    yield session


def _service(db_session: Session, made: list[FakeSource]) -> IngestionService:
    def factory(slug: str) -> FakeSource:
        src = FakeSource(sample_run_postings(), slug=slug)
        made.append(src)
        return src

    return IngestionService(
        session_factory=lambda: _use(db_session),
        source_factory=factory,
        ruleset=RULESET,
    )


def _seed_source(session: Session) -> Source:
    src = Source(slug=f"greenhouse-{uuid.uuid4()}", display_name="Greenhouse")
    session.add(src)
    session.flush()
    return src


async def test_run_source_executes_a_run_and_returns_a_dto(db_session: Session) -> None:
    src_row = _seed_source(db_session)
    made: list[FakeSource] = []

    dto = await _service(db_session, made).run_source(src_row.slug, targets=["acme"], trigger="cli")

    assert dto.source == src_row.slug
    assert dto.status == "success"
    assert (dto.inserted, dto.filtered_out, dto.matched) == (2, 1, 2)
    assert dto.run_id is not None
    assert made[0].closed is True  # the service owns the adapter lifecycle

    assert db_session.execute(select(func.count()).select_from(Job)).scalar_one() == 2
    run = db_session.execute(
        select(IngestionRun).where(IngestionRun.source_id == src_row.id)
    ).scalar_one()
    assert run.status == "success"
    assert run.trigger == "cli"


async def test_run_source_raises_when_the_source_is_not_seeded(db_session: Session) -> None:
    made: list[FakeSource] = []
    service = _service(db_session, made)

    with pytest.raises(IngestionSetupError):
        await service.run_source("greenhouse-unseeded", targets=["acme"])

    assert made[0].closed is True  # still cleaned up on the failure path


async def test_run_all_covers_every_source_in_the_plan(db_session: Session) -> None:
    first = _seed_source(db_session)
    second = _seed_source(db_session)
    made: list[FakeSource] = []

    report = await _service(db_session, made).run_all(
        plan={first.slug: ["acme"], second.slug: ["acme"]}, trigger="scheduled"
    )

    assert {r.source for r in report.results} == {first.slug, second.slug}
    assert {r.status for r in report.results} == {"success"}
    assert all(r.inserted == 2 for r in report.results)
    assert db_session.execute(select(func.count()).select_from(Job)).scalar_one() == 4


async def test_a_second_run_uses_watermarks_and_skips_unchanged_rejects(
    db_session: Session,
) -> None:
    from app.models import FilteredPosting, TargetScan

    src_row = _seed_source(db_session)
    made: list[FakeSource] = []
    service = _service(db_session, made)

    first = await service.run_source(src_row.slug, targets=["acme"])
    assert (first.targets, first.targets_incremental) == (1, 0)
    scan = db_session.execute(
        select(TargetScan).where(TargetScan.source_id == src_row.id)
    ).scalar_one()
    assert scan.target == "acme"
    assert scan.last_success_at is not None
    assert scan.last_full_at == scan.last_success_at
    assert scan.ruleset_version == RULESET.version
    assert scan.consecutive_failures == 0
    reject = db_session.execute(
        select(FilteredPosting).where(FilteredPosting.source_id == src_row.id)
    ).scalar_one()
    # now() is fixed within the test's transaction, so plant a sentinel to detect
    # a re-write rather than comparing timestamps.
    sentinel = dt.datetime(2000, 1, 1, tzinfo=dt.UTC)
    reject.last_seen_at = sentinel
    db_session.flush()

    second = await service.run_source(src_row.slug, targets=["acme"])
    assert second.targets_incremental == 1
    assert second.filtered_out == 1  # still judged ...
    db_session.expire_all()
    reject = db_session.execute(
        select(FilteredPosting).where(FilteredPosting.source_id == src_row.id)
    ).scalar_one()
    assert reject.last_seen_at == sentinel  # ... but not written again

    full = await service.run_source(src_row.slug, targets=["acme"], full=True)
    assert full.targets_incremental == 0


async def test_a_failing_board_counts_failures_and_keeps_its_watermark(
    db_session: Session,
) -> None:
    from app.models import TargetScan
    from app.services.ingestion import RepositoryRunStore

    src_row = _seed_source(db_session)
    store = RepositoryRunStore(db_session)
    t0 = dt.datetime(2026, 11, 26, 8, tzinfo=dt.UTC)
    store.record_target(
        src_row.slug, "acme", started_at=t0, ok=True, full=True, ruleset_version="v1", error=None
    )
    for hours in (4, 8):
        store.record_target(
            src_row.slug,
            "acme",
            started_at=t0 + dt.timedelta(hours=hours),
            ok=False,
            full=False,
            ruleset_version="v1",
            error="SourceUnavailable: 503",
        )
    store.record_target(
        src_row.slug, "new", started_at=t0, ok=False, full=True, ruleset_version="v1", error="x"
    )

    marks = store.target_watermarks(src_row.slug)
    assert marks["acme"].last_success_at == t0
    assert marks["new"].last_success_at is None
    acme = db_session.execute(
        select(TargetScan).where(TargetScan.source_id == src_row.id, TargetScan.target == "acme")
    ).scalar_one()
    assert acme.last_full_at == t0
    assert acme.consecutive_failures == 2
    assert acme.last_error == "SourceUnavailable: 503"
    assert acme.last_attempt_at == t0 + dt.timedelta(hours=8)


async def test_known_keys_cover_kept_and_rejected_postings_of_that_source_only(
    db_session: Session,
) -> None:
    from app.services.ingestion import RepositoryRunStore

    mine, other = _seed_source(db_session), _seed_source(db_session)
    made: list[FakeSource] = []
    await _service(db_session, made).run_all(plan={mine.slug: ["acme"], other.slug: ["acme"]})

    store = RepositoryRunStore(db_session)
    # ids 1 and 2 were kept (source_postings), 3 rejected (filtered_postings)
    assert store.known_keys(mine.slug, ("company_name", "id")) == {
        "Acme|1",
        "Acme|2",
        "Acme|3",
    }
    assert store.known_keys(mine.slug, ("company_name", "no_such_field")) == set()
    assert store.known_keys(mine.slug, ()) == set()
    assert store.known_keys(_seed_source(db_session).slug, ("company_name", "id")) == set()
