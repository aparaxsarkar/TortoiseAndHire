"""Title words and description keywords: what each rule catches, and what it must not."""

from __future__ import annotations

from collections import defaultdict

import pytest

from app.profile.model import RESUME_KEYS
from app.resume_choice import (
    DESCRIPTION_RULES,
    TITLE_RULES,
    Tier,
    Where,
    description_signals,
    title_signals,
)


def _names(title: str) -> set[str]:
    return {s.name for s in title_signals(title)}


def test_every_rule_names_a_known_resume() -> None:
    for rule in (*TITLE_RULES, *DESCRIPTION_RULES):
        assert rule.track in RESUME_KEYS
        assert rule.name


def test_each_tier_belongs_to_one_resume() -> None:
    # The chooser relies on it: the highest tier in a title names exactly one resume.
    tracks: defaultdict[Tier | None, set[str]] = defaultdict(set)
    for rule in TITLE_RULES:
        tracks[rule.tier].add(rule.track)
    assert None not in tracks
    assert all(len(owners) == 1 for owners in tracks.values())


def test_title_signals_quote_the_title_verbatim() -> None:
    [signal] = title_signals("Software Engineer, Computer VISION")
    assert signal.quote == "VISION"
    assert signal.where is Where.TITLE
    assert signal.tier is Tier.CV_TOPIC
    assert signal.track == "cv"


@pytest.mark.parametrize(
    ("title", "name"),
    [
        ("Data Scientist", "data science"),
        ("Data Science Intern", "data science"),
        ("Quantitative Research Intern", "quant research"),
        ("Machine Learning Researcher", "researcher"),
        ("Research Scientist", "scientist"),
        ("Summer Research Intern", "research"),
        ("Postdoctoral Fellow", "postdoc"),
        ("Research Engineer", "research engineer"),
        ("Research Engineering Intern", "research engineer"),
        ("Applied Scientist", "applied scientist"),
        ("Machine Learning Scientist", "ML scientist"),
        ("ML Engineer - Robot Learning", "robot learning"),
        ("AI Engineer (VLM customization)", "vision"),
        ("Perception Engineer", "perception"),
        ("Image Processing Engineer", "imaging"),
        ("Perception Engineer, 3D Representation", "3D / mapping"),
        ("Robotics AI Engineer, Calibration, Localization, and Mapping", "3D / mapping"),
        ("LiDAR Characterization Engineer", "sensors"),
        ("Research Scientist - Video Generation", "video understanding"),
        ("Roboticist", "robotics"),
        ("Autonomy Software Engineer", "autonomy"),
        ("Software Engineer - Graphics", "graphics"),
        ("Machine Learning Engineer", "machine learning"),
        ("Data/AIML Engineer", "machine learning"),
        ("Full-Stack Software Engineer - GenAI", "AI"),
        ("Agentic Systems Engineer", "LLM / NLP"),
        ("Software Engineer Intern, Inference", "inference"),
        ("Software Engineer, Backend", "web / mobile"),
        ("Embedded Software Engineer", "embedded"),
        ("Site Reliability Engineer", "infrastructure"),
        ("Software Engineer (C++ Systems)", "systems"),
        ("Data Engineer", "data engineering"),
        ("Forward Deployed Engineer", "product / client"),
        ("Quantitative Software Developer", "product / client"),
    ],
)
def test_title_words(title: str, name: str) -> None:
    assert name in _names(title)


@pytest.mark.parametrize(
    ("title", "absent"),
    [
        ("Applied Scientist", "scientist"),  # applied / data / ML scientist are ml
        ("Data Scientist", "scientist"),
        ("Machine Learning Scientist", "scientist"),
        ("Research Engineer", "research"),  # the research *role* is not research engineering
        ("R&D Software Engineer", "research"),
        ("Computer Science Intern", "scientist"),
        ("Software Engineer, Localization", "3D / mapping"),  # translation, not robots
        ("Software Engineer - Prime Video Personalization", "video understanding"),
        ("Quantum Software Intern", "quant research"),
        ("Join us as a Software Engineer", "AI"),
    ],
)
def test_title_near_misses(title: str, absent: str) -> None:
    assert absent not in _names(title)


