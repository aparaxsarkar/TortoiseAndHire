"""The chooser: one resume per posting, its basis, its reason, and a shortlist."""

from __future__ import annotations

import pytest

from app.profile.model import ResumeKey
from app.resume_choice import (
    DEFAULT,
    RULES_VERSION,
    SHORTLIST_SIZE,
    Basis,
    Where,
    choose,
)

# Made-up description fragments.
ML_WORK = (
    "You will train models with PyTorch, fine-tune them, and own model serving. "
    "Background in machine learning and statistics."
)
CV_WORK = "You will build object detection and SLAM for our perception stack, with LiDAR."
RESEARCH_WORK = "Publications at NeurIPS or ICML. PhD preferred. Set the research agenda."
AI_BLURB = (
    "We are bringing autonomy, AI, computer vision, sensor fusion and machine learning to "
    "robotics. Our LLMs and autonomous systems lead the field."
)
SDE_WORK = "React, TypeScript, Kubernetes, AWS, distributed systems, SQL, Java, code reviews."


# The borderline families, as decided on 2026-11-27.
@pytest.mark.parametrize(
    ("title", "resume"),
    [
        ("Software Engineer, ML Infrastructure", "ml"),
        ("Site Reliability Engineer, AI Infrastructure", "ml"),
        ("Machine Learning Ops Engineer", "ml"),
        ("Applied Scientist Intern", "ml"),
        ("Research Engineer, Machine Learning", "ml"),
        # no description to back "research engineer", so the vision word decides
        ("Research Engineer - 3D Vision and Generation", "cv"),
        ("Applied Researcher", "research"),
        ("Machine Learning Researcher", "research"),
        ("AI Vision Research Scientist Intern", "research"),  # role beats topic
        ("Research Engineer / Research Scientist, Post-Training", "research"),
        ("Data Scientist", "ml"),
        ("Ph.D. Research Data Scientist, GenAI", "ml"),
        ("Data Scientist - Perception Verification", "ml"),
        ("Full Stack Engineer - GenAI & Agentic Systems", "ml"),
        ("Front End AI Engineer", "ml"),
        ("Machine Learning Engineer, 3D Perception", "cv"),
        ("AI Engineer (Vision model (VLM) customization)", "cv"),
        ("Robotics Software Engineer", "cv"),
        ("Software Engineer - Autonomy Infrastructure", "cv"),
        ("Machine Learning Engineer - Robot Learning (Reinforcement Learning)", "ml"),
        ("Quantitative Research Intern", "ml"),
        ("Quant Developer / Quant Research Intern", "ml"),
        ("Quantitative Software Developer", "sde"),
        ("PhD Intern, Software Engineer - Graphics", "cv"),
        ("Data Engineer", "sde"),
    ],
)
def test_the_title_decides(title: str, resume: ResumeKey) -> None:
    choice = choose(title, None)
    assert (choice.resume, choice.basis) == (resume, Basis.TITLE)


def test_a_software_title_keeps_sde_whatever_the_description_says() -> None:
    choice = choose("Software Engineer, Backend", ML_WORK + CV_WORK)
    assert (choice.resume, choice.basis) == ("sde", Basis.TITLE)
    assert choice.reason == 'title "Backend" (web / mobile) -> sde'


@pytest.mark.parametrize(
    ("description", "resume"),
    [(ML_WORK, "ml"), (CV_WORK + " Camera calibration too.", "cv"), (RESEARCH_WORK, "research")],
)
def test_a_generic_title_follows_a_clear_description(description: str, resume: ResumeKey) -> None:
    choice = choose("Software Engineer", description)
    assert (choice.resume, choice.basis) == (resume, Basis.DESCRIPTION)
    assert choice.reason.startswith("generic title; description: ")
    assert choice.reason.endswith(f"-> {resume}")


def test_a_company_blurb_does_not_switch_the_resume() -> None:
    # Many topic words, no technique: still the default.
    choice = choose("Software Engineer, Generalist", AI_BLURB)
    assert choice.description_groups()["cv"] >= 3
    assert (choice.resume, choice.basis) == ("sde", Basis.DEFAULT)


