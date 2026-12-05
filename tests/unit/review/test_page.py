"""The review page's HTML and the terminal digest, from made-up cards (roadmap 2.7)."""

from __future__ import annotations

import datetime as dt
import stat
import subprocess
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from app.review.page import _ago, list_page, queue_page
from app.services.review import Card, CoverView, Digest, DraftView, Finding
from scripts.review import already_running, format_digest, port_taken, review_token

NOW = dt.datetime(2026, 12, 1, 15, 0, tzinfo=dt.UTC)


def _draft(**kw: Any) -> DraftView:
    base: dict[str, Any] = {
        "id": uuid.uuid4(), "job_id": uuid.uuid4(), "question_key": "q", "label": "Why us?",
        "kind": "essay", "required": True, "answer": "Because.", "final_answer": None,
        "approved_at": None, "status": "ok", "details": {},
    }  # fmt: skip
    return DraftView(**{**base, **kw})


CARD = Card(
    job_id=uuid.uuid4(), rank=1, company="Acme", title="Intern", location=None,
    posted=NOW - dt.timedelta(days=3), first_seen=NOW, fit_score=88, fit_band="strong",
    resume="ml", resume_basis="judge", resume_reason="Strong on PyTorch.", eligibility="blocked",
    findings=(Finding("citizenship", "note", "U.S. citizens only."),),
    apply_url="https://x.example.com/1", apply_source="ashby", excerpt="About Acme.", drafts=(),
)  # fmt: skip
DIGEST = Digest(
    now=NOW, queue_size=1_000, new_today=12, applied_today=1, applied_total=3, to_approve=7,
    last_discovery=NOW - dt.timedelta(hours=2), last_discovery_status="success", new=[CARD],
)  # fmt: skip


def _page(*drafts: DraftView, **kw: Any) -> str:
    card = replace(CARD, drafts=drafts, **kw)
    return queue_page(DIGEST, [card], page=1, pages=3, token="t", nonce="n")


def test_ages() -> None:
    assert _ago(None, NOW) == "never"
    assert _ago(NOW - dt.timedelta(minutes=5), NOW) == "5m ago"
    assert _ago(NOW - dt.timedelta(hours=5), NOW) == "5h ago"
    assert _ago(NOW + dt.timedelta(hours=1), NOW) == "0m ago"  # a clock skew isn't negative


def test_the_card_shows_the_resume_why_the_notes_and_the_link() -> None:
    page = _page()
    assert "#1" in page and "location not given" in page and "posted 3d ago" in page
    assert "fit 88 · strong" in page and "<b>ml</b> (judge)" in page
    assert "Why ml: Strong on PyTorch." in page and "U.S. citizens only." in page
    assert 'doesn&#x27;t meet">eligibility: blocked' in page
    assert 'href="https://x.example.com/1"' in page and "Apply on ashby" in page
    assert 'rel="noopener noreferrer"' in page and "page 1 of 3" in page and "Next →" in page
    assert "New today (best 1 of 12)" in page and "1,000" in page and "2h ago" in page
    assert "Nothing is submitted for you yet" in page and 'id="undo"' in page
    assert 'title="A requirement your profile doesn&#x27;t meet"' in page
    plain = _page(
        eligibility="unchecked", apply_url=None, resume_reason=None, findings=(), excerpt=""
    )
    assert (
        "eligibility: nothing stated" in plain and "no link" in plain and "<details>" not in plain
    )


def test_each_answer_says_where_it_stands() -> None:
    flagged = _draft(
        status="review", details={"unsupported": ["led a team"], "problems": ["too long"]}
    )
    assert "draft - check the flags" in _page(flagged)
    assert "<li>led a team</li><li>too long</li>" in _page(flagged)
    assert "Revert to draft" not in _page(flagged)
    approved = _draft(final_answer="Mine.", approved_at=NOW, details={"unsupported": ["x"]})
    page = _page(approved)
    assert "approved ✓" in page and ">Mine.</textarea>" in page and "<li>x</li>" not in page
    assert "Revert to draft" in page
    assert "edited, not approved" in _page(_draft(final_answer="Mine."))
    assert "no draft - write it yourself" in _page(_draft(status="failed", answer=None))
    letter = _draft(kind="cover_letter", answer="Sincerely,\n[name]")
    assert "· cover letter" in _page(letter) and '"[name]" is your name' in _page(letter)
    assert "· optional" in _page(_draft(required=False))
    assert "2 drafted answer(s) · 1 not approved yet" in _page(_draft(), approved)
    assert "1 drafted answer(s) · all approved" in _page(approved)


