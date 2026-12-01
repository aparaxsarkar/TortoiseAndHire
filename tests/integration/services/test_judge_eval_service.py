"""The resume judge's evaluation against a real database and a scripted model (roadmap 2.8)."""

from __future__ import annotations

import json
import uuid
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.db.repositories.application_packets import ApplicationPacketRepository
from app.fit.excerpt import relevant_excerpt
from app.llm import Caps, LLMClient, LLMRequest, Outcome, ProviderResult, Usage
from app.llm.fake import FakeProvider, InMemoryLedger
from app.llm.routes import HAIKU, SONNET
from app.models import Job, JudgeLabel
from app.models.enums import JudgeStatus
from app.profile.resume_text import RedactedResume
from app.resume_choice.judge import distinct, judge_request
from app.services.judge_eval import EITHER, JudgeEvalService, LabelError, aliases
from tests.integration.conftest import SessionFactory
from tests.integration.services.test_review_service import _job

RESUMES = {
    "sde": RedactedResume("EXPERIENCE\nBackend services.", 0, (), ()),
    "ml": RedactedResume("EXPERIENCE\nBackend services.", 0, (), ()),  # the same file
    "cv": RedactedResume("EXPERIENCE\nDetectors.", 0, (), ()),
    "research": RedactedResume("EXPERIENCE\nPapers.", 0, (), ()),
}
TITLE = "Software Engineer Intern"
DESCRIPTION = "About Acme\nAcme builds robots.\n\nWhat you'll do\n- Build things."


def _judged(session: Session, shortlist: tuple[str, ...]) -> uuid.UUID:
    job = _job(session, fit=90, age_days=0, shortlist=shortlist)
    texts = {k: RESUMES[k].text for k in shortlist}
    keys = [c.key for c in distinct(shortlist, texts)]
    ApplicationPacketRepository(session).record_judgement(
        job, status=JudgeStatus.JUDGED, resume=keys[0], details={"distinct": keys}, version="v"
    )
    session.flush()
    return job


def _model(best: dict[str, str]) -> FakeProvider:
    """Each model names a fixed label best (A or B) and scores it 80, the others 60."""

    def answer(request: LLMRequest) -> ProviderResult:
        labels = request.json_schema["properties"]["scores"]["required"]  # type: ignore[index]
        top = best[request.model]
        body = {
            "scores": {x: {"reason": f"r{x}", "score": 80 if x == top else 60} for x in labels},
            "best": top,
        }
        return ProviderResult(
            Outcome.OK, json.dumps(body), request.model, "end_turn",
            Usage(input_tokens=1_000, output_tokens=100),
        )  # fmt: skip

    return FakeProvider(answer=answer)


def _client(provider: FakeProvider, daily: str = "100") -> LLMClient:
    return LLMClient(provider, InMemoryLedger(), Caps(Decimal(daily), Decimal("1000")))


def test_the_sample_spreads_over_resume_pairs_and_is_drawn_once(
    db_session: Session, session_factory: SessionFactory
) -> None:
    pairs = [("sde", "cv")] * 4 + [("sde", "research")] * 4 + [("ml", "cv", "research")]
    jobs = [_judged(db_session, p) for p in pairs]
    _job(db_session, fit=90, age_days=0)  # not judged: never in the sample
    service = JudgeEvalService(RESUMES, session_factory=session_factory)
    assert service.sample(3) == 3
    mine = [i for i in service.items() if i.job_id in jobs]
    assert len({tuple(sorted(i.options)) for i in mine}) == 3  # one of each pair
    assert service.sample(3) == 3 and service.sample(100) >= 3  # more, never twice
    assert len([i for i in service.items() if i.job_id in jobs]) == len(jobs)
    assert service.sample(5) == 0


def test_labels_and_cards(db_session: Session, session_factory: SessionFactory) -> None:
    job = _judged(db_session, ("ml", "cv"))
    service = JudgeEvalService(RESUMES, session_factory=session_factory)
    service.sample(1_000)
    card = next(c for c in service.cards() if c.job_id == job)
    assert (card.options, card.choice) == (["sde", "ml", "cv", "research"], None)
    assert service.notes() == [
        "sde and ml are the same file today. Pick the one you'd send once they're "
        "tailored apart - the label will still hold."
    ]
    assert "Acme builds robots." in card.excerpt
    service.label(job, "cv")
    row = db_session.get(JudgeLabel, job, populate_existing=True)
    assert row is not None and row.choice == "cv" and row.labelled_at is not None
    service.label(job, EITHER)
    service.label(job, None)
    row = db_session.get(JudgeLabel, job, populate_existing=True)
    assert row is not None and (row.choice, row.labelled_at) == (None, None)
    service.label(job, "research")  # not on the shortlist, but a fine thing to send
    with pytest.raises(LabelError, match="not one of the resumes"):
        service.label(job, "bogus")
    with pytest.raises(LabelError, match="no such posting"):
        service.label(uuid.uuid4(), "cv")
    assert aliases(RESUMES) == {
        "sde": "sde / ml",
        "ml": "sde / ml",
        "cv": "cv",
        "research": "research",
    }


