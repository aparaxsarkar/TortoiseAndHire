"""The cover letter service against a real database and a scripted model (roadmap 3.9).
Everything here is made up."""

from __future__ import annotations

import datetime as dt
import json
import uuid
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.cover.prompts import RESEARCH_VERSION
from app.cover.templates import EXAMPLE
from app.db.repositories.cover import CoverRepository
from app.llm import Caps, LLMClient, LLMRequest, Outcome, ProviderResult, Purpose, Usage
from app.llm.fake import FakeProvider, InMemoryLedger
from app.llm.types import Citation, Segment
from app.models import (
    ApplicationForm,
    ApplicationPacket,
    CompanyResearch,
    CoverLetter,
    Job,
)
from app.profile.model import Profile
from app.profile.resume_text import RedactedResume
from app.services.cover_letters import CoverLetterService, CoverReport, build_header
from tests.integration.conftest import SessionFactory
from tests.integration.services.test_drafting_service import DESCRIPTION, _seed
from tests.unit.fillers.test_mapper import ME

RESUME = "EXPERIENCE\nInitech - Intern\n- Java and Spring Boot API in Docker on Linux, with Python."
NOTES = "I genuinely like systems that keep working when something upstream breaks."
EVIDENCE = "Acme Robotics designs, builds and operates its own warehouse robots on Atlas OS."
HIT = Citation("https://acme.example/about", "About Acme", EVIDENCE)
GOOD = {
    "family": "domain",
    "respect": "its own warehouse robots",
    "respect_source": "research",
    "respect_quote": EVIDENCE,
    "sector": "logistics",
    "product": "",
}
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


class _Model:
    """A scripted model: what the web found, and the blanks it fills, in order."""

    def __init__(self, fills: list[dict[str, str]], found: list[Segment] | None = None) -> None:
        self.fills = list(fills)
        self.found = [Segment("Acme builds warehouse robots.", (HIT,))] if found is None else found
        self.calls: list[LLMRequest] = []

    def __call__(self, request: LLMRequest) -> ProviderResult:
        self.calls.append(request)
        if request.purpose is Purpose.RESEARCH:
            usage = Usage(input_tokens=3_000, output_tokens=300, web_searches=2)
            return ProviderResult(
                Outcome.OK, "".join(s.text for s in self.found), request.model, "end_turn", usage,
                segments=tuple(self.found),
            )  # fmt: skip
        usage = Usage(input_tokens=1_500, output_tokens=150)
        return ProviderResult(
            Outcome.OK, json.dumps(self.fills.pop(0)), request.model, "end_turn", usage
        )

    def of(self, purpose: Purpose) -> list[LLMRequest]:
        return [c for c in self.calls if c.purpose is purpose]


def _service(
    session_factory: SessionFactory, model: _Model, daily: str = "100"
) -> CoverLetterService:
    caps = Caps(Decimal(daily), Decimal("1000"))
    client = LLMClient(FakeProvider(answer=model), InMemoryLedger(), caps)
    resumes = {
        "sde": RedactedResume(RESUME, 2, (), ()),
        "ml": RedactedResume(RESUME, 2, (), ()),
        "cv": RedactedResume("", 0, (), ("x",)),
    }
    return CoverLetterService(
        resumes,
        client,
        EXAMPLE,
        notes=RedactedResume(NOTES, 1, (), ()),
        session_factory=session_factory,
    )


def _job(
    db: Session, *, cover: bool = True, resume: str = "sde", title: str | None = None
) -> uuid.UUID:
    job = _seed(db)
    questions = [COVER_Q] if cover else [dict(COVER_Q, key="why", kind="essay")]
    db.add(
        ApplicationForm(job_id=job, ats="greenhouse", questions=questions, classifier_version="v")
    )
    packet = ApplicationPacket.__table__
    db.execute(packet.update().where(packet.c.job_id == job).values(resume_key=resume))
    found = db.get(Job, job)
    assert found is not None
    found.description_text = DESCRIPTION + "\nAcme builds warehouse robots."
    if title:
        found.title = title
    db.flush()
    return job


