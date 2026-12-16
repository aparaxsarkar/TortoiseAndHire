"""ReviewService against a real database (roadmap 2.7). Everything here is made up."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.repositories.application_packets import (
    ApplicationPacketRepository,
    PacketRow,
    RuleVersions,
)
from app.db.repositories.drafts import DraftRepository, DraftRow
from app.models import (
    AnswerDraft,
    Application,
    ApplicationForm,
    Company,
    IngestionRun,
    Job,
    QueueSkip,
    Source,
    SourcePosting,
)
from app.models.enums import JudgeStatus
from app.services.review import ReviewError, ReviewService, start_of_day
from tests.integration.conftest import SessionFactory

NOW = dt.datetime(2026, 12, 1, 15, 0, tzinfo=dt.UTC)


def _source(session: Session, slug: str) -> Source:
    source = session.scalars(select(Source).where(Source.slug == slug)).first()
    if source is None:
        source = Source(slug=slug, display_name=slug.title())
        session.add(source)
        session.flush()
    return source


def _job(
    session: Session,
    *,
    fit: int,
    age_days: float,
    company: str = "Acme",
    title: str = "Software Engineer Intern",
    status: str = "ready",
    job_status: str = "open",
    first_seen: dt.datetime | None = None,
    links: tuple[str, ...] = ("greenhouse",),
    reasons: dict[str, Any] | None = None,
    shortlist: tuple[str, ...] = ("sde", "ml"),
) -> uuid.UUID:
    c = Company(name=company, normalized_name=f"{company.lower()}-{uuid.uuid4()}")
    session.add(c)
    session.flush()
    posted = NOW - dt.timedelta(days=age_days)
    job = Job(
        company_id=c.id,
        title=title,
        normalized_title=title.lower(),
        location_raw="New York, NY",
        description_text="About Acme\nAcme builds robots.\n\nWhat you'll do\n- Build things.",
        posted_at=posted,
        first_seen_at=first_seen or posted,
        status=job_status,
    )
    session.add(job)
    session.flush()
    for slug in links:
        gid = str(uuid.uuid4().int)[:12]
        session.add(
            SourcePosting(
                source_id=_source(session, slug).id,
                job_id=job.id,
                source_job_id=gid,
                canonical_url=f"https://{slug}.example.com/{gid}",
                dedup_key=gid,
                raw_payload={"_board_token": "acme"} if slug == "greenhouse" else {},
                content_hash="h",
            )
        )
        session.flush()
    ApplicationPacketRepository(session).insert(
        [
            PacketRow(
                job.id,
                status,
                shortlist[0],
                list(shortlist),
                fit,
                "strong",
                "ok",
                reasons or {"eligibility": {"status": "ok", "findings": []}},
                RuleVersions("p", "r", "f", "e"),
            )  # fmt: skip
        ]
    )
    session.flush()
    return job.id


def _service(session_factory: SessionFactory, **kw: Any) -> ReviewService:
    return ReviewService(session_factory=session_factory, clock=lambda: NOW, **kw)


def _ids(cards: list[Any]) -> list[uuid.UUID]:
    return [c.job_id for c in cards]


def test_the_queue_ranks_fit_by_freshness_and_leaves_out_what_is_done(
    db_session: Session, session_factory: SessionFactory
) -> None:
    fresh = _job(db_session, fit=60, age_days=1)  # 60 - 5
    old = _job(db_session, fit=90, age_days=60)  # 90 - 300
    mid = _job(db_session, fit=80, age_days=10)  # 80 - 50
    closed = _job(db_session, fit=99, age_days=0, job_status="closed")
    blocked = _job(db_session, fit=99, age_days=0, status="blocked")
    applied = _job(db_session, fit=99, age_days=0)
    skipped = _job(db_session, fit=99, age_days=0)
    service = _service(session_factory, queue_size=100_000)
    service.mark_applied(applied)
    service.skip(skipped, reason="  not for me  ")

    cards, _ = service.queue(per_page=10_000)
    mine = [i for i in _ids(cards) if i in {fresh, old, mid, closed, blocked, applied, skipped}]
    assert mine == [fresh, mid, old]
    assert [c.rank for c in cards][:3] == [1, 2, 3]
    skip = db_session.get(QueueSkip, skipped)
    assert skip is not None and skip.reason == "not for me"

    assert _ids(service.applied())[:1] == [applied]
    assert skipped in _ids(service.skipped())
    service.unskip(skipped)
    service.mark_applied(applied, applied=False)
    cards, _ = service.queue(per_page=10_000)
    assert {applied, skipped} <= set(_ids(cards))


def test_every_day_a_posting_is_old_takes_five_points_off_its_fit(
    db_session: Session, session_factory: SessionFactory
) -> None:
    """Said 2026-12-15: being on the first pages of a posting's candidates is what counts, so a
    worse fit for a posting made today beats a better fit for one made three days ago."""
    today_72 = _job(db_session, fit=72, age_days=0)  # 72
    day3_85 = _job(db_session, fit=85, age_days=3)  # 70
    day2_85 = _job(db_session, fit=85, age_days=2)  # 75
    day1_100 = _job(db_session, fit=100, age_days=1)  # 95
    today_90 = _job(db_session, fit=90, age_days=0)  # 90
    service = _service(session_factory, queue_size=100_000)
    cards, _ = service.queue(per_page=10_000)
    ids = {today_72, day3_85, day2_85, day1_100, today_90}
    assert [i for i in _ids(cards) if i in ids] == [day1_100, today_90, day2_85, today_72, day3_85]


def test_pages_and_the_queue_limit(db_session: Session, session_factory: SessionFactory) -> None:
    for fit in (90, 80, 70):
        _job(db_session, fit=fit, age_days=0)
    service = _service(session_factory, queue_size=2)
    first, pages = service.queue(page=1, per_page=1)
    second, _ = service.queue(page=2, per_page=1)
    beyond, _ = service.queue(page=3, per_page=1)
    assert pages == 2 and len(first) == len(second) == 1 and beyond == []
    assert first[0].job_id != second[0].job_id and second[0].rank == 2


def test_a_card_has_the_resume_to_use_why_the_link_and_the_notes(
    db_session: Session, session_factory: SessionFactory
) -> None:
    finding = {"quote": "Must be a U.S. citizen.", "family": "citizenship", "verdict": "note"}
    job = _job(
        db_session,
        fit=99,
        age_days=0,
        links=("simplify", "lever"),
        reasons={"eligibility": {"status": "ok", "findings": [finding]}},
    )
    ApplicationPacketRepository(db_session).record_judgement(
        job,
        status=JudgeStatus.JUDGED,
        resume="ml",
        details={"reasons": {"ml": "Strong on PyTorch.", "sde": "Fine."}},
        version="v",
    )
    db_session.flush()
    judging = _service(session_factory, use_judge=True)
    card = next(c for c in judging.queue(per_page=10_000)[0] if c.job_id == job)
    assert (card.resume, card.resume_basis, card.resume_reason) == (
        "ml",
        "judge",
        "Strong on PyTorch.",
    )
    assert card.apply_source == "lever" and card.apply_url and "lever.example.com" in card.apply_url
    assert [(f.family, f.quote) for f in card.findings] == [
        ("citizenship", "Must be a U.S. citizen.")
    ]
    assert "Acme builds robots." in card.excerpt and card.location == "New York, NY"

    other = _job(db_session, fit=98, age_days=0, links=("simplify",))
    card = next(c for c in _service(session_factory).queue(per_page=10_000)[0] if c.job_id == other)
    assert (card.resume, card.resume_basis, card.apply_source) == ("sde", "rules", "simplify")


def _drafts(session: Session, job: uuid.UUID, keys: tuple[str, ...]) -> dict[str, uuid.UUID]:
    session.add(
        ApplicationForm(
            job_id=job,
            ats="greenhouse",
            questions=[{"key": k} for k in reversed(keys)],  # the form asks them in reverse
            classifier_version="c",
        )
    )
    DraftRepository(session).save(
        job,
        [
            DraftRow(k, f"Question {k}?", "essay", True, f"Draft {k}.", "ok", {}, "sde", "v1")
            for k in keys
        ],
    )
    session.flush()
    rows = session.scalars(select(AnswerDraft).where(AnswerDraft.job_id == job))
    return {d.question_key: d.id for d in rows}


def test_answers_come_in_form_order_and_my_edits_and_approvals_stick(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _job(db_session, fit=99, age_days=0)
    ids = _drafts(db_session, job, ("a", "b"))
    service = _service(session_factory)

    def card() -> Any:
        return next(c for c in service.queue(per_page=10_000)[0] if c.job_id == job)

    assert [d.question_key for d in card().drafts] == ["b", "a"] and card().to_approve == 2
    service.save_answer(ids["a"], "  My own words.  ", approve=True)
    a = db_session.get(AnswerDraft, ids["a"], populate_existing=True)
    assert a is not None and (a.final_answer, a.approved_at, a.answer) == (
        "My own words.", NOW, "Draft a.",
    )  # fmt: skip
    assert card().to_approve == 1

    service.save_answer(ids["a"], "Edited again.", approve=False)  # saving unapproves
    a = db_session.get(AnswerDraft, ids["a"], populate_existing=True)
    assert a is not None and (a.final_answer, a.approved_at) == ("Edited again.", None)

    # A redraft never touches an answer I edited or approved...
    DraftRepository(db_session).save(
        job, [DraftRow("a", "Question a?", "essay", True, "Redrafted.", "ok", {}, "sde", "v2")]
    )
    a = db_session.get(AnswerDraft, ids["a"], populate_existing=True)
    assert a is not None and (a.answer, a.draft_version) == ("Draft a.", "v1")
    work = next(w for w in DraftRepository(db_session).with_forms() if w.job_id == job)
    assert work.kept == {"a"}

    # ...until I revert it.
    service.revert_answer(ids["a"])
    a = db_session.get(AnswerDraft, ids["a"], populate_existing=True)
    assert a is not None and (a.final_answer, a.approved_at) == (None, None)

    with pytest.raises(ReviewError, match="empty"):
        service.save_answer(ids["a"], "   ", approve=True)
    with pytest.raises(ReviewError, match="longer"):
        service.save_answer(ids["a"], "x" * 20_001, approve=True)
    with pytest.raises(ReviewError, match="no such answer"):
        service.save_answer(uuid.uuid4(), "Hi.", approve=True)
    with pytest.raises(ReviewError, match="no such answer"):
        service.revert_answer(uuid.uuid4())


def test_applied_goes_through_the_one_write_path(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _job(db_session, fit=99, age_days=0)
    service = _service(session_factory)
    service.mark_applied(job)
    app = db_session.scalars(select(Application).where(Application.job_id == job)).one()
    assert app.applied and app.applied_at is not None and app.updated_via == "review"
    service.mark_applied(job, applied=False)
    db_session.refresh(app)
    assert (app.applied, app.applied_at, app.revision) == (False, None, 2)
    with pytest.raises(ReviewError, match="no such job"):
        service.mark_applied(uuid.uuid4())
    with pytest.raises(ReviewError, match="no such job"):
        service.skip(uuid.uuid4())


def test_the_digest(db_session: Session, session_factory: SessionFactory) -> None:
    today = start_of_day(NOW)
    new = _job(db_session, fit=99, age_days=3, first_seen=today + dt.timedelta(minutes=1))
    _job(db_session, fit=98, age_days=3, first_seen=today - dt.timedelta(minutes=1))
    _drafts(db_session, new, ("a",))
    done = _job(db_session, fit=97, age_days=0)
    db_session.add(
        IngestionRun(
            source_id=_source(db_session, "greenhouse").id,
            trigger="scheduled",
            status="success",
            started_at=NOW - dt.timedelta(hours=2),
            finished_at=NOW - dt.timedelta(hours=1),
        )
    )
    db_session.flush()
    service = _service(session_factory, queue_size=100_000)
    before = service.digest()
    service.mark_applied(done)
    digest = service.digest()

    assert digest.now == NOW and new in _ids(digest.new)
    assert digest.new_today >= 1 and all(c.first_seen >= today for c in digest.new)
    assert digest.applied_today == before.applied_today + 1
    assert digest.applied_total == before.applied_total + 1
    assert digest.queue_size == before.queue_size - 1
    assert digest.to_approve >= 1
    assert digest.last_discovery is not None and digest.last_discovery_status is not None


def test_the_judge_the_form_reader_and_the_drafter_follow_the_queue(
    db_session: Session, session_factory: SessionFactory
) -> None:
    fresh = _job(db_session, fit=60, age_days=1)
    old = _job(db_session, fit=90, age_days=60)
    applied = _job(db_session, fit=99, age_days=0)
    skipped = _job(db_session, fit=99, age_days=0)
    closed = _job(db_session, fit=99, age_days=0, job_status="closed")
    service = _service(session_factory)
    service.mark_applied(applied)
    service.skip(skipped)
    mine = {fresh, old, applied, skipped, closed}

    def order(ids: list[uuid.UUID]) -> list[uuid.UUID]:
        return [i for i in ids if i in mine]

    packets = ApplicationPacketRepository(db_session)
    drafts = DraftRepository(db_session)
    assert order([w.job_id for w in packets.to_judge("v", limit=100_000)]) == [fresh, old]
    assert order([f.job_id for f in drafts.greenhouse_without_form(limit=100_000)]) == [fresh, old]
    for job in mine:
        db_session.add(
            ApplicationForm(job_id=job, ats="greenhouse", questions=[], classifier_version="c")
        )
    db_session.flush()
    assert order([w.job_id for w in drafts.with_forms()]) == [fresh, old]


def test_by_default_the_card_shows_the_rules_pick_not_the_judges(
    db_session: Session, session_factory: SessionFactory
) -> None:
    """Roadmap 2.8: the judge agreed with me less often than the rules, so it's off."""
    job = _job(db_session, fit=99, age_days=0)  # the rules' pick is sde
    ApplicationPacketRepository(db_session).record_judgement(
        job,
        status=JudgeStatus.JUDGED,
        resume="cv",
        details={"reasons": {"cv": "More skills."}},
        version="v",
    )
    db_session.flush()
    card = next(c for c in _service(session_factory).queue(per_page=10_000)[0] if c.job_id == job)
    assert (card.resume, card.resume_basis, card.resume_reason) == ("sde", "rules", None)


def test_a_card_carries_the_cover_letter_written_for_the_job(
    db_session: Session, session_factory: SessionFactory
) -> None:
    from app.db.repositories.cover import CoverRepository

    job = _job(db_session, fit=99, age_days=0)
    service = _service(session_factory)

    def card() -> Any:
        return next(c for c in service.queue(per_page=10_000)[0] if c.job_id == job)

    assert card().cover is None
    repo = CoverRepository(db_session)
    repo.store_letter(
        job, status="review", salutation="Dear A,", paragraphs=["x", "y", "z"], problems=["p"],
        claims=[], facts_used=[], rounds=3, cost=0, resume_key="sde", version="v",
    )  # fmt: skip
    db_session.flush()
    failed = card().cover
    assert failed is not None and not failed.sent and failed.paragraphs == ("x", "y", "z")
    repo.store_letter(
        job, status="ok", salutation="Dear A,", paragraphs=["x", "y", "z"], problems=[],
        claims=[], facts_used=[], rounds=1, cost=0, resume_key="sde", version="v",
    )  # fmt: skip
    db_session.flush()
    assert card().cover is not None and card().cover.sent  # type: ignore[union-attr]