def test_a_run_scores_both_models_against_my_picks(
    db_session: Session, session_factory: SessionFactory
) -> None:
    a = _judged(db_session, ("sde", "cv"))
    b = _judged(db_session, ("sde", "research"))
    c = _judged(db_session, ("sde", "cv"))
    service = JudgeEvalService(RESUMES, session_factory=session_factory)
    service.sample(1_000)
    labels: dict[uuid.UUID, dict[str, str]] = {}
    for job, shortlist in ((a, ("sde", "cv")), (b, ("sde", "research")), (c, ("sde", "cv"))):
        texts = {k: RESUMES[k].text for k in shortlist}
        call = judge_request(TITLE, relevant_excerpt(DESCRIPTION).text, distinct(shortlist, texts))
        labels[job] = dict(call.labels)
    # I pick what Haiku will (label A) on a, Sonnet's (label B) on b; c has no preference.
    service.label(a, labels[a]["A"])
    service.label(b, labels[b]["B"])
    service.label(c, EITHER)
    for other in service.items():
        if other.job_id not in (a, b, c):
            service.label(other.job_id, None)

    provider = _model({HAIKU: "A", SONNET: "B"})
    jobs, bound = JudgeEvalService(RESUMES, session_factory=session_factory).plan(runs=2)
    assert jobs >= 3 and bound > 0
    report = JudgeEvalService(RESUMES, _client(provider), session_factory=session_factory).run(
        runs=2
    )
    assert {r.model for r in provider.sent} == {HAIKU, SONNET}
    assert all(r.effort == "low" for r in provider.sent)
    assert len(provider.sent) == 3 * 2 * 2  # 3 postings x 2 models x 2 runs, no cache
    haiku, sonnet = report.scores[HAIKU], report.scores[SONNET]
    assert (haiku.cases, haiku.agreement, haiku.consistency) == (2, 0.5, 1.0)
    assert sonnet.agreement == 0.5 and report.cost_usd[HAIKU] > 0
    assert report.passes is True  # equal agreement, perfectly steady
    data = report.as_dict()
    case = next(x for x in data["cases"] if x["job_id"] == str(a))
    assert case["runs"][HAIKU][0]["winner"] == labels[a]["A"]
    assert case["reasons"][HAIKU][0]["scores"][0]["reason"].startswith("r")


def test_failures_and_the_spend_cap(db_session: Session, session_factory: SessionFactory) -> None:
    job = _judged(db_session, ("sde", "cv"))
    service = JudgeEvalService(RESUMES, session_factory=session_factory)
    service.sample(1_000)
    for item in service.items():
        service.label(item.job_id, "cv" if item.job_id == job else None)

    def broken(request: LLMRequest) -> ProviderResult:
        return ProviderResult(Outcome.OK, "not json", request.model, "end_turn", Usage(10, 10))

    report = JudgeEvalService(
        RESUMES, _client(FakeProvider(answer=broken)), session_factory=session_factory
    ).run(runs=1)
    assert report.scores[HAIKU].failures == 1 and report.scores[HAIKU].consistency == 0.0

    capped = JudgeEvalService(
        RESUMES, _client(_model({HAIKU: "A", SONNET: "A"}), daily="0"),
        session_factory=session_factory,
    ).run(runs=1)  # fmt: skip
    assert capped.stopped and capped.scores[HAIKU].runs == 0
    with pytest.raises(RuntimeError, match="needs an LLMClient"):
        JudgeEvalService(RESUMES, session_factory=session_factory).run()


