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
from app.applying.submission import SubmitPolicy
from app.db.repositories.workday_queue import CLEARED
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


def _service(
    session_factory: SessionFactory,
    tmp_path: Path,
    browser: FakeBrowser,
    policy: SubmitPolicy | None = None,
) -> ApplyService:
    return ApplyService(
        lambda: browser,
        private_dir=tmp_path,
        session_factory=session_factory,
        clock=lambda: NOW,
        submit_policy=policy,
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
    assert waiting[mangled].reason == "not verified: Email (read back differs)"
    assert waiting[stuck].url == "file:///a.html" and " - " in waiting[stuck].label
    assert SECRET not in str(list(waiting.values()))


# --- submitting (roadmap 3.6) -------------------------------------------------------------


def _filled(service: ApplyService, job: uuid.UUID, ats: str = "lever", **kw: bool) -> uuid.UUID:
    return service.run_batch([ApplyJob(job, ats, "file:///f.html", PLAN, "sde", **kw)])[0].id


def test_a_form_i_submit_as_filled_counts_clean_one_i_had_to_fix_counts_edited(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    service = _service(session_factory, tmp_path, FakeBrowser(FakePage()))
    clean_job = _job(db_session, fit=90, age_days=0)
    clean = _filled(service, clean_job)
    assert service.record_submission(clean) == "clean"
    fixed_job = _job(db_session, fit=90, age_days=0)
    stuck = _service(session_factory, tmp_path, FakeBrowser(FakePage(mangled={"#email": "x"})))
    waiting = _filled(stuck, fixed_job)  # a field didn't verify: needs me
    assert service.record_submission(waiting) == "edited"
    row = _row(db_session, clean)
    assert (row.submitted_by, row.verdict, row.submitted_at) == ("me", "clean", NOW)
    assert service.clean_runs() == {"lever": 1}  # only the clean one counts
    service.flag_wrong(clean_job)  # a field was wrong although it verified
    assert service.clean_runs() == {}
    with pytest.raises(ApplyError, match="no submitted attempt"):
        service.flag_wrong(_job(db_session, fit=90, age_days=0))


def test_the_tabs_i_submitted_are_found_by_their_name_and_captured(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    pages = [FakePage(), FakePage()]
    browser = FakeBrowser(pages=pages)
    service = ApplyService(
        lambda: browser,
        private_dir=tmp_path,
        session_factory=session_factory,
        clock=lambda: NOW,
        leave_open=True,  # fill-and-stop: the tabs wait for me
    )
    jobs = [_job(db_session, fit=90, age_days=0) for _ in range(2)]
    ids = [r.id for r in service.run_batch([ApplyJob(j, "lever", "u", PLAN, "sde") for j in jobs])]
    assert [p.tag for p in pages] == [f"tah:{i}" for i in ids]  # each tab says whose it is
    assert service.collect_confirmations() == []  # nobody pressed Submit yet
    pages[0].submitted, pages[0].confirms = 1, True  # I submitted the first one
    [done] = service.collect_confirmations()
    assert done.attempt_id == ids[0] and done.verdict == "clean" and pages[0].closed
    assert (tmp_path / done.screenshot).exists()
    assert (
        _row(db_session, ids[0]).status == "submitted"
        and _row(db_session, ids[1]).status == "filled"
    )
    app = db_session.scalars(select(Application).where(Application.job_id == jobs[0])).one()
    assert app.applied and not pages[1].closed
    assert service.collect_confirmations() == []  # captured once, not twice


def test_auto_submit_waits_for_the_clean_runs_then_obeys_the_day_cap(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    service = _service(
        session_factory,
        tmp_path,
        FakeBrowser(FakePage(confirms=True)),
        SubmitPolicy(daily_cap=10),
    )
    assert "0 of 20" in (service.earned("lever") or "")
    assert "0 of 20" in (service.submit_refusal("lever") or "")
    for _ in range(20):  # twenty clean runs of mine on other jobs
        other = _job(db_session, fit=90, age_days=0)
        service.record_submission(_filled(service, other))
    assert service.earned("lever") is None
    assert service.earned("greenhouse")  # earned per ATS: Lever's runs don't count there
    # 20 submitted today: the daily cap of 10 is passed
    assert "cap of 10" in (service.submit_refusal("lever") or "")
    assert "cap of 10" in (service.submit_refusal("lever", chosen=3) or "")


def test_a_job_submitted_by_the_worker_is_recorded_with_its_confirmation(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    page = FakePage(confirms=True)
    service = _service(session_factory, tmp_path, FakeBrowser(page))
    job = _job(db_session, fit=90, age_days=0)
    attempt = _filled(service, job, submit=True)
    row = _row(db_session, attempt)
    assert (row.status, row.submitted_by, row.verdict) == ("submitted", "auto", None)
    assert row.confirmation and (tmp_path / row.confirmation).exists()
    assert service.clean_runs() == {}  # an automatic submission is never counted as a clean run
    app = db_session.scalars(select(Application).where(Application.job_id == job)).one()
    assert app.applied and app.updated_via == "autoapply"


def test_an_auto_submit_run_is_refused_outright_until_the_ats_has_earned_it(
    session_factory: SessionFactory, tmp_path: Path
) -> None:
    from typing import Any, cast

    from app.services.apply import SubmitRefused
    from app.services.autoapply import AutoApplyService

    service = _service(session_factory, tmp_path, FakeBrowser())
    auto = AutoApplyService(cast(Any, None), service, session_factory=session_factory)
    with pytest.raises(SubmitRefused, match="ashby: 0 of 20 clean runs"):
        auto.run(ats="ashby", submit=True)  # refused before any plan is even looked at


def test_open_forms_are_the_filled_ones_still_waiting_for_my_submit(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    service, _ = _open_tabs(session_factory, tmp_path, 1, db_session)
    assert service.open_forms(48) == 0
    attempt = _filled(service, _job(db_session, fit=90, age_days=0))
    assert service.open_forms(48) == 1  # its tab is open in Chrome
    service.record_submission(attempt)  # I pressed Submit: no longer waiting
    assert service.open_forms(48) == 0


def test_a_form_whose_tab_i_closed_is_not_counted_as_waiting(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    service, pages = _open_tabs(session_factory, tmp_path, 1, db_session)
    _filled(service, _job(db_session, fit=90, age_days=0))
    pages[0].closed = True  # I closed the tab without submitting
    assert service.open_forms(48) == 0
    broken = _service(session_factory, tmp_path, FakeBrowser(broken=True))
    assert broken.open_forms(48) == 1  # no browser: the database's filled forms, as before


def test_a_form_i_closed_without_submitting_is_skipped_for_good(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    from app.db.repositories.review import ReviewRepository
    from app.services.apply import ApplyError

    service, _ = _open_tabs(session_factory, tmp_path, 2, db_session)
    job = _job(db_session, fit=90, age_days=0)
    waiting = _filled(service, job)
    sent_job = _job(db_session, fit=90, age_days=0)
    sent = _filled(service, sent_job)
    service.record_submission(sent)
    assert service.open_forms(48) == 1

    assert service.skip_job(job, reason="a networks role, not software") == 1
    assert _row(db_session, waiting).status == "skipped"
    assert service.open_forms(48) == 0  # no longer a form waiting for my Submit
    skip = ReviewRepository(db_session)
    assert job in {row.job_id for row in skip.skipped(
        now=NOW, points_per_day=5.0, limit=50
    )}  # fmt: skip

    # a job I did submit keeps its submission: skipping it settles nothing
    assert service.skip_job(sent_job) == 0
    assert _row(db_session, sent).status == "submitted"
    with pytest.raises(ApplyError, match="no such job"):
        service.skip_job(uuid.uuid4())


def _open_tabs(session_factory: SessionFactory, tmp_path: Path, n: int, db_session: Session):  # type: ignore[no-untyped-def]
    pages = [FakePage() for _ in range(n)]
    browser = FakeBrowser(pages=pages)
    service = ApplyService(
        lambda: browser, private_dir=tmp_path, session_factory=session_factory,
        clock=lambda: NOW, leave_open=True,
    )  # fmt: skip
    return service, pages


def test_a_tab_whose_attempt_had_failed_but_i_submitted_is_still_my_submission(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    service, pages = _open_tabs(session_factory, tmp_path, 1, db_session)
    job = _job(db_session, fit=90, age_days=0)
    [attempt] = [r.id for r in service.run_batch([ApplyJob(job, "ashby", "u", PLAN, "sde")])]
    _row(db_session, attempt).status = "failed"  # the worker could not press Submit
    db_session.commit()
    pages[0].submitted, pages[0].confirms = 1, True  # ... and I did
    [done] = service.collect_confirmations()
    assert done.kind == "submitted" and done.verdict == "edited" and pages[0].closed
    db_session.expire_all()
    assert _row(db_session, attempt).status == "submitted"


def test_a_tab_for_a_job_that_had_already_gone_out_is_a_duplicate_reported_and_closed(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    service, pages = _open_tabs(session_factory, tmp_path, 2, db_session)
    job = _job(db_session, fit=90, age_days=0)
    old = service.run_batch([ApplyJob(job, "ashby", "u", PLAN, "sde")])[0].id
    _row(db_session, old).status = "failed"  # the first run could not press Submit
    db_session.commit()
    other, _ = _open_tabs(session_factory, tmp_path, 1, db_session)  # (a run in another window)
    new = other.run_batch([ApplyJob(job, "ashby", "u", PLAN, "sde")])[0].id
    assert service.record_submission(new) == "clean"  # the next run's form went out
    pages[0].submitted, pages[0].confirms = 1, True  # and then I submitted the old tab too
    [dup] = service.collect_confirmations()
    assert (dup.kind, dup.attempt_id, dup.already_by) == ("duplicate", old, "me")
    assert pages[0].closed and dup.screenshot == ""
    db_session.expire_all()
    row = _row(db_session, old)
    assert row.status == "failed" and "duplicate" in (row.error or "")
    assert service.clean_runs() == {"ashby": 1}  # the duplicate counts for nothing


def test_filling_a_job_again_closes_its_earlier_tab(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    service, pages = _open_tabs(session_factory, tmp_path, 2, db_session)
    job = _job(db_session, fit=90, age_days=0)
    service.run_batch([ApplyJob(job, "ashby", "u", PLAN, "sde")])
    assert not pages[0].closed
    service.run_batch([ApplyJob(job, "ashby", "u", PLAN, "sde")])  # the same job, filled again
    assert pages[0].closed and not pages[1].closed  # only the new copy is left to submit


def test_a_posting_that_is_gone_closes_the_job_instead_of_waiting_for_me(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    from app.models import Job

    page = FakePage(text="Job not found")
    service = _service(session_factory, tmp_path, FakeBrowser(page))
    job = _job(db_session, fit=90, age_days=0)
    [result] = service.run_batch([ApplyJob(job, "ashby", "file:///gone.html", PLAN, "sde")])
    assert result.status is AttemptStatus.FAILED and (result.error or "").startswith("posting_gone")
    db_session.expire_all()
    assert db_session.get(Job, job).status == "closed"


class _Receipts:
    """A made-up Workday mailbox: the subjects it lists."""

    def __init__(self, *subjects: str) -> None:
        from app.applying.mail import MailRow

        self.rows = [MailRow(f"k{i}", "acme@myworkday.com", s) for i, s in enumerate(subjects)]

    def recent(self):  # type: ignore[no-untyped-def]
        return self.rows


def _with_receipts(session_factory: SessionFactory, tmp_path: Path, *subjects: str) -> ApplyService:
    return ApplyService(
        lambda: FakeBrowser(pages=[]),
        private_dir=tmp_path,
        session_factory=session_factory,
        clock=lambda: NOW,
        leave_open=True,
        receipts=lambda: _Receipts(*subjects),  # type: ignore[arg-type,return-value]
    )


def test_a_workday_form_whose_tab_is_gone_is_submitted_by_the_employers_receipt(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    job = _job(db_session, fit=90, age_days=0, title="Software Engineer Intern - AI")
    other = _job(db_session, fit=90, age_days=0, title="Data Analyst")  # same company name
    service = _with_receipts(
        session_factory,
        tmp_path,
        "Verify your account",
        "Software Engineer Intern - AI at Acme: Thank you for applying",
    )
    waiting = _filled(service, job, "workday")
    other_waiting = _filled(service, other, "workday")
    [done] = service.collect_confirmations()
    assert done.attempt_id == waiting and done.verdict == "clean"
    assert _row(db_session, waiting).status == "submitted"
    assert _row(db_session, other_waiting).status == "filled"  # another job: not touched
    assert service.collect_confirmations() == []  # recorded once


def test_a_receipt_with_no_job_in_it_is_matched_by_its_sender_when_one_job_waits(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    job = _job(db_session, fit=90, age_days=0, title="Software Engineer Intern")
    service = _with_receipts(session_factory, tmp_path, "Thank you for your application!")
    waiting = _filled(service, job, "workday")  # (the made-up sender is acme@myworkday.com)
    [done] = service.collect_confirmations()
    assert done.attempt_id == waiting and _row(db_session, waiting).status == "submitted"


def test_a_receipt_that_names_no_job_or_two_is_never_guessed(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    one = _job(db_session, fit=90, age_days=0, title="Software Engineer Intern")
    two = _job(db_session, fit=90, age_days=0, title="Software Engineer Intern")  # twin postings
    service = _with_receipts(
        session_factory,
        tmp_path,
        "Thank you for applying to Acme",  # names no job
        "Software Engineer Intern at Acme: Thank you for applying",  # fits both jobs
    )
    a, b = _filled(service, one, "workday"), _filled(service, two, "workday")
    assert service.collect_confirmations() == []
    assert _row(db_session, a).status == _row(db_session, b).status == "filled"


def test_only_workday_attempts_are_matched_to_receipts(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    job = _job(db_session, fit=90, age_days=0, title="Software Engineer Intern")
    service = _with_receipts(
        session_factory, tmp_path, "Software Engineer Intern at Acme: Thank you for applying"
    )
    attempt = _filled(service, job, "lever")
    assert service.collect_confirmations() == []
    assert _row(db_session, attempt).status == "filled"


# --- a Workday tab that forgot its name after Submit ------------------------------------------

HOST = "https://acme.wd1.myworkdayjobs.com/en-US/ext"
DONE = f"{HOST}/jobTasks/completed/application"


def _workday_waiting(
    db_session: Session,
    session_factory: SessionFactory,
    tmp_path: Path,
    job: uuid.UUID,
    number: str,
) -> uuid.UUID:
    filler = _service(session_factory, tmp_path, FakeBrowser(FakePage()))
    attempt = _filled(filler, job, "workday")
    # (the form was filled from a local copy; the attempt records the posting's own address)
    _row(db_session, attempt).url = f"{HOST}/job/Remote/Research-Intern_{number}"
    db_session.flush()
    return attempt


def _after_submit(
    session_factory: SessionFactory, tmp_path: Path, text: str
) -> tuple[ApplyService, FakePage]:
    tab = FakePage(untagged=True, url=DONE, text=text)
    return _service(session_factory, tmp_path, FakeBrowser(pages=[tab])), tab


def test_an_untagged_workday_confirmation_tab_is_matched_to_its_job_by_the_requisition(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    mine = _job(db_session, fit=90, age_days=0, title="Research Intern")
    other = _job(
        db_session, fit=90, age_days=0, title="Data Analyst"
    )  # waiting at the same employer
    waiting = _workday_waiting(db_session, session_factory, tmp_path, mine, "R-0015098")
    other_waiting = _workday_waiting(db_session, session_factory, tmp_path, other, "R-0099999")
    service, tab = _after_submit(
        session_factory,
        tmp_path,
        "My Applications Job Title Job Req Status Intern R-0015098 In Process",
    )
    [done] = service.collect_confirmations()
    assert done.attempt_id == waiting and done.verdict == "clean" and tab.closed
    assert _row(db_session, waiting).status == "submitted"
    assert _row(db_session, other_waiting).status == "filled"  # another job: not touched
    assert (tmp_path / done.screenshot).exists()


def test_an_untagged_confirmation_tab_that_lists_no_waiting_job_is_left_alone(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    job = _job(db_session, fit=90, age_days=0, title="Research Intern")
    waiting = _workday_waiting(db_session, session_factory, tmp_path, job, "R-0015098")
    service, tab = _after_submit(
        session_factory, tmp_path, "My Applications Job Title Job Req Status Designer R-0000001"
    )
    assert service.collect_confirmations() == []
    assert not tab.closed and _row(db_session, waiting).status == "filled"


def _aged(db_session: Session, attempt: uuid.UUID, hours: float) -> None:
    _row(db_session, attempt).started_at = NOW - dt.timedelta(hours=hours)
    db_session.commit()


def test_a_form_open_over_a_day_is_closed_and_marked_to_be_tried_again(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    service, pages = _open_tabs(session_factory, tmp_path, 3, db_session)
    ids = [r.id for r in service.run_batch([
        ApplyJob(_job(db_session, fit=90, age_days=0), "lever", "u", PLAN, "sde") for _ in range(3)
    ])]  # fmt: skip
    _aged(db_session, ids[0], 25)  # forgotten
    _aged(db_session, ids[1], 23)  # still fresh
    assert service.close_stale(24) == 1
    assert pages[0].closed and not pages[1].closed and not pages[2].closed
    db_session.expire_all()
    stale = _row(db_session, ids[0])
    assert stale.status == "failed" and stale.error is not None
    assert stale.error.startswith(CLEARED)  # a retry, not a failure counted against the job
    assert _row(db_session, ids[1]).status == "filled"
    assert service.open_forms(48) == 2


def test_a_form_i_submitted_is_recorded_not_closed_to_be_retried(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    service, pages = _open_tabs(session_factory, tmp_path, 2, db_session)
    ids = [r.id for r in service.run_batch([
        ApplyJob(_job(db_session, fit=90, age_days=0), "lever", "u", PLAN, "sde") for _ in range(2)
    ])]  # fmt: skip
    for i in ids:
        _aged(db_session, i, 30)
    pages[0].submitted, pages[0].confirms = 1, True  # I pressed Submit on the first, days ago
    assert service.close_stale(24) == 1  # only the second is a forgotten form
    db_session.expire_all()
    assert _row(db_session, ids[0]).status == "submitted"  # never marked to be retried
    assert _row(db_session, ids[1]).status == "failed"


def test_the_forms_that_need_me_are_closed_too_and_zero_turns_the_rule_off(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    pages = [FakePage(mangled={"#email": "x"})]  # a field that will not verify: needs me
    browser = FakeBrowser(pages=pages)
    service = ApplyService(
        lambda: browser, private_dir=tmp_path, session_factory=session_factory,
        clock=lambda: NOW, leave_open=True,
    )  # fmt: skip
    [attempt] = [
        r.id for r in service.run_batch(
            [ApplyJob(_job(db_session, fit=90, age_days=0), "lever", "u", PLAN, "sde")]
        )
    ]  # fmt: skip
    assert _row(db_session, attempt).status == "needs_review"
    _aged(db_session, attempt, 48)
    assert service.close_stale(0) == 0 and not pages[0].closed  # off
    assert service.close_stale(24) == 1 and pages[0].closed
    db_session.expire_all()
    assert _row(db_session, attempt).status == "failed"
    assert service.close_stale(24) == 0  # nothing left to close


def test_a_form_the_worker_submitted_is_recorded_as_submitted_by_auto_and_the_job_applied(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    service, _ = _open_tabs(session_factory, tmp_path, 1, db_session)
    job = _job(db_session, fit=90, age_days=0)
    attempt = _filled(service, job)
    service.record_auto_submission(attempt, shot="apply/x/03-confirmation.png")
    db_session.expire_all()
    row = _row(db_session, attempt)
    assert (row.status, row.submitted_by, row.verdict) == ("submitted", "auto", None)
    assert row.confirmation == "apply/x/03-confirmation.png" and row.submitted_at == NOW
    app = db_session.scalars(select(Application).where(Application.job_id == job)).one()
    assert app.applied


def test_a_form_submitted_with_no_confirmation_page_is_held_for_me_with_the_reason(
    db_session: Session, session_factory: SessionFactory, tmp_path: Path
) -> None:
    service, _ = _open_tabs(session_factory, tmp_path, 1, db_session)
    attempt = _filled(service, _job(db_session, fit=90, age_days=0))
    service.hold_for_me(attempt, "no confirmation page after Submit")
    db_session.expire_all()
    row = _row(db_session, attempt)
    assert row.status == "needs_review" and row.error == "no confirmation page after Submit"
    assert row.submitted_at is None
