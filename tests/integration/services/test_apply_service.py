"""ApplyService against a real database and a fake browser (roadmap 3.1). All made up."""

from __future__ import annotations

import datetime as dt
import json
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.applying import AttemptStatus, FieldKind, HumanCheckPolicy, PlanField
from app.models import Application, ApplyAttempt
from app.services.apply import ApplyError, ApplyJob, ApplyService
from tests.integration.conftest import SessionFactory
from tests.integration.services.test_review_service import _job
from tests.unit.applying.fakes import FakeBrowser, FakeNotifier, FakePage

NOW = dt.datetime(2026, 12, 2, 12, 0, tzinfo=dt.UTC)
SECRET = "ada.example.secret@mail.test"


def _f(key: str, selector: str, value: str, kind: FieldKind = "text") -> PlanField:
    return PlanField(key, key.title(), selector, kind, f"profile:{key}", value)


PLAN = [_f("email", "#email", SECRET), _f("why", "#why", "Because robots exist.", "textarea")]


def _service(session_factory: SessionFactory, tmp_path: Path, browser: FakeBrowser) -> ApplyService:
    return ApplyService(
        lambda: browser, private_dir=tmp_path, session_factory=session_factory, clock=lambda: NOW
    )


def _row(db_session: Session, attempt_id: uuid.UUID) -> ApplyAttempt:
    row = db_session.get(ApplyAttempt, attempt_id, populate_existing=True)
    assert row is not None
    return row