def test_a_posting_whose_resumes_no_longer_differ_is_skipped(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _judged(db_session, ("sde", "cv"))
    service = JudgeEvalService(RESUMES, session_factory=session_factory)
    service.sample(1_000)
    for item in service.items():
        service.label(item.job_id, "cv" if item.job_id == job else None)
    same = {**RESUMES, "cv": RESUMES["sde"]}
    assert JudgeEvalService(same, session_factory=session_factory).plan()[0] == 0


def test_progress_errors_refusals_and_disagreements(
    db_session: Session, session_factory: SessionFactory
) -> None:
    from app.llm import ProviderError

    job = _judged(db_session, ("sde", "cv"))
    service = JudgeEvalService(RESUMES, session_factory=session_factory)
    service.sample(1_000)
    for item in service.items():
        service.label(item.job_id, "cv" if item.job_id == job else None)
    assert service.progress()[0] == 1

    calls = iter(range(10))

    def flaky(request: LLMRequest) -> ProviderResult:
        if next(calls) % 2:
            raise ProviderError("network")
        return ProviderResult(Outcome.REFUSED, "", request.model, "refusal", Usage(10, 0))

    report = JudgeEvalService(
        RESUMES, _client(FakeProvider(answer=flaky)), session_factory=session_factory
    ).run(runs=2)
    assert report.scores[HAIKU].failures == 2 and report.scores[SONNET].failures == 2
    assert [c.job_id for c in JudgeEvalService.disagreements(report, HAIKU)] == [job]


def test_sde_and_ml_are_separate_choices_and_same_file_postings_join_the_sample(
    db_session: Session, session_factory: SessionFactory
) -> None:
    three = _judged(db_session, ("cv", "sde", "ml"))  # the rules' pick first...
    pair = _job(db_session, fit=90, age_days=0, shortlist=("ml", "sde"))
    ApplicationPacketRepository(db_session).record_judgement(
        pair, status=JudgeStatus.SINGLE, resume="ml", details={}, version="v"
    )
    db_session.flush()
    service = JudgeEvalService(RESUMES, session_factory=session_factory)
    service.sample(1_000)
    cards = {c.job_id: c for c in service.cards()}
    assert cards[three].options == ["sde", "ml", "cv", "research"]  # ...but a fixed order
    assert cards[pair].options == cards[three].options  # all four, whatever was shortlisted
    service.label(three, "ml")
    service.label(pair, "sde")
    for other in service.items():
        if other.job_id not in (three, pair):
            service.label(other.job_id, None)
    assert service.plan()[0] == 1  # sde vs ml waits until the files differ
    apart = {**RESUMES, "ml": RedactedResume("EXPERIENCE\nModels.", 0, (), ())}
    assert JudgeEvalService(apart, session_factory=session_factory).plan()[0] == 2


def test_the_test_set_is_redrawn_only_while_nothing_is_labelled(
    db_session: Session, session_factory: SessionFactory
) -> None:
    jobs = [_judged(db_session, ("sde", "cv")) for _ in range(3)]
    service = JudgeEvalService(RESUMES, session_factory=session_factory)
    service.sample(2)
    size = service.resample(1_000)
    assert size >= 3 and {i.job_id for i in service.items()} >= set(jobs)
    service.label(jobs[0], "cv")
    with pytest.raises(LabelError, match="has labels"):
        service.resample(1_000)


def test_a_pick_outside_the_shortlist_is_counted_on_its_own(
    db_session: Session, session_factory: SessionFactory
) -> None:
    left_out = _judged(db_session, ("sde", "cv"))  # a research-engineer role: I'd send research
    waiting = _job(db_session, fit=90, age_days=0, shortlist=("sde", "ml"))
    ApplicationPacketRepository(db_session).record_judgement(
        waiting, status=JudgeStatus.SINGLE, resume="sde", details={}, version="v"
    )
    db_session.flush()
    service = JudgeEvalService(RESUMES, session_factory=session_factory)
    service.sample(1_000)
    for item in service.items():
        service.label(item.job_id, None)
    service.label(left_out, "research")
    service.label(waiting, "ml")

    report = JudgeEvalService(RESUMES, _client(_model({HAIKU: "A", SONNET: "A"})),
                              session_factory=session_factory).run(runs=1)  # fmt: skip
    assert (report.waiting, report.skipped) == (1, 0)
    assert (report.shortlist_hits, report.shortlist_total) == (
        1,
        2,
    )  # sde+ml has ml; sde+cv not research
    assert [c.job_id for c in JudgeEvalService.misses(report)] == [left_out]
    assert report.scores[HAIKU].cases == 0  # the one judged posting couldn't be got right
    assert JudgeEvalService.disagreements(report, HAIKU) == []
    assert report.as_dict()["shortlist_recall"] == [1, 2] and report.as_dict()["waiting"] == 1


def test_roles_that_need_a_new_resume_are_labelled_counted_and_left_out_of_scoring(
    db_session: Session, session_factory: SessionFactory
) -> None:
    ds = _judged(db_session, ("sde", "cv"))
    quant = _judged(db_session, ("sde", "cv"))
    plain = _judged(db_session, ("sde", "cv"))
    service = JudgeEvalService(RESUMES, session_factory=session_factory)
    service.sample(1_000)
    for item in service.items():
        service.label(item.job_id, None)
    service.label(ds, "data_science")
    service.label(quant, "quant")
    service.label(plain, "cv")
    for job, title in ((ds, "Data Scientist"), (quant, "Quantitative Developer")):
        db_session.get(Job, job).title = title  # type: ignore[union-attr]
    db_session.flush()

    cards = {c.job_id: c for c in service.cards()}
    assert (cards[ds].hint, cards[quant].hint, cards[plain].hint) == ("data_science", "quant", None)
    report = JudgeEvalService(
        RESUMES, _client(_model({HAIKU: "A", SONNET: "A"})), session_factory=session_factory
    ).run(runs=1)
    found = {k: [c.job_id for c in v] for k, v in JudgeEvalService.needing_new(report).items()}
    assert found == {"data_science": [ds], "quant": [quant]}
    assert report.scores[HAIKU].cases == 1  # only the plain one is scored
    assert (report.shortlist_hits, report.shortlist_total) == (1, 1)
    assert report.as_dict()["needs_a_new_resume"] == {
        "data_science": [str(ds)], "quant": [str(quant)],
    }  # fmt: skip
    assert JudgeEvalService.suspects(report) == []
