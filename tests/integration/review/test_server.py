"""The review page's web app: its guards, its pages and its actions (roadmap 2.7)."""

from __future__ import annotations

import re
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AnswerDraft, Application, QueueSkip
from app.review.server import TOKEN_HEADER, create_app
from app.services.review import ReviewService
from tests.integration.conftest import SessionFactory
from tests.integration.services.test_review_service import NOW, _drafts, _job

PORT = 8765
EITHER_ = "either"
TOKEN = "t0ken"
GOOD = {TOKEN_HEADER: TOKEN}


def _client(session_factory: SessionFactory, host: str = f"127.0.0.1:{PORT}") -> TestClient:
    service = ReviewService(session_factory=session_factory, clock=lambda: NOW, queue_size=100_000)
    return TestClient(create_app(service, token=TOKEN, port=PORT), base_url=f"http://{host}")


def test_only_localhost_may_ask(session_factory: SessionFactory) -> None:
    for host in ("evil.example.com", f"127.0.0.1:{PORT + 1}", "testserver"):
        response = _client(session_factory, host).get("/")
        assert response.status_code == 403 and "localhost only" in response.text
    assert _client(session_factory, f"localhost:{PORT}").get("/").status_code == 200
    assert _client(session_factory).get("/ping").json() == {"app": "tortoiseandhire-review"}


