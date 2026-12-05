"""What a Greenhouse page asks beyond its listed questions (roadmap 3.4); a made-up applicant."""

from __future__ import annotations

import dataclasses

from app.browser.playwright_browser import pick_option
from app.drafting.questions import Kind
from app.fillers import FillContext, Outcome, Question, decide
from app.fillers.greenhouse import standard_extras
from app.profile.model import Profile
from tests.unit.fillers.test_mapper import ME


def test_the_extras_come_from_the_profile_with_the_other_wordings_of_each_answer() -> None:
    extras = {e.key: e for e in standard_extras(Profile.model_validate(ME))}
    assert extras["candidate-location"].value == "Testville, New Jersey, United States"
    assert extras["candidate-location"].search == "Testville"
    assert extras["gender"].value == "Female"
    assert extras["hispanic_ethnicity"].value == "No"
    assert extras["veteran_status"].value == "I am not a protected veteran"
    # "decline" is the profile's own word, written in the form's wording of it
    assert "I do not want to answer" in {
        extras["disability_status"].value,
        *extras["disability_status"].alternatives,
    }


def test_nothing_in_the_profile_means_no_extra() -> None:
    bare = {
        **ME,
        "eeo": {},
        "education": [],
        "experience": [],
        "personal": {**ME["personal"], "address": {"city": "Testville"}},
    }
    assert standard_extras(Profile.model_validate(bare)) == []


def test_an_option_is_the_one_that_says_the_answer_never_a_near_miss() -> None:
    options = ["Yes", "No", "No, I do not have a disability", "Notes"]
    assert pick_option(options, ["No"]) == 1  # exact beats "No, I do ..." and "Notes"
    assert pick_option(options, ["No, I do not have a disability and never did", "No"]) == 1
    assert pick_option(["I am not a protected veteran"], ["I am not a veteran"]) is None
    assert pick_option(["United States +1", "Canada +1"], ["United States"]) == 0
    # "&" and "and" are the same word, either way round
    majors = ["Electronics", "Electrical & Computer Engineering", "Other"]
    assert pick_option(majors, ["Electrical and Computer Engineering"]) == 1
    assert pick_option(["Arts and Letters"], ["Arts & Letters"]) == 0
    assert (
        pick_option(majors, ["Electronics with Honors in Data Science"]) is None
    )  # not a near miss
    assert pick_option(["Yes"], ["Maybe"]) is None


def _ctx(ats: str = "greenhouse") -> FillContext:
    return FillContext(Profile.model_validate(ME), "Acme", "Intern", "/p/sde.pdf", {}, ats)


def _q(key: str, label: str, *, required: bool = True) -> Question:
    return Question(key, label, Kind.OTHER, required, ("input_text",))


def test_greenhouse_names_and_phone() -> None:
    assert decide(_q("first_name", "First Name"), _ctx()).value == "Ada"
    assert decide(_q("last_name", "Last Name"), _ctx()).value == "Lovelace-Fixture"
    assert decide(_q("preferred_name", "Preferred First Name", required=False), _ctx()).value == (
        "Addie"
    )
    # Greenhouse's phone box works out the country from the +code; Lever's takes what's written
    assert decide(_q("phone", "Phone"), _ctx()).value == "+15550107777"
    assert decide(_q("phone", "Phone"), _ctx("lever")).value == "555 010 7777"


def _with_letter(ctx: FillContext, text: str = "", tried: bool = False) -> FillContext:
    return dataclasses.replace(ctx, cover_text=text, cover_tried=tried)


def test_every_cover_letter_box_gets_the_letter_optional_ones_too() -> None:
    types = ("input_file", "textarea")
    for required in (False, True):
        box = Question("cover_letter", "Cover Letter", Kind.COVER_LETTER, required, types)
        got = decide(box, _with_letter(_ctx(), "Dear Acme Hiring Team,"))
        assert got.outcome is Outcome.FILL and got.source == "cover:letter"
        assert got.value == "Dear Acme Hiring Team,"
    # a custom question on any ATS, recognised by its label, gets it too
    custom = Question("question_9", "Cover letter", Kind.COVER_LETTER, False, ("textarea",))
    assert decide(custom, _with_letter(_ctx("ashby"), "Dear Acme,")).source == "cover:letter"


