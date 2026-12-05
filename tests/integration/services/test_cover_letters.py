"""The cover letter service against a real database and a scripted model (roadmap 3.9).
Everything here is made up."""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import uuid
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.cover.letter import Letter
from app.cover.prompts import RESEARCH_VERSION
from app.db.repositories.cover import CoverRepository
from app.llm import Caps, LLMClient, LLMRequest, Outcome, ProviderResult, Purpose, Usage
from app.llm.fake import FakeProvider, InMemoryLedger
from app.llm.types import Citation, Segment
from app.models import ApplicationForm, CompanyResearch, CoverLetter, Job
from app.profile.model import Profile
from app.profile.resume_text import RedactedResume
from app.services.cover_letters import VERSION, CoverLetterService, CoverReport, build_header
from tests.integration.conftest import SessionFactory
from tests.integration.services.test_drafting_service import DESCRIPTION, _seed
from tests.unit.cover.test_style import GOOD, P1, P2, P3
from tests.unit.fillers.test_mapper import ME

RESUME = (
    "EXPERIENCE\nInitech - Intern\n- I wrote a Python service that three teams used to schedule "
    "their nightly data jobs.\n- Added checkpoints and retries to it."
)
NOTES = "I like systems that keep working when something upstream breaks."
HIT = Citation("https://acme.example/blog", "Acme Blog", "We moved our scheduler off cron in 2025.")
QUOTES = [
    {"claim": "moved off cron", "source": "research", "quote": "We moved our scheduler off cron"},
    {"claim": "wrote a service", "source": "resume", "quote": "wrote a Python service that three"},
]
COVER_Q = {
    "key": "cover_letter",
    "label": "Cover Letter",
    "required": False,
    "field_types": ["input_file"],
    "description": None,
    "options": [],
    "kind": "cover_letter",
    "max_words": None,
    "max_chars": None,
}


def _json(letter: Letter, used: list[int] | None = None) -> str:
    return json.dumps(
        {
            "salutation": letter.salutation,
            "paragraphs": list(letter.paragraphs),
            "facts_used": used or [],
        }
    )


class _Model:
    """A scripted model: the next write, the next check, and what the web found."""

    def __init__(
        self,
        writes: list[Letter],
        checks: list[list[dict[str, str]]] | None = None,
        found: list[Segment] | None = None,
    ) -> None:
        self.writes, self.checks = list(writes), list(checks or [QUOTES] * 5)
        self.found = (
            [Segment("Acme moved its scheduler off cron.", (HIT,))] if found is None else found
        )
        self.calls: list[LLMRequest] = []

    def __call__(self, request: LLMRequest) -> ProviderResult:
        self.calls.append(request)
        usage = Usage(input_tokens=2_000, output_tokens=400)
        if request.purpose is Purpose.RESEARCH:
            usage = Usage(input_tokens=3_000, output_tokens=300, web_searches=2)
            return ProviderResult(
                Outcome.OK, "".join(s.text for s in self.found), request.model, "end_turn", usage,
                segments=tuple(self.found),
            )  # fmt: skip
        text = (
            _json(self.writes.pop(0), [0])
            if request.purpose is Purpose.COVER
            else json.dumps({"claims": self.checks.pop(0)})
        )
        return ProviderResult(Outcome.OK, text, request.model, "end_turn", usage)

    def of(self, purpose: Purpose) -> list[LLMRequest]:
        return [c for c in self.calls if c.purpose is purpose]


def _service(
    session_factory: SessionFactory, model: _Model, daily: str = "100"
) -> CoverLetterService:
    client = LLMClient(
        FakeProvider(answer=model), InMemoryLedger(), Caps(Decimal(daily), Decimal("1000"))
    )
    resumes = {"sde": RedactedResume(RESUME, 2, (), ()), "cv": RedactedResume("", 0, (), ("x",))}
    return CoverLetterService(
        resumes, client, notes=RedactedResume(NOTES, 1, (), ()), session_factory=session_factory
    )


