"""What a Greenhouse page asks beyond its listed questions (roadmap 3.4); a made-up applicant."""

from __future__ import annotations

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


def test_a_cover_letter_field_is_blank_unless_required() -> None:
    types = ("input_file", "textarea")
    optional = Question("cover_letter", "Cover Letter", Kind.COVER_LETTER, False, types)
    assert decide(optional, _ctx()).outcome is Outcome.BLANK
    required = Question("cover_letter", "Cover Letter", Kind.COVER_LETTER, True, types)
    assert decide(required, _ctx()).outcome is Outcome.REVIEW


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
