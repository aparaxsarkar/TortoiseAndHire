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
    looks_like,
    misses,
    needing_new,
    rules_agreement,
    score,
    shortlist_recall,
    suspects,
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


def test_a_pick_the_shortlist_left_out_is_no_models_miss() -> None:
    seen = frozenset({"sde", "cv"})
    in_list = Case(uuid.uuid4(), "A", "x", "cv", "sde", {"m": [Run("cv")] * 2}, seen)
    left_out = Case(uuid.uuid4(), "B", "Research Engineer", "research", "sde",
                    {"m": [Run("sde"), Run("cv")]}, seen)  # fmt: skip
    waiting = Case(uuid.uuid4(), "C", "y", "sde", "sde", {}, seen)  # nothing judged yet
    either = Case(uuid.uuid4(), "D", "z", EITHER, "sde", {"m": [Run("sde")]}, seen)
    cases = [in_list, left_out, waiting, either]
    assert not left_out.answerable and in_list.answerable and not either.answerable
    s = score(cases, "m")
    assert (s.cases, s.agreement, s.consistency) == (1, 1.0, 1.0)  # only the answerable one
    assert shortlist_recall(cases) == (2, 3)  # 'either' has no pick to find
    assert misses(cases) == [left_out]
    assert disagreements(cases, "m") == []  # the model couldn't have got it right
    # the rules are scored where the models were run: in_list (sde vs cv) is wrong; the
    # waiting posting (no model call) must not flatter them
    assert rules_agreement(cases) == 0.0


@pytest.mark.parametrize(
    ("title", "kind"),
    [
        ("Quantitative Software Developer Intern", "quant"),
        ("Quant Researcher, New Grad", "quant"),
        ("Data Scientist, Safeguards", "data_science"),
        ("Data-Science Intern", "data_science"),
        ("Quantitative Data Scientist", "quant"),  # quant wins
        ("Software Engineer Intern, Robotics", "robotics"),
        ("Co-Op, Robot Perception & State Estimation", "robotics"),
        ("Robotic Process Automation Intern", "robotics"),
        ("Robotics Data Scientist", "data_science"),  # data science before robotics
        ("Roboticist", None),
        ("Lab Automation Intern", None),
        ("Data Engineer Intern", None),
        ("Research Scientist", None),
        ("Software Engineer", None),
    ],
)
def test_a_title_that_plainly_says_data_science_or_quant(title: str, kind: str | None) -> None:
    assert looks_like(title) == kind


def test_roles_that_need_a_resume_i_dont_have_yet() -> None:
    def c(title: str, choice: str, **kw: object) -> Case:
        return Case(uuid.uuid4(), "Acme", title, choice, "sde", {"m": [Run(choice)]}, **kw)  # type: ignore[arg-type]

    said = c("Data Scientist", "quant")  # I said so (even if the title says otherwise)
    inferred = c("Quant Developer Intern", EITHER)  # "either" on a quant title: I meant no resume
    plain_either = c("Software Engineer", EITHER)
    placeholder = c("Data Science Intern", "sde")  # a real pick on a data science title
    normal = c("Software Engineer", "sde")
    cases = [said, inferred, plain_either, placeholder, normal]

    assert said.needs_new == "quant" and not said.counted and not said.inferred
    assert inferred.needs_new == "quant" and inferred.inferred and not inferred.counted
    assert plain_either.needs_new is None and not plain_either.counted
    assert placeholder.counted and placeholder.suspect and placeholder.needs_new is None
    assert normal.counted and not normal.suspect
    assert needing_new(cases) == {"quant": [said, inferred]}
    assert suspects(cases) == [placeholder]
    assert shortlist_recall(cases) == (2, 2)  # only the two real picks have a pick to find
    assert score(cases, "m").cases == 2


def test_robotics_roles_a_real_pick_is_fine_but_either_means_no_resume_yet() -> None:
    def c(choice: str) -> Case:
        return Case(
            uuid.uuid4(), "Acme", "Software Engineer Intern, Robotics", choice, "sde",
            {"m": [Run(choice)]},
        )  # fmt: skip

    either, picked, said = c(EITHER), c("cv"), c("robotics")
    assert either.needs_new == "robotics" and either.inferred and not either.counted
    assert said.needs_new == "robotics" and not said.inferred and not said.counted
    assert picked.counted and picked.needs_new is None
    assert not picked.suspect  # a cv resume can well fit a robotics role: not flagged
    assert needing_new([either, picked, said]) == {"robotics": [either, said]}
    assert suspects([either, picked, said]) == []
    assert Case(
        uuid.uuid4(), "A", "Quant Intern", "sde", "sde", {}
    ).suspect  # data science/quant is