def _job(db: Session, *, cover: bool = True, resume: str = "sde") -> uuid.UUID:
    job = _seed(db)
    questions = [COVER_Q] if cover else [dict(COVER_Q, key="why", kind="essay")]
    db.add(
        ApplicationForm(job_id=job, ats="greenhouse", questions=questions, classifier_version="v")
    )
    from app.models import ApplicationPacket

    db.execute(
        ApplicationPacket.__table__.update()
        .where(ApplicationPacket.job_id == job)
        .values(resume_key=resume)
    )
    db.flush()
    found = db.get(Job, job)
    assert found is not None
    found.description_text = DESCRIPTION
    db.flush()
    return job


def _row(db: Session, job: uuid.UUID) -> CoverLetter:
    row = db.scalars(select(CoverLetter).where(CoverLetter.job_id == job)).one()
    db.refresh(row)
    return row


def _run(service: CoverLetterService, **kw: int) -> CoverReport:
    return service.run(limit=kw.get("limit", 10))


def test_a_letter_is_researched_written_checked_and_stored(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _job(db_session)
    model = _Model([GOOD])
    report = _run(_service(session_factory, model))
    assert report.counts == {"ok": 1} and report.searches == 2 and report.cost_usd > 0
    row = _row(db_session, job)
    assert row.status == "ok" and row.paragraphs == [P1, P2, P3] and row.version == VERSION
    assert row.problems == [] and all(c["verified"] for c in row.claims)
    assert len(model.of(Purpose.RESEARCH)) == len(model.of(Purpose.COVER)) == 1
    research = db_session.scalars(select(CompanyResearch)).one()
    assert research.status == "ok" and research.facts[0]["evidence"] == HIT.cited_text


def test_a_letter_that_sounds_machine_made_is_rewritten_before_any_fact_check(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _job(db_session)
    stock = dataclasses.replace(
        GOOD, paragraphs=(P1.replace("made me apply", "thrilled me"), P2, P3)
    )
    model = _Model([stock, GOOD])
    assert _run(_service(session_factory, model)).counts == {"ok": 1}
    first, second = model.of(Purpose.COVER)
    assert "Your previous attempt" not in first.prompt
    assert "Remove these stock words" in second.prompt and "thrill" in second.prompt
    assert len(model.of(Purpose.FACTCHECK)) == 1  # only the clean letter was fact-checked
    assert _row(db_session, job).rounds == 2


def test_an_unsupported_claim_is_rewritten_then_the_letter_passes(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _job(db_session)
    unsupported = [{"claim": "led a team", "source": "resume", "quote": "Led a team of five"}]
    rewritten = dataclasses.replace(GOOD, paragraphs=(P1, P2, P3.replace("I hope", "I do hope")))
    model = _Model([GOOD, rewritten], checks=[QUOTES + unsupported, QUOTES])
    assert _run(_service(session_factory, model)).counts == {"ok": 1}
    assert "not supported by your resume, notes, the posting or the company facts: led a team" in (
        model.of(Purpose.COVER)[1].prompt
    )
    assert _row(db_session, job).rounds == 2


def test_a_letter_that_keeps_failing_is_kept_for_review_and_never_used(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _job(db_session)
    bad = dataclasses.replace(GOOD, paragraphs=(P1.replace("made me apply", "thrilled me"), P2, P3))
    service = _service(session_factory, _Model([bad, bad, bad]))
    assert _run(service).counts == {"review": 1}
    row = _row(db_session, job)
    assert row.status == "review" and row.rounds == 3 and "thrill" in " ".join(row.problems)
    with session_factory() as session:
        assert CoverRepository(session).usable() == {}  # a review letter is not sent


def test_unverifiable_claims_are_not_taken_on_trust(
    db_session: Session, session_factory: SessionFactory
) -> None:
    _job(db_session)
    model = _Model([GOOD, GOOD, GOOD], checks=[[], [], []])  # the checker lists nothing
    assert _run(_service(session_factory, model)).counts == {"review": 1}


def test_one_companys_research_serves_all_its_jobs(
    db_session: Session, session_factory: SessionFactory
) -> None:
    first, second = _job(db_session), _job(db_session)
    a, b = db_session.get(Job, first), db_session.get(Job, second)
    assert a is not None and b is not None
    b.company_id = a.company_id
    b.title = "Platform Engineer Intern"  # a different role: its own letter
    db_session.flush()
    model = _Model([GOOD, GOOD])
    assert _run(_service(session_factory, model)).counts == {"ok": 2}
    assert len(model.of(Purpose.RESEARCH)) == 1 and len(model.of(Purpose.COVER)) == 2


def test_a_company_nothing_is_found_about_still_gets_a_letter_from_the_posting(
    db_session: Session, session_factory: SessionFactory
) -> None:
    _job(db_session)
    model = _Model([GOOD], checks=[[QUOTES[1]]], found=[Segment("No pages were found.", ())])
    assert _run(_service(session_factory, model)).counts == {"ok": 1}
    assert db_session.scalars(select(CompanyResearch)).one().status == "thin"
    assert "use the posting only" in model.of(Purpose.COVER)[0].prompt


def test_old_research_is_looked_up_again(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _job(db_session)
    model = _Model([GOOD, GOOD])
    service = _service(session_factory, model)
    _run(service)
    row = db_session.scalars(select(CompanyResearch)).one()
    row.fetched_at = dt.datetime.now(dt.UTC) - dt.timedelta(days=45)
    db_session.flush()
    db_session.execute(CoverLetter.__table__.delete().where(CoverLetter.job_id == job))
    db_session.flush()
    _run(service)
    assert len(model.of(Purpose.RESEARCH)) == 2
    assert row.version == RESEARCH_VERSION


def test_the_model_never_sees_the_applicants_name_or_contact_details(
    db_session: Session, session_factory: SessionFactory
) -> None:
    _job(db_session)
    model = _Model([GOOD])
    _run(_service(session_factory, model))
    seen = " ".join(f"{c.system} {c.prompt}" for c in model.calls)
    who = ME["personal"]
    for secret in (who["email"], who["phone"], who["first_name"], who["last_name"]):
        assert secret not in seen


def test_forms_without_a_cover_letter_box_and_unsendable_resumes_are_left_alone(
    db_session: Session, session_factory: SessionFactory
) -> None:
    _job(db_session, cover=False)
    _job(db_session, resume="cv")  # that resume failed its contact check: never sent
    model = _Model([GOOD])
    report = _run(_service(session_factory, model))
    assert report.letters == [] and report.not_sent == 1 and model.calls == []


def test_a_letter_i_wrote_myself_is_never_overwritten(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _job(db_session)
    service = _service(session_factory, _Model([GOOD, GOOD]))
    _run(service)
    row = _row(db_session, job)
    row.final_paragraphs = ["mine one", "mine two", "mine three"]
    db_session.flush()
    with session_factory() as session:
        assert CoverRepository(session).store_letter(
            job, status="ok", salutation="Dear X,", paragraphs=["a", "b", "c"], problems=[],
            claims=[], facts_used=[], rounds=1, cost=Decimal(0), resume_key="sde", version="new",
        ) is False  # fmt: skip
        assert CoverRepository(session).usable()[job][1] == ["mine one", "mine two", "mine three"]


def test_the_spend_cap_stops_the_run_and_nothing_half_written_is_kept(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _job(db_session)
    report = _run(_service(session_factory, _Model([GOOD]), daily="0.0001"))
    assert report.stopped is not None and report.letters == []
    assert db_session.scalars(select(CoverLetter).where(CoverLetter.job_id == job)).first() is None


PROFILE = Profile.model_validate(ME)


def test_a_finished_letter_has_the_letterhead_the_date_and_the_sign_off(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _job(db_session)
    service = _service(session_factory, _Model([GOOD]))
    _run(service)
    text = service.render(
        job, PROFILE, "Acme Robotics", "Software Engineer Intern", dt.date(2026, 12, 5)
    )
    assert text is not None
    lines = text.splitlines()
    who = ME["personal"]
    assert lines[0] == f"{who['first_name']} {who['last_name']}" or who["first_name"] in lines[0]
    assert who["email"] in lines[1] and "December 5, 2026" in text
    assert text.index(P1) < text.index(P2) < text.index(P3)
    assert text.rstrip().endswith(lines[0])  # signed at the bottom as at the top
    header = build_header(PROFILE, "Acme Robotics", "Intern", dt.date(2026, 1, 9))
    assert header.date == "January 9, 2026"
    assert service.render(uuid.uuid4(), PROFILE, "A", "B", dt.date(2026, 12, 5)) is None