def test_a_generic_title_has_no_signal() -> None:
    assert title_signals("Software Engineer II") == []
    assert title_signals("Member of Technical Staff") == []


def test_no_description_means_no_signals() -> None:
    assert description_signals(None) == []
    assert description_signals("") == []


def test_a_description_group_counts_once() -> None:
    found = description_signals("PyTorch. More PyTorch. PyTorch everywhere, and TensorFlow.")
    assert [(s.name, s.quote) for s in found] == [("ML frameworks", "PyTorch")]
    assert found[0].where is Where.DESCRIPTION
    assert found[0].tier is None


@pytest.mark.parametrize(
    ("text", "name", "strong"),
    [
        ("Experience with PyTorch", "ML frameworks", True),
        ("You will fine-tune foundation models", "model training", True),
        ("Optimize model serving on GPUs", "model inference", True),
        ("Train learned policies with imitation learning", "robot learning", True),
        ("We are a machine learning company", "machine learning", False),
        ("Build products on LLMs", "LLMs", False),
        ("Strong statistics background", "statistics", False),
        ("Object detection and segmentation", "vision techniques", True),
        ("Calibration of sensor intrinsic and extrinsic parameters", "sensor calibration", True),
        ("Our mission: computer vision for everyone", "computer vision", False),
        ("LiDAR and camera hardware", "sensors", False),
        ("Autonomous vehicles at scale", "robotics", False),
        ("A record of publications in top venues", "publications", True),
        ("Papers at NeurIPS or CVPR", "venues", True),
        ("PhD preferred", "PhD", False),
        ("Set the research agenda", "research agenda", False),
        ("React and TypeScript", "web stack", False),
        ("Kubernetes and AWS", "cloud / infra", False),
        ("Distributed systems and SQL", "systems", False),
        ("Fluent in Java", "languages", False),
        ("Participate in code reviews", "shipping software", False),
    ],
)
def test_description_groups(text: str, name: str, strong: bool) -> None:
    found = {s.name: s.strong for s in description_signals(text)}
    assert found.get(name) is strong


@pytest.mark.parametrize(
    ("text", "absent"),
    [
        ("Read our privacy policy and cookie policy.", "robot learning"),
        ("Expert review and calibration are built into the system.", "sensor calibration"),
        ("We publish our APIs to developers.", "publications"),
    ],
)
def test_description_near_misses(text: str, absent: str) -> None:
    assert absent not in {s.name for s in description_signals(text)}


def test_a_software_role_and_research_mentions() -> None:
    from app.resume_choice.signals import has_software_role, research_mentions

    assert has_software_role("Engineer II, Software - Perception")
    assert has_software_role("C++ Engineer (Computer Vision)")
    assert has_software_role("Embedded Developer")
    assert not has_software_role("Perception Engineer")
    assert research_mentions("Research, researchers and Researcher. Research!") == 4
    assert research_mentions("researching, researched") == 0  # other words
    assert research_mentions(None) == 0 and research_mentions("") == 0


def test_an_engineering_scientist_is_not_a_scientist_title() -> None:
    from app.resume_choice import title_signals

    assert title_signals("Engineering Scientist Associate") == []
    assert [s.name for s in title_signals("Research Scientist")] == ["scientist", "research"]


def test_researchers_and_shipping_mentions() -> None:
    from app.resume_choice.signals import researcher_mentions, ship_mentions

    assert (
        researcher_mentions("Researchers iterate. Work with researchers; Researchers rely on it.")
        == 3
    )
    assert researcher_mentions("a researcher and research") == 0  # only the plural: the customers
    assert researcher_mentions(None) == 0
    text = "Your work ships to production. Build production-grade features. We are shipping fast."
    assert ship_mentions(text) == 4  # ships, production-grade features?, to production, shipping
    assert ship_mentions("a product-minded engineer; customer-facing") == 2
    assert ship_mentions("relationship, shipment, production of papers") == 0
    assert ship_mentions(None) == 0
