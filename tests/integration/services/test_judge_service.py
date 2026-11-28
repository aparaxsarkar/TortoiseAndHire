"""JudgeService against a real database with a scripted model (roadmap 2.5b). Made-up resumes."""

from __future__ import annotations

import json
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.repositories.application_packets import (
    NOT_JUDGED,
    ApplicationPacketRepository,
    PacketRow,
    RuleVersions,
)
from app.llm import Caps, LLMClient, LLMRequest, Outcome, ProviderResult, Usage
from app.llm.fake import FakeProvider, InMemoryLedger
from app.models import ApplicationPacket, Company, Job
from app.profile.resume_text import RedactedResume
from app.services.judge import JudgeService, judge_version
from tests.integration.conftest import SessionFactory

DESCRIPTION = (
    "What you'll do\n- Train perception models in PyTorch for warehouse robots.\n"
    "- Ship them to production with the platform team.\n\n"
    "Requirements\n- Python and PyTorch\n- Computer vision coursework or projects\n"
    "- Comfortable with Linux and Git; experience with Docker is a plus.\n"
)


def _resume(text: str, *problems: str) -> RedactedResume:
    return RedactedResume(text, 2, (), problems)


RESUMES = {
    "sde": _resume("EXPERIENCE\nBuilt web services in Go."),
    "ml": _resume("EXPERIENCE\nBuilt web services in Go."),  # the same file as sde
    "cv": _resume("EXPERIENCE\nTrained object detectors in PyTorch."),
    "research": _resume("", "still contains personal.email"),
}


def _seed(
    session: Session,
    packets: list[tuple[str, list[str], str | None]],
    *,
    status: str = "ready",
) -> list[uuid.UUID]:
    """(rules pick, shortlist, description) per packet; every one at fit 100 so it comes first."""
    company = Company(name="Acme", normalized_name=f"acme-{uuid.uuid4()}")
    session.add(company)
    session.flush()
    ids = []
    for i, (pick, shortlist, description) in enumerate(packets):
        job = Job(
            company_id=company.id,
            title=f"Perception Engineer {i}",
            normalized_title=f"perception engineer {i}",
            description_text=description,
        )
        session.add(job)
        session.flush()
        ids.append(job.id)
        ApplicationPacketRepository(session).insert(
            [
                PacketRow(
                    job_id=job.id,
                    status=status,
                    resume_key=pick,
                    shortlist=shortlist,
                    fit_score=100,
                    fit_band="strong",
                    eligibility="eligible",
                    reasons={},
                    versions=RuleVersions("p", "r", "f", "e"),
                )
            ]
        )
    return ids


def _prefers(key_text: str) -> FakeProvider:
    """A model that scores the resume containing `key_text` 85 and the others 40."""

    def answer(request: LLMRequest) -> ProviderResult:
        scores = {}
        best = "A"
        for label in "ABC":
            start = request.system.find(f'<resume id="{label}">')
            if start < 0:
                continue
            body = request.system[start : request.system.find("</resume>", start)]
            hit = key_text in body
            best = label if hit else best
            scores[label] = {"reason": "Fits.", "score": 85 if hit else 40}
        return ProviderResult(
            Outcome.OK,
            text=json.dumps({"scores": scores, "best": best}),
            model=request.model,
            stop_reason="end_turn",
            usage=Usage(input_tokens=1_500, output_tokens=150),
        )

    return FakeProvider(answer=answer)


def _client(provider: FakeProvider, daily: str = "100") -> LLMClient:
    return LLMClient(provider, InMemoryLedger(), Caps(Decimal(daily), Decimal("1000")))


def _packets(session: Session, ids: list[uuid.UUID]) -> list[ApplicationPacket]:
    rows = {
        p.job_id: p
        for p in session.scalars(select(ApplicationPacket).where(ApplicationPacket.job_id.in_(ids)))
    }
    for row in rows.values():
        session.refresh(row)
    return [rows[i] for i in ids]


