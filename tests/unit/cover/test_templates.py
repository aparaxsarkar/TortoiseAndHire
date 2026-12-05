"""The letter with blanks (roadmap 3.9): every variant reads right and passes the wording check
for typical blanks, so an edit to a sentence that breaks the voice is caught here.
Every company is made up."""

from __future__ import annotations

import itertools
from pathlib import Path

import pytest
import yaml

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

HOOK = "designs, builds and operates its own satellite constellations"


def _domain(sector: str = "space", skills: tuple[str, ...] = ("Python", "Docker")) -> Slots:
    return Slots(Family.DOMAIN, HOOK, sector, skills=skills)


def test_a_domain_letter_tells_the_story_of_moving_into_the_field() -> None:
    letter = compose(_domain(), EXAMPLE, employer="Muon Space", track=Track.SDE, seed=0)
    assert letter.salutation == "Dear Muon Space Hiring Team,"
    p1, p2, p3 = letter.paragraphs
    assert p1.startswith(
        "Muon Space designs, builds and operates its own satellite constellations."
    )
    assert "worked in energy and in education" in p1 and "which happens to be space" in p1
    assert "Work in space is critical, and it has to be done right the first time." in p1
    assert p1.endswith("I love working on things that actually matter, and this is one of them.")
    assert "satellite" not in p1.split("constellations.")[-1]  # nothing more about the field
    assert "Initech" in p2
    assert "I have worked extensively with Python and Docker" in p2
    assert "take ownership of projects quickly" in p2 and "required for this role" not in p2
    assert p3.startswith("Thank you for your time. I hope to hear from you soon")


def test_a_field_the_applicant_has_worked_in_is_not_a_new_challenge() -> None:
    energy = compose(_domain("oil and gas"), EXAMPLE, employer="Gridwell", track=Track.SDE, seed=0)
    assert (
        "I have already worked in energy, at Initech, and I want to keep working in it"
        in (energy.paragraphs[0])
    )
    assert "my next challenge" not in energy.paragraphs[0]
    school = compose(_domain("education"), EXAMPLE, employer="Tutorly", track=Track.SDE, seed=0)
    assert (
        "I have already worked in education, as a lecturer at Springfield College"
        in school.paragraphs[0]
    )
    assert "Work in education is crucial, and it has to be done well." in school.paragraphs[0]
    assert "critical" not in school.paragraphs[0]  # education is crucial, not critical
    assert past_sector("space", EXAMPLE) is None and past_sector("finance", EXAMPLE) is None
    assert past_sector("renewable energy", EXAMPLE) is not None


def test_a_company_whose_work_is_not_critical_gets_the_things_people_use_line() -> None:
    slots = Slots(Family.EVERYDAY, "makes vacuum cleaners and kitchen appliances")
    letter = compose(slots, EXAMPLE, employer="Homeware Inc.", track=Track.SDE, seed=0)
    p1 = letter.paragraphs[0]
    assert p1.startswith("Homeware makes vacuum cleaners and kitchen appliances.")
    assert "I love working on things that people actually use" in p1
    assert "critical" not in p1 and "next challenge" in p1  # no claim that it is critical


def test_a_technology_company_gets_the_applied_work_to_the_technology_story() -> None:
    slots = Slots(Family.TECH, "builds a cloud database", product="Atlas")
    letter = compose(slots, EXAMPLE, employer="DataCo, Inc.", track=Track.SDE, seed=0)
    assert letter.salutation == "Dear DataCo Hiring Team,"  # no "Inc."
    p1 = letter.paragraphs[0]
    assert "DataCo builds a cloud database." in p1 and "work on the technology itself" in p1
    assert "Atlas is where I would like to do that" in p1
    plain = compose(
        Slots(Family.TECH, "builds tools"), EXAMPLE, employer="Toolco", track=Track.SDE, seed=0
    )
    assert "Toolco is where I would like to do that" in plain.paragraphs[0]  # no product named


