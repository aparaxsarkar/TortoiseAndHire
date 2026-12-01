"""Scoring the resume judge against my picks (roadmap 2.8). Made-up cases."""

from __future__ import annotations

import uuid

import pytest

from app.resume_choice.evaluation import (
    EITHER,
    Case,
    Run,
    canonical,
    disagreements,
    rules_agreement,
    score,
    verdict,
)


def _case(choice: str, rules: str, runs: dict[str, list[Run]]) -> Case:
    return Case(uuid.uuid4(), "Acme", "Intern", choice, rules, runs)


def test_resumes_with_the_same_text_are_one_resume() -> None:
    assert canonical({"sde": "x", "ml": "x", "cv": "y"}) == {"sde": "sde", "ml": "sde", "cv": "cv"}


def test_agreement_consistency_and_failures() -> None:
    cases = [
        _case("cv", "sde", {"m": [Run("cv"), Run("cv"), Run("cv")]}),  # right, steady
        _case("cv", "sde", {"m": [Run("cv"), Run("sde"), Run("cv")]}),  # mostly right, unsteady
        _case("sde", "sde", {"m": [Run("cv"), Run(None), Run("cv")]}),  # wrong, one failure
        _case(EITHER, "sde", {"m": [Run("sde")] * 3}),  # no preference: not counted
    ]
    s = score(cases, "m")
    assert (s.cases, s.runs, s.failures) == (3, 9, 1)
    assert s.agreement == pytest.approx(5 / 9)
    assert s.majority_agreement == pytest.approx(2 / 3)
    assert s.consistency == pytest.approx(1 / 3)
    assert score(cases, "absent").agreement == 0.0
    assert rules_agreement(cases) == pytest.approx(1 / 3)
    assert disagreements(cases, "m") == cases[1:3]


def test_a_margin_keeps_the_rules_pick_on_close_calls() -> None:
    close = _case("sde", "sde", {"m": [Run("cv", {"cv": 70, "sde": 66})]})
    clear = _case("cv", "sde", {"m": [Run("cv", {"cv": 90, "sde": 60})]})
    failed = _case("cv", "sde", {"m": [Run(None)]})
    s = score([close, clear, failed], "m")
    assert s.with_margin[0] == pytest.approx(1 / 3)  # the judge as it is
    assert s.with_margin[5] == pytest.approx(2 / 3)  # close call reverts to the rules: right
    assert s.with_margin[20] == pytest.approx(2 / 3)
    assert score([clear], "m", margins=(40,)).with_margin[40] == 0.0  # too strict: rules win


def test_the_verdict() -> None:
    def s(agreement: float, consistency: float) -> object:
        return score([], "x").__class__("x", 60, 180, 0, agreement, agreement, consistency, {})

    passes, reasons = verdict(s(0.80, 0.95), s(0.84, 0.97))  # type: ignore[arg-type]
    assert passes and reasons[0].startswith("agreement 80% vs 84% (within")
    assert not verdict(s(0.70, 0.95), s(0.84, 0.97))[0]  # type: ignore[arg-type]
    failed, why = verdict(s(0.84, 0.80), s(0.84, 0.97))  # type: ignore[arg-type]
    assert not failed and "below 90%" in why[1]
