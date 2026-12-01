"""`make draft` output: counts, costs and titles; answers only with --show."""

from __future__ import annotations

import uuid
from decimal import Decimal

from app.drafting.answers import AnswerStatus
from app.models.enums import DraftStatus, values
from app.services.drafting import DraftPlan, DraftReport, FetchReport, JobSummary
from scripts.draft import format_drafts, format_fetch, format_plan, format_report


def test_the_database_statuses_mirror_the_code() -> None:
    assert tuple(s.value for s in AnswerStatus) == values(DraftStatus)


def test_fetch_and_plan_lines() -> None:
    assert format_fetch(FetchReport(fetched=200, failed=1, with_drafts=43)) == (
        "forms: read 200 (43 with a question to draft), 1 could not be read"
    )
    out = format_plan(DraftPlan(13, 19, 30, 2, Decimal("3.36")))
    assert "13 posting(s), 19 question(s), at most $3.36" in out
    assert "30 posting(s) wait for the judge" in out and "2 posting(s) skipped" in out
    assert "wait for the judge" not in format_plan(DraftPlan())


def test_the_report_names_postings_and_counts_never_answers() -> None:
    report = DraftReport(
        jobs=[JobSummary(uuid.uuid4(), "Software Engineer Intern", "Acme", {"ok": 1, "review": 1})],
        answers={"ok": 1, "review": 1},
        cost_usd=Decimal("0.0312"),
        cached=1,
        stopped="daily AI spend cap $5 reached",
    )
    out = format_report(report, {"ok": 1, "review": 1, "forms": 200})
    assert "drafted 1 posting(s): answers ok 1  review 1" in out
    assert "cost $0.0312; 1 call(s) answered from the cache" in out
    assert "Acme - Software Engineer Intern: ok 1  review 1" in out
    assert "stopped early" in out and "all drafts: forms 200  ok 1  review 1" in out
    assert report.as_dict()["jobs"] == 1
    assert "stopped early" not in format_report(DraftReport(), {})


def test_show_prints_the_answer_and_what_was_flagged() -> None:
    out = format_drafts(
        [
            {
                "job_id": "j1",
                "company": "Acme",
                "title": "Engineer",
                "label": "Why Acme?",
                "status": "review",
                "answer": "I led 12 engineers.",
                "unsupported": ["the number 12"],
                "problems": ["160 words, the limit is 150"],
            },
            {
                "job_id": "j1",
                "company": "Acme",
                "title": "Engineer",
                "label": "Cover Letter",
                "status": "failed",
                "answer": None,
                "unsupported": [],
                "problems": [],
            },
        ]
    )
    assert out.count("=== Acme - Engineer") == 1  # one header per posting
    assert "[review] Why Acme?\nI led 12 engineers." in out
    assert "! not found in the resume, notes or posting: the number 12" in out
    assert "! 160 words, the limit is 150" in out and "(no draft)" in out
