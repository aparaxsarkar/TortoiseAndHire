"""Cover letters in the forms (roadmap 3.9b): a form with a cover letter box waits for its letter,
carries it once there is one, and never carries one that failed its checks. The file box gets the
letter printed to a PDF when the job is filled. Everything here is made up."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path

import pytest
from pypdf import PdfWriter
from sqlalchemy.orm import Session

from app.applying import PlanField
from app.cover.letter import Header, Letter
from app.db.repositories.cover import CoverRepository
from app.fillers import Outcome
from app.models import ApplicationForm
from app.services.autoapply import AutoApplyService, letter_file_name
from app.services.filling import FillService, JobPlan, plan_fields
from tests.integration.conftest import SessionFactory
from tests.integration.services.test_cover_letters import _job
from tests.integration.services.test_filling_service import _loaded

TODAY = dt.date(2026, 12, 5)


def _store(session: Session, job: object, status: str = "ok") -> None:
    CoverRepository(session).store_letter(
        job,  # type: ignore[arg-type]
        status=status,
        salutation="Dear Acme Hiring Team,",
        paragraphs=["First paragraph.", "Second paragraph.", "Third paragraph."],
        problems=[],
        claims=[],
        facts_used=[],
        rounds=1,
        cost=Decimal("0.02"),
        resume_key="sde",
        version="v",
    )
    session.flush()


def _plan(session_factory: SessionFactory, tmp_path: Path, job: object) -> JobPlan:
    service = FillService(_loaded(tmp_path), session_factory=session_factory, today=lambda: TODAY)
    plan = service.plan(job)  # type: ignore[arg-type]
    assert plan is not None
    return plan


def _cover(plan: JobPlan) -> tuple[Outcome, str, str | None]:
    [(q, d)] = [(q, d) for q, d in zip(plan.questions, plan.decisions, strict=True)
                if q.key == "cover_letter"]  # fmt: skip
    return d.outcome, d.source, d.reason


def test_a_form_waits_for_its_letter_then_carries_it(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    job = _job(db_session)
    waiting = _plan(session_factory, tmp_path, job)
    assert _cover(waiting) == (Outcome.REVIEW, "-", "waiting for its cover letter")
    assert waiting.cover is None and waiting.review

    _store(db_session, job)
    ready = _plan(session_factory, tmp_path, job)
    assert _cover(ready)[:2] == (Outcome.FILL, "cover:letter")
    header, letter = ready.cover  # type: ignore[misc]
    assert header.date == "December 5, 2026" and letter.paragraphs[0] == "First paragraph."
    [(_, decision)] = [(q, d) for q, d in zip(ready.questions, ready.decisions, strict=True)
                       if q.key == "cover_letter"]  # fmt: skip
    assert decision.value.startswith(header.name) and "Sincerely," in decision.value
    assert decision.value.rstrip().endswith(header.name)  # the sign-off is the profile's name


def test_a_letter_that_failed_its_checks_is_not_sent_and_does_not_hold_the_form(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    job = _job(db_session)
    _store(db_session, job, status="review")
    plan = _plan(session_factory, tmp_path, job)
    assert _cover(plan)[0] is Outcome.BLANK  # an optional box stays empty
    assert plan.cover is None


# --- the file box: the letter printed to a PDF ---------------------------------------------


def _pages(n: int):  # type: ignore[no-untyped-def]
    def printer(html: str, dest: Path) -> None:
        writer = PdfWriter()
        for _ in range(n):
            writer.add_blank_page(612, 792)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("wb") as handle:
            writer.write(handle)

    return printer


def _auto(printer: object, folder: Path | None) -> AutoApplyService:
    return AutoApplyService(None, None, pdf=printer, letters_dir=folder)  # type: ignore[arg-type]


COVER_FIELD = PlanField("cover_letter", "Cover Letter", "#c", "file", "cover:letter", "text")
OTHER_FIELD = PlanField("email", "Email", "#e", "text", "profile:email", "ada@mail.test")


def _job_plan(cover: bool = True) -> JobPlan:
    header = Header("Ada Fixture", ("ada@mail.test",), "December 5, 2026", "Acme", "Engineer")
    letter = Letter("Dear Acme Hiring Team,", ("One.", "Two.", "Three."))
    import uuid

    return JobPlan(uuid.uuid4(), "Acme", "Engineer", "greenhouse", "sde", (), (),
                   (header, letter) if cover else None)  # fmt: skip


def test_a_file_box_gets_the_letter_as_a_one_page_pdf_named_for_the_applicant(
    tmp_path: Path,
) -> None:
    plan = _job_plan()
    fields, lost = _auto(_pages(1), tmp_path)._with_letter_pdf(plan, [OTHER_FIELD, COVER_FIELD], ())
    assert lost == () and fields[0] == OTHER_FIELD
    path = Path(fields[1].value)
    assert path.is_file() and path.name == "Ada Fixture Cover Letter.pdf"
    assert path.parent == tmp_path / str(plan.job_id)  # one folder per job
    assert fields[1].source == "cover:letter" and fields[1].kind == "file"


@pytest.mark.parametrize("pages", [0, 2])
def test_a_letter_that_is_not_one_page_is_not_attached(tmp_path: Path, pages: int) -> None:
    plan = _job_plan()
    fields, lost = _auto(_pages(pages), tmp_path)._with_letter_pdf(plan, [COVER_FIELD], ())
    assert fields == [] and len(lost) == 1 and not lost[0].written
    assert "could not be made" in (lost[0].problem or "")
    assert not list((tmp_path / str(plan.job_id)).glob("*.pdf"))  # the bad file is removed


def test_no_printer_means_the_box_is_left_for_me_with_the_reason(tmp_path: Path) -> None:
    fields, lost = _auto(None, None)._with_letter_pdf(_job_plan(), [COVER_FIELD], ())
    assert fields == [] and "could not be made" in (lost[0].problem or "")


def test_a_text_box_keeps_the_text_and_needs_no_pdf(tmp_path: Path) -> None:
    text_box = PlanField("cover_letter", "Cover Letter", "#c", "textarea", "cover:letter", "text")
    fields, lost = _auto(None, None)._with_letter_pdf(_job_plan(), [text_box], ())
    assert fields == [text_box] and lost == ()


def test_the_file_name_never_carries_odd_characters() -> None:
    header = Header("Ada/Fixture: Jr.", (), "d", "c", "r")
    assert letter_file_name(header) == "AdaFixture Jr. Cover Letter.pdf"
    assert letter_file_name(Header("", (), "d", "c", "r")) == "Applicant Cover Letter.pdf"


def test_plan_fields_marks_a_greenhouse_cover_letter_as_a_file(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    job = _job(db_session)
    _store(db_session, job)
    plan = _plan(session_factory, tmp_path, job)
    fields, _ = plan_fields(plan)
    [box] = [f for f in fields if f.key == "cover_letter"]
    assert box.kind == "file" and box.source == "cover:letter"


def test_with_cover_letter_takes_only_forms_that_have_a_box(
    db_session: Session,
    session_factory: SessionFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.db.repositories.drafts import DraftRepository
    from app.services.apply import ApplyJob

    with_box = _job(db_session)
    _store(db_session, with_box)
    without_box = _job(db_session, cover=False)
    fill = FillService(_loaded(tmp_path), session_factory=session_factory, today=lambda: TODAY)
    monkeypatch.setattr(
        DraftRepository,
        "payloads",
        lambda self, ids, slug: dict.fromkeys(
            ids, {"absolute_url": "https://job-boards.greenhouse.io/acme/jobs/1"}
        ),
    )

    class _Worker:
        batches: list[list[ApplyJob]] = []

        def earned(self, ats: str) -> str | None:
            return "no"

        def submit_refusal(self, ats: str, *, chosen: int = 0) -> str | None:
            return None

        def run_batch(self, jobs: list[ApplyJob]) -> list[object]:
            self.batches.append(jobs)
            return [object() for _ in jobs]

    for flag, expected in ((True, {with_box}), (False, {with_box, without_box})):
        worker = _Worker()
        worker.batches = []
        auto = AutoApplyService(fill, worker, session_factory=session_factory)  # type: ignore[arg-type]
        auto.run(ats="greenhouse", limit=10, with_cover_letter=flag)
        picked = {j.job_id for batch in worker.batches for j in batch}
        assert picked >= expected and (flag is False or without_box not in picked)


def test_letters_go_first_to_the_forms_that_only_lack_their_letter(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    only_letter = _job(db_session)
    other_gap = _job(db_session)
    form = db_session.query(ApplicationForm).filter_by(job_id=other_gap).one()
    form.questions = [
        *form.questions,
        {
            "key": "q_gap", "label": "An unusual question nothing answers?", "required": True,
            "field_types": ["input_text"], "description": None, "options": [], "kind": "other",
            "max_words": None, "max_chars": None,
        },
    ]  # fmt: skip
    db_session.flush()
    fill = FillService(_loaded(tmp_path), session_factory=session_factory, today=lambda: TODAY)
    assert fill.letter_only() == [only_letter]  # the other has a second gap: a letter won't do


def test_a_greenhouse_question_that_takes_only_a_file_is_a_file_box(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    """ "Portfolio or Cover Letter" is a custom question (its own id), not the standard
    `cover_letter` one; filling text into its file input is an error."""
    job = _job(db_session)
    form = db_session.query(ApplicationForm).filter_by(job_id=job).one()
    custom = dict(form.questions[0], key="question_123", label="Portfolio or Cover Letter")
    form.questions = [custom]
    db_session.flush()
    _store(db_session, job)
    fields, _ = plan_fields(_plan(session_factory, tmp_path, job))
    [box] = [f for f in fields if f.key == "question_123"]
    assert box.kind == "file" and box.source == "cover:letter"
    assert box.selector == '[id="question_123"]'
    # the page shows the attached file's name a moment after the upload: the check waits for it
    assert box.settle > 0


def _letter_attempt(db: Session, job: object, by: str | None, written: bool = True) -> None:
    from app.db.repositories.apply_attempts import ApplyAttemptRepository

    repo = ApplyAttemptRepository(db)
    attempt = repo.create(job, ats="greenhouse", url="u", resume_key="sde")  # type: ignore[arg-type]
    attempt.fields = [{"key": "cover_letter", "source": "cover:letter", "written": written}]
    attempt.submitted_by = by
    db.flush()


def test_the_first_letter_forms_are_left_for_me_to_read_before_any_is_sent_for_me(
    db_session: Session,
    session_factory: SessionFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.db.repositories.apply_attempts import ApplyAttemptRepository
    from app.db.repositories.drafts import DraftRepository
    from app.services.apply import ApplyJob

    monkeypatch.setattr(
        DraftRepository,
        "payloads",
        lambda self, ids, slug: dict.fromkeys(
            ids, {"absolute_url": "https://job-boards.greenhouse.io/acme/jobs/1"}
        ),
    )

    class _Worker:
        def __init__(self) -> None:
            self.batches: list[list[ApplyJob]] = []

        def earned(self, ats: str) -> str | None:
            return None  # Greenhouse has earned auto-submit

        def submit_refusal(self, ats: str, *, chosen: int = 0) -> str | None:
            return None

        def run_batch(self, jobs: list[ApplyJob]) -> list[object]:
            self.batches.append(jobs)
            return [object() for _ in jobs]

    job = _job(db_session)
    _store(db_session, job)
    fill = FillService(_loaded(tmp_path), session_factory=session_factory, today=lambda: TODAY)

    def run(to_check: int) -> tuple[list[bool], int]:
        worker = _Worker()
        auto = AutoApplyService(
            fill, worker, session_factory=session_factory,  # type: ignore[arg-type]
            pdf=_pages(1), letters_dir=tmp_path / "letters", letter_forms_to_check=to_check,
        )  # fmt: skip
        got = auto.run(ats="greenhouse", limit=5, submit=True, redo=False)
        return [j.submit for b in worker.batches for j in b], got.held_for_letter

    assert run(0) == ([True], 0)  # no check asked for: it goes
    assert run(2) == ([False], 1)  # nothing of mine checked yet: left for me
    for _ in range(2):  # I submitted two letter forms myself
        _letter_attempt(db_session, _job(db_session), "me")
    _letter_attempt(db_session, _job(db_session), "auto")  # (not mine: does not count)
    _letter_attempt(db_session, _job(db_session), "me", written=False)  # (no letter went in)
    assert ApplyAttemptRepository(db_session).letter_forms_submitted_by_me() == 2
    assert run(2) == ([True], 0)  # I have checked two: this one goes


def test_ready_lists_the_complete_forms_that_carry_a_letter_in_order(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    with_letter, without_letter = _job(db_session), _job(db_session)
    _store(db_session, with_letter)
    fill = FillService(_loaded(tmp_path), session_factory=session_factory, today=lambda: TODAY)
    assert fill.ready(10) == [with_letter]  # the other one still waits for its letter
    assert without_letter in fill.letter_only() and fill.ready(0) == []
