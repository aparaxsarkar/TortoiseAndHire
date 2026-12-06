"""The letter with blanks (roadmap 3.9): every variant reads right and passes the wording check
for typical blanks, so an edit to a sentence that breaks the voice is caught here.
Every company is made up."""

from __future__ import annotations

import itertools
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from app.cover.letter import Letter
from app.cover.style import lint
from app.cover.templates import (
    EXAMPLE,
    EXAMPLE_YAML,
    TEMPLATE_FILE,
    Family,
    Slots,
    TemplateError,
    Track,
    compose,
    employer_name,
    load_templates,
    parse_templates,
    past_sector,
    role_name,
    track_for,
)

RESPECT = "reusable rockets"


def _letter(
    slots: Slots, *, employer: str = "Muon Space", track: Track = Track.SDE, seed: int = 0
) -> Letter:
    return compose(slots, EXAMPLE, employer=employer, track=track, seed=seed)


def _domain(
    sector: str = "space", respect: str = RESPECT, skills: tuple[str, ...] = ("Python", "Docker")
) -> Slots:
    return Slots(Family.DOMAIN, respect, sector, skills=skills)


def test_a_domain_letter_opens_with_something_the_company_did_not_what_it_does() -> None:
    letter = _letter(_domain())
    assert letter.salutation == "Dear Muon Space Hiring Team,"
    p1, p2, p3 = letter.paragraphs
    assert p1.startswith("What Muon Space has done with reusable rockets is the kind of work")
    assert "Work in space is critical, and it has to be done right the first time." in p1
    assert p1.endswith(
        "I love stress testing ideas and working on things that actually matter, "
        "and that is what interests me about working at Muon Space."
    )
    assert "next challenge" not in p1
    assert "Initech" in p2 and "which taught me to work in a team" in p2
    assert "under pressure and tight time constraints" in p2 and "runs by the deadline" not in p2
    assert "I have worked extensively with Python and Docker" in p2
    assert p3 == (
        "Thank you for your time. I hope to hear from you soon, and I would be glad to discuss "
        "this role at Muon Space further."
    )


def test_a_company_nothing_concrete_was_found_about_is_only_named() -> None:
    p1 = _letter(_domain(respect="")).paragraphs[0]
    assert p1.startswith("Work in space is critical")
    assert p1.endswith("and that is what interests me about working at Muon Space.")  # named
    assert "What Muon Space has done" not in p1


def test_what_makes_me_good_at_the_work_follows_the_kind_of_company() -> None:
    stress = "I love stress testing ideas and working on things that actually matter"
    curious = "I am curious to learn and I love coming up with creative solutions"
    innovate = "I love to brainstorm new ideas and challenge the way things are done"
    for sector in ("space", "finance", "health care", "logistics"):  # mistakes are costly
        assert stress in _letter(_domain(sector)).paragraphs[0], sector
    for sector in ("education", "edtech", "online learning"):  # creative, whatever the kind
        for family in (Family.DOMAIN, Family.EVERYDAY, Family.TECH):
            p1 = _letter(Slots(family, "", sector)).paragraphs[0]
            assert curious in p1 and "stress testing" not in p1, (family, sector)
    assert innovate in _letter(Slots(Family.TECH, "", "developer tools")).paragraphs[0]
    assert curious in _letter(Slots(Family.EVERYDAY, "", "retail")).paragraphs[0]


def test_energy_and_education_come_into_a_letter_only_for_a_company_in_that_field() -> None:
    kept = "I have already worked in energy, at Initech, and I want to keep working in it"
    energy = _letter(_domain("oil and gas"), employer="Gridwell").paragraphs[0]
    assert kept in energy and "Work in oil and gas is critical" in energy
    worked = "I have already worked in education, as a lecturer at Springfield College"
    for family in (Family.DOMAIN, Family.EVERYDAY, Family.TECH):  # whatever the kind
        school = _letter(Slots(family, RESPECT, "education"), employer="Tutorly").paragraphs[0]
        assert worked in school, family
        assert "Work in education is crucial, and it has to be done well." in school
        assert "critical" not in school  # education is crucial, not critical
    # ... and never otherwise
    for family, sector in itertools.product(Family, ("space", "finance", "retail", "cloud")):
        for respect in (RESPECT, ""):
            p1 = _letter(Slots(family, respect, sector)).paragraphs[0]
            assert "energy" not in p1 and "education" not in p1, (family, sector)
    assert past_sector("space", EXAMPLE) is None and past_sector("finance", EXAMPLE) is None
    assert past_sector("renewable energy", EXAMPLE) is not None


