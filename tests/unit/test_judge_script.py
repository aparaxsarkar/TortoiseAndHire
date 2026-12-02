"""`make judge` output: counts, costs, titles and scores - never resume text or profile values."""

from __future__ import annotations

import uuid
from decimal import Decimal

from app.profile.resume_text import RedactedResume
from app.services.judge import Change, JudgePlan, JudgeReport
from scripts.judge import format_plan, format_report, format_resumes, refusal

SECRET_TEXT = "EXPERIENCE\nA sentence from the resume that must never be printed."


def test_resumes_show_size_and_safety_never_text() -> None:
    out = format_resumes(
        {
            "sde": RedactedResume(SECRET_TEXT, 2, (), ()),
            "research": RedactedResume("", 0, (), ("still contains personal.email",)),
        }
    )
    assert "resume sde: ~" in out and "contact header removed" in out
    assert "resume research: NOT SENT - still contains personal.email" in out
    assert "sentence from the resume" not in out


def test_the_plan_says_how_many_calls_and_the_most_they_cost() -> None:
    plan = JudgePlan({"judged": 3, "single": 10}, Decimal("0.0123"))
    out = format_plan(plan, "v1")
    assert "would handle 13 packet(s)" in out
    assert "judged 3  single 10" in out
    assert "3 call(s), at most $0.0123" in out
    assert "nothing to do" in format_plan(JudgePlan(), "v1")


def test_the_report_lists_changed_picks_and_why_it_stopped() -> None:
    report = JudgeReport(
        statuses={"judged": 2, "single": 5},
        cached=1,
        cost_usd=Decimal("0.0021"),
        agreed=1,
        changes=[Change(uuid.uuid4(), "Perception Engineer", "sde", "cv", {"sde": 40, "cv": 85})],
        stopped="daily AI spend cap $5 reached",
    )
    out = format_report(report, {"judged": 2, "not judged": 9}, "v1")
    assert "handled 7 packet(s)" in out
    assert "cost $0.0021; 1 answer(s) from the cache" in out
    assert "kept the rules' pick on 1 of 2 judged" in out
    assert "Perception Engineer: sde -> cv (cv 85, sde 40)" in out
    assert "stopped early: daily AI spend cap" in out
    assert "judged 2  not judged 9" in out
    assert report.as_dict()["changed"] == 1


def test_a_quiet_report_has_no_empty_sections() -> None:
    out = format_report(JudgeReport(statuses={"single": 3}), {}, "v1")
    assert "kept the rules' pick" not in out and "changed picks" not in out
    assert "stopped early" not in out


def test_the_judge_is_off_unless_forced_or_only_planning() -> None:
    assert "the resume judge is off" in (refusal(plan_only=False, force=False) or "")
    assert "agreed with you less often than the rules" in (
        refusal(plan_only=False, force=False) or ""
    )
    assert refusal(plan_only=True, force=False) is None  # looking is free
    assert refusal(plan_only=False, force=True) is None