def test_the_project_follows_the_kind_of_role() -> None:
    sde = compose(_domain(), EXAMPLE, employer="Acme", track=Track.SDE, seed=0).paragraphs[1]
    ml = compose(_domain(), EXAMPLE, employer="Acme", track=Track.ML, seed=0).paragraphs[1]
    assert "Initech" in sde and "Fixture Labs" not in sde
    assert "Fixture Labs" in ml and "LoRA" in ml and "Initech" not in ml
    assert "autograding" not in sde + ml  # not the grading pipeline
    assert track_for("sde") is Track.SDE and track_for("ml") is Track.ML
    assert track_for("research") is Track.ML and track_for("cv") is Track.ML


def test_the_tools_are_named_only_when_there_are_some() -> None:
    none = compose(_domain(skills=()), EXAMPLE, employer="Acme", track=Track.SDE, seed=0)
    assert "worked extensively" not in none.paragraphs[1]
    three = compose(
        _domain(skills=("Python", "Go", "Rust", "Docker")),
        EXAMPLE,
        employer="A",
        track=Track.SDE,
        seed=0,
    )
    assert "worked extensively with Python, Go and Rust" in three.paragraphs[1]  # three at most
    one = compose(_domain(skills=("Java",)), EXAMPLE, employer="A", track=Track.SDE, seed=0)
    assert "worked extensively with Java," in one.paragraphs[1]
    other = compose(_domain(), EXAMPLE, employer="A", track=Track.SDE, seed=1)
    assert "with Python and Docker, and I can take ownership" in other.paragraphs[1]


def test_a_job_always_gets_the_same_variant_and_other_jobs_can_differ() -> None:
    again = [
        compose(_domain(), EXAMPLE, employer="Acme", track=Track.SDE, seed=4) for _ in range(2)
    ]
    assert again[0] == again[1]
    seen = {
        compose(_domain(), EXAMPLE, employer="Acme", track=Track.SDE, seed=s).body for s in range(6)
    }
    assert len(seen) > 1


def _slots(family: Family) -> Slots:
    if family is Family.DOMAIN:
        return Slots(family, HOOK, "space", skills=("Python",))
    return Slots(family, HOOK, product="Atlas", skills=("Python",))


def test_no_blank_is_left_unfilled() -> None:
    for family, track, seed in itertools.product(Family, Track, range(4)):
        text = compose(_slots(family), EXAMPLE, employer="Acme", track=track, seed=seed).body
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
    Slots(Family.TECH, "builds a cloud database used by developers", product="Atlas",
          skills=("Go", "Python")),
    Slots(Family.TECH, "builds developer tools"),
    Slots(Family.EVERYDAY, "makes vacuum cleaners and kitchen appliances", skills=("Python",)),
]  # fmt: skip


@pytest.mark.parametrize("track", list(Track))
@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("slots", TYPICAL)
def test_every_variant_passes_the_wording_check_for_typical_blanks(
    slots: Slots, seed: int, track: Track
) -> None:
    letter = compose(slots, EXAMPLE, employer="Muon Space", track=track, seed=seed)
    assert lint(letter, company="Muon Space", templated=True, voice=EXAMPLE.voice) == [], (
        letter.body
    )


def test_every_sentence_of_every_variant_exists_for_both_tracks() -> None:
    assert len(EXAMPLE.fit[Track.SDE]) == len(EXAMPLE.fit[Track.ML]) >= 2


def test_names_are_cleaned_for_a_letter() -> None:
    assert employer_name("Acme Robotics, Inc.") == "Acme Robotics"
    assert employer_name("Acme  Labs LLC") == "Acme Labs"
    assert employer_name("Corporation Street Ltd") == "Corporation Street"
    assert employer_name("Tenstorrent University Jobs") == "Tenstorrent"
    assert employer_name("Acme Careers, Inc.") == "Acme"
    assert employer_name("Jobs") == "Jobs"  # nothing left to strip it to
    assert role_name("Software Engineering Intern (Summer 2027)") == "Software Engineering Intern"
    assert role_name("Research Engineer - Applied AI Team") == "Research Engineer"
    assert role_name("Backend Engineer") == "Backend Engineer"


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
            {"domain_new": ["{employer} {hook}. {sector} {mystery}"]},
            "unknown blank {mystery}",
        ),
        ({"domain_new": ["{employer} {hook}. {stakes}"]}, "unknown blank {stakes}"),
        ({"domain_new": ["{employer} {hook}."]}, "every variant must have {sector}"),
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