def test_a_form_waits_for_a_letter_that_is_not_written_yet() -> None:
    optional = Question("cover_letter", "Cover Letter", Kind.COVER_LETTER, False, ("input_file",))
    waiting = decide(optional, _ctx())
    assert waiting.outcome is Outcome.REVIEW and waiting.reason == "waiting for its cover letter"


def test_a_letter_that_failed_its_checks_is_never_sent() -> None:
    types = ("input_file", "textarea")
    optional = Question("cover_letter", "Cover Letter", Kind.COVER_LETTER, False, types)
    assert decide(optional, _with_letter(_ctx(), tried=True)).outcome is Outcome.BLANK
    required = Question("cover_letter", "Cover Letter", Kind.COVER_LETTER, True, types)
    assert decide(required, _with_letter(_ctx(), tried=True)).outcome is Outcome.REVIEW


def test_employment_and_education_come_from_the_profiles_first_entries() -> None:
    extras = {e.key: e for e in standard_extras(Profile.model_validate(ME))}
    assert extras["company-name-0"].value == "Initech"
    assert extras["title-0"].value == "Software Intern"
    assert extras["current-role-0_1"].kind == "checkbox"  # a current job: no end date
    assert "end-date-year-0" not in extras
    school = extras["school--0"]
    assert school.value == "Example State University - New Brunswick" and school.search == (
        "Example State University"
    )
    assert extras["degree--0"].value == "Bachelor's"
    assert extras["discipline--0"].value == "Computer Science"
    assert (extras["start-month--0"].value, extras["start-year--0"].value) == ("September", "2024")
    assert (extras["end-month--0"].value, extras["end-year--0"].value) == ("May", "2027")


def test_every_job_and_the_two_latest_schools_are_added_by_add_another() -> None:
    me = {
        **ME,
        "experience": [
            *ME["experience"],
            {"company": "Hooli", "title": "RA", "start": "2023-01", "end": "2023-12"},
            {"company": "Pied Piper", "title": "Analyst", "start": "2021-06", "end": "2022-08"},
            {"company": "Fourth", "title": "Ignored", "start": "2019-01", "end": "2019-06"},
        ],
        "education": [
            *ME["education"],
            {
                "school": "Far Away Institute",
                "school_if_none": "Other",
                "degree": "BTech",
                "major": "Maths",
                "start": "2018-08",
                "end": "2022-05",
            },
            {"school": "Third", "degree": "Diploma", "major": "Art"},
        ],
    }
    extras = {e.key: e for e in standard_extras(Profile.model_validate(me))}
    assert [extras[f"company-name-{n}"].value for n in range(3)] == [
        "Initech",
        "Hooli",
        "Pied Piper",
    ]
    assert "company-name-3" not in extras  # three jobs: all of mine
    assert extras["company-name-0"].reveal == ""  # the first entry is on the page
    assert extras["company-name-1"].reveal == extras["end-date-year-2"].reveal != ""
    assert "end-date-year-1" in extras and "current-role-0_1" in extras
    assert "current-role-1_1" not in extras  # an ended job has an end date
    assert extras["school--0"].reveal == "" and extras["school--1"].reveal != ""
    assert "school--2" not in extras  # the two most recent schools
    far = extras["school--1"]
    assert far.fallback == "Other" and "Other" in far.alternatives and far.base == "school--0"
    assert extras["school--0"].searches == ("Example State",)  # its other name, tried next
    assert extras["school--0"].fallback == "Other"  # a school the list lacks: "Other"
    assert extras["company-name-1"].base == "company-name-0"
    assert extras["current-role-0_1"].base == "" and extras["end-year--1"].base == "end-year--0"
    assert extras["end-year--1"].reveal == far.reveal


def test_a_campus_is_never_guessed() -> None:
    campuses = [
        "Example, the State University - Camden",
        "Example, the State University - Newark",
        "Example, the State University - New Brunswick",
    ]
    # two campuses start the same way: not a match; the campus in the wording is
    assert pick_option(campuses, ["Example, The State University"]) is None
    assert (
        pick_option(
            campuses, ["Example, The State University", "Example University - New Brunswick"]
        )
        == 2
    )
    assert pick_option(campuses, ["Example University - Newark"]) == 1
    assert pick_option(campuses, ["Example University - Hoboken"]) is None
    # an exact wording beats a looser one that came first
    assert pick_option(["Bachelor's Degree", "Bachelor's"], ["Bachelor", "Bachelor's"]) == 1
