"""The fit score: explainable points, the orderings it must produce, and a stable ranking."""

from __future__ import annotations

import random

import pytest

from app.fit import WEIGHTS, Band, Degree, Fit, FitProfile, band, rank, score
from app.profile.model import Profile
from app.resume_choice import choose

# A made-up profile.
ME = FitProfile.of(["Python", "C/C++", "PyTorch", "SQL", "Docker", "React"], ["B.S. in CS"])

WELL_MATCHED = "Requirements:\n- Python\n- PyTorch\n- SQL\n- Docker"
POORLY_MATCHED = "Requirements:\n- Java\n- Kotlin\n- Scala\n- Kubernetes"


def _points(fit: Fit) -> dict[str, int]:
    return {d.name: d.points for d in fit.dimensions}


def test_the_total_is_the_weighted_sum_and_every_dimension_says_why() -> None:
    fit = score("Software Engineer II", WELL_MATCHED + "\n2+ years of experience.", ME)
    assert fit.total == round(
        sum(d.points * WEIGHTS[d.name] for d in fit.dimensions) / sum(WEIGHTS.values())
    )
    assert fit.band is band(fit.total)
    assert all(d.reasons for d in fit.dimensions)
    assert fit.reason.startswith(f"{fit.total} {fit.band}: skills ")
    assert (fit.rules_version, fit.method) == ("2026-11-27.b", "rules")


def test_skills_points_and_reasons() -> None:
    fit = score("Software Engineer", WELL_MATCHED + "\nNice to have:\n- Rust", ME)
    skills = fit.dimension("skills")
    # 4 required met + a half-weight nice-to-have missed: (4 + .5) / (4.5 + 1)
    assert skills.points == round(100 * 4.5 / 5.5)
    assert skills.reasons == (
        "meets 4 of 5 skill requirements",
        "has python pytorch sql docker",
        "missing rust(nice-to-have)",
    )
    assert fit.have == ("python", "pytorch", "sql", "docker")
    assert fit.missing == ("rust",)


def test_any_one_alternative_meets_the_requirement() -> None:
    fit = score("Software Engineer", "Requirements:\n- Java, Go, or C++", ME)
    assert fit.dimension("skills").reasons[0] == "meets 1 of 1 skill requirements"
    poor = score("Software Engineer", "Requirements:\n- Java, Go, or Rust", ME)
    assert poor.dimension("skills").reasons[-1] == "missing java/go/rust"


@pytest.mark.parametrize(
    ("description", "profile", "reason"),
    [
        (None, ME, "no description"),
        ("We value kindness.", ME, "names no skills the vocabulary knows"),
        (WELL_MATCHED, FitProfile.of([]), "the profile lists no skills"),
    ],
)
def test_no_evidence_is_neutral(description: str | None, profile: FitProfile, reason: str) -> None:
    skills = score("Software Engineer", description, profile).dimension("skills")
    assert (skills.points, skills.reasons) == (50, (reason,))


@pytest.mark.parametrize(
    ("better", "worse"),
    [
        # level: entry > unstated > II > III
        ("Software Engineer Intern", "Software Engineer"),
        ("Software Engineer", "Software Engineer II"),
        ("Software Engineer II", "Software Engineer III"),
        ("Junior Software Engineer", "Full Stack Engineer 4"),
        # function: the title names it > generic > not a software title
        ("Backend Engineer", "Software Engineer"),
        ("Software Engineer", "Hardware Reliability Engineer"),
    ],
)
def test_title_orderings(better: str, worse: str) -> None:
    assert score(better, WELL_MATCHED, ME).total > score(worse, WELL_MATCHED, ME).total


def test_held_skills_beat_missing_ones() -> None:
    assert score("Software Engineer", WELL_MATCHED, ME).total > (
        score("Software Engineer", POORLY_MATCHED, ME).total
    )


@pytest.mark.parametrize(("years", "points"), [(0, 85), (1, 85), (2, 70), (3, 50), (5, 30)])
def test_stated_years_cap_the_level(years: int, points: int) -> None:
    fit = score("Software Engineer", f"{WELL_MATCHED}\n{years}+ years of experience.", ME)
    assert fit.dimension("level").points == points  # the title alone gives 85


@pytest.mark.parametrize(
    ("profile", "points", "reason"),
    [
        (ME, 25, 'requires phd ("PhD in CS is required.")'),  # two steps short
        (FitProfile.of(["Python"], ["MS in CS"]), 40, 'requires phd ("PhD in CS is required.")'),
        (FitProfile.of(["Python"], ["PhD, CS"]), 85, "requires phd, met"),
        (
            FitProfile.of(["Python"], ["Diploma"]),
            85,
            "requires phd; education.degree not recognised",
        ),
    ],
)
def test_a_required_degree_above_the_profiles_caps_the_level(
    profile: FitProfile, points: int, reason: str
) -> None:
    level = score("Research Scientist", "PhD in CS is required.", profile).dimension("level")
    assert level.points == points
    assert reason in level.reasons