def test_each_packet_gets_the_right_verdict(
    db_session: Session, session_factory: SessionFactory
) -> None:
    ids = _seed(
        db_session,
        [
            ("sde", ["sde", "cv"], DESCRIPTION),  # judged: the model prefers cv
            ("cv", ["cv", "sde"], DESCRIPTION),  # judged: agrees with the rules
            ("ml", ["ml", "sde"], DESCRIPTION),  # one distinct resume: no call
            ("research", ["research", "sde"], DESCRIPTION),  # research fails its check
            ("cv", ["cv", "sde"], None),  # no posting text
            ("cv", ["cv", "robotics"], DESCRIPTION),  # an area with no resume
        ],
    )
    provider = _prefers("PyTorch")
    service = JudgeService(RESUMES, _client(provider), session_factory=session_factory)
    report = service.run(limit=10_000)

    changed, agreed, single, unsafe, empty, missing = _packets(db_session, ids)
    assert (changed.judge_status, changed.judged_resume) == ("judged", "cv")
    assert changed.judge is not None and changed.judge["scores"] == {"cv": 85, "sde": 40}
    assert changed.judge["reasons"] == {"cv": "Fits.", "sde": "Fits."}
    assert sorted(changed.judge["labels"].values()) == ["cv", "sde"]
    assert (agreed.judge_status, agreed.judged_resume) == ("judged", "cv")
    assert (single.judge_status, single.judged_resume) == ("single", "ml")
    assert (unsafe.judge_status, unsafe.judged_resume) == ("not_sent", None)
    assert unsafe.judge == {"problems": {"research": ["still contains personal.email"]}}
    assert (empty.judge_status, empty.judged_resume) == ("no_posting", "cv")
    assert missing.judge_status == "not_sent"
    assert all(p.judge_version == service.version and p.judged_at for p in (changed, missing))

    # Only the two judged packets were sent, and never the unsafe resume.
    assert len(provider.sent) == 2
    assert all("still contains" not in r.system and "SLAM" not in r.system for r in provider.sent)
    assert report.statuses["judged"] == 2 and report.agreed == 1
    assert [(c.rules_pick, c.judge_pick) for c in report.changes if c.job_id in ids] == [
        ("sde", "cv")
    ]
    assert report.cost_usd > 0 and report.stopped is None


def test_a_packet_is_judged_once_per_version(
    db_session: Session, session_factory: SessionFactory
) -> None:
    [job] = _seed(db_session, [("sde", ["sde", "cv"], DESCRIPTION)])
    provider = _prefers("PyTorch")
    service = JudgeService(RESUMES, _client(provider), session_factory=session_factory)
    service.run(limit=10_000)
    sent = len(provider.sent)
    service.run(limit=10_000)
    assert len(provider.sent) == sent  # nothing left to judge

    changed = {**RESUMES, "cv": _resume("EXPERIENCE\nTrained segmentation models in PyTorch.")}
    assert judge_version(changed) != service.version
    again = JudgeService(changed, _client(provider), session_factory=session_factory)
    assert job in {w.job_id for w in again._work(10_000, retry_failed=False)}


def test_failures_are_stored_stop_the_run_and_wait_for_a_retry(
    db_session: Session, session_factory: SessionFactory
) -> None:
    ids = _seed(db_session, [("sde", ["sde", "cv"], DESCRIPTION)] * 4)
    down = FakeProvider(fail_with="overloaded")
    service = JudgeService(
        RESUMES, _client(down), session_factory=session_factory, max_consecutive_failures=2
    )
    report = service.run(limit=10_000)
    assert report.stopped == "2 calls failed in a row"
    statuses = [p.judge_status for p in _packets(db_session, ids)]
    assert statuses.count("failed") == 2 and statuses.count(None) == 2
    failed = next(p for p in _packets(db_session, ids) if p.judge_status == "failed")
    assert failed.judge is not None and "overloaded" in failed.judge["error"]

    up = JudgeService(RESUMES, _client(_prefers("PyTorch")), session_factory=session_factory)
    waiting = {w.job_id for w in up._work(10_000, retry_failed=False)}
    assert failed.job_id not in waiting
    assert failed.job_id in {w.job_id for w in up._work(10_000, retry_failed=True)}
    up.run(limit=10_000, retry_failed=True)
    assert {p.judge_status for p in _packets(db_session, ids)} == {"judged"}


