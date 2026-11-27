"""Title levels, required degrees, and the profile's highest degree."""

from __future__ import annotations

import pytest

from app.fit import Degree, Level, highest_degree, required_degree, title_level


@pytest.mark.parametrize(
    ("title", "level", "quote"),
    [
        ("Software Engineer Intern", Level.ENTRY, "Intern"),
        ("Software Engineering Co-op", Level.ENTRY, "Co-op"),
        ("Software Engineer, New Grad", Level.ENTRY, "New Grad"),
        ("Machine Learning Engineer Graduate - Search", Level.ENTRY, "Graduate"),
        ("Junior Software Developer", Level.ENTRY, "Junior"),
        ("Jr. Software Engineer", Level.ENTRY, "Jr."),
        ("Associate Software Engineer", Level.ENTRY, "Associate"),
        ("Software Engineer I", Level.ENTRY, "Engineer I"),
        ("Software Engineer 1 (Platform)", Level.ENTRY, "Engineer 1"),
        ("MTS 1 - Embedded", Level.ENTRY, "MTS 1"),
        ("Software Engineer level 0", Level.ENTRY, "level 0"),
        ("Software Engineer (Associate or Experienced)", Level.ENTRY, "Associate"),
        ("Software Engineer", Level.UNSTATED, None),
        ("Member of Technical Staff", Level.UNSTATED, None),
        ("Software Engineer II", Level.MID, "Engineer II"),
        ("Machine Learning Engineer, II - 3D Perception", Level.MID, "Engineer, II"),
        ("Mid-Level Software Engineer", Level.MID, "Mid-Level"),
        ("Intermediate Software Engineer", Level.MID, "Intermediate"),
        ("Software Engineer III", Level.ABOVE, "Engineer III"),
        ("Full Stack Engineer 4", Level.ABOVE, "Engineer 4"),
        ("Data Engineer 5 (Python)", Level.ABOVE, "Engineer 5"),
        ("Software Engineer (Experienced)", Level.ABOVE, "Experienced"),
        ("Software Engineer, Level 3", Level.ABOVE, "Level 3"),
    ],
)
def test_title_level(title: str, level: Level, quote: str | None) -> None:
    assert title_level(title) == (level, quote)


def test_a_version_number_is_not_a_level() -> None:
    assert title_level("Software Engineer 2.0 Platform")[0] is Level.UNSTATED


@pytest.mark.parametrize(
    ("degrees", "highest"),
    [
        (["B.S. Computer Science"], Degree.BACHELOR),
        (["Bachelor of Technology", "M.S. in Robotics"], Degree.MASTER),
        (["MS in Computer Science"], Degree.MASTER),
        (["PhD, Computer Science"], Degree.PHD),
        (["Diploma"], None),
        ([], None),
    ],
)
def test_highest_degree(degrees: list[str], highest: Degree | None) -> None:
    assert highest_degree(degrees) is highest


@pytest.mark.parametrize(
    ("title", "description", "needed"),
    [
        ("PhD Research Intern", None, Degree.PHD),
        ("AI Researcher - New Grad (PhD)", None, Degree.PHD),
        ("AI Researcher - New Grad (BS/MS)", None, None),
        (
            "Research Scientist",
            "PhD in Computer Science or a related field is required.",
            Degree.PHD,
        ),
        ("Intern", "Must be currently enrolled in a Master's or PhD program.", Degree.MASTER),
        ("Intern", "Currently pursuing a BS/MS degree in CS.", Degree.BACHELOR),
        ("Engineer", "BS, MS, or PhD in CS required.", Degree.BACHELOR),
        ("Engineer", "PhD preferred.\nBachelor's degree required.", Degree.BACHELOR),
        ("Engineer", "Master's degree or equivalent experience required.", None),
        ("Engineer", "Proficiency in MS Office required.", None),
        ("Engineer", "We have many PhDs on the team.", None),
        ("Engineer", None, None),
    ],
)
def test_required_degree(title: str, description: str | None, needed: Degree | None) -> None:
    found, quote = required_degree(title, description)
    assert found is needed
    assert (quote is None) == (needed is None)