def test_a_company_whose_work_is_not_critical_gets_the_things_people_use_line() -> None:
    slots = Slots(Family.EVERYDAY, "vacuum cleaners and kitchen appliances", "retail")
    p1 = _letter(slots, employer="Homeware Inc.").paragraphs[0]
    assert p1.startswith("What Homeware has done with vacuum cleaners and kitchen appliances")
    assert "I love working on things that people actually use" in p1
    assert "critical" not in p1 and "stress testing" not in p1
    bare = _letter(Slots(Family.EVERYDAY, "", "retail"), employer="Homeware Inc.")
    assert "what interests me about working at Homeware" in bare.paragraphs[0]


def test_a_technology_company_gets_a_line_about_new_ideas_and_nothing_about_energy() -> None:
    slots = Slots(Family.TECH, "its open chip architecture", "developer tools", product="Atlas")
    letter = _letter(slots, employer="DataCo, Inc.")
    assert letter.salutation == "Dear DataCo Hiring Team,"  # no "Inc."
    p1 = letter.paragraphs[0]
    assert p1.startswith("What DataCo has done with its open chip architecture")
    assert "brainstorm new ideas" in p1 and "internships" not in p1
    plain = _letter(Slots(Family.TECH, "", "cloud"), employer="Toolco").paragraphs[0]
    assert plain.startswith("I love to brainstorm new ideas")  # nothing said about the company
    assert plain.endswith("and that is what interests me about working at Toolco.")


def test_the_project_follows_the_kind_of_role() -> None:
    sde = _letter(_domain(), employer="Acme").paragraphs[1]
    ml = _letter(_domain(), employer="Acme", track=Track.ML).paragraphs[1]
    assert "Initech" in sde and "Fixture Labs" not in sde
    assert "Fixture Labs" in ml and "LoRA" in ml and "Initech" not in ml
    assert "autograding" not in sde + ml  # not the grading pipeline
    assert track_for("sde") is Track.SDE and track_for("ml") is Track.ML
    assert track_for("research") is Track.ML and track_for("cv") is Track.ML


def test_the_tools_are_named_only_when_there_are_some() -> None:
    none = _letter(_domain(skills=()), employer="Acme")
    assert "worked extensively" not in none.paragraphs[1]
    four = _domain(skills=("Python", "Go", "Rust", "Docker"))
    three = _letter(four, employer="A")
    assert "worked extensively with Python, Go and Rust" in three.paragraphs[1]  # three at most
    one = _letter(_domain(skills=("Java",)), employer="A")
    assert "worked extensively with Java," in one.paragraphs[1]
    assert "required for this role" not in three.paragraphs[1] + one.paragraphs[1]


def test_a_job_always_gets_the_same_letter() -> None:
    again = [_letter(_domain(), employer="Acme", seed=4) for _ in range(2)]
    assert again[0] == again[1]


def _slots(family: Family) -> Slots:
    if family is Family.DOMAIN:
        return Slots(family, RESPECT, "space", skills=("Python",))
    return Slots(family, RESPECT, "retail", product="Atlas", skills=("Python",))


def test_no_blank_is_left_unfilled() -> None:
    for family, track, seed, respect in itertools.product(Family, Track, range(4), (RESPECT, "")):
        slots = replace(_slots(family), respect=respect)
        text = _letter(slots, employer="Acme", track=track, seed=seed).body
        assert "{" not in text and "}" not in text and "  " not in text


SEEDS = range(
    max(
        len(EXAMPLE.domain_new),
        len(EXAMPLE.domain_same),
        len(EXAMPLE.everyday),
        len(EXAMPLE.tech),
        len(EXAMPLE.close),
        len(EXAMPLE.skills),
        2,
    )
)
TYPICAL = [
    _domain(),
    _domain("finance", skills=()),
    _domain("oil and gas"),
    _domain("education", skills=("Java",)),
    _domain("space", respect=""),
    _domain("education", respect=""),
    Slots(Family.TECH, "its cloud database", "cloud", product="Atlas", skills=("Go", "Python")),
    Slots(Family.TECH, "", "developer tools"),
    Slots(Family.TECH, "its tutoring platform", "education"),
    Slots(Family.EVERYDAY, "vacuum cleaners and kitchen appliances", "retail", skills=("Python",)),
    Slots(Family.EVERYDAY, "", "education"),
]  # fmt: skip


@pytest.mark.parametrize("track", list(Track))
@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("slots", TYPICAL)
def test_every_variant_passes_the_wording_check_for_typical_blanks(
    slots: Slots, seed: int, track: Track
) -> None:
    letter = _letter(slots, track=track, seed=seed)
    assert lint(letter, company="Muon Space", templated=True, voice=EXAMPLE.voice) == [], (
        letter.body
    )


def test_every_kind_of_role_has_a_paragraph() -> None:
    assert len(EXAMPLE.fit[Track.SDE]) >= 1 and len(EXAMPLE.fit[Track.ML]) >= 1