def test_empty_pages() -> None:
    empty = queue_page(replace(DIGEST, new=[]), [], page=2, pages=2, token="t", nonce="n")
    assert "Nothing in the queue" in empty and "← Previous" in empty and "Next" not in empty
    assert 'class="tiles"' not in empty  # the digest is on page 1 only
    assert "Nothing applied yet." in list_page("applied", [], NOW, token="t", nonce="n")
    skipped = list_page("skipped", [replace(CARD, skipped_at=NOW)], NOW, token="t", nonce="n")
    assert "skipped 0m ago" in skipped and "Back to the queue" in skipped
    applied = list_page("applied", [replace(CARD, applied_at=NOW)], NOW, token="t", nonce="n")
    assert "applied 0m ago" in applied and "Not applied after all" in applied


def test_the_terminal_digest_names_postings_and_counts_never_answers() -> None:
    text = format_digest(replace(DIGEST, new=[replace(CARD, drafts=(_draft(answer="SECRET"),))]))
    assert "queue: 1,000 job(s) · new today 12 · answers to approve 7" in text
    assert "applied: 1 today, 3 in all" in text and "(success)" in text
    assert "88  Acme - Intern" in text and "SECRET" not in text
    assert "none yet" in format_digest(replace(DIGEST, last_discovery=None, new=[]))


def test_the_token_is_made_once_kept_private_and_reused(tmp_path: Path) -> None:
    token = review_token(tmp_path)
    path = tmp_path / ".review-token"
    assert len(token) >= 32 and path.read_text() == token
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert review_token(tmp_path) == token  # a restart keeps open tabs working
    path.write_text("short")
    assert review_token(tmp_path) not in {token, "short"}


@respx.mock
def test_a_page_already_running_is_recognised() -> None:
    route = respx.get("http://127.0.0.1:8765/ping")
    route.mock(return_value=httpx.Response(200, json={"app": "tortoiseandhire-review"}))
    assert already_running(8765) == "ours"
    route.mock(return_value=httpx.Response(200, json={"app": "something else"}))
    assert already_running(8765) == "other"
    route.mock(return_value=httpx.Response(404, text="not json"))
    assert already_running(8765) == "other"
    route.mock(side_effect=httpx.ConnectError("refused"))
    assert already_running(8765) is None


def _fake_run(outputs: list[str]) -> Any:
    calls = iter(outputs)

    def run(*_: Any, **__: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess([], 0, stdout=next(calls), stderr="")

    return run


def test_an_older_review_page_on_the_port_is_named_with_how_to_stop_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    command = "ttys004  /venv/bin/python -m scripts.review"
    monkeypatch.setattr(subprocess, "run", _fake_run(["35973\n", command]))
    assert port_taken(8765) == (
        "An older review page is still running (pid 35973 in the terminal on ttys004). "
        "Stop it there with Ctrl-C - or run `kill 35973` - then `make review` again."
    )
    monkeypatch.setattr(subprocess, "run", _fake_run(["42\n", "?? /usr/bin/nginx"]))
    assert port_taken(8765) == (
        'review: port 8765 is used by something else (/usr/bin/nginx, pid 42) - try a="--port 8800"'
    )
    monkeypatch.setattr(subprocess, "run", _fake_run([""]))  # lsof found nothing it can show
    assert port_taken(8765).endswith('something else - try a="--port 8800"')


def test_an_empty_test_set_says_how_to_draw_one() -> None:
    from app.review.page import label_page

    assert 'make judge-eval a="--sample 60"' in label_page([], token="t", nonce="n")


def test_a_cover_letter_is_shown_with_its_state() -> None:
    ready = CoverView("ok", "Dear Acme Hiring Team,", ("One.", "Two.", "Three."), False)
    page = _page(cover=ready)
    assert "cover letter: ready" in page and "<p>Dear Acme Hiring Team,</p>" in page
    assert "<p>Two.</p>" in page and "added when the form is filled" in page
    mine = CoverView("review", "Dear A,", ("X.", "Y.", "Z."), True)
    assert "cover letter: yours, edited" in _page(cover=mine)
    failed = CoverView("review", "Dear A,", ("X.", "Y.", "Z."), False)
    assert "failed its checks, not sent" in _page(cover=failed)
    assert "cover letter" not in _page().replace("cover letter(s)", "")  # no letter, no block