def test_function_points_follow_the_resume_choice() -> None:
    assert score("Machine Learning Engineer", None, ME).dimension("function").reasons == (
        'title names ml: "Machine Learning"',
    )
    assert _points(score("Member of Technical Staff", None, ME))["function"] == 90
    ml_work = "Train models with PyTorch, fine-tune them, statistics and machine learning."
    described = score("Software Engineer", ml_work, ME)
    assert described.dimension("function").reasons == ("ml read from the description",)
    assert described.dimension("function").points == 80
    off = score("Perception Intelligence Analyst", None, ME).dimension("function")
    assert (off.points, off.reasons) == (40, ("not a software / ML / research title",))


def test_a_given_choice_is_used_as_is() -> None:
    choice = choose("Robotics Software Engineer", None)
    assert score("Robotics Software Engineer", None, ME, choice) == score(
        "Robotics Software Engineer", None, ME
    )


@pytest.mark.parametrize(
    ("total", "expected"),
    [(100, Band.STRONG), (75, Band.STRONG), (74, Band.GOOD), (60, Band.GOOD), (59, Band.MODERATE),
     (45, Band.MODERATE), (44, Band.WEAK), (30, Band.WEAK), (29, Band.POOR), (0, Band.POOR)],
)  # fmt: skip
def test_bands(total: int, expected: Band) -> None:
    assert band(total) is expected


# --- ranking -----------------------------------------------------------------------

POSTINGS = {
    "a": ("Software Engineer Intern", WELL_MATCHED),
    "b": ("Software Engineer III", POORLY_MATCHED),
    "c": ("Software Engineer", WELL_MATCHED),
    "d": ("Software Engineer", WELL_MATCHED),  # same as c: a tie
    "e": ("Hardware Reliability Engineer", None),
    "f": ("Backend Engineer", POORLY_MATCHED),
}


def _scored() -> list[tuple[str, Fit]]:
    return [(key, score(title, text, ME)) for key, (title, text) in POSTINGS.items()]


def test_rank_is_best_first_with_fixed_tie_breaks() -> None:
    order = [key for key, _ in rank(_scored())]
    assert order[0] == "a"
    assert order.index("c") + 1 == order.index("d")  # tie broken by key, not by input order
    assert order[-1] == "b"


def test_rank_does_not_depend_on_input_order() -> None:
    items = _scored()
    expected = [key for key, _ in rank(items)]
    for seed in range(5):
        random.Random(seed).shuffle(items)
        assert [key for key, _ in rank(items)] == expected


def test_scoring_is_deterministic() -> None:
    assert all(score(*POSTINGS["a"], ME) == score(*POSTINGS["a"], ME) for _ in range(3))


def test_ties_on_total_fall_back_to_level_then_skills() -> None:
    def fit(total: int, level: int, skills: int) -> Fit:
        from app.fit import Dimension

        dims = (
            Dimension("skills", skills, 40, ("x",)),
            Dimension("level", level, 40, ("x",)),
            Dimension("function", 90, 20, ("x",)),
        )
        return Fit(total, band(total), dims, (), ())

    ranked = rank([("z", fit(70, 60, 80)), ("y", fit(70, 80, 60)), ("x", fit(70, 60, 90))])
    assert [key for key, _ in ranked] == ["y", "x", "z"]


def test_from_profile_reads_skills_and_degrees_only() -> None:
    profile = Profile.model_validate(
        {
            "version": 1,
            "personal": {
                "first_name": "Test",
                "last_name": "Person",
                "email": "test@example.com",
                "phone": "555-0100",
            },
            "education": [
                {"school": "Example U", "degree": "B.S.", "major": "CS"},
                {"school": "Example U", "degree": "M.S.", "major": "CS"},
            ],
            "skills": {"languages": ["Python", "C/C++"], "ml": ["PyTorch"]},
            "resumes": {
                "sde": "a.pdf",
                "ml": "b.pdf",
                "cv": "c.pdf",
                "research": "d.pdf",
                "master": "e.pdf",
            },  # fmt: skip
        }
    )
    fit_profile = FitProfile.from_profile(profile)
    assert [t.name for t in fit_profile.skills] == ["python", "c", "c++", "pytorch"]
    assert fit_profile.degree is Degree.MASTER