def test_names_are_cleaned_for_a_letter() -> None:
    assert employer_name("Acme Robotics, Inc.") == "Acme Robotics"
    assert employer_name("Acme  Labs LLC") == "Acme Labs"
    assert employer_name("Corporation Street Ltd") == "Corporation Street"
    assert employer_name("Tenstorrent University Jobs") == "Tenstorrent"
    assert employer_name("Acme Careers, Inc.") == "Acme"
    assert employer_name("ATOMS Careers page") == "ATOMS"
    assert employer_name("DMC Engineering - Campus Recruiting") == "DMC Engineering"
    assert employer_name("Acme Career Site") == "Acme"
    assert employer_name("Jobs") == "Jobs"  # nothing left to strip it to
    assert role_name("Software Engineering Intern (Summer 2027)") == "Software Engineering Intern"
    assert role_name("Research Engineer - Applied AI Team") == "Research Engineer"
    assert role_name("Backend Engineer") == "Backend Engineer"
    # a posting under a program names its employer before a colon: that is not part of the role
    assert role_name("ProFound Therapeutics: AI/ML Engineering") == "AI/ML Engineering"
    assert role_name("Co-Op: Software Engineer") == "Co-Op: Software Engineer"  # a job word


# --- the applicant's own file (in the private folder) ---------------------------------------


def _data() -> dict[str, object]:
    loaded = yaml.safe_load(EXAMPLE_YAML)
    assert isinstance(loaded, dict)
    return loaded


def test_the_example_is_a_valid_file_and_a_file_in_the_private_folder_is_loaded(
    tmp_path: Path,
) -> None:
    assert parse_templates(_data()) == EXAMPLE  # (the example parses to itself)
    (tmp_path / TEMPLATE_FILE).write_text(EXAMPLE_YAML, encoding="utf-8")
    assert load_templates(tmp_path).version == "example.1"


def test_a_missing_file_says_how_to_start_one(tmp_path: Path) -> None:
    with pytest.raises(TemplateError, match="--init-template"):
        load_templates(tmp_path)


def test_a_broken_file_says_what_to_fix(tmp_path: Path) -> None:
    (tmp_path / TEMPLATE_FILE).write_text("version: [unclosed", encoding="utf-8")
    with pytest.raises(TemplateError, match="not valid YAML"):
        load_templates(tmp_path)


def _broken(**changes: object) -> dict[str, object]:
    return {**_data(), **changes}


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        (
            {"domain_new": ["{respect_line} {sector} {personal} {mystery}"]},
            "unknown blank {mystery}",
        ),
        ({"domain_new": ["{respect_line} {personal} {stakes}"]}, "unknown blank {stakes}"),
        ({"domain_new": ["{respect_line} {personal}"]}, "every variant must have {sector}"),
        ({"domain_new": ["{respect_line} {sector}"]}, "every variant must have {personal}"),
        ({"domain_new": ["{respect_line} {sector} {personal} {named}"]}, "unknown blank {named}"),
        ({"respect_line": "What {employer} did is good."}, "respect_line: needs {respect}"),
        ({"respect_line": "What {employer} did with {respect} and {oops}."}, "unknown blank"),
        ({"stress_line": "I love stress testing ideas."}, "stress_line: needs {employer}"),
        ({"stress_line": ""}, "stress_line: needs a sentence"),
        ({"curious_line": "I am curious about {oops}."}, "unknown blank"),
        ({"innovate_line": 5}, "innovate_line: needs a sentence"),
        ({"curious_sectors": "("}, "curious_sectors"),
        ({"close": ["Thanks for {mystery}."]}, "unknown blank {mystery}"),
        ({"everyday": ["{respect_line}"]}, "every variant must have {personal}"),
        ({"everyday": []}, "everyday: needs a list"),
        ({"tech": []}, "tech: needs a list"),
        ({"close": "Thank you."}, "close: needs a list"),
        ({"skills": ["I work in tools."]}, "every variant must have {skills}"),
        ({"fit": {"sde": ["{skills_sentence}"]}}, "fit.ml"),
        ({"fit": {"sde": ["no blank"], "ml": ["{skills_sentence}"]}}, "{skills_sentence}"),
        ({"past_sectors": [{"name": "x", "pattern": "(", "where": "y"}]}, "past_sectors"),
        (
            {"past_sectors": [{"name": "x", "pattern": "x", "where": "y", "matters": "{oops}"}]},
            "may only use",
        ),
    ],
)
def test_each_mistake_in_the_file_is_named(changes: dict[str, object], message: str) -> None:
    with pytest.raises(TemplateError, match=message.replace("{", r"\{").replace("}", r"\}")):
        parse_templates(_broken(**changes))
    with pytest.raises(TemplateError):
        parse_templates("not a mapping")


def test_the_example_in_the_repository_is_marked_as_one() -> None:
    """The real sentences are personal data and live in the private folder, never here: the
    example is a fictional applicant's, and says so in its version."""
    assert EXAMPLE.version.startswith("example")
    assert "Initech" in EXAMPLE_YAML and "Fixture Labs" in EXAMPLE_YAML
