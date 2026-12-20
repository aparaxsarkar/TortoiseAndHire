"""DraftService against a real database, a scripted model and a fake form source (roadmap 2.6).

Everything here is made up.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.repositories.application_packets import (
    ApplicationPacketRepository,
    PacketRow,
    RuleVersions,
)
from app.drafting.questions import CLASSIFIER_VERSION
from app.llm import Caps, LLMClient, LLMRequest, Outcome, ProviderResult, Purpose, Usage
from app.llm.fake import FakeProvider, InMemoryLedger
from app.models import AnswerDraft, ApplicationForm, Company, Job, Source, SourcePosting
from app.models.enums import JudgeStatus
from app.profile.resume_text import RedactedResume
from app.schemas.forms import FormQuestion
from app.services.drafting import VERSION, DraftService, version
from tests.integration.conftest import SessionFactory

RESUME = "EXPERIENCE\nInitech - Intern\n- Built a Python service used by 3 teams."
RESUMES = {
    "sde": RedactedResume(RESUME, 2, (), ()),
    "cv": RedactedResume("", 0, (), ("still contains personal.email",)),
}
DESCRIPTION = (
    "About Acme\nAcme builds warehouse robots and the software that runs them.\n\n"
    "What you'll do\n- Build Python services for the robot fleet.\n"
    "- Work with the perception team.\n"
    "Requirements\n- Python\n- Linux, Git and Docker; experience with SQL is a plus.\n" * 2
)
FORM = [
    FormQuestion(key="first_name", label="First Name", required=True, field_types=("input_text",)),
    FormQuestion(key="q_why", label="Why Acme?", required=True, field_types=("textarea",)),
    FormQuestion(
        key="cover_letter",
        label="Cover Letter",
        required=False,
        field_types=("input_file", "textarea"),
    ),
]


def _greenhouse(session: Session) -> Source:
    source = session.scalars(select(Source).where(Source.slug == "greenhouse")).first()
    if source is None:
        source = Source(slug="greenhouse", display_name="Greenhouse")
        session.add(source)
        session.flush()
    return source


def _lever(session: Session) -> Source:
    source = session.scalars(select(Source).where(Source.slug == "lever")).first()
    if source is None:
        source = Source(slug="lever", display_name="Lever")
        session.add(source)
        session.flush()
    return source


def _seed(
    session: Session,
    *,
    ats: str = "greenhouse",
    judge: JudgeStatus | None = JudgeStatus.SINGLE,
    judged_resume: str | None = None,
    token: str = "acme",
    fit: int = 100,
) -> uuid.UUID:
    company = Company(name="Acme", normalized_name=f"acme-{uuid.uuid4()}")
    session.add(company)
    session.flush()
    job = Job(
        company_id=company.id,
        title="Software Engineer Intern",
        normalized_title="software engineer intern",
        description_text=DESCRIPTION,
    )
    session.add(job)
    session.flush()
    gid = str(uuid.uuid4().int)[:9]
    session.add(
        SourcePosting(
            source_id=(_lever if ats == "lever" else _greenhouse)(session).id,
            job_id=job.id,
            source_job_id=gid,
            canonical_url=f"https://example.com/{gid}",
            dedup_key=gid,
            raw_payload={"_account" if ats == "lever" else "_board_token": token},
            content_hash="h",
        )
    )
    repo = ApplicationPacketRepository(session)
    repo.insert(
        [
            PacketRow(
                job.id,
                "ready",
                "sde",
                ["sde"],
                fit,
                "strong",
                "eligible",
                {},
                RuleVersions("p", "r", "f", "e"),
            )  # fmt: skip
        ]
    )
    if judge is not None:
        repo.record_judgement(
            job.id, status=judge, resume=judged_resume or "sde", details={}, version="v"
        )
    session.flush()
    return job.id


class _Forms:
    """A form source: the same form for every posting; token "broken" fails."""

    instances: list[_Forms] = []

    def __init__(self) -> None:
        self.closed = False
        self.asked: list[tuple[str, str]] = []
        _Forms.instances.append(self)

    async def fetch_form(self, token: str, job_id: str) -> list[FormQuestion]:
        self.asked.append((token, job_id))
        if token == "broken":
            raise RuntimeError("closed posting")
        return list(FORM)

    async def aclose(self) -> None:
        self.closed = True


def _model(
    *,
    draft: Callable[[list[str]], dict[str, str]] | None = None,
    quote: str = "Built a Python service",
    check_text: str | None = None,
) -> FakeProvider:
    def answer(request: LLMRequest) -> ProviderResult:
        assert request.json_schema is not None
        ids = request.json_schema["properties"]["answers"]["required"]
        if request.purpose is Purpose.DRAFT:
            texts = draft(ids) if draft else dict.fromkeys(ids, "I built a Python service.")
            body = {"answers": {q: {"answer": texts[q]} for q in ids}}
        else:
            claim = {"claim": "built a Python service", "source": "resume", "quote": quote}
            body = {
                "answers": {q: {"claims": [claim], "sendable": True, "reason": ""} for q in ids}
            }
        text = (
            check_text if check_text is not None and request.purpose is Purpose.FACTCHECK else None
        )
        return ProviderResult(
            Outcome.OK,
            text=text if text is not None else json.dumps(body),
            model=request.model,
            stop_reason="end_turn",
            usage=Usage(input_tokens=2_000, output_tokens=500),
        )

    return FakeProvider(answer=answer)


def _client(provider: FakeProvider, daily: str = "100") -> LLMClient:
    return LLMClient(provider, InMemoryLedger(), Caps(Decimal(daily), Decimal("1000")))


def _service(
    session_factory: SessionFactory, provider: FakeProvider | None = None, **kw: object
) -> DraftService:
    client = _client(provider) if provider else None
    return DraftService(
        RESUMES,
        client,
        form_source=_Forms,
        session_factory=session_factory,
        **kw,  # type: ignore[arg-type]
    )


def _drafts(session: Session, job: uuid.UUID) -> dict[str, AnswerDraft]:
    query = select(AnswerDraft).where(AnswerDraft.job_id == job)
    rows = session.scalars(query.execution_options(populate_existing=True))
    return {row.question_key: row for row in rows}


def test_forms_are_read_classified_and_stored_once(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _seed(db_session)
    broken = _seed(db_session, token="broken")
    service = _service(session_factory)
    report = service.fetch_forms(limit=10_000)
    assert report.failed >= 1 and report.fetched >= 1 and report.with_drafts >= 1
    assert _Forms.instances[-1].closed
    form = db_session.scalars(select(ApplicationForm).where(ApplicationForm.job_id == job)).one()
    assert form.ats == "greenhouse" and form.classifier_version == CLASSIFIER_VERSION
    assert [(q["key"], q["kind"]) for q in form.questions] == [
        ("first_name", "profile"), ("q_why", "essay"), ("cover_letter", "cover_letter"),
    ]  # fmt: skip
    assert (
        db_session.scalars(select(ApplicationForm).where(ApplicationForm.job_id == broken)).first()
        is None
    )

    service.fetch_forms(limit=10_000)
    asked = {gid for _, gid in _Forms.instances[-1].asked}
    stored = db_session.scalars(
        select(SourcePosting.source_job_id).where(SourcePosting.job_id == job)
    )
    assert not asked & set(stored)  # a stored form isn't read again


def test_a_grounded_answer_is_drafted_checked_and_stored_ok(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _seed(db_session)
    provider = _model()
    service = _service(session_factory, provider)
    service.fetch_forms(limit=10_000)
    report = service.run(limit=10_000)

    drafts = _drafts(db_session, job)
    assert set(drafts) == {"q_why"}  # no name, and no optional cover letter by default
    why = drafts["q_why"]
    assert (why.status, why.answer, why.kind, why.required) == (
        "ok", "I built a Python service.", "essay", True,
    )  # fmt: skip
    assert (why.resume_key, why.draft_version) == ("sde", VERSION)
    assert why.details["claims"][0]["verified"] is True and why.details["unsupported"] == []
    assert why.details["words"] == 5
    assert [r.purpose for r in provider.sent][-2:] == [Purpose.DRAFT, Purpose.FACTCHECK]
    assert RESUME in provider.sent[-1].system  # the resume, contact header already removed
    assert report.answers.get("ok", 0) >= 1 and report.cost_usd > 0
    assert any(s.job_id == job and s.statuses == {"ok": 1} for s in report.jobs)

    sent = len(provider.sent)
    service.run(limit=10_000)
    assert len(provider.sent) == sent  # a drafted question isn't drafted again
    shown = service.drafts([job])
    assert shown == [
        {"job_id": str(job), "company": "Acme", "title": "Software Engineer Intern",
         "label": "Why Acme?", "status": "ok", "answer": "I built a Python service.",
         "unsupported": [], "problems": []}
    ]  # fmt: skip
    assert any(d["job_id"] == str(job) for d in service.drafts())  # every stored draft
    assert service.counts()["forms"] >= 1


def test_an_invented_fact_sends_the_answer_to_review(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _seed(db_session)
    provider = _model(
        draft=lambda ids: dict.fromkeys(ids, "I led 12 engineers."), quote="Led 12 engineers"
    )
    service = _service(session_factory, provider)
    service.fetch_forms(limit=10_000)
    service.run(limit=10_000)
    why = _drafts(db_session, job)["q_why"]
    assert why.status == "review"
    assert why.details["unsupported"] == ["built a Python service", "the number 12"]


def test_cover_letters_are_never_drafted_here(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _seed(db_session)
    service = _service(session_factory, _model())
    service.fetch_forms(limit=10_000)
    service.run(limit=10_000)
    assert set(_drafts(db_session, job)) == {"q_why"}  # the form has a cover letter box too


def test_who_waits_and_who_is_never_sent(
    db_session: Session, session_factory: SessionFactory
) -> None:
    waiting = _seed(db_session, judge=None)
    unsafe = _seed(db_session, judge=JudgeStatus.JUDGED, judged_resume="cv")
    blocked = _seed(db_session, judge=JudgeStatus.NOT_SENT)
    service = _service(session_factory, _model(), use_judge=True)  # the judge's pick is opt-in
    service.fetch_forms(limit=10_000)
    plan = service.plan(limit=10_000)
    assert plan.waiting_for_judge >= 1 and plan.not_sent >= 2
    report = service.run(limit=10_000)
    assert report.waiting_for_judge >= 1 and report.not_sent >= 2
    for job in (waiting, unsafe, blocked):
        assert _drafts(db_session, job) == {}


def test_by_default_the_rules_pick_is_used_and_nothing_waits_for_the_judge(
    db_session: Session, session_factory: SessionFactory
) -> None:
    """Roadmap 2.8: the judge is off - its pick is ignored and drafting doesn't wait for it."""
    waiting = _seed(db_session, judge=None)  # never judged: drafts anyway
    overridden = _seed(db_session, judge=JudgeStatus.JUDGED, judged_resume="cv")  # rules say sde
    service = _service(session_factory, _model())
    service.fetch_forms(limit=10_000)
    report = service.run(limit=10_000)
    assert report.waiting_for_judge == 0
    assert _drafts(db_session, waiting)["q_why"].resume_key == "sde"
    assert _drafts(db_session, overridden)["q_why"].resume_key == "sde"  # not the judge's cv


