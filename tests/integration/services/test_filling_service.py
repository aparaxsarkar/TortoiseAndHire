"""FillService: stored forms + drafted answers + a profile -> a plan per job (roadmap 3.3b).

Everything here is made up. Nothing is written by the service; these tests only read.
"""

from __future__ import annotations

import datetime as dt
import uuid
from pathlib import Path

from sqlalchemy.orm import Session

from app.drafting.questions import classify
from app.fillers import Outcome
from app.models import AnswerDraft, ApplicationForm
from app.profile import LoadedProfile
from app.profile.model import Profile
from app.schemas.forms import FormQuestion
from app.services.drafting import stored_question
from app.services.filling import FillService, reasons, summary
from tests.integration.conftest import SessionFactory
from tests.integration.services.test_drafting_service import _seed
from tests.unit.fillers.test_mapper import ME

QUESTIONS = [
    FormQuestion(key="name", label="Full name", required=True, field_types=("input_text",)),
    FormQuestion(key="email", label="Email", required=True, field_types=("input_text",)),
    FormQuestion(
        key="cards[c][field0]",
        label="What is the hardest technical challenge you've faced?",
        required=True,
        field_types=("textarea",),
    ),
    FormQuestion(
        key="cards[c][field1]",
        label="Are you legally authorized to work in the United States?",
        required=True,
        field_types=("multi_value_single_select",),
        options=("Yes", "No"),
    ),
    FormQuestion(
        key="cards[c][field2]",
        label="What is your seniority level for this role?",
        required=True,
        field_types=("input_text",),
    ),
]


def _loaded(tmp_path: Path) -> LoadedProfile:
    (tmp_path / "r").mkdir(exist_ok=True)
    for name in ("sde", "ml", "cv", "re", "m"):
        (tmp_path / "r" / f"{name}.pdf").write_bytes(b"%PDF-1.4")
    return LoadedProfile(Profile.model_validate(ME), tmp_path, (), ())


def _form(session: Session, job: uuid.UUID) -> None:
    session.add(
        ApplicationForm(
            job_id=job,
            ats="lever",
            questions=[stored_question(classify(q)) for q in QUESTIONS],
            classifier_version="v",
        )
    )
    session.flush()


def _draft(session: Session, job: uuid.UUID, **kw: object) -> None:
    values: dict[str, object] = {
        "job_id": job,
        "question_key": "cards[c][field0]",
        "label": "x",
        "kind": "essay",
        "required": True,
        "answer": "I built a Python service.",
        "status": "ok",
        "details": {},
        "resume_key": "sde",
        "draft_version": "v",
    }
    session.add(AnswerDraft(**{**values, **kw}))
    session.flush()


def test_a_plan_has_a_decision_per_question_and_uses_only_usable_drafts(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    job = _seed(db_session)
    _form(db_session, job)
    _draft(db_session, job)
    plan = FillService(_loaded(tmp_path), session_factory=session_factory).plan(job)
    assert plan is not None and plan.ats == "lever" and plan.resume_key == "sde"
    by_key = {q.key: d for q, d in zip(plan.questions, plan.decisions, strict=True)}
    assert by_key["name"].outcome is Outcome.FILL and by_key["name"].source.startswith("profile:")
    assert by_key["cards[c][field0]"].value == "I built a Python service."
    assert by_key["cards[c][field1]"].value == "Yes"
    assert by_key["cards[c][field2]"].outcome is Outcome.REVIEW
    assert [q.key for q, _ in plan.review] == ["cards[c][field2]"]


def test_a_draft_that_failed_its_fact_check_is_not_used_unless_i_edited_it(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    job = _seed(db_session)
    _form(db_session, job)
    _draft(db_session, job, status="review")
    service = FillService(_loaded(tmp_path), session_factory=session_factory)
    plan = service.plan(job)
    assert plan is not None
    d = {q.key: d for q, d in zip(plan.questions, plan.decisions, strict=True)}
    assert d["cards[c][field0]"].outcome is Outcome.REVIEW  # unusable and required

    row = db_session.query(AnswerDraft).filter_by(job_id=job).one()
    row.final_answer = "My own words."
    row.approved_at = dt.datetime.now(dt.UTC)
    db_session.flush()
    plan = service.plan(job)
    assert plan is not None
    d = {q.key: d for q, d in zip(plan.questions, plan.decisions, strict=True)}
    assert d["cards[c][field0]"].value == "My own words."


def test_the_cover_letters_name_placeholder_is_filled_in_at_plan_time(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    job = _seed(db_session)
    _form(db_session, job)
    _draft(db_session, job, answer="Thank you.\n[name]")
    plan = FillService(_loaded(tmp_path), session_factory=session_factory).plan(job)
    assert plan is not None
    got = {q.key: d for q, d in zip(plan.questions, plan.decisions, strict=True)}
    assert got["cards[c][field0]"].value.endswith("Ada Lovelace-Fixture")


def test_summary_and_reasons_report_counts_and_question_text_but_no_values(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    job = _seed(db_session)
    _form(db_session, job)
    plans = FillService(_loaded(tmp_path), session_factory=session_factory).plans(ats="lever")
    counts = summary(plans)
    assert counts["forms"] >= 1 and counts["review"] >= 1 and counts["fill"] >= 3
    text = str(reasons(plans)) + str(counts)
    assert "Lovelace-Fixture" not in text and "ada.example@mail.test" not in text
    assert any("seniority" in label for label, _, _, _ in reasons(plans))
    assert (
        FillService(_loaded(tmp_path), session_factory=session_factory).plans(ats="greenhouse")
        == []
    )