def test_the_queue_page_escapes_everything_and_locks_scripts_to_a_nonce(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _job(db_session, fit=99, age_days=0, company="<script>alert(1)</script>")
    _drafts(db_session, job, ("a",))
    response = _client(session_factory).get("/")
    page = response.text
    assert response.status_code == 200
    assert "<script>alert(1)</script>" not in page and "&lt;script&gt;alert(1)" in page
    nonce = re.search(r"script-src 'nonce-([^']+)'", response.headers["content-security-policy"])
    assert nonce and f'<script nonce="{nonce.group(1)}">' in page
    assert f'<meta name="review-token" content="{TOKEN}">' in page
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "in the queue" in page and "Draft a." in page and "Apply on greenhouse" in page
    assert _client(session_factory).get("/?page=999").status_code == 200


def test_changes_need_the_token(db_session: Session, session_factory: SessionFactory) -> None:
    job = _job(db_session, fit=99, age_days=0)
    draft = _drafts(db_session, job, ("a",))["a"]
    client = _client(session_factory)
    body = {"text": "Mine.", "approve": True}
    assert client.post(f"/api/answers/{draft}", json=body).status_code == 403
    wrong = {TOKEN_HEADER: "nope"}
    assert client.post(f"/api/answers/{draft}", json=body, headers=wrong).status_code == 403
    assert client.post(f"/api/jobs/{job}/applied", json={}).status_code == 403
    assert client.post(f"/api/jobs/{job}/skip", json={}).status_code == 403
    assert client.post(f"/api/answers/{draft}/revert").status_code == 403
    row = db_session.get(AnswerDraft, draft, populate_existing=True)
    assert row is not None and row.final_answer is None


def test_answers_applied_and_skipped_from_the_page(
    db_session: Session, session_factory: SessionFactory
) -> None:
    job = _job(db_session, fit=99, age_days=0)
    other = _job(db_session, fit=98, age_days=0, company="Initech")
    draft = _drafts(db_session, job, ("a",))["a"]
    client = _client(session_factory)

    ok = client.post(f"/api/answers/{draft}", json={"text": "Mine.", "approve": True}, headers=GOOD)
    assert ok.status_code == 204
    row = db_session.get(AnswerDraft, draft, populate_existing=True)
    assert row is not None and row.final_answer == "Mine." and row.approved_at is not None
    assert "Mine." in client.get("/").text and "approved ✓" in client.get("/").text
    assert client.post(f"/api/answers/{draft}/revert", headers=GOOD).status_code == 204

    empty = client.post(f"/api/answers/{draft}", json={"text": " "}, headers=GOOD)
    assert empty.status_code == 400 and "empty" in empty.json()["detail"]
    missing = client.post(f"/api/answers/{uuid.uuid4()}", json={"text": "x"}, headers=GOOD)
    assert missing.status_code == 404
    assert client.post(f"/api/answers/{uuid.uuid4()}/revert", headers=GOOD).status_code == 404
    extra = client.post(f"/api/answers/{draft}", json={"text": "x", "bad": 1}, headers=GOOD)
    assert extra.status_code == 422

    assert (
        client.post(f"/api/jobs/{job}/applied", json={"applied": True}, headers=GOOD).status_code
        == 204
    )
    app = db_session.scalars(select(Application).where(Application.job_id == job)).one()
    assert app.applied and app.updated_via == "review"
    assert "Not applied after all" in client.get("/applied").text
    unknown = client.post(f"/api/jobs/{uuid.uuid4()}/applied", json={}, headers=GOOD)
    assert unknown.status_code == 404

    skip = client.post(f"/api/jobs/{other}/skip", json={"reason": "no"}, headers=GOOD)
    assert skip.status_code == 204 and db_session.get(QueueSkip, other) is not None
    skipped_page = client.get("/skipped").text
    assert "Initech" in skipped_page and "Back to the queue" in skipped_page
    back = client.post(f"/api/jobs/{other}/skip", json={"skip": False}, headers=GOOD)
    assert back.status_code == 204 and db_session.get(QueueSkip, other) is None
    assert client.post(f"/api/jobs/{uuid.uuid4()}/skip", json={}, headers=GOOD).status_code == 404


def test_empty_lists_say_so(session_factory: SessionFactory) -> None:
    client = _client(session_factory)
    assert (
        "Nothing applied yet" in client.get("/applied").text
        or "Not applied" in client.get("/applied").text
    )
    assert client.get("/skipped").status_code == 200


def test_the_label_tab(db_session: Session, session_factory: SessionFactory) -> None:
    from app.models import JudgeLabel
    from app.services.judge_eval import JudgeEvalService
    from tests.integration.services.test_judge_eval_service import RESUMES, _judged

    service = ReviewService(session_factory=session_factory, clock=lambda: NOW)
    labels = JudgeEvalService(RESUMES, session_factory=session_factory)
    client = TestClient(
        create_app(service, token=TOKEN, port=PORT, labels=labels),
        base_url=f"http://127.0.0.1:{PORT}",
    )
    job = _judged(db_session, ("ml", "cv"))
    labels.sample(1_000)
    page = client.get("/label").text
    assert "Label resumes" in page and ">ml</button>" in page and "Either - no preference" in page
    assert "labelled; every click saves" in page and "rules" in page  # says picks are hidden
    assert ">research</button>" in page and ">sde</button>" in page  # all four, every card
    assert "sde and ml are the same file today" in page
    assert "fit " not in page.split("<main>")[1]  # no judge / rules / fit info on the cards

    assert client.post(f"/api/labels/{job}", json={"choice": "cv"}).status_code == 403
    assert client.post(f"/api/labels/{job}", json={"choice": "cv"}, headers=GOOD).status_code == 204
    row = db_session.get(JudgeLabel, job, populate_existing=True)
    assert row is not None and row.choice == "cv"
    # any of the four is fine, even one the shortlist didn't hold; anything else isn't
    assert (
        client.post(f"/api/labels/{job}", json={"choice": "research"}, headers=GOOD).status_code
        == 204
    )
    bad = client.post(f"/api/labels/{job}", json={"choice": "bogus"}, headers=GOOD)
    assert bad.status_code == 400
    missing = client.post(f"/api/labels/{uuid.uuid4()}", json={"choice": "cv"}, headers=GOOD)
    assert missing.status_code == 404

    without = _client(session_factory)  # started without the resumes
    assert "Labelling needs your resumes" in without.get("/label").text
    assert without.post(f"/api/labels/{job}", json={}, headers=GOOD).status_code == 404


def test_the_label_tab_flags_data_science_and_quant_titles(
    db_session: Session, session_factory: SessionFactory
) -> None:
    from app.models import Job, JudgeLabel
    from app.services.judge_eval import JudgeEvalService
    from tests.integration.services.test_judge_eval_service import RESUMES, _judged

    labels = JudgeEvalService(RESUMES, session_factory=session_factory)
    client = TestClient(
        create_app(
            ReviewService(session_factory=session_factory, clock=lambda: NOW),
            token=TOKEN, port=PORT, labels=labels,
        ),
        base_url=f"http://127.0.0.1:{PORT}",
    )  # fmt: skip
    ds = _judged(db_session, ("sde", "cv"))
    plain = _judged(db_session, ("sde", "cv"))
    db_session.get(Job, ds).title = "Data Scientist, Safeguards"  # type: ignore[union-attr]
    db_session.flush()
    labels.sample(1_000)

    page = client.get("/label").text
    assert "Data science - no resume yet" in page and "Quant - no resume yet" in page
    assert "title looks like data science." in page
    assert "Show only the 1 whose title looks like data science, quant or robotics" in page
    assert "Robotics - no resume yet" in page and "Other - no resume yet" in page
    only = client.get("/label?only=hinted").text
    assert "Data Scientist, Safeguards" in only and "Show all" in only
    assert str(plain) not in only and str(ds) in only

    for choice, warning in ((EITHER_, "You chose Either"), ("sde", "You picked sde")):
        client.post(f"/api/labels/{ds}", json={"choice": choice}, headers=GOOD)
        assert warning in client.get("/label").text
    ok = client.post(f"/api/labels/{ds}", json={"choice": "data_science"}, headers=GOOD)
    assert ok.status_code == 204
    row = db_session.get(JudgeLabel, ds, populate_existing=True)
    assert row is not None and row.choice == "data_science"
    after = client.get("/label").text
    assert "You chose Either" not in after and "You picked" not in after


def test_a_robotics_title_is_tagged_but_a_real_pick_isnt_questioned(
    db_session: Session, session_factory: SessionFactory
) -> None:
    from app.models import Job
    from app.services.judge_eval import JudgeEvalService
    from tests.integration.services.test_judge_eval_service import RESUMES, _judged

    labels = JudgeEvalService(RESUMES, session_factory=session_factory)
    client = TestClient(
        create_app(
            ReviewService(session_factory=session_factory, clock=lambda: NOW),
            token=TOKEN, port=PORT, labels=labels,
        ),
        base_url=f"http://127.0.0.1:{PORT}",
    )  # fmt: skip
    job = _judged(db_session, ("sde", "cv"))
    db_session.get(Job, job).title = "Software Engineer Intern, Robotics"  # type: ignore[union-attr]
    db_session.flush()
    labels.sample(1_000)
    assert "title looks like robotics." in client.get("/label").text
    client.post(f"/api/labels/{job}", json={"choice": "either"}, headers=GOOD)
    assert "if you meant no robotics resume yet" in client.get("/label").text
    client.post(f"/api/labels/{job}", json={"choice": "cv"}, headers=GOOD)
    assert "You picked" not in client.get("/label").text
    assert (
        client.post(f"/api/labels/{job}", json={"choice": "other"}, headers=GOOD).status_code == 204
    )
    assert (
        client.post(f"/api/labels/{job}", json={"choice": "robotics"}, headers=GOOD).status_code
        == 204
    )