def test_an_attempt_that_verifies_every_field_is_filled_and_fully_logged(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    job = _job(db_session, fit=90, age_days=0)
    browser = FakeBrowser()
    service = _service(session_factory, tmp_path, browser)
    result = service.run(job, ats="fixture", url="file:///form.html", plan=PLAN, resume_key="sde")

    assert result.status is AttemptStatus.FILLED and result.error is None
    assert [(a.key, a.verified) for a in result.fields] == [("email", True), ("why", True)]
    assert browser.page.visited == ["file:///form.html"] and browser.page.closed
    row = _row(db_session, result.id)
    assert (row.status, row.ats, row.resume_key, row.job_id) == ("filled", "fixture", "sde", job)
    assert row.finished_at == NOW and row.url == "file:///form.html"
    assert [f["key"] for f in row.fields] == ["email", "why"]
    # the screenshots are files under the private folder, named in the row
    assert row.screenshots == [f"apply/{row.id}/01-loaded.png", f"apply/{row.id}/02-filled.png"]
    assert all((tmp_path / name).read_bytes().startswith(b"\x89PNG") for name in row.screenshots)
    assert ((tmp_path / "apply" / str(row.id)).stat().st_mode & 0o777) == 0o700
    # nothing the page was given is in the log
    assert SECRET not in json.dumps(row.fields) and "Because robots" not in json.dumps(row.fields)
    assert service.attempts(job)[0].id == result.id and service.counts() == {"filled": 1}


def test_a_field_that_does_not_read_back_right_sends_the_attempt_to_review(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    job = _job(db_session, fit=90, age_days=0)
    page = FakePage(mangled={"#why": "something else"})
    result = _service(session_factory, tmp_path, FakeBrowser(page)).run(
        job, ats="fixture", url="u", plan=PLAN
    )
    assert result.status is AttemptStatus.NEEDS_REVIEW
    assert {a.key: a.problem for a in result.fields} == {"email": None, "why": "read back differs"}
    assert _row(db_session, result.id).status == "needs_review"


def test_an_empty_plan_means_nothing_was_mapped_so_it_needs_review(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    job = _job(db_session, fit=90, age_days=0)
    result = _service(session_factory, tmp_path, FakeBrowser()).run(
        job, ats="fixture", url="u", plan=[]
    )
    assert result.status is AttemptStatus.NEEDS_REVIEW and result.fields == ()


def test_a_browser_that_fails_is_a_failed_attempt_not_a_crash(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    job = _job(db_session, fit=90, age_days=0)
    down = _service(session_factory, tmp_path, FakeBrowser(broken=True)).run(
        job, ats="fixture", url="u", plan=PLAN
    )
    assert down.status is AttemptStatus.FAILED
    assert down.error == "ConnectionError: Chrome isn't running" and down.screenshots == ()
    page = FakePage(broken_goto=True)
    gone = _service(session_factory, tmp_path, FakeBrowser(page)).run(
        job, ats="fixture", url="https://gone.example", plan=PLAN
    )
    assert gone.status is AttemptStatus.FAILED and "ERR_NAME_NOT_RESOLVED" in str(gone.error)
    assert page.closed  # the tab is closed even when loading failed
    row = _row(db_session, gone.id)
    assert row.status == "failed" and row.finished_at == NOW and row.fields == []
    assert _service(session_factory, tmp_path, FakeBrowser()).counts() == {"failed": 2}


def test_an_unknown_job_is_refused_before_anything_opens(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    browser = FakeBrowser()
    with pytest.raises(ApplyError, match="no such job"):
        _service(session_factory, tmp_path, browser).run(uuid.uuid4(), ats="x", url="u", plan=PLAN)
    assert browser.opened == 0


def test_only_a_submission_marks_the_job_applied_and_only_through_autoapply(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    job = _job(db_session, fit=90, age_days=0)
    service = _service(session_factory, tmp_path, FakeBrowser())
    result = service.run(job, ats="fixture", url="u", plan=PLAN)
    assert db_session.scalars(select(Application).where(Application.job_id == job)).first() is None
    service.record_submission(result.id)

    row = _row(db_session, result.id)
    assert row.status == "submitted" and row.error is None
    app = db_session.scalars(select(Application).where(Application.job_id == job)).one()
    assert app.applied and app.applied_at is not None
    assert (app.updated_via, app.revision) == ("autoapply", 1)
    with pytest.raises(ApplyError, match="a submitted attempt can't become submitted"):
        service.record_submission(result.id)  # once is enough: no second write


def test_a_failed_attempt_cannot_be_recorded_as_submitted(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    job = _job(db_session, fit=90, age_days=0)
    service = _service(session_factory, tmp_path, FakeBrowser(broken=True))
    failed = service.run(job, ats="fixture", url="u", plan=PLAN)
    with pytest.raises(ApplyError, match="a failed attempt can't become submitted"):
        service.record_submission(failed.id)
    with pytest.raises(ApplyError, match="no such attempt"):
        service.record_submission(uuid.uuid4())
    assert db_session.scalars(select(Application).where(Application.job_id == job)).first() is None


BFRAME = "https://www.google.com/recaptcha/api2/bframe?hl=en&k=KEY"


def test_a_batch_carries_on_past_a_human_check_and_records_each_outcome(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    stuck, free = _job(db_session, fit=90, age_days=0), _job(db_session, fit=80, age_days=0)
    pages = [FakePage(blocked=BFRAME), FakePage()]
    notes = FakeNotifier()
    clock = {"now": 0.0}

    def sleep(seconds: float) -> None:
        clock["now"] += seconds  # nobody solves the check

    service = ApplyService(
        lambda: FakeBrowser(pages=pages),
        private_dir=tmp_path,
        session_factory=session_factory,
        clock=lambda: NOW,
        notifier=notes,
        human_check=HumanCheckPolicy(wait=3.0, poll=1.0),
        sleep=sleep,
    )
    first, second = service.run_batch(
        [
            ApplyJob(stuck, "fixture", "file:///a.html", PLAN),
            ApplyJob(free, "fixture", "file:///b.html", PLAN),
        ]
    )
    assert (first.status, second.status) == (AttemptStatus.NEEDS_REVIEW, AttemptStatus.FILLED)
    assert first.error == "human_check: recaptcha" and second.error is None
    rows = {r.job_id: r for r in db_session.scalars(select(ApplyAttempt)).all()}
    assert (rows[stuck].status, rows[stuck].error) == ("needs_review", "human_check: recaptcha")
    assert rows[free].status == "filled" and rows[free].finished_at == NOW
    assert len(notes.sent) == 1 and "recaptcha" in notes.sent[0][1]
    assert not pages[0].closed and pages[1].closed  # the waiting tab is left for me


def test_a_batch_with_an_unknown_job_records_nothing(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    real = _job(db_session, fit=90, age_days=0)
    service = _service(session_factory, tmp_path, FakeBrowser())
    with pytest.raises(ApplyError):
        service.run_batch(
            [
                ApplyJob(real, "fixture", "file:///a.html", PLAN),
                ApplyJob(uuid.uuid4(), "x", "u", PLAN),
            ]
        )
    assert db_session.scalars(select(ApplyAttempt)).all() == []


def test_an_unreachable_chrome_fails_every_job_in_the_batch(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    a, b = _job(db_session, fit=90, age_days=0), _job(db_session, fit=80, age_days=0)

    def no_chrome() -> FakeBrowser:
        raise ConnectionError("Chrome isn't running")

    service = ApplyService(no_chrome, private_dir=tmp_path, session_factory=session_factory)
    results = service.run_batch([ApplyJob(a, "x", "u", PLAN), ApplyJob(b, "x", "u", PLAN)])
    assert [r.status for r in results] == [AttemptStatus.FAILED, AttemptStatus.FAILED]
    assert all("ConnectionError" in (r.error or "") for r in results)


def test_attempts_waiting_on_me_say_why_without_a_value(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    stuck, mangled, fine = (_job(db_session, fit=f, age_days=0) for f in (90, 80, 70))
    pages = [FakePage(blocked=BFRAME), FakePage(mangled={"#email": "other@mail.test"}), FakePage()]
    service = ApplyService(
        lambda: FakeBrowser(pages=pages),
        private_dir=tmp_path,
        session_factory=session_factory,
        human_check=HumanCheckPolicy(wait=1.0, poll=1.0),
        sleep=lambda s: None,
    )
    service.run_batch(
        [
            ApplyJob(j, "fixture", f"file:///{n}.html", PLAN)
            for j, n in ((stuck, "a"), (mangled, "b"), (fine, "c"))
        ]
    )
    waiting = {w.job_id: w for w in service.waiting_on_me()}
    assert set(waiting) == {stuck, mangled}  # the filled one isn't waiting on me
    assert waiting[stuck].reason == "human_check: recaptcha"
    assert waiting[mangled].reason == "didn't verify: email"
    assert waiting[stuck].url == "file:///a.html" and " - " in waiting[stuck].label
    assert SECRET not in str(list(waiting.values()))