def test_the_plan_prices_without_calling(
    db_session: Session, session_factory: SessionFactory
) -> None:
    _seed(db_session)
    service = _service(session_factory)
    service.fetch_forms(limit=10_000)
    plan = service.plan(limit=10_000)
    assert plan.jobs >= 1 and plan.questions >= 1 and plan.upper_bound_usd > 0
    with pytest.raises(RuntimeError, match="LLMClient"):
        service.run(limit=1)
    with pytest.raises(RuntimeError, match="form source"):
        DraftService(RESUMES, session_factory=session_factory).fetch_forms(limit=1)


def test_a_refusal_is_stored_for_review_never_as_ok(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _seed(db_session)
    refusal = "I cannot name one recent publication with confidence, so I will not pretend to."
    service = _service(session_factory, _model(draft=lambda ids: dict.fromkeys(ids, refusal)))
    service.fetch_forms(limit=10_000)
    service.run(limit=10_000)
    why = _drafts(db_session, job)["q_why"]
    assert why.status == "review" and why.answer == refusal
    assert any("talks about its writer" in p for p in why.details["problems"])


def test_an_answer_the_checker_would_not_send_is_stored_for_review(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _seed(db_session)
    verdict = {"claims": [], "sendable": False, "reason": "it dodges the question"}
    service = _service(session_factory, _model(check_text=json.dumps({"answers": {"Q1": verdict}})))
    service.fetch_forms(limit=10_000)
    service.run(limit=10_000)
    why = _drafts(db_session, job)["q_why"]
    assert why.status == "review"
    assert any("the checker would not send it" in p for p in why.details["problems"])


def test_failed_drafts_stop_the_run_and_wait_for_a_retry(
    db_session: Session, session_factory: SessionFactory
) -> None:
    jobs = [_seed(db_session, fit=101) for _ in range(3)]
    down = FakeProvider(fail_with="overloaded")
    service = _service(session_factory, down, max_consecutive_failures=2)
    service.fetch_forms(limit=10_000)
    report = service.run(limit=10_000)
    assert report.stopped == "2 drafts failed in a row"
    failed = [j for j in jobs if _drafts(db_session, j)]
    assert len(failed) == 2
    row = _drafts(db_session, failed[0])["q_why"]
    assert row.status == "failed" and row.answer is None
    assert "drafting failed" in row.details["error"]

    up = _service(session_factory, _model())
    up.run(limit=10_000)
    assert _drafts(db_session, failed[0])["q_why"].status == "failed"  # waits for a retry
    up.run(limit=10_000, retry_failed=True)
    assert _drafts(db_session, failed[0])["q_why"].status == "ok"


def test_a_refused_draft_fails(db_session: Session, session_factory: SessionFactory) -> None:
    job = _seed(db_session, fit=102)
    refused = FakeProvider(
        answer=lambda r: ProviderResult(Outcome.REFUSED, model=r.model, error="refused: cyber")
    )
    service = _service(session_factory, refused)
    service.fetch_forms(limit=10_000)
    service.run(limit=1)
    row = _drafts(db_session, job)["q_why"]
    assert row.status == "failed" and "refused: cyber" in row.details["error"]


def _refuses_the_check() -> FakeProvider:
    drafting = _model()

    def answer(request: LLMRequest) -> ProviderResult:
        if request.purpose is Purpose.FACTCHECK:
            return ProviderResult(Outcome.REFUSED, model=request.model, error="refused")
        return drafting.answer(request)

    return FakeProvider(answer=answer)


@pytest.mark.parametrize("provider", [_model(check_text="not json"), _refuses_the_check()])
def test_a_failed_fact_check_means_review_never_ok(
    provider: FakeProvider, db_session: Session, session_factory: SessionFactory
) -> None:
    job = _seed(db_session, fit=103)
    service = _service(session_factory, provider)
    service.fetch_forms(limit=10_000)
    service.run(limit=1)
    row = _drafts(db_session, job)["q_why"]
    assert row.status == "review" and row.answer == "I built a Python service."
    assert any("fact-check failed" in p for p in row.details["problems"])


def test_the_spend_cap_stops_drafting(db_session: Session, session_factory: SessionFactory) -> None:
    job = _seed(db_session, fit=104)
    provider = _model()
    service = DraftService(
        RESUMES, _client(provider, daily="0"), form_source=_Forms, session_factory=session_factory
    )
    service.fetch_forms(limit=10_000)
    report = service.run(limit=10_000)
    assert report.stopped is not None and "daily" in report.stopped
    assert provider.sent == [] and _drafts(db_session, job) == {}


def test_a_cap_between_draft_and_check_keeps_the_draft_unchecked(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _seed(db_session, fit=105)
    provider = _model()
    ledger = InMemoryLedger()

    class _Once(LLMClient):
        calls = 0

        def complete(self, request: LLMRequest, **kw: object) -> object:  # type: ignore[override]
            _Once.calls += 1
            if _Once.calls > 1:
                from app.llm import SpendCapReached

                raise SpendCapReached("daily", Decimal(1), Decimal(1), Decimal("0.1"))
            return super().complete(request, **kw)  # type: ignore[arg-type]

    client = _Once(provider, ledger, Caps(Decimal(100), Decimal(1000)))
    service = DraftService(RESUMES, client, form_source=_Forms, session_factory=session_factory)
    service.fetch_forms(limit=10_000)
    report = service.run(limit=10_000)
    row = _drafts(db_session, job)["q_why"]
    assert row.status == "review"
    assert "not fact-checked: the spend cap was reached" in row.details["problems"]
    assert report.stopped is not None


def _fixed_on_revision(*, revise: ProviderResult | None = None) -> FakeProvider:
    """Drafts an invented claim; the revision (its prompt lists the problems) drops it."""
    grounded = _model()

    def answer(request: LLMRequest) -> ProviderResult:
        revising = "<previous_answers>" in request.prompt
        if request.purpose is Purpose.DRAFT and revising and revise is not None:
            return revise
        if request.purpose is Purpose.DRAFT and not revising:
            ids = request.json_schema["properties"]["answers"]["required"]  # type: ignore[index]
            body = {"answers": {q: {"answer": "I led 12 engineers."} for q in ids}}
            return ProviderResult(Outcome.OK, text=json.dumps(body), model=request.model)
        if request.purpose is Purpose.FACTCHECK and "I led 12 engineers." in request.prompt:
            ids = request.json_schema["properties"]["answers"]["required"]  # type: ignore[index]
            claim = {"claim": "led engineers", "source": "none", "quote": ""}
            body = {
                "answers": {q: {"claims": [claim], "sendable": True, "reason": ""} for q in ids}
            }
            return ProviderResult(Outcome.OK, text=json.dumps(body), model=request.model)
        return grounded.answer(request)

    return FakeProvider(answer=answer)


def test_one_revision_round_fixes_an_unsupported_claim(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _seed(db_session, fit=106)
    provider = _fixed_on_revision()
    service = _service(session_factory, provider)
    service.fetch_forms(limit=10_000)
    service.run(limit=1)
    why = _drafts(db_session, job)["q_why"]
    assert (why.status, why.answer) == ("ok", "I built a Python service.")
    assert why.details["revised"] is True
    assert why.details["first_round_unsupported"] == ["led engineers", "the number 12"]
    assert [r.purpose for r in provider.sent] == [
        Purpose.DRAFT, Purpose.FACTCHECK, Purpose.DRAFT, Purpose.FACTCHECK,
    ]  # fmt: skip


def test_a_failed_revision_keeps_the_first_draft_for_review(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _seed(db_session, fit=107)
    from app.llm.routes import SONNET

    refused = ProviderResult(Outcome.REFUSED, model=SONNET, error="refused")
    service = _service(session_factory, _fixed_on_revision(revise=refused))
    service.fetch_forms(limit=10_000)
    service.run(limit=1)
    why = _drafts(db_session, job)["q_why"]
    assert (why.status, why.answer) == ("review", "I led 12 engineers.")
    assert why.details["revised"] is False and why.details["revision_error"] == "refused"


def test_a_cap_during_revision_keeps_the_first_draft(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _seed(db_session, fit=108)

    class _Capped(LLMClient):
        calls = 0

        def complete(self, request: LLMRequest, **kw: object) -> object:  # type: ignore[override]
            _Capped.calls += 1
            if _Capped.calls > 2:
                from app.llm import SpendCapReached

                raise SpendCapReached("daily", Decimal(1), Decimal(1), Decimal("0.1"))
            return super().complete(request, **kw)  # type: ignore[arg-type]

    client = _Capped(_fixed_on_revision(), InMemoryLedger(), Caps(Decimal(100), Decimal(1000)))
    service = DraftService(RESUMES, client, form_source=_Forms, session_factory=session_factory)
    service.fetch_forms(limit=10_000)
    report = service.run(limit=10_000)
    why = _drafts(db_session, job)["q_why"]
    assert why.status == "review" and why.details["revision_error"] == "the spend cap was reached"
    assert report.stopped is not None


NOTES = RedactedResume("## Why\nI enjoy building Python services for robots.", 0, (), ())


def test_the_notes_go_with_every_call_and_redraft_redoes_older_answers(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _seed(db_session)
    old = _service(session_factory, _model())
    old.fetch_forms(limit=10_000)
    old.run(limit=10_000)
    assert _drafts(db_session, job)["q_why"].draft_version == VERSION  # made without notes

    provider = _model()
    service = _service(session_factory, provider, notes=NOTES)
    assert service.version == version(NOTES) != VERSION
    assert service.version.startswith(f"{VERSION}/notes-")
    service.run(limit=10_000)
    assert not provider.sent  # without redraft, a drafted question is left alone

    assert service.plan(limit=10_000, redraft=True).jobs >= 1
    service.run(limit=10_000, redraft=True)
    assert provider.sent and all(NOTES.text in r.system for r in provider.sent)
    assert _drafts(db_session, job)["q_why"].draft_version == service.version
    sent = len(provider.sent)
    service.run(limit=10_000, redraft=True)
    assert len(provider.sent) == sent  # up to date: nothing to redo

    edited = RedactedResume(f"{NOTES.text}\nAnd debugging.", 0, (), ())
    assert version(edited) != service.version  # edited notes: their answers can be redone


def test_a_draft_too_long_for_its_single_line_box_is_redrafted_once(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _seed(db_session)
    first = _service(session_factory, _model(draft=lambda ids: dict.fromkeys(ids, "x" * 300)))
    first.fetch_forms(limit=10_000)
    first.run(limit=10_000)  # a textarea, as far as anyone knew: no limit
    form = db_session.scalars(select(ApplicationForm).where(ApplicationForm.job_id == job)).one()
    form.questions = [
        {**q, "field_types": ["input_text"]} if q["key"] == "q_why" else q for q in form.questions
    ]
    db_session.flush()

    provider = _model(draft=lambda ids: dict.fromkeys(ids, "y" * 300))  # still over
    service = _service(session_factory, provider)
    service.run(limit=10_000)
    why = _drafts(db_session, job)["q_why"]
    assert why.details["max_chars"] == 255 and why.status == "review"
    assert "300 characters, the limit is 255" in why.details["problems"]
    assert "at most 255 characters" in provider.sent[0].prompt
    sent = len(provider.sent)
    service.run(limit=10_000)
    assert len(provider.sent) == sent  # it knew the limit: not drafted again and again


def test_notes_that_failed_the_contact_check_stop_the_service(
    session_factory: SessionFactory,
) -> None:
    unsafe = RedactedResume("x", 0, (), ("still contains personal.email",))
    with pytest.raises(ValueError, match="still contains personal.email"):
        _service(session_factory, notes=unsafe)


def test_an_answer_i_edited_or_approved_is_never_redrafted(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _seed(db_session)
    _service(session_factory, _model()).fetch_forms(limit=10_000)
    _service(session_factory, _model()).run(limit=10_000)
    why = _drafts(db_session, job)["q_why"]
    why.final_answer = "My own words."
    db_session.flush()

    provider = _model(draft=lambda ids: dict.fromkeys(ids, "Redrafted."))
    service = _service(session_factory, provider, notes=NOTES)  # a new version: all are stale
    service.run(limit=10_000, redraft=True)
    why = _drafts(db_session, job)["q_why"]
    assert (why.answer, why.final_answer) == ("I built a Python service.", "My own words.")
    assert not provider.sent  # the only drafted question is mine now: nothing to send


def test_lever_forms_are_read_too_and_stored_under_their_ats(
    db_session: Session, session_factory: SessionFactory
) -> None:
    gh, lv = _seed(db_session), _seed(db_session, ats="lever", token="lev-acme")
    service = DraftService(
        RESUMES,
        None,
        form_sources={"greenhouse": _Forms, "lever": _Forms},
        session_factory=session_factory,
    )
    report = service.fetch_forms(limit=10_000)
    assert report.fetched >= 2
    ats = {
        f.job_id: f.ats
        for f in db_session.scalars(
            select(ApplicationForm).where(ApplicationForm.job_id.in_([gh, lv]))
        )
    }
    assert ats == {gh: "greenhouse", lv: "lever"}
    # the Lever reader was asked with Lever's own board key
    assert any(tok == "lev-acme" for inst in _Forms.instances for tok, _ in inst.asked)


def test_forms_made_by_an_older_classifier_are_reclassified_without_the_network(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _seed(db_session)
    old = {
        "key": "q1",
        "label": "Tell us one thing that's not on your resume that you're proud of",
        "required": False,
        "field_types": ["textarea"],
        "description": None,
        "options": [],
        "kind": "file",  # what the older rules made of it
        "max_words": None,
        "max_chars": None,
    }
    db_session.add(
        ApplicationForm(job_id=job, ats="lever", questions=[old], classifier_version="old")
    )
    db_session.flush()
    service = _service(session_factory)
    assert service.reclassify() >= 1
    form = db_session.scalars(
        select(ApplicationForm)
        .where(ApplicationForm.job_id == job)
        .execution_options(populate_existing=True)
    ).one()
    assert form.classifier_version == CLASSIFIER_VERSION and form.ats == "lever"
    assert [(q["key"], q["kind"]) for q in form.questions] == [("q1", "essay")]
    assert service.reclassify() == 0  # nothing left to do


def test_a_form_an_older_reader_read_is_read_again_once(
    db_session: Session, session_factory: SessionFactory
) -> None:
    from app.sources.greenhouse import FORM_READER_VERSION

    job = _seed(db_session)
    short = {
        "key": "first_name",
        "label": "First Name",
        "required": True,
        "field_types": ["input_text"],
        "description": None,
        "options": [],
        "kind": "profile",
        "max_words": None,
        "max_chars": None,
    }
    db_session.add(  # read before the reader saw the whole page: it has one question
        ApplicationForm(
            job_id=job,
            ats="greenhouse",
            questions=[short],
            classifier_version=CLASSIFIER_VERSION,
            reader_version="0",
        )
    )
    db_session.flush()
    service = _service(session_factory)
    report = service.fetch_forms(limit=10_000)
    assert report.fetched >= 1
    form = db_session.scalars(
        select(ApplicationForm)
        .where(ApplicationForm.job_id == job)
        .execution_options(populate_existing=True)
    ).one()
    assert form.reader_version == FORM_READER_VERSION
    assert [q["key"] for q in form.questions] == ["first_name", "q_why", "cover_letter"]

    service.fetch_forms(limit=10_000)  # the current reader read it: not again
    asked = {gid for _, gid in _Forms.instances[-1].asked}
    stored = db_session.scalars(
        select(SourcePosting.source_job_id).where(SourcePosting.job_id == job)
    )
    assert not asked & set(stored)


WORKDAY_WHY = FormQuestion(
    key="q-9a",
    label="In a few sentences, please share why you are interested in this role:",
    required=True,
    field_types=("textarea",),
)


def test_a_workday_question_is_drafted_checked_stored_and_not_drafted_twice(
    db_session: Session, session_factory: SessionFactory
) -> None:
    from app.services.workday_drafting import WorkdayDrafter

    job = _seed(db_session)
    provider = _model()
    service = _service(session_factory, provider)
    drafter = WorkdayDrafter(service, session_factory=session_factory)

    assert drafter(job, WORKDAY_WHY) == "I built a Python service."
    stored = _drafts(db_session, job)["q-9a"]
    assert (stored.status, stored.kind, stored.required) == ("ok", "essay", True)
    assert [r.purpose for r in provider.sent][-2:] == [Purpose.DRAFT, Purpose.FACTCHECK]

    sent = len(provider.sent)
    assert drafter(job, WORKDAY_WHY) == "I built a Python service."
    assert len(provider.sent) == sent  # a stored answer is used again: no second spend


def test_a_workday_answer_that_did_not_pass_the_check_is_not_written(
    db_session: Session, session_factory: SessionFactory
) -> None:
    from app.services.workday_drafting import WorkdayDrafter

    job = _seed(db_session)
    provider = _model(quote="Won a national robotics prize")  # not in the resume
    drafter = WorkdayDrafter(_service(session_factory, provider), session_factory=session_factory)
    assert drafter(job, WORKDAY_WHY) is None
    assert _drafts(db_session, job)["q-9a"].status == "review"  # stored, for me to read
    sent = len(provider.sent)
    assert drafter(job, WORKDAY_WHY) is None
    assert len(provider.sent) == sent  # not drafted again


def test_a_workday_question_is_not_drafted_when_the_judge_has_not_chosen(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _seed(db_session, judge=None)
    service = _service(session_factory, _model(), use_judge=True)
    assert service.draft_one(job, WORKDAY_WHY, ats="workday") is None
