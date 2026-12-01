"""The judge evaluation's terminal report (roadmap 2.8): scores and titles, never reasons."""

from __future__ import annotations

import uuid
from decimal import Decimal

from app.llm.routes import HAIKU, SONNET
from app.resume_choice.evaluation import Case, Run, score
from app.services.judge_eval import EvalReport
from scripts.judge_eval import format_report


def test_the_report() -> None:
    case = Case(
        uuid.uuid4(), "Acme", "ML Intern", "cv", "sde",
        {HAIKU: [Run("cv"), Run("sde"), Run("cv")], SONNET: [Run("cv")] * 3},
    )  # fmt: skip
    left_out = Case(
        uuid.uuid4(), "Initech", "Research Engineer", "research", "sde", {},
        frozenset({"sde", "cv"}),
    )  # fmt: skip
    report = EvalReport(
        cases=[case, left_out],
        scores={m: score([case], m) for m in (HAIKU, SONNET)},
        shortlist_hits=1,
        shortlist_total=2,
        waiting=3,
        rules_agreement=0.0,
        cost_usd={HAIKU: Decimal("0.0012"), SONNET: Decimal("0.0390")},
        skipped=1,
        stopped="daily cap",
        passes=False,
        reasons=["agreement 67% vs 100% (more than 5% of it)", "consistency 0% (below 90%)"],
        reasons_by_job={str(case.job_id): {HAIKU: [{"scores": [{"reason": "SECRET"}]}]}},
    )
    text = format_report(report)
    assert "1 labelled posting(s) judged" in text and "1 skipped" in text
    assert "3 waiting: their shortlisted resumes are one file today" in text
    assert "STOPPED EARLY" in text
    assert "shortlist held the resume you'd send: 1 of 2 (50%)" in text
    assert "the shortlist left out your pick on 1" in text
    assert "you research  shortlist cv+sde" in text and "Initech - Research Engineer" in text
    assert "Haiku     67%      100%          0%         0  $0.0012" in text
    assert "Haiku stays the judge: NO" in text and "below 90%" in text
    assert "Haiku disagreed with you on 1:" in text and "[cv, sde, cv]  Acme - ML Intern" in text
    assert "Sonnet disagreed" not in text and "SECRET" not in text