def _row(db: Session, job: uuid.UUID) -> CoverLetter:
    row = db.scalars(select(CoverLetter).where(CoverLetter.job_id == job)).one()
    db.refresh(row)
    return row


def _run(service: CoverLetterService, limit: int = 10) -> CoverReport:
    return service.run(limit=limit)


def test_a_letter_is_researched_filled_checked_composed_and_stored(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _job(db_session)
    model = _Model([GOOD])
    service = _service(session_factory, model)
    report = _run(service)
    assert report.counts == {"ok": 1} and report.searches == 2 and report.cost_usd > 0
    row = _row(db_session, job)
    assert row.status == "ok" and row.version == service.version and row.problems == []
    assert row.salutation.startswith("Dear ") and row.salutation.endswith("Hiring Team,")
    p1, p2, p3 = row.paragraphs
    assert "has done with its own warehouse robots" in p1
    assert "Work in logistics is critical" in p1 and "things that actually matter" in p1
    assert "Initech" in p2 and "Fixture Labs" not in p2  # an SDE role: the internship
    assert "Python" in p2 and "Docker" in p2  # the tools the resume and the job text share
    assert "I hope to hear" in p3
    assert len(model.of(Purpose.RESEARCH)) == len(model.of(Purpose.COVER)) == 1
    research = db_session.scalars(select(CompanyResearch)).one()
    assert research.status == "ok" and research.facts[0]["evidence"] == EVIDENCE
    assert row.facts_used == [0] and row.claims[0]["sector"] == "logistics"


def test_an_ml_role_gets_the_ml_internship_not_the_software_one(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _job(db_session, resume="ml")
    _run(_service(session_factory, _Model([GOOD])))
    p2 = _row(db_session, job).paragraphs[1]
    assert "Fixture Labs" in p2 and "LoRA" in p2 and "Initech" not in p2


def test_a_blank_the_pages_do_not_back_is_asked_for_again_with_what_was_wrong(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _job(db_session)
    invented = {**GOOD, "respect_quote": "Acme Robotics was founded on Mars by a team of eleven."}
    model = _Model([invented, GOOD])
    assert _run(_service(session_factory, model)).counts == {"ok": 1}
    first, second = model.of(Purpose.COVER)
    assert "previous answer" not in first.prompt
    assert "respect_quote must be copied exactly" in second.prompt
    assert _row(db_session, job).rounds == 2


def test_a_stock_word_in_a_blank_is_caught_after_the_letter_is_composed(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _job(db_session)
    stock = {**GOOD, "sector": "exciting logistics"}
    model = _Model([stock, GOOD])
    assert _run(_service(session_factory, model)).counts == {"ok": 1}
    assert "stock words" in model.of(Purpose.COVER)[1].prompt
    assert "exciting" not in " ".join(_row(db_session, job).paragraphs)


def test_blanks_that_keep_failing_leave_a_letter_for_review_that_is_never_used(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _job(db_session)
    bad = {**GOOD, "sector": ""}  # (a bad respect phrase alone is dropped on the last try)
    assert _run(_service(session_factory, _Model([bad, bad, bad]))).counts == {"review": 1}
    row = _row(db_session, job)
    assert row.status == "review" and row.rounds == 3 and row.paragraphs == []
    with session_factory() as session:
        assert CoverRepository(session).usable() == {}  # a review letter is not sent


def test_the_hook_may_come_from_the_job_text_when_the_web_had_nothing(
    db_session: Session, session_factory: SessionFactory
) -> None:
    _job(db_session)
    posting = {
        **GOOD,
        "respect_source": "posting",
        "respect_quote": "Acme builds warehouse robots.",
        "respect": "warehouse robots",
    }
    model = _Model([posting], found=[Segment("No pages were found.", ())])
    assert _run(_service(session_factory, model)).counts == {"ok": 1}
    assert db_session.scalars(select(CompanyResearch)).one().status == "thin"
    assert "use the job text only" in model.of(Purpose.COVER)[0].prompt


def test_a_field_already_worked_in_is_not_a_new_challenge(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _job(db_session)
    energy = {**GOOD, "sector": "energy"}
    _run(_service(session_factory, _Model([energy])))
    p1 = _row(db_session, job).paragraphs[0]
    assert "already worked in energy, at Initech" in p1 and "next challenge" not in p1


def test_a_company_that_makes_everyday_things_gets_the_things_people_use_line(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _job(db_session)
    everyday = {**GOOD, "family": "everyday", "sector": "retail"}
    _run(_service(session_factory, _Model([everyday])))
    p1 = _row(db_session, job).paragraphs[0]
    assert "things that people actually use" in p1 and "critical" not in p1
    assert "energy" not in p1 and "education" not in p1


def test_a_technology_company_gets_the_story_about_the_technology(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _job(db_session)
    tech = {**GOOD, "family": "tech", "sector": "developer tools", "product": "Atlas OS"}
    _run(_service(session_factory, _Model([tech])))
    p1 = _row(db_session, job).paragraphs[0]
    assert "brainstorm new ideas" in p1 and "Acme" in p1  # about the technology, not past fields
    assert "energy" not in p1 and "education" not in p1


def test_a_posting_under_a_program_names_the_real_employer(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _job(db_session, title="Acme Robotics: Platform Engineering - Co-Op")
    _run(_service(session_factory, _Model([GOOD])))
    assert _row(db_session, job).salutation == "Dear Acme Robotics Hiring Team,"


def test_one_companys_research_serves_all_its_jobs(
    db_session: Session, session_factory: SessionFactory
) -> None:
    first, second = _job(db_session), _job(db_session, title="Platform Engineer Intern")
    a, b = db_session.get(Job, first), db_session.get(Job, second)
    assert a is not None and b is not None
    b.company_id = a.company_id
    db_session.flush()
    model = _Model([GOOD, GOOD])
    assert _run(_service(session_factory, model)).counts == {"ok": 2}
    # the web is asked once for the company; each job's blanks are its own (the phrase fits it)
    assert len(model.of(Purpose.RESEARCH)) == 1 and len(model.of(Purpose.COVER)) == 2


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
    assert len(model.of(Purpose.RESEARCH)) == 2 and row.version == RESEARCH_VERSION


def test_the_model_never_sees_the_applicant_their_resume_or_their_notes(
    db_session: Session, session_factory: SessionFactory
) -> None:
    _job(db_session)
    model = _Model([GOOD])
    _run(_service(session_factory, model))
    seen = " ".join(f"{c.system} {c.prompt}" for c in model.calls)
    who = ME["personal"]
    for private in (
        who["email"], who["phone"], who["first_name"], who["last_name"],  # who they are
        "Initech", "Spring Boot", "keep working when something upstream",  # resume, notes
    ):  # fmt: skip
        assert private not in seen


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
    _run(_service(session_factory, _Model([GOOD])))
    row = _row(db_session, job)
    row.final_paragraphs = ["mine one", "mine two", "mine three"]
    db_session.flush()
    with session_factory() as session:
        stored = CoverRepository(session).store_letter(
            job, status="ok", salutation="Dear X,", paragraphs=["a", "b", "c"], problems=[],
            claims=[], facts_used=[], rounds=1, cost=Decimal(0), resume_key="sde", version="new",
        )  # fmt: skip
        assert stored is False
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
    assert who["first_name"] in lines[0] and who["email"] in lines[1]
    assert "December 5, 2026" in text and "Re: Software Engineer Intern" in text
    assert text.rstrip().endswith(lines[0])  # signed at the bottom as at the top
    row = _row(db_session, job)
    assert (
        text.index(row.paragraphs[0])
        < text.index(row.paragraphs[1])
        < text.index(row.paragraphs[2])
    )
    header = build_header(PROFILE, "Acme", "Intern (Summer 2027)", dt.date(2026, 1, 9))
    assert header.date == "January 9, 2026" and header.role == "Intern"
    assert service.render(uuid.uuid4(), PROFILE, "A", "B", dt.date(2026, 12, 5)) is None


def test_jobs_named_first_are_written_first(
    db_session: Session, session_factory: SessionFactory
) -> None:
    first_in_rank = _job(db_session)
    second_in_rank = _job(db_session)
    service = _service(session_factory, _Model([GOOD, GOOD]))
    report = service.run(limit=1, first=[second_in_rank])
    assert report.job_ids == [second_in_rank]  # the budget went to the one named first
    assert first_in_rank not in report.job_ids


def test_the_letterhead_carries_the_portfolio_link_when_there_is_one() -> None:
    plain = build_header(PROFILE, "Acme", "Intern", dt.date(2026, 1, 9))
    assert not any("portfolio" in c for c in plain.contact)
    links = {**ME["links"], "portfolio": "https://www.portfolio.example/ada/"}
    with_site = Profile.model_validate({**ME, "links": links})
    header = build_header(with_site, "Acme", "Intern", dt.date(2026, 1, 9))
    assert header.contact[-1] == "portfolio.example/ada"  # last, without the scheme and "www."


def test_a_company_with_nothing_concrete_found_is_only_named_in_its_letter(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _job(db_session)
    blank = {**GOOD, "respect": "", "respect_source": "none", "respect_quote": ""}
    report = _run(_service(session_factory, _Model([blank])))
    assert report.counts == {"ok": 1}
    p1, _, p3 = _row(db_session, job).paragraphs
    assert "What Acme" not in p1 and "what interests me about working at Acme" in p1
    assert "discuss this role at Acme further" in p3


def test_a_respect_phrase_the_pages_never_back_is_dropped_on_the_last_try(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _job(db_session)
    bad = {**GOOD, "respect_quote": "nothing like the pages at all, none of it"}
    model = _Model([bad, bad, bad])
    assert _run(_service(session_factory, model)).counts == {"ok": 1}
    row = _row(db_session, job)
    assert row.rounds == 3 and "What Acme" not in row.paragraphs[0]
    assert "what interests me about working at Acme" in row.paragraphs[0]  # only named


def test_a_company_in_education_gets_the_education_experience_whatever_its_kind(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _job(db_session)
    school = {**GOOD, "family": "everyday", "sector": "education"}
    _run(_service(session_factory, _Model([school])))
    p1 = _row(db_session, job).paragraphs[0]
    assert "I have already worked in education, as a lecturer at Springfield College" in p1
    assert "curious to learn" in p1 and "stress testing" not in p1


def test_only_the_named_jobs_stale_letters_are_redone(
    db_session: Session, session_factory: SessionFactory
) -> None:
    about_to_fill, not_yet = _job(db_session), _job(db_session)
    repo = CoverRepository(db_session)
    for job in (about_to_fill, not_yet):  # both have a letter written to an older wording
        repo.store_letter(
            job, status="ok", salutation="Dear A,", paragraphs=["old", "old", "old"], problems=[],
            claims=[], facts_used=[], rounds=1, cost=Decimal("0"), resume_key="sde", version="old",
        )  # fmt: skip
    db_session.flush()
    service = _service(session_factory, _Model([GOOD, GOOD]))
    report = service.run(limit=10, redraft=True, only=[about_to_fill])
    assert report.job_ids == [about_to_fill]  # a letter is redone when a form is about to use it
    assert _row(db_session, about_to_fill).paragraphs[0] != "old"
    assert _row(db_session, not_yet).paragraphs == ["old", "old", "old"]  # left as it was