def _answering(text: str, outcome: Outcome = Outcome.OK) -> FakeProvider:
    def answer(request: LLMRequest) -> ProviderResult:
        error = "refused: general_harms" if outcome is Outcome.REFUSED else None
        return ProviderResult(outcome, text=text, model=request.model, error=error)

    return FakeProvider(answer=answer)


@pytest.mark.parametrize(
    ("provider", "error"),
    [
        (_answering("", Outcome.REFUSED), "refused: general_harms"),
        (_answering("not json"), "the answer is not JSON"),
    ],
)
def test_a_refusal_or_an_unusable_answer_is_a_failure(
    provider: FakeProvider, error: str, db_session: Session, session_factory: SessionFactory
) -> None:
    [job] = _seed(db_session, [("sde", ["sde", "cv"], DESCRIPTION)])
    JudgeService(RESUMES, _client(provider), session_factory=session_factory).run(limit=10_000)
    [packet] = _packets(db_session, [job])
    assert packet.judge_status == "failed" and packet.judge is not None
    assert packet.judge["error"] == error and packet.judged_resume is None


def test_the_spend_cap_stops_the_run_and_leaves_the_rest_unjudged(
    db_session: Session, session_factory: SessionFactory
) -> None:
    [job] = _seed(db_session, [("sde", ["sde", "cv"], DESCRIPTION)])
    provider = _prefers("PyTorch")
    service = JudgeService(RESUMES, _client(provider, daily="0"), session_factory=session_factory)
    report = service.run(limit=10_000)
    assert report.stopped is not None and "daily" in report.stopped
    assert provider.sent == []
    [packet] = _packets(db_session, [job])
    assert packet.judge_status is None


def test_the_plan_counts_and_prices_without_calling(
    db_session: Session, session_factory: SessionFactory
) -> None:
    _seed(db_session, [("sde", ["sde", "cv"], DESCRIPTION), ("ml", ["ml", "sde"], DESCRIPTION)])
    service = JudgeService(RESUMES, session_factory=session_factory)
    plan = service.plan(limit=10_000)
    assert plan.statuses["judged"] >= 1 and plan.statuses["single"] >= 1
    assert plan.upper_bound_usd > 0
    with pytest.raises(RuntimeError, match="LLMClient"):
        service.run(limit=1)


def test_only_packets_that_may_be_applied_to_are_judged(
    db_session: Session, session_factory: SessionFactory
) -> None:
    [blocked] = _seed(db_session, [("sde", ["sde", "cv"], DESCRIPTION)], status="blocked")
    [review] = _seed(db_session, [("sde", ["sde", "cv"], DESCRIPTION)], status="review")
    service = JudgeService(RESUMES, _client(_prefers("PyTorch")), session_factory=session_factory)
    waiting = {w.job_id for w in service._work(10_000, retry_failed=False)}
    assert review in waiting and blocked not in waiting
    service.run(limit=10_000)
    assert [p.judge_status for p in _packets(db_session, [blocked, review])] == [None, "judged"]

    counts = service.counts()
    assert counts["judged"] >= 1 and NOT_JUDGED in counts


def test_a_rebuilt_packet_loses_its_verdict(
    db_session: Session, session_factory: SessionFactory
) -> None:
    [job] = _seed(db_session, [("sde", ["sde", "cv"], DESCRIPTION)])
    JudgeService(RESUMES, _client(_prefers("PyTorch")), session_factory=session_factory).run(
        limit=10_000
    )
    repo = ApplicationPacketRepository(db_session)
    row = PacketRow(job, "ready", "sde", ["sde", "ml"], 90, "strong", "eligible", {},
                    RuleVersions("p2", "r", "f", "e"))  # fmt: skip
    assert repo.rebuild(row)
    [packet] = _packets(db_session, [job])
    assert (packet.judge_status, packet.judged_resume, packet.judge, packet.judge_version) == (
        None, None, None, None,
    )  # fmt: skip