def test_too_few_groups_do_not_switch_it() -> None:
    choice = choose("Software Engineer", "Experience with PyTorch is a plus.")
    assert (choice.resume, choice.basis) == ("sde", Basis.DEFAULT)
    assert choice.reason == (
        "generic title; description not decisive (sde 0, ml 1, cv 0, research 0) -> sde (default)"
    )


def test_more_software_than_ml_keeps_sde() -> None:
    some_ml = "Experience with PyTorch, machine learning and statistics."
    choice = choose("Member of Technical Staff", f"{some_ml} {SDE_WORK}")
    assert choice.description_groups()["ml"] == 3
    assert choice.description_groups()["sde"] == 5
    assert (choice.resume, choice.basis) == ("sde", Basis.DEFAULT)


def test_software_localization_is_translation_not_robots() -> None:
    choice = choose("Software Engineer, Localization", None)
    assert (choice.resume, choice.basis) == ("sde", Basis.DEFAULT)


def test_a_tie_with_software_goes_to_the_specialised_resume() -> None:
    description = (
        "Train learned policies with PyTorch and fine-tune them. C++, code reviews, React."
    )
    choice = choose("Software Engineer - Manipulation", description)
    groups = choice.description_groups()
    assert groups["ml"] == groups["sde"] == 3
    assert choice.resume == "ml"
    assert choice.reason == (
        "generic title; description: ML frameworks, model training, robot learning "
        "(3 ml vs 3 sde) -> ml"
    )


def test_no_description_and_a_generic_title_is_the_default() -> None:
    for description in (None, ""):
        choice = choose("Software Engineer II", description)
        assert (choice.resume, choice.basis) == (DEFAULT, Basis.DEFAULT)
        assert choice.signals == ()
        assert choice.shortlist == ("sde",)


def test_the_reason_names_what_the_winner_outranks() -> None:
    choice = choose("Research Scientist Intern - Computer Vision", None)
    assert choice.resume == "research"
    assert choice.reason == ('title "Scientist" (scientist) -> research; outranks "Vision" (cv)')


def test_signals_record_where_they_were_found() -> None:
    choice = choose("Machine Learning Engineer", ML_WORK)
    title = choice.matched(Where.TITLE)
    description = choice.matched(Where.DESCRIPTION)
    assert [s.quote for s in title] == ["Machine Learning"]
    assert {s.name for s in description} >= {"ML frameworks", "model training", "statistics"}
    assert choice.rules_version == RULES_VERSION


def test_the_same_track_twice_in_a_title_is_one_vote() -> None:
    choice = choose("AI/ML Engineer, Inference", None)
    assert choice.resume == "ml"
    assert {s.name for s in choice.signals} == {"machine learning", "AI", "inference"}


@pytest.mark.parametrize(
    ("title", "description", "shortlist"),
    [
        # the pick, then the others with evidence - sde always on it
        ("Robotics Software Engineer", None, ("cv", "sde")),
        ("Robotics Software Engineer", ML_WORK, ("cv", "ml", "sde")),
        ("Software Engineer, Backend", CV_WORK + " Camera calibration.", ("sde", "cv")),
        ("Software Engineer", ML_WORK, ("ml", "sde")),
        ("Software Engineer", AI_BLURB, ("sde", "cv", "ml")),
        # three areas in the title: the runner-up is kept, sde replaces the third
        (
            "Research Scientist, Computer Vision and Machine Learning",
            None,
            ("research", "cv", "sde"),
        ),
    ],
)
def test_the_shortlist(
    title: str, description: str | None, shortlist: tuple[ResumeKey, ...]
) -> None:
    choice = choose(title, description)
    assert choice.shortlist == shortlist
    assert len(choice.shortlist) <= SHORTLIST_SIZE
    assert choice.shortlist[0] == choice.resume


def test_choose_is_deterministic() -> None:
    first = choose("Software Engineer", ML_WORK)
    assert all(choose("Software Engineer", ML_WORK) == first for _ in range(3))


RESEARCH_TEXT = (
    "Our research team publishes. You will do research on new methods; research is core."
)


def test_a_research_engineer_is_research_when_the_description_reads_like_research() -> None:
    choice = choose("Embodied AI / VLA Research Engineer", RESEARCH_TEXT)
    assert (choice.resume, choice.basis) == ("research", Basis.TITLE)
    assert '"research" appears 3 times in the description' in choice.reason
    assert "research" in choice.shortlist


def test_a_research_engineer_without_research_in_the_description_goes_by_the_rest() -> None:
    # nothing to back "research engineer": the other title words, then the description
    ml = choose("Machine Learning Research Engineer", "Build the serving stack. Python.")
    assert (ml.resume, ml.basis) == ("ml", Basis.TITLE)
    assert "only 0 time(s)" in ml.reason
    sde = choose("Research Engineer, Lab Automation", SDE_WORK)
    assert sde.resume == "sde"
    assert "only 0 time(s)" in sde.reason
    two = choose("Research Engineer", "One research project. A research mention.")
    assert two.resume == "sde" and "only 2 time(s)" in two.reason


def test_a_research_scientist_stays_research_whatever_the_description_says() -> None:
    assert choose("Research Scientist, Robot Learning", SDE_WORK).resume == "research"
    assert choose("Research Intern", None).resume == "research"


def test_an_engineering_scientist_is_not_a_research_scientist() -> None:
    title = "R&D Data Analysis and Machine Learning Software Engineer (Engineering Scientist)"
    assert choose(title, "Analyse data.").resume == "ml"


def test_a_vision_word_in_a_software_title_is_a_software_role() -> None:
    for title in (
        "Engineer II, Software - Perception",
        "C++ Engineer (Computer Vision/Embedded Systems)",
        "Software Engineer, Computer Vision",
    ):
        choice = choose(title, "Python, C++ and tests. Some vision work.")
        assert (choice.resume, choice.basis) == ("sde", Basis.SOFTWARE_ROLE), title
        assert "software role with a vision topic" in choice.reason
        assert "0 strong vision group(s)" in choice.reason
    # strongly vision work in the description keeps cv
    strong = "object detection and SLAM; camera calibration and extrinsics"
    assert choose("Software Engineer, Perception", strong).resume == "cv"
    # without a software word the vision title still decides
    assert choose("Perception Engineer", "Python.").resume == "cv"
    assert choose("Robotics Software Engineer", "Python.").resume == "cv"  # not a vision word


def test_a_research_like_description_puts_research_on_the_shortlist() -> None:
    assert "research" in choose("Member of Technical Staff", RESEARCH_TEXT).shortlist
    assert "research" not in choose("Software Engineer, Backend", SDE_WORK).shortlist


def test_a_research_engineer_for_researchers_or_shipping_work_is_engineering() -> None:
    served = "Research tooling for our research team. Researchers depend on it. " * 4
    served += "Researchers iterate; researchers train; researchers evaluate. Python."
    infra = choose("Research Engineer, Machine Learning (RL Velocity)", served)
    assert (infra.resume, infra.basis) == ("ml", Basis.TITLE)  # the ML in the title decides
    assert '"researchers" 7 times - they are the customers' in infra.reason
    security = choose("Security Engineer / Research Engineer, RL Security", served)
    assert security.resume == "sde"  # security is a software word
    shipping = (
        "Research on agents. More research. Even more research here. "
        "Your work ships to production. Production-grade features. Shipping every week."
    )
    product = choose("Member of Technical Staff, Research Engineer", shipping)
    assert product.resume == "sde" and "mentions of shipping / production work" in product.reason
    assert "research" in product.shortlist  # still a candidate, for a person to weigh
    papers = "Our research publishes papers. Research directions are yours. Novel research."
    assert choose("Research Engineer", papers).resume == "research"


def test_a_research_role_in_vision_is_the_cv_research_resume() -> None:
    work = "Research on 3D reconstruction and depth estimation from multi-view cameras."
    for title in (
        "Research Scientist - 3D Vision and Generation, Self-Driving",
        "Research Engineer - 3D Vision and Generation",
    ):
        choice = choose(title, work + " " + RESEARCH_TEXT)
        assert choice.resume == "cv", title
        assert "the CV Research resume" in choice.reason
    # no vision techniques in the description: the general research resume
    assert choose("Research Scientist - Vision Language Model", RESEARCH_TEXT).resume == "research"
    # no vision word in the title: research stays research, whatever the description says
    assert (
        choose("Research Scientist, Robot Learning", work + " " + RESEARCH_TEXT).resume
        == "research"
    )
    # "perception" alone isn't a vision word here
    assert (
        choose("Research Intern - Multimodal Perception", work + " " + RESEARCH_TEXT).resume
        == "research"
    )
