"""What goes into each question (roadmap 3.3b): a made-up applicant, made-up questions.

The rules that matter most: eligibility answers are the profile's, verbatim, and never
inferred; an attestation is only ever a standing answer; a required question nothing can
answer is review, an optional one is blank; no decision carries a value in its repr.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import replace
from typing import Any

import pytest

from app.drafting.questions import Kind
from app.fillers import FillContext, Outcome, Question, decide, decide_all, question_from_stored
from app.profile.model import Profile

ME: dict[str, Any] = {
    "version": 2,
    "personal": {
        "first_name": "Ada",
        "last_name": "Lovelace-Fixture",
        "email": "ada.example@mail.test",
        "phone": "555 010 7777",
        "phone_e164": "+15550107777",
        "preferred_name": "Addie",
        "pronouns": "she/her",
        "address": {"street": "1 Test Way", "city": "Testville", "state": ["NJ"],
                    "postal_code": "07000", "country": "USA"},
    },  # fmt: skip
    "links": {"linkedin": "https://linkedin.example/in/ada", "github": "https://github.example/ada"},
    "work_authorization": {
        "us_citizen": False,
        "authorized_us": True,
        "require_sponsorship_now_or_future": True,
        "require_sponsorship_now": False,
        "us_citizen_or_lpr": False,
        "us_person_itar": False,
        "hold_clearance": "none",
        "can_obtain_clearance": False,
        "embargoed_country_ties": False,
        "citizenship": "Testland",
    },
    "logistics": {
        "willing_to_relocate": True,
        "onsite_ok": "yes",
        "earliest_start_date": "2027-06-01",
        "earliest_start_internship": "2027-05-17",
    },
    "compensation": {"salary_expectation": "$40/hour"},
    "previous_employers": [{"names": ["Globex"], "worked_here_before": True}],
    "worked_here_before_default": False,
    "education": [
        {
            "school": "Example State University",
            "school_dropdown_labels": ["Example State University - New Brunswick", "Example State"],
            "degree": "Bachelor of Science",
            "degree_dropdown_labels": ["Bachelor's", "Bachelors Degree"],
            "major": "Computer Science",
            "gpa": "3.7",
            "gpa_4_scale": "3.7",
            "start": "2024-09",
            "end": "2027-05-15",
            "end_is_expected": True,
        }
    ],
    "experience": [
        {"company": "Initech", "title": "Software Intern", "current": True},
    ],
    "eeo": {
        "gender": "Female",
        "race_ethnicity": "Asian",
        "race_dropdown_labels": ["Asian", "Asian (Not Hispanic or Latino)"],
        "hispanic_latino": False,
        "veteran_status": False,
        "disability_status": "decline",
    },
    "resumes": {"sde": "r/sde.pdf", "ml": "r/ml.pdf", "cv": "r/cv.pdf", "research": "r/re.pdf",
                "master": "r/m.pdf"},
    "exam_scores": {"sat": "none", "act": "none", "gre": "311"},
    "standing_answers": [
        {"matches": "ai notetaker", "answer": "Yes, I consent"},
        {"matches": "high school name", "answer": "Fixture High School"},
    ],
}  # fmt: skip


def _ctx(**over: Any) -> FillContext:
    profile = Profile.model_validate({**ME, **over})
    return FillContext(profile, "Acme", "Software Engineer Intern", "/p/sde.pdf",
                       {"cards[c][field0]": "A drafted answer."})  # fmt: skip


def _q(
    label: str,
    kind: Kind = Kind.OTHER,
    *,
    key: str = "cards[c][field9]",
    required: bool = True,
    options: tuple[str, ...] = (),
    types: tuple[str, ...] | None = None,
) -> Question:
    default = ("multi_value_single_select",) if options else ("input_text",)
    return Question(key, label, kind, required, types or default, options)


YN = ("Yes", "No")


def _fill(q: Question, ctx: FillContext | None = None) -> tuple[str, str]:
    d = decide(q, ctx or _ctx())
    assert d.outcome is Outcome.FILL, (d.outcome, d.reason)
    return d.value, d.source


# --- fixed fields -------------------------------------------------------------------------


def test_the_fixed_fields_come_from_the_profile() -> None:
    c = _ctx()
    assert _fill(_q("Full name", key="name"), c)[0] == "Ada Lovelace-Fixture"
    assert _fill(_q("Email", key="email"), c)[0] == "ada.example@mail.test"
    assert _fill(_q("Phone", key="phone", required=False), c)[0] == "555 010 7777"
    assert (
        _fill(_q("Resume/CV", Kind.FILE, key="resume", types=("input_file",)), c)[0] == "/p/sde.pdf"
    )
    assert _fill(_q("LinkedIn URL", key="urls[LinkedIn]", required=False), c)[0].endswith("/in/ada")
    assert _fill(_q("Current location", key="location"), c)[0] == "Testville, NJ"


def test_a_missing_link_is_blank_when_optional_and_review_when_required() -> None:
    d = decide(_q("Portfolio URL", key="urls[Portfolio]", required=False), _ctx())
    assert d.outcome is Outcome.BLANK
    d = decide(_q("Portfolio URL", key="urls[Portfolio]", required=True), _ctx())
    assert d.outcome is Outcome.REVIEW


def test_additional_information_is_left_empty() -> None:
    d = decide(_q("Additional information", Kind.NOTE, key="comments", required=False), _ctx())
    assert d.outcome is Outcome.BLANK


def test_current_company_only_when_the_job_is_current() -> None:
    assert _fill(_q("Current company", key="org", required=False))[0] == "Initech"
    c = _ctx(experience=[{"company": "Initech", "title": "Intern", "current": False}])
    assert decide(_q("Current company", key="org", required=False), c).outcome is Outcome.BLANK


# --- eligibility: the profile's answers, verbatim ----------------------------------------


def test_work_authorization_and_sponsorship_are_the_profiles_answers() -> None:
    assert (
        _fill(
            _q(
                "Are you legally authorized to work in the United States?",
                Kind.ELIGIBILITY,
                options=YN,
            )
        )[0]
        == "Yes"
    )
    assert (
        _fill(
            _q(
                "Will you now or in the future require sponsorship for employment visa status?",
                Kind.ELIGIBILITY,
                options=YN,
            )
        )[0]
        == "Yes"
    )
    # "currently" only asks about now
    assert (
        _fill(_q("Do you currently require visa sponsorship?", Kind.ELIGIBILITY, options=YN))[0]
        == "No"
    )


def test_without_sponsorship_flips_the_polarity() -> None:
    q = _q(
        "Are you eligible to work in the US without visa sponsorship?", Kind.ELIGIBILITY, options=YN
    )
    assert _fill(q)[0] == "No"  # the profile says sponsorship IS needed


def test_a_question_the_profile_does_not_answer_is_review_never_a_guess() -> None:
    c = _ctx(work_authorization={"authorized_us": None})
    q = _q("Are you authorized to work in the United States?", Kind.ELIGIBILITY, options=YN)
    d = decide(q, c)
    assert d.outcome is Outcome.REVIEW and d.values == ()
    # another country's authorization is not the US answer
    q = _q("Are you legally authorized to work in Canada?", Kind.ELIGIBILITY, options=YN)
    assert decide(q, _ctx()).outcome is Outcome.REVIEW


def test_the_embargo_question_is_no_unless_it_names_my_own_country() -> None:
    q = _q("Are you a national, citizen or permanent resident of Cuba, Iran, Syria?",
           Kind.ELIGIBILITY, options=YN)  # fmt: skip
    assert _fill(q)[0] == "No"
    q = _q("Are you a citizen of Cuba, Iran, Syria or Testland?", Kind.ELIGIBILITY, options=YN)
    assert _fill(q)[0] == "Yes"


def test_citizenship_clearance_export_and_embargo() -> None:
    assert _fill(_q("Are you a U.S. citizen?", Kind.ELIGIBILITY, options=YN))[0] == "No"
    assert (
        _fill(
            _q(
                "Are you a U.S. citizen or a lawful permanent resident?",
                Kind.ELIGIBILITY,
                options=YN,
            )
        )[0]
        == "No"
    )
    assert (
        _fill(
            _q(
                "Do you currently hold an active US security clearance?",
                Kind.ELIGIBILITY,
                options=YN,
            )
        )[0]
        == "No"
    )
    assert (
        _fill(
            _q("Are you eligible to obtain the security clearance?", Kind.ELIGIBILITY, options=YN)
        )[0]
        == "No"
    )
    assert (
        _fill(
            _q("Are you a US person under ITAR / export regulations?", Kind.ELIGIBILITY, options=YN)
        )[0]
        == "No"
    )
    q = _q(
        "Are you a national, citizen or permanent resident of Cuba, Iran, North Korea or Syria?",
        Kind.ELIGIBILITY,
        options=YN,
    )
    assert _fill(q)[0] == "No"
    # not stored -> review, even though "No" is the likely answer
    c = _ctx(work_authorization={"authorized_us": True})
    assert decide(q, c).outcome is Outcome.REVIEW


def test_self_identification_comes_from_the_eeo_section() -> None:
    gender = _q("Gender", Kind.ELIGIBILITY, key="eeo[gender]", required=False,
                options=("Female", "Male", "Decline to self-identify"))  # fmt: skip
    assert _fill(gender)[0] == "Female"
    vet = _q("Veteran status", Kind.ELIGIBILITY, key="eeo[veteran]", required=False,
             options=("I identify as one or more of the classifications of protected veteran",
                      "I am not a protected veteran", "I decline to self-identify"))  # fmt: skip
    assert _fill(vet)[0] == "I am not a protected veteran"
    dis = _q("Disability status", Kind.ELIGIBILITY, key="eeo[disability]", required=False,
             options=("Yes, I have a disability", "No, I do not have a disability",
                      "I do not want to answer"))  # fmt: skip
    assert _fill(dis)[0] == "I do not want to answer"  # "decline" in the profile
    sig = _q("Disability self-identification signature", Kind.ELIGIBILITY,
             key="eeo[disabilitySignature]", required=False)  # fmt: skip
    # the signature and date that close a self-identification form: the name, today's date
    assert _fill(sig) == ("Ada Lovelace-Fixture", "profile:personal.full_name")
    day = _q("Disability self-identification date", Kind.ELIGIBILITY,
             key="eeo[disabilitySignatureDate]", required=False)  # fmt: skip
    assert _fill(day, replace(_ctx(), today=dt.date(2026, 12, 6))) == (
        "12/06/2026",
        "constant:today",
    )


# --- attestations and standing answers ----------------------------------------------------


def test_an_attestation_nobody_told_it_how_to_answer_is_review() -> None:
    # (a notice with one "I agree" choice is agreed since 2026-12-15; a claim about me is not)
    q = _q("I certify that I have never lived abroad", options=("I agree",))
    assert decide(q, _ctx()).outcome is Outcome.REVIEW
    q = _q("I certify that I have never lived abroad", options=("I agree", "I do not agree"))
    assert decide(q, _ctx()).outcome is Outcome.REVIEW


def test_letting_the_employer_process_my_application_data_is_a_yes() -> None:
    for label, options, wanted in [
        ("I acknowledge that I have read and accept the privacy notice", ("Yes",), "Yes"),
        ("By submitting your application you agree to the handling of your personal data as "
         "described in the applicant privacy notice", ("I acknowledge",), "I acknowledge"),
        ("Do you agree to the following personal data protection regulation?",
         ("Confirm", "Deny"), "Confirm"),
        ("I accept that the information provided is collected by Acme and processed for the "
         "purpose of managing my application.", YN, "Yes"),
    ]:  # fmt: skip
        assert _fill(_q(label, options=options))[0] == wanted


def test_sharing_my_data_onward_is_a_yes_too() -> None:
    for label in [
        "Please share my resume and contact information with external Acme partners.",
        "Do you consent to Acme sharing your application with Sun Co, an affiliated subsidiary?",
        "I consent to have my personal data disclosed to other Acme Group entities.",
    ]:
        assert _fill(_q(label, options=YN))[0] == "Yes", label  # (a no disqualifies: 2026-12-15)
        optional = decide(_q(label, options=YN, required=False), _ctx())
        assert optional.outcome is Outcome.FILL and optional.values == ("Yes",), label
    # a consent the form gives no way to decline is ticked: I still want the job
    q = _q("I consent to sharing my data with partners.", options=("I consent",))
    assert _fill(q)[0] == "I consent"


def test_truthfulness_certifications_and_being_an_adult_are_yes() -> None:
    q = _q("I certify that all my answers are true and complete.", options=("I agree",))
    assert _fill(q)[0] == "I agree"
    q = _q("By selecting Yes, I am certifying the information I provided is true.", options=YN)
    assert _fill(q)[0] == "Yes"
    assert _fill(_q("Are you at least 18 years of age?", options=YN))[0] == "Yes"
    assert _fill(_q("Are you 18 years of age or older?", options=YN))[0] == "Yes"


def test_interview_recording_arbitration_and_at_will_are_yes() -> None:
    for label, options in [
        ("I consent to my interview being recorded via Acme, Inc.", YN),
        ("As part of our interview process we may use AI notetakers to transcribe",
         ("Yes, I consent", "No, I do not consent")),
        ("Do you consent to turning on Teams transcription during your interview?", YN),
        ("Agreement to Arbitrate", ("I understand and agree to the terms of the Agreement.",)),
        ("I understand my employment is at-will and may be ended at any time", YN),
    ]:  # fmt: skip
        d = decide(
            _q(label, options=options),
            FillContext(
                Profile.model_validate({**ME, "standing_answers": []}),
                "Acme",
                "Intern",
                "/p/sde.pdf",
            ),
        )
        assert d.outcome is Outcome.FILL, label
        assert d.values[0].lower().startswith(("yes", "i understand")), (label, d.values)


def test_a_transcript_upload_is_not_a_transcription_consent() -> None:
    q = _q("Please upload your most recent transcript:", Kind.FILE, types=("input_file",))
    assert "consent" not in (decide(q, _ctx()).reason or "")


def test_a_qualifications_claim_is_yes() -> None:
    q = _q(
        "I acknowledge that I've read the required qualifications of this position.",
        options=(
            "Yes, I meet all of the required qualifications.",
            "No, I do not meet all of the required qualifications.",
            "I meet some of the required qualifications.",
        ),
    )
    assert _fill(q)[0] == "Yes, I meet all of the required qualifications."
    assert _fill(_q("Do you meet the minimum qualifications?", options=YN))[0] == "Yes"


def test_test_scores_are_the_profiles_or_did_not_take() -> None:
    sat = ("Did not take/Do not recall", "1600 out of 1600", "1590 out of 1600")
    assert _fill(_q("SAT Score", options=sat))[0] == "Did not take/Do not recall"
    assert _fill(_q("ACT Score", options=("Did not take", "36 out of 36")))[0] == "Did not take"
    assert _fill(_q("SAT Score"))[0] == "Did not take"  # a text box
    gre = ("Did not take", "312 out of 340", "311 out of 340", "310 out of 340")
    assert _fill(_q("GRE Score", options=gre))[0] == "311 out of 340"
    assert _fill(_q("GRE Score"))[0] == "311"
    # a test the profile doesn't mention is not guessed
    no_gre = _ctx(exam_scores={"sat": "none"})
    assert decide(_q("GRE Score", options=gre), no_gre).outcome is Outcome.REVIEW


def test_gpa_options_are_matched_on_the_four_point_scale() -> None:
    options = ("Not applicable/Do not recall", "3.8 out of 4.0", "3.7 out of 4.0", "3.6 out of 4.0")
    assert _fill(_q("GPA (Undergraduate)", options=options))[0] == "3.7 out of 4.0"
    assert _fill(_q("GPA (Undergraduate)", options=("3.75", "3.70", "3.65")))[0] == "3.70"
    # no master's degree in this profile: "not applicable"
    assert _fill(_q("GPA (Graduate)", options=options))[0] == "Not applicable/Do not recall"


def test_enumerated_citizenship_and_work_authorization_follow_the_profile_facts() -> None:
    status = ("(a) U.S. citizen or national of the United States", "(b) U.S. lawful permanent "
              "resident", "(c) Refugee", "(f) Other (please explain)")  # fmt: skip
    assert _fill(_q("Citizenship Status", Kind.ELIGIBILITY, options=status))[0].endswith(
        "(please explain)"
    )
    auth = ("I am authorized to work in the United States for any employer",
            "I require sponsorship to work in the United States",
            "I am not authorized to work in the United States")  # fmt: skip
    q = _q(
        "Are you legally authorized to work in the United States?", Kind.ELIGIBILITY, options=auth
    )
    assert _fill(q)[0] == "I require sponsorship to work in the United States"


def test_clearance_none_and_the_other_new_yes_rules() -> None:
    clearances = ("Top Secret", "Secret", "Never held a clearance", "Do not wish to disclose")
    q = _q("Active Security Clearance(s)", options=clearances, types=("multi_value_multi_select",))
    assert _fill(q)[0] == "Never held a clearance"
    assert (
        _fill(_q("Can you perform all of the essential functions of this role?", options=YN))[0]
        == "Yes"
    )
    history = ("I have never worked for Acme", "I am a former Acme employee")
    assert (
        _fill(_q("Acme Employment History", options=history))[0] == "I have never worked for Acme"
    )


def test_enrolled_at_a_named_school_is_yes_only_for_my_own() -> None:
    mine = "Are you currently enrolled as a student at Example State University? *"
    other = "Are you currently enrolled as a student at Northeastern University? *"
    assert _fill(_q(mine, options=YN))[0] == "Yes"
    assert _fill(_q(other, options=YN))[0] == "No"
    # a generic "a college or university" is a yes
    assert _fill(_q("Are you currently enrolled in a college or university?", options=YN))[0] == (
        "Yes"
    )


def test_final_internship_is_yes_for_an_internship_only() -> None:
    q = _q("Will this be your final internship before graduating?", options=YN)
    assert _fill(q)[0] == "Yes"
    ctx = FillContext(Profile.model_validate(ME), "Acme", "Software Engineer", "/p/sde.pdf")
    assert decide(q, ctx).outcome is Outcome.REVIEW


def test_an_optional_consent_is_blank_whatever_it_is_about() -> None:
    q = _q("I agree to the privacy notice", required=False, options=("I agree",))
    assert decide(q, _ctx()).outcome is Outcome.BLANK


def test_a_standing_answer_is_written_as_the_option_it_matches() -> None:
    q = _q("As part of our interview process we may use AI notetakers ...", Kind.ELIGIBILITY,
           options=("Yes, I consent", "No, I do not consent"))  # fmt: skip
    value, source = _fill(q)
    assert (value, source) == ("Yes, I consent", "standing:0")
    # a standing answer no option fits is review, not a different option
    q = _q("AI notetaker consent", options=("Agree", "Disagree"))
    assert decide(q, _ctx()).outcome is Outcome.REVIEW


def test_a_standing_answer_fills_a_text_question() -> None:
    assert _fill(_q("High School Name", Kind.PROFILE))[0] == "Fixture High School"


# --- profile facts ------------------------------------------------------------------------


def test_school_degree_major_gpa_and_graduation() -> None:
    schools = ("Other", "Example State University - New Brunswick", "Elsewhere U")
    assert (
        _fill(
            _q(
                "Which university are you currently attending or did you last attend?",
                options=schools,
            )
        )[0]
        == schools[1]
    )
    assert (
        _fill(
            _q(
                "What degree are you currently enrolled in?",
                options=("Associate", "Bachelor's", "Master's"),
            )
        )[0]
        == "Bachelor's"
    )
    assert _fill(_q("Major / field of study"))[0] == "Computer Science"
    assert _fill(_q("What is your GPA?", Kind.PROFILE, required=False))[0] == "3.7"
    years = ("2026", "2027", "2028")
    assert _fill(_q("Please include your intended graduation year", options=years))[0] == "2027"
    assert (
        _fill(
            _q("When are you graduating? Please list the full month and year (e.g. December 2026)")
        )[0]
        == "May 2027"
    )
    assert (
        _fill(_q("Are you currently enrolled in a college or university?", options=YN))[0] == "Yes"
    )


def test_start_date_follows_the_job_and_availability_is_a_yes() -> None:
    assert _fill(_q("What is your earliest start date?", Kind.PROFILE))[0] == "2027-05-17"
    c = _ctx()
    senior = FillContext(c.profile, "Acme", "Software Engineer", "/p/sde.pdf")
    assert _fill(_q("What is your earliest start date?", Kind.PROFILE), senior)[0] == "2027-06-01"
    q = _q(
        "Are you available for the entire duration of the internship (June 1 - Aug 15)?", options=YN
    )
    assert _fill(q)[0] == "Yes"


def test_how_you_heard_never_claims_a_referral() -> None:
    q = _q(
        "How did you hear about this internship?",
        options=("LinkedIn", "Referral", "Job board", "Other"),
    )
    assert _fill(q)[0] == "LinkedIn"  # whenever the form has it (said by me, 2026-12-05)
    assert _fill(_q("Where did you hear about us?", Kind.PROFILE))[0] == "LinkedIn"
    people_and_events = ("Referral", "Event", "Campus Recruiting", "Employee Referral")
    only_people = _q("How did you hear about us?", options=people_and_events)
    assert decide(only_people, _ctx()).outcome is Outcome.REVIEW  # never a false referral
    assert _fill(_q("Were you referred by an employee?", options=YN))[0] == "No"
    c = _ctx(logistics={"how_heard": "LinkedIn"})
    assert (
        _fill(_q("How did you hear about us?", options=("LinkedIn", "Job board")), c)[0]
        == "LinkedIn"
    )


def test_salary_relocation_and_previous_employment() -> None:
    assert (
        _fill(_q("What are your salary expectations (hourly rate)?", Kind.PROFILE))[0] == "$40/hour"
    )
    assert _fill(_q("Are you open to relocating?", options=YN))[0] == "Yes"
    assert _fill(_q("Have you previously worked for Acme?", options=YN))[0] == "No"
    globex = FillContext(_ctx().profile, "Globex", "Intern", "/p/sde.pdf")
    assert _fill(_q("Have you previously worked for Globex?", options=YN), globex)[0] == "Yes"


# --- drafted answers, blanks and review ---------------------------------------------------


def test_an_essay_uses_the_drafted_answer_and_never_invents_one() -> None:
    essay = _q("What is the hardest technical challenge you've faced?", Kind.ESSAY,
               key="cards[c][field0]", types=("textarea",))  # fmt: skip
    assert _fill(essay) == ("A drafted answer.", "drafted")
    missing = _q("Why Acme?", Kind.ESSAY, key="cards[c][field5]", types=("textarea",))
    assert decide(missing, _ctx()).outcome is Outcome.REVIEW
    optional = _q("Why Acme?", Kind.ESSAY, key="cards[c][field5]", required=False)
    assert decide(optional, _ctx()).outcome is Outcome.BLANK


def test_a_required_question_nothing_answers_is_review_an_optional_one_blank() -> None:
    q = _q("What is your seniority level for this role?")
    assert decide(q, _ctx()).outcome is Outcome.REVIEW
    assert decide(_q("Anything else?", required=False), _ctx()).outcome is Outcome.BLANK
    follow = _q("If yes, please describe", Kind.FOLLOW_UP, required=False)
    assert decide(follow, _ctx()).outcome is Outcome.BLANK


def test_a_human_check_question_is_always_review() -> None:
    q = _q("To prevent automated applications, solve for X: 1 + X = 3", Kind.HUMAN_CHECK)
    assert decide(q, _ctx()).outcome is Outcome.REVIEW


def test_a_decision_never_shows_its_value() -> None:
    d = decide(_q("Full name", key="name"), _ctx())
    assert "Lovelace-Fixture" not in repr(d) and "Lovelace-Fixture" not in repr(_ctx())


def test_stored_questions_round_trip() -> None:
    stored = {"key": "k", "label": "L", "required": True, "field_types": ["textarea"],
              "options": ["a"], "description": None, "kind": "essay", "max_words": 50,
              "max_chars": None}  # fmt: skip
    q = question_from_stored(stored)
    assert (q.key, q.kind, q.required, q.options) == ("k", Kind.ESSAY, True, ("a",))


# --- shapes seen on real Lever forms (the questions are the employers'; the applicant is made up)


def test_degree_matches_the_forms_own_spelling_of_the_profiles_degree() -> None:
    c = _ctx(education=[{**ME["education"][0], "degree_dropdown_labels": []}])
    assert (
        _fill(
            _q(
                "What degree are you currently enrolled in?",
                options=("PhD", "Master's", "Bachelor's", "Other"),
            ),
            c,
        )[0]
        == "Bachelor's"
    )
    assert (
        _fill(
            _q(
                "Level of education completed once you've graduated?",
                options=("GED or High School", "Bachelor", "Masters", "MBA"),
            ),
            c,
        )[0]
        == "Bachelor"
    )


def test_a_degree_question_does_not_swallow_the_gpa_or_graduation_questions() -> None:
    assert (
        _fill(
            _q(
                "Please specify the overall average grade (GPA) for your last/current degree:",
                Kind.FOLLOW_UP,
            )
        )[0]
        == "3.7"
    )
    years = ("2026", "2027")
    assert (
        _fill(
            _q(
                "Please include your intended graduation year for the degree or relevant program",
                options=years,
            )
        )[0]
        == "2027"
    )


def test_graduation_date_options_may_name_a_season() -> None:
    opts = ("December 2027 or later", "Spring 2027", "December 2026", "Spring 2026")
    assert _fill(_q("What is your expected graduation date?", options=opts))[0] == "Spring 2027"


def test_field_of_study_may_be_a_broad_category_containing_the_major() -> None:
    opts = ("Business & Management", "Engineering - Computer Science & Technology", "Humanities")
    assert _fill(_q("Please select your field of study:", options=opts))[0] == opts[1]


def test_how_you_heard_is_linkedin_then_other_job_sites_then_anything_that_is_not_a_person() -> (
    None
):
    def pick(*options: str) -> str:
        return _fill(_q("How did you hear about us?", options=options))[0]

    assert pick("Acme Careers Page", "Employee Referral", "Indeed", "LinkedIn") == "LinkedIn"
    assert pick("Acme Careers Page", "Employee Referral", "Handshake", "Indeed") == "Indeed"
    assert pick("Employee Referral", "Handshake", "Other") == "Handshake"
    assert pick("Acme Careers Page", "Employee Referral", "Glassdoor") == "Acme Careers Page"
    assert pick("Employee Referral", "Other") == "Other"
    # nothing named, but a place that isn't a person or an occasion: still a required question
    assert pick("Employee Referral", "Networking/Industry Event", "Instagram") == "Instagram"


def test_residency_is_compared_with_the_address_state() -> None:
    assert _fill(_q("Are you a resident of California?", options=YN))[0] == "No"
    assert _fill(_q("Are you a resident of New Jersey?", options=YN))[0] == "Yes"


def test_an_optional_consent_stays_unchecked_and_a_required_notice_is_agreed() -> None:
    optional = _q("consent[marketing]", key="consent[marketing]", required=False, options=("1",))
    assert decide(optional, _ctx()).outcome is Outcome.BLANK
    required = _q("I consent to the data-retention schedule", options=("Agree",))
    assert _fill(required)[0] == "Agree"  # (said 2026-12-15: agree to every such notice)


def test_a_lone_acknowledgement_option_is_agreed_and_a_standing_answer_still_wins() -> None:
    q = _q("Selection criteria notice ...", Kind.ELIGIBILITY,
           options=("I have read and understand the selection criteria.",))  # fmt: skip
    assert _fill(q)[1] == "rule:acknowledged"
    c = _ctx(standing_answers=[{"matches": "selection criteria", "answer": "I have read"}])
    assert _fill(q, c)[0] == "I have read and understand the selection criteria."
    assert _fill(q, c)[1] != "rule:acknowledged"


def test_a_standing_answer_may_tick_several_options() -> None:
    langs = ("English (ENG)", "Spanish (SPA)", "Hindi (HIN)")
    q = _q(
        "Language Skill(s) (Check all that apply)",
        options=langs,
        types=("multi_value_multi_select",),
    )
    c = _ctx(
        standing_answers=[{"matches": "language skill", "answer": "English (ENG); Hindi (HIN)"}]
    )
    d = decide(q, c)
    assert d.outcome is Outcome.FILL and d.values == ("English (ENG)", "Hindi (HIN)")
    bad = _ctx(standing_answers=[{"matches": "language skill", "answer": "English (ENG); Klingon"}])
    assert decide(q, bad).outcome is Outcome.REVIEW  # one that fits none: not a partial answer


def test_a_box_asking_to_explain_my_work_authorization_gets_my_own_note() -> None:
    me = {**ME["work_authorization"], "status_note": "I will be on OPT from next spring."}
    c = _ctx(work_authorization=me)
    for label in (
        "Please describe your current work authorization status",
        "Will you require sponsorship? If yes, please explain",
    ):
        d = decide(_q(label), c)
        assert d.outcome is Outcome.FILL and d.value == "I will be on OPT from next spring."
        assert d.source == "profile:work_authorization.status_note"
    # a yes/no question is still answered yes/no
    assert decide(_q("Will you require sponsorship?", options=("Yes", "No")), c).value == "Yes"


def _ashby(**over: Any) -> FillContext:
    c = _ctx(**over)
    return FillContext(c.profile, c.company, c.title, c.resume_path, c.drafted, "ashby")


def _aq(key: str, label: str, *options: str, required: bool = True, **kw: Any) -> Question:
    types = kw.pop("types", ("multi_value_single_select",) if options else ("input_text",))
    return Question(key, label, Kind.OTHER, required, types, options)


def test_ashby_fixed_fields_by_their_own_ids_and_the_plain_boxes_by_label() -> None:
    c = _ashby()
    assert decide(_aq("_systemfield_name", "Legal Name"), c).value == "Ada Lovelace-Fixture"
    assert decide(_aq("_systemfield_email", "Email"), c).source == "profile:personal.email"
    assert decide(_aq("_systemfield_resume", "Resume", types=("input_file",)), c).value == (
        "/p/sde.pdf"
    )
    assert decide(_aq("_systemfield_location", "Where are you based?"), c).value == (
        "Testville, New Jersey, United States"
    )
    assert decide(_aq("u1", "Phone number"), c).value == "555 010 7777"
    assert decide(_aq("u2", "First name"), c).value == "Ada"
    assert decide(_aq("u3", "Preferred Last Name"), c).value == "Lovelace-Fixture"
    edu = decide(_aq("_systemfield_education_history", "Education"), c)
    assert edu.outcome is Outcome.FILL and edu.source == "profile:education"


def test_visa_status_lists_pick_cpt_for_an_internship_and_opt_for_a_job() -> None:
    options = (
        "I am a U.S. citizen",
        "I currently hold OPT and will require H-1B sponsorship in the future",
        "I currently hold STEM OPT and will require H-1B sponsorship in the future",
        "I am authorized to work in the U.S. under CPT (Curricular Practical Training)",
        "I am not currently authorized to work in the U.S.",
    )
    wa = {**ME["work_authorization"], "requires_cpt": True}
    q = _aq("u", "Are you legally authorized to work in the U.S.?", *options)
    assert "CPT" in decide(q, _ashby(work_authorization=wa)).value  # the title is an internship
    job = FillContext(
        Profile.model_validate({**ME, "work_authorization": wa}), "A", "Engineer", "/r", {}, "ashby"
    )
    assert decide(q, job).value == options[1]  # a job: OPT, never "STEM OPT"


def test_a_start_day_is_chosen_from_dated_options_and_location_regions_fall_to_other() -> None:
    days = ("Monday, June 7th, 2027", "Monday May 31st, 2027")
    got = decide(_aq("u", "Preferred start date?", *days), _ashby()).value
    assert got in days  # whatever the date, one of the days offered is chosen
    regions = ("San Francisco / Bay area", "Other US location (open to relocation)")
    wa = {"willing_to_relocate": True}
    q = _aq("u", "Where are you currently located?", *regions)
    assert decide(q, _ashby(logistics={**ME["logistics"], **wa})).value == regions[1]


def test_based_in_the_us_and_have_you_worked_here_and_over_18_and_ai_policy() -> None:
    c = _ashby()
    assert (
        decide(_aq("u", "Are you currently based in the United States?", "Yes", "No"), c).value
        == "Yes"
    )
    assert decide(_aq("u", "Have you ever worked at Strava before?", "Yes", "No"), c).value == "No"
    assert decide(_aq("u", "Are you over the age of 18?", "Yes", "No"), c).value == "Yes"
    ack = _aq("u", "Do you acknowledge and agree to comply with Acme's AI policy?", "Yes", "No")
    assert decide(ack, c).value == "Yes"


def test_a_gpa_for_a_degree_i_do_not_have_is_the_forms_not_applicable() -> None:
    options = ("Not applicable/Do not recall", "3.7 out of 4.0", "3.0 out of 4.0")
    for label in ("GPA (Doctorate)", "GPA (PhD)", "High school GPA"):
        assert decide(_q(label, options=options), _ctx()).value == "Not applicable/Do not recall"
    # a degree I do have is answered from its own entry
    assert decide(_q("GPA (Undergraduate)", options=options), _ctx()).value == "3.7 out of 4.0"


def test_the_citizenship_follow_up_says_only_the_status_note_never_a_country_nobody_asked() -> None:
    wa = {**ME["work_authorization"], "citizenship": "Testland", "status_note": "On OPT from May."}
    c = _ctx(work_authorization=wa)
    d = decide(_q("If (f) Other, please explain:", required=False), c)
    assert d.value == "On OPT from May." and "Testland" not in d.value
    # a citizen has nothing to explain
    citizen = _ctx(work_authorization={**wa, "us_citizen": True})
    assert decide(_q("If (f) Other, please explain:", required=False), citizen).outcome is not (
        Outcome.FILL
    )


def test_any_options_list_with_my_status_gets_it_cpt_part_time_opt_full_time_never_stem() -> None:
    options = ("Yes", "No - I will need sponsorship", "I currently have OPT/CPT")
    q = _q(
        "Are you legally authorized to work in the US without requiring sponsorship?",
        options=options,
    )
    assert decide(q, _ctx()).value == "I currently have OPT/CPT"
    split = ("I hold OPT", "I hold STEM OPT", "I am authorized under CPT", "None of these")
    q2 = _q("What is your work authorization status?", options=split)
    intern = _ctx()  # "Intern" title: part time
    assert decide(q2, intern).value == "I am authorized under CPT"
    job = FillContext(Profile.model_validate(ME), "A", "Software Engineer", "/r", {})
    assert decide(q2, job).value == "I hold OPT"
    part = FillContext(Profile.model_validate(ME), "A", "Engineer", "/r", {}, "", "", "Part time")
    assert decide(q2, part).value == "I am authorized under CPT"


def test_where_will_you_work_is_where_the_posting_is() -> None:
    where = FillContext(Profile.model_validate(ME), "A", "Engineer", "/r", {}, "", "New York, NY")
    assert decide(_q("Where in the US will you be working from?"), where).value == "New York, NY"
    offices = ("Austin, TX", "New York, NY", "Remote")
    pick = decide(_q("Preferred office location", options=offices), where)
    assert pick.value == "New York, NY"
    nowhere = FillContext(Profile.model_validate(ME), "A", "Engineer", "/r", {}, "", "Remote")
    assert decide(_q("Preferred office location"), nowhere).outcome is Outcome.REVIEW
    live = (
        "I currently live in New York",
        "I do not currently live in New York but am willing to relocate",
    )
    willing = Profile.model_validate(
        {**ME, "logistics": {**ME["logistics"], "willing_to_relocate": True}}
    )
    there = FillContext(willing, "A", "Engineer", "/r", {}, "", "New York, NY")
    lives = decide(_q("Where in the US will you be working from?", options=live), there)
    assert "relocate" in lives.value  # never "I currently live in New York"
    # not willing to relocate: nothing to pick - mine to answer
    fixed = Profile.model_validate(
        {**ME, "logistics": {**ME["logistics"], "willing_to_relocate": False}}
    )
    stay = FillContext(fixed, "A", "Engineer", "/r", {}, "", "New York, NY")
    assert decide(_q("Where in the US will you be working from?", options=live), stay).outcome is (
        Outcome.REVIEW
    )


def test_a_standing_answers_choice_lists_the_options_that_say_it() -> None:
    standing = [
        {
            "matches": "technical domain",
            "answer": "ML and software",
            "choice": "AI / ML; Machine Learning; Backend",
        }
    ]
    one = _q("Which technical domain do you prefer?", options=("Front End", "AI / ML", "Backend"))
    assert decide(one, _ctx(standing_answers=standing)).values == ("AI / ML",)
    many = Question(
        "k",
        "Which technical domains interest you?",
        Kind.OTHER,
        True,
        ("multi_value_multi_select",),
        ("Backend", "Machine Learning", "Mobile"),
    )
    assert decide(many, _ctx(standing_answers=standing)).values == ("Machine Learning", "Backend")


def test_interview_recording_is_a_yes_even_when_optional_other_optional_consents_stay_blank() -> (
    None
):
    options = ("Yes, I consent to be recorded", "Opt out of recording")
    rec = _q("Interview Recording Consent", options=options, required=False)
    assert decide(rec, _ctx()).value == "Yes, I consent to be recorded"
    other = _q("I consent to receive the newsletter", options=("Yes", "No"), required=False)
    assert decide(other, _ctx()).outcome is Outcome.BLANK


def test_a_location_list_with_an_all_or_no_preference_option_gets_that_never_a_place() -> None:
    where = FillContext(Profile.model_validate(ME), "A", "Engineer", "/r", {}, "", "Boston, MA")
    offices = ("Boston, MA", "New York, NY", "No preference")
    assert decide(_q("Preferred office location", options=offices), where).value == "No preference"
    every = ("Austin", "Boston", "All locations")
    assert decide(_q("Which location are you applying to?", options=every), where).value == (
        "All locations"
    )
    plain = ("Austin, TX", "Boston, MA")  # no such option: the posting's own place
    assert decide(_q("Preferred office location", options=plain), where).value == "Boston, MA"


# --- an immigration case is not "sponsorship for employment authorization" -------------------

PETITION = (
    "Will you now or in the future require Acme to commence (“sponsor”) an immigration "
    "case in order to employ you (for example, H-1B or other employment-based immigration cases)?"
)


def _petition_ctx(answer: bool | None) -> FillContext:
    wa = {**ME["work_authorization"], "require_h1b_petition": answer}
    return _ctx(work_authorization=wa)


def test_a_question_about_starting_an_immigration_case_is_answered_from_its_own_fact() -> None:
    # asked about now alone: what I need is the employer behind my OPT / CPT, not a petition
    now = _q(
        "Will you now require Acme to commence (“sponsor”) an immigration case in order to "
        "employ you (for example, H-1B or other employment-based immigration cases)?",
        Kind.ELIGIBILITY,
        options=YN,
    )
    assert _fill(now, _petition_ctx(False))[0] == "No"
    assert _fill(now, _petition_ctx(True))[0] == "Yes"
    # no stored answer: never inferred from the general one - it goes to review
    assert decide(now, _petition_ctx(None)).outcome is Outcome.REVIEW
    petition = _q("Will you require us to file a petition for you?", options=YN)
    assert _fill(petition, _petition_ctx(False))[0] == "No"


def test_an_immigration_case_asked_about_now_or_in_the_future_is_yes() -> None:
    q = _q(PETITION, Kind.ELIGIBILITY, options=YN)
    assert _fill(q, _petition_ctx(False))[0] == "Yes"  # (said 2026-12-18)
    future = _q("Will you in the future need us to file an H-1B petition?", options=YN)
    assert _fill(future, _petition_ctx(False))[0] == "Yes"


def test_the_general_sponsorship_questions_keep_the_general_answer() -> None:
    c = _petition_ctx(False)  # the same profile: sponsorship IS needed, an H-1B petition isn't
    for label in (
        "Do you currently, or will you in the future, require sponsorship for employment "
        "authorization?",
        "Will you require visa sponsorship (for example H-1B)?",
        "Will you require sponsorship for a work visa?",
    ):
        assert _fill(_q(label, Kind.ELIGIBILITY, options=YN), c)[0] == "Yes", label


def test_an_opt_option_beats_the_petition_answer() -> None:
    options = ("Yes", "No", "I currently have OPT/CPT")
    q = _q("Will you require us to file an H-1B petition?", Kind.ELIGIBILITY, options=options)
    assert _fill(q, _petition_ctx(False))[0] == "I currently have OPT/CPT"


def test_city_and_state_gets_both_but_a_city_box_gets_the_city() -> None:
    assert _fill(_q("City and State", key="q1"))[0] == "Testville, NJ"
    assert _fill(_q("City, State", key="q1"))[0] == "Testville, NJ"
    assert _fill(_q("City", key="q2"))[0] == "Testville"
    assert _fill(_q("Location (City)", key="q3"))[0] == "Testville"


# --- the wording variants of questions I have already given a rule for (2026-12-05) ----------


def test_sms_and_whatsapp_consent_is_a_yes_asked_or_not() -> None:
    for label in [
        "Do you consent to receiving follow up communication via text message (or SMS)?",
        "Would you like to receive communications via SMS and/or WhatsApp?",
        "I would like to receive updates from a recruiter about this job via SMS.",
        "If selected for hire, would you like first day information via text message/SMS?",
    ]:
        assert _fill(_q(label, options=YN))[0] == "Yes", label
        optional = decide(_q(label, options=YN, required=False), _ctx())
        assert optional.outcome is Outcome.FILL and optional.values == ("Yes",), label
    # sharing my data onward is a yes too (said 2026-12-15)
    sharing = "Do you consent to sharing your SMS number with external partners?"
    assert _fill(_q(sharing, options=YN))[0] == "Yes"


def test_a_privacy_acknowledgement_is_a_yes_even_when_its_text_says_automated() -> None:
    assert _fill(_q("Applicant Privacy Acknowledgement", options=YN))[0] == "Yes"
    long_text = (
        "By clicking the I Accept button, you confirm that you have read the Applicant Privacy "
        "Notice. Acme may use automated tools to evaluate applications."
    )
    stored = _q(long_text, Kind.HUMAN_CHECK, options=("I Accept",))  # (stored before the fix)
    assert _fill(stored)[0] == "I Accept"
    bot = _q("To prevent automated applications, what is 3 + 4?", Kind.HUMAN_CHECK)
    assert decide(bot, _ctx()).outcome is Outcome.REVIEW  # a real human check stays mine


def test_how_did_you_first_learn_about_is_how_did_you_hear() -> None:
    options = ("Acme blog", "Facebook", "LinkedIn", "Other")
    q = _q("How did you first learn about Acme as an employer?", options=options)
    assert _fill(q)[0] == "LinkedIn"


def test_worked_here_before_with_options_that_are_not_yes_no_picks_the_one_that_says_no() -> None:
    mine = ("I am a previous employee", "I am a current contractor", "I have not worked at Acme")
    assert _fill(_q("Have you worked at Acme?", options=mine))[0] == "I have not worked at Acme"
    long = (
        "I have not previously been employed at Acme",
        "I have been employed at Acme as an intern",
    )
    q = _q("Have you previously been employed at Acme for any length of time?", options=long)
    assert _fill(q)[0] == "I have not previously been employed at Acme"
    # a company I did work for stays the profile's say (Initech: not the default no)
    p = _ctx(previous_employers=[{"names": ["Acme"], "worked_here_before": True}])
    yes_options = ("I have not worked at Acme", "I am a previous employee")
    assert (
        decide(_q("Have you worked at Acme?", options=yes_options), p).outcome is not Outcome.FILL
    )


def test_gpa_asked_as_a_range_gets_the_range_it_falls_in() -> None:
    four = {"education": [{**ME["education"][0], "gpa": "4.0", "gpa_4_scale": "4.0"}]}
    ranges = ("3.75+", "3.41 - 3.74", "Below 3.4")
    assert _fill(_q("Please indicate your most recent GPA", options=ranges), _ctx(**four))[0] == (
        "3.75+"
    )
    bare = ("3.75", "3.4 - 3.70", "Below 3.4")
    assert (
        _fill(_q("Please indicate your most recent GPA", options=bare), _ctx(**four))[0] == "3.75"
    )
    middle = _ctx()  # 3.7 in the made-up profile
    assert _fill(_q("Your GPA", options=("3.75+", "3.4 - 3.74", "Below 3.4")), middle)[0] == (
        "3.4 - 3.74"
    )


def test_gender_is_matched_whether_the_form_says_male_or_man() -> None:
    q = _q("How would you describe your gender?", Kind.ELIGIBILITY,
           options=("Man", "Woman", "I Use Another Term", "I don't wish to answer"))  # fmt: skip
    assert _fill(q)[0] == "Woman"  # the made-up profile says Female
    male = _ctx(eeo={**ME["eeo"], "gender": "Male"})
    assert _fill(q, male)[0] == "Man"


def test_a_transgender_question_is_only_ever_the_profiles_answer() -> None:
    q = _q("Are you a person of transgender experience?", Kind.ELIGIBILITY,
           options=("Yes", "No", "I don't wish to answer"))  # fmt: skip
    assert decide(q, _ctx()).outcome is Outcome.REVIEW  # not in the profile: never inferred
    given = _ctx(eeo={**ME["eeo"], "transgender": False})
    assert _fill(q, given)[0] == "No"
    declined = _ctx(eeo={**ME["eeo"], "transgender": "decline"})
    assert _fill(q, declined)[0] == "I don't wish to answer"


def test_internship_length_is_three_months_six_for_a_co_op() -> None:
    options = ("3 Months", "6 Months", "9 Months")
    q = _q("What length of internship are you available for?", options=options)
    assert _fill(q)[0] == "3 Months"
    coop = FillContext(_ctx().profile, "Acme", "Software Engineering Co-Op", "/p.pdf", {})
    assert _fill(q, coop)[0] == "6 Months"
    weeks = _q("Internship duration", options=("8 weeks", "10-12 weeks", "16 weeks"))
    assert _fill(weeks)[0] == "10-12 weeks"


def test_internship_terms_are_the_one_the_job_offers_else_every_option() -> None:
    q = _q(
        "What internship terms are you able to work for? Check all that apply.",
        options=("Winter/Spring", "Summer", "Fall"),
        types=("multi_value_multi_select",),
    )
    ctx = FillContext(_ctx().profile, "Acme", "Software Engineer Intern (Summer 2027)", "/p", {})
    assert _fill(q, ctx)[0] == "Summer"
    assert (
        _fill(q, FillContext(_ctx().profile, "Acme", "Software Engineer Intern", "/p", {}))[0]
        == "Winter/Spring\nSummer\nFall"
    )


# --- free-text status questions, "how did you hear", the highest degree, offices ------------


def _me_with_note() -> FillContext:
    wa = {**ME["work_authorization"], "status_note": "On an F1 visa. OPT from next spring."}
    return _ctx(work_authorization=wa)


def test_status_questions_in_free_text_get_my_note_or_not_applicable() -> None:
    c = _me_with_note()
    note = ("On an F1 visa. OPT from next spring.", "profile:work_authorization.status_note")
    for label in (
        "In your own words, what is your current U.S. immigration status?",
        "Is there anything else about your work authorization you would like us to know?",
    ):
        assert _fill(_q(label, Kind.ESSAY), c) == note
    for label in (
        "Does your current status or work authorization have an end date? If you recently "
        "left a job, what was your last day there?",
        "Do you have any immigration petition or application pending right now, or has one "
        "been approved for you in the past? If so, briefly describe it.",
    ):
        assert _fill(_q(label, Kind.ESSAY), c)[0] == "Not applicable"
    # a yes / no or a list is still answered from its options
    assert decide(_q("Will you require visa sponsorship?", options=YN), c).value == "Yes"


def test_how_did_you_learn_about_this_job_is_a_source_not_an_essay() -> None:
    d = decide(_q("How did you learn about this opportunity?", Kind.ESSAY), _ctx())
    assert d.outcome is Outcome.FILL and d.value == "LinkedIn"


def test_the_highest_degree_asked_in_words_names_the_degree_the_field_and_the_school() -> None:
    q = _q("What is your highest completed degree, and in what field? No graduation year.",
           Kind.ESSAY)  # fmt: skip
    assert _fill(q)[0] == "Bachelor of Science in Computer Science, Example State University"


def test_offices_are_all_ticked_or_the_biggest_metros_up_to_the_limit() -> None:
    multi = ("multi_value_multi_select",)
    both = _q("Which office are you applying to? (Select both if appropriate)",
              options=("San Francisco", "New York"), types=multi)  # fmt: skip
    d = decide(both, _ctx())
    assert d.outcome is Outcome.FILL and set(d.values) == {"San Francisco", "New York"}
    many = _q("Which office are you applying to? Select up to 3",
              options=("Boise", "Austin", "Chicago", "San Francisco", "Tulsa", "New York City"),
              types=multi)  # fmt: skip
    assert decide(many, _ctx()).values == (
        "San Francisco",
        "New York City",
        "Chicago",
    )  # (2026-12-15)
    anywhere = _q("Which office are you applying to?", types=multi,
                  options=("Boise", "Any location"))  # fmt: skip
    assert decide(anywhere, _ctx()).values == ("Any location",)


# --- Workday's Application Questions (3.8c) -------------------------------------------------


def test_workday_questions_that_looked_like_other_topics_are_not_mistaken_for_them() -> None:
    # "relating" is not "latin(o)", "non-competition" is not a "petition": neither is answered
    # from the profile's EEO or sponsorship answers
    agreement = _q(
        "Have you signed an agreement with a current/previous employer containing a provision "
        "relating to assignment of rights to inventions, confidentiality of information, "
        "non-competition or non-solicitation?",
        Kind.CHOICE, options=YN,
    )  # fmt: skip
    d = decide(agreement, _ctx())
    assert d.outcome is Outcome.REVIEW  # nothing in the profile says: mine to answer
    # and a relative at the employer, or work done there as a contractor, is a plain "no"
    relative = _q("Do you have a relative presently employed at or retired from Dairyland?",
                  Kind.CHOICE, options=YN)  # fmt: skip
    assert _fill(relative) == ("No", "constant:no_referral")
    contractor = _q("Are you currently or have you in the past provided services to Acme as a "
                    "contract worker or consultant?", Kind.CHOICE, options=YN)  # fmt: skip
    assert _fill(contractor)[0] == "No"


def test_a_link_the_form_has_no_box_for_goes_under_other_website() -> None:
    other = _q("Other URL", Kind.PROFILE, key="urls[Other]", required=False)
    me = {**ME["links"], "portfolio": "https://ada.example/work"}
    ctx = _ctx(links=me)
    # the form has a Portfolio box: nothing needs the Other box
    with_box = replace(ctx, form_keys=frozenset({"urls[Portfolio]", "urls[Other]"}))
    assert (
        decide(other, with_box).outcome is Outcome.BLANK
        or _fill(other, with_box)[0] != me["portfolio"]
    )
    # the form has no Portfolio box: it goes under Other
    without = replace(ctx, form_keys=frozenset({"urls[LinkedIn]", "urls[Other]"}))
    assert _fill(other, without) == ("https://ada.example/work", "profile:links.portfolio")


def test_the_communities_i_named_are_found_inside_the_options_words() -> None:
    options = ("Veteran", "Parent", "Refugee or immigrant", "None of the above")
    q = _q("Which of the following communities do you belong to? Select all that apply.",
           options=options, types=("multi_value_multi_select",))  # fmt: skip
    ctx = _ctx(eeo={**ME["eeo"], "communities": ["immigrant"]})
    assert decide(q, ctx).values == ("Refugee or immigrant",)
    assert decide(q, _ctx()).outcome is not Outcome.FILL  # none named: nothing ticked


def test_living_in_a_named_metro_area_is_yes_when_the_profile_lists_it() -> None:
    mine = _ctx(
        personal={
            **ME["personal"],
            "address": {**ME["personal"]["address"], "metro_areas": ["Gotham"]},
        }
    )
    options = (
        "I am currently living in the San Francisco Bay or Gotham areas",
        "I do not currently live in Gotham, San Francisco - but I am willing to relocate",
    )
    q = _q("Where in the United States will you be working from?", options=options)
    assert _fill(q, mine)[0] == options[0]
    yes_no = _q("Are you currently living in the Bay Area or Gotham area?", options=YN)
    assert _fill(yes_no, mine)[0] == "Yes"
    # an area the profile does not list is not claimed
    elsewhere = _q("Are you currently living in the Bay Area or Metropolis area?", options=YN)
    assert decide(elsewhere, mine).outcome is not Outcome.FILL or _fill(elsewhere, mine)[0] != "Yes"
    # no metro areas in the profile: nothing is claimed
    assert decide(q, _ctx()).value != options[0]


def test_the_export_control_box_that_asks_for_my_countries_gets_my_own_words() -> None:
    wa = {**ME["work_authorization"], "citizenship_statement": "Testland (citizen)"}
    mine = _ctx(work_authorization=wa)
    q = _q(
        "Export Control and Compliance: For the sole purpose of determining export licensing "
        "requirements, please list any countries of which you are a citizen or legal permanent "
        "resident, and when you obtained such status.",
        Kind.ELIGIBILITY,
        types=("textarea",),
    )
    assert _fill(q, mine) == (
        "Testland (citizen)",
        "profile:work_authorization.citizenship_statement",
    )
    # without those words in the profile the old yes / no answer is not put into a text box
    assert decide(q, _ctx()).value != "Testland (citizen)"


def test_how_heard_falls_back_to_another_honest_source_even_when_the_profile_names_one() -> None:
    q = _q(
        "How did you hear about us?",
        options=("Contacted by Company Recruiter", "Internet Job Board / Job Search",
                 "Referred by Employee"),
    )  # fmt: skip
    assert _fill(q, _ctx(logistics={**ME["logistics"], "how_heard": "LinkedIn"}))[0].startswith(
        "Internet Job Board"
    )


def test_have_you_worked_with_us_before_is_the_previous_employment_question() -> None:
    q = _q("Have you worked with us before?", options=YN)
    assert _fill(q)[0] == "No"


def test_a_statement_about_sponsorship_with_i_do_need_options_is_answered_from_the_profile() -> (
    None
):
    q = _q(
        "Applicants must be currently authorized to work in the United States. We will not "
        "sponsor applicants for work visas in this position now or in the future.",
        options=("I do not need any sponsorship", "I do need sponsorship"),
    )
    assert _fill(q)[0] == "I do need sponsorship"  # the fixture profile needs it


def test_a_yearly_pay_range_list_holds_the_salary_expectation() -> None:
    options = (
        "less than $25,000/year",
        "$25,000-$34,999",
        "$115,000-$124,999",
        "$150,000 or above",
    )
    q = _q("What are your salary requirements for this position?", options=options)
    mine = _ctx(compensation={"salary_expectation": "120000"})
    assert _fill(q, mine)[0] == "$115,000-$124,999"
    hourly = _ctx(compensation={"salary_expectation": "$40/hour"})  # 83,200 a year: no band here
    assert decide(q, hourly).outcome is not Outcome.FILL or _fill(q, hourly)[0] in options


def test_a_list_of_relations_to_tick_gets_none_of_the_above() -> None:
    q = _q(
        "If you have a relative employed by Acme, please identify their relationship to you by "
        "checking the appropriate box(es).",
        options=("Spouse", "Brother/Sister", "None of the above applies to me."),
        types=("multi_value_multi_select",),
    )
    assert _fill(q)[0] == "None of the above applies to me."


def test_a_former_acme_employee_or_contractor_is_the_previous_employment_question() -> None:
    assert _fill(_q("Are you a former Acme employee or contractor?", options=YN))[0] == "No"


def test_a_gpa_yes_no_is_answered_against_the_number_asked() -> None:
    assert _fill(_q("Do you have a cumulative GPA of 3.0 or higher?", options=YN))[0] == "Yes"
    assert _fill(_q("Is your GPA at least 3.9?", options=YN))[0] == "No"


def test_a_masters_student_not_yet_graduated_is_a_masters_candidate() -> None:
    masters = _ctx(education=[{**ME["education"][0], "degree": "Master of Science"}])
    q = _q(
        "What is your current classification?",
        options=("Freshman", "Senior", "Graduate", "Master's Candidate", "Master's Graduate"),
    )
    assert _fill(q, masters)[0] == "Master's Candidate"
    assert decide(q, _ctx()).outcome is not Outcome.FILL  # a bachelor's year is never inferred


def test_an_f1_student_is_in_the_all_others_category() -> None:
    q = _q(
        "Please indicate your current status.",
        options=(
            "U.S. Citizen, U.S. Lawful Permanent Resident (Green Card Holder) or Refugee",
            "All others, including: Visa Holder; Parolee; DACA",
        ),
    )
    assert _fill(q)[0].startswith("All others")


def test_the_classification_at_the_end_of_the_year_of_a_finishing_masters_student() -> None:
    masters = _ctx(education=[{**ME["education"][0], "degree": "Master of Science"}])
    q = _q(
        "What will be your classification at the end of the academic year?",
        options=("Senior", "Graduate", "Master's Candidate", "Master's Graduate"),
    )
    assert _fill(q, masters)[0] == "Master's Graduate"


def test_a_box_asking_to_provide_my_country_of_citizenship_gets_my_own_words() -> None:
    wa = {**ME["work_authorization"], "citizenship_statement": "Testland (citizen)"}
    q = _q(
        "Please provide country of citizenship and/or permanent residency and the year granted.",
        Kind.PROFILE,
        types=("textarea",),
    )
    assert _fill(q, _ctx(work_authorization=wa))[0] == "Testland (citizen)"


def test_a_school_text_question_carries_my_other_wordings_for_a_page_that_draws_a_list() -> None:
    d = decide(_q("Which school do you attend?", Kind.PROFILE), _ctx())
    assert d.value == "Example State University"  # what a text box gets
    assert "Example State University - New Brunswick" in d.alternatives


# --- answers given 2026-12-07 -------------------------------------------------------------


def test_legal_names_country_state_and_personal_email_come_from_the_profile() -> None:
    assert _fill(_q("Legal First Name"))[0] == "Ada"
    assert _fill(_q("Legal Last Name"))[0] == "Lovelace-Fixture"
    assert _fill(_q("Please enter your personal email ID (If you havent already)"))[0] == (
        "ada.example@mail.test"
    )
    assert _fill(_q("What is your country?"))[0] == "United States of America"
    countries = ("Afghanistan", "India", "United States", "Zambia")
    assert _fill(_q("Country of current residence", options=countries))[0] == "United States"
    assert _fill(_q("What is your state/ province?"))[0] == "New Jersey"


def test_relocation_picks_the_option_that_says_i_can_relocate_never_that_i_live_there() -> None:
    willing = _ctx(logistics={**ME["logistics"], "willing_to_relocate": True})
    q = _q(
        "Are you currently based in San Francisco Bay Area, or ready to relocate",
        options=("Yes- I'm in San Francisco Bay Area and willing to work hybrid",
                 "No - But can relocate within 1-2 months (if offered the role)",
                 "No - I am not in San Francisco Bay Area and will not be able to relocate"),
    )  # fmt: skip
    assert _fill(q, willing)[0].startswith("No - But can relocate")
    onsite = _q(
        "This role is fully onsite in Sunnyvale, CA. Do you currently live in the Bay Area, or "
        "are you willing to relocate before your start date?",
        options=("I live in the Bay Area", "I'm willing to relocate", "No"),
    )
    gotham = _ctx(logistics={**ME["logistics"], "willing_to_relocate": True},
                  personal={**ME["personal"], "address": {**ME["personal"]["address"],
                                                          "metro_areas": ["Gotham"]}})  # fmt: skip
    assert _fill(onsite, gotham)[0] == "I'm willing to relocate"
    assert (
        _fill(_q("Do you currently live in the San Francisco Bay Area?", options=YN), gotham)[0]
        == "No"
    )


def test_the_office_list_follows_my_order_new_york_then_california_then_the_big_cities() -> None:
    q = _q("opportunityLocationId", key="opportunityLocationId",
           options=("Select...", "Baltimore, MD", "Austin, TX", "New York, NY"))  # fmt: skip
    assert _fill(q)[0] == "New York, NY"
    west = _q("opportunityLocationId", key="opportunityLocationId",
              options=("Select...", "Chicago, IL", "Irvine, California"))  # fmt: skip
    assert _fill(west)[0] == "Irvine, California"
    none = _q("opportunityLocationId", key="opportunityLocationId",
              options=("Select...", "Baltimore, MD", "Boise, ID"))  # fmt: skip
    assert _fill(none)[0] == "Baltimore, MD"  # nothing ranked: the first office, never blank


def test_experience_questions_yes_for_what_is_on_my_resume_no_for_the_rest() -> None:
    skilled = _ctx(skills={"languages": ["Python"], "ml_ai": ["LLMs", "RAG"]})
    assert _fill(_q("Do you have hands-on Python experience building production systems?",
                    options=YN), skilled)[0] == "Yes"  # fmt: skip
    assert (
        _fill(_q("Do you have production experience with GenAI?", options=YN), skilled)[0] == "Yes"
    )
    assert _fill(_q("Do you have experience in pre-sales?", options=YN), skilled)[0] == "No"
    assert _fill(_q("Have you worked with Model Context Protocol (MCP) in production?",
                    options=YN), skilled)[0] == "No"  # fmt: skip
    trans = _q("Are you a person of transgender experience?", Kind.ELIGIBILITY,
               options=("Yes", "No", "I don't wish to answer"))  # fmt: skip
    assert decide(trans, skilled).outcome is Outcome.REVIEW  # not a skill: never this rule


def test_export_control_i_am_not_a_us_person() -> None:
    cats = (
        "A United States citizen or national",
        "A person lawfully admitted for permanent residence (Green Card holder)",
        "A person admitted as a refugee",
        "None of the above",
    )
    q = _q("EXPORT CONTROLS - This position requires access to information subject to U.S. "
           "export controls. Are you:", options=cats)  # fmt: skip
    assert _fill(q)[0] == "None of the above"
    q = _q(
        "EXPORT COMPLIANCE", options=("I am currently a “U.S. Person”", 'I am not a “U.S. Person"')
    )
    assert _fill(q)[0].startswith("I am not")
    ack = _q("U.S. export control laws, including the regulations of the Export Administration "
             "Regulations, require that export licenses ...", Kind.ELIGIBILITY,
             options=("I acknowledge",))  # fmt: skip
    assert _fill(ack)[0] == "I acknowledge"
    deemed = _q("Does the deemed export rule affect your employment by Acme?", options=YN)
    assert decide(deemed, _ctx()).outcome is Outcome.REVIEW  # not a fact the profile holds


def test_seniority_ote_and_up_to_two_ethnicities() -> None:
    levels = ("Trainee", "Junior", "Middle", "Senior", "Lead")
    job = FillContext(Profile.model_validate(ME), "Acme", "Software Engineer", "/r", {})
    assert _fill(_q("What is your seniority level for this role?", options=levels), job)[0] == (
        "Junior"
    )
    assert _fill(_q("What is your seniority level?", options=levels))[0] == "Trainee"  # an intern
    pay = _ctx(compensation={"salary_expectation": "120000"})
    assert _fill(_q("What is your preferred OTE Range for the role?"), pay)[0] == "120000"
    groups = ("East Asian", "South Asian", "Southeast Asian", "White", "Asian")
    q = _q("Please select up to 2 ethnicities that you most closely identify with.",
           Kind.ELIGIBILITY, options=groups, types=("multi_value_multi_select",))  # fmt: skip
    assert set(decide(q, _ctx()).values) == {"South Asian", "Asian"}


def test_a_survey_that_asks_which_categories_describe_you_is_the_race_question() -> None:
    groups = ("American Indian or Alaska Native", "Black/of African origin",
              "East Asian (For example - Chinese, Korean, Japanese)",
              "South Asian (For example, Bangladeshi, Bhutanese, Indian)",
              "Southeast Asian (For example, Filipino, Indonesian, Vietnamese)",
              "Non-Hispanic White or Caucasian", "I don't wish to answer")  # fmt: skip
    q = _q("Which categories describe you? Select all that apply to you:", Kind.ELIGIBILITY,
           options=groups, types=("multi_value_multi_select",))  # fmt: skip
    assert decide(q, _ctx()).values == (
        "South Asian (For example, Bangladeshi, Bhutanese, Indian)",
    )


def test_a_member_of_the_lgb_community_is_the_yes_no_answer_not_the_orientation_list() -> None:
    q = _q("Do you consider yourself a member of the Lesbian, Gay or Bisexual (LGB) community?",
           Kind.ELIGIBILITY, options=("Yes", "No", "I don't wish to answer"))  # fmt: skip
    eeo = {"gender": "Female", "lgbtq": False, "sexual_orientation": ["Heterosexual"]}
    assert _fill(q, _ctx(eeo=eeo))[0] == "No"
    # ... and the orientation list is still answered from the orientation
    orient = _q("What is your sexual orientation?", Kind.ELIGIBILITY,
                options=("Heterosexual", "Gay or Lesbian", "Bisexual"))  # fmt: skip
    assert _fill(orient, _ctx(eeo=eeo))[0] == "Heterosexual"


def test_a_veteran_list_that_says_not_a_veteran_protected_or_otherwise_is_the_profiles_answer() -> (
    None
):
    vet = _q("Veteran Status", Kind.ELIGIBILITY, options=(
        "I am an Active Duty Wartime/Campaign Badge Veteran",
        "I am a Veteran, but do not fall into any of the other categories",
        "I am not a veteran, protected or otherwise",
        "I do not wish to provide this information"))  # fmt: skip
    assert _fill(vet)[0] == "I am not a veteran, protected or otherwise"
    other = _q("Are you a Protected Veteran?", Kind.ELIGIBILITY, options=(
        "I am a Protected Veteran", "I have other military service",
        "I have no military service", "I do not wish to provide this information"))  # fmt: skip
    assert _fill(other)[0] == "I have no military service"


def test_how_soon_would_you_be_able_to_start_and_expected_base_pay_are_the_profiles() -> None:
    start = _q("If you were to join Acme, how soon would you be able to start?", Kind.ESSAY,
               types=("textarea",))  # fmt: skip
    assert decide(start, _ctx()).outcome is Outcome.FILL
    pay = _q("What is your expected base pay?", Kind.PROFILE, types=("textarea",))
    assert _fill(pay)[0] == "$40/hour"
    current = _q("What is your current base pay?", Kind.PROFILE, types=("textarea",))
    assert decide(current, _ctx()).outcome is not Outcome.FILL or _fill(current)[0] != "$40/hour"


def test_an_identity_verification_request_is_agreed_even_when_optional() -> None:
    q = _q("Provectus uses Veriff to confirm candidate identity. Do you agree to complete a quick "
           "ID verification if you move forward?", options=YN, required=False)  # fmt: skip
    assert _fill(q)[0] == "Yes"


# --- said 2026-12-15 -----------------------------------------------------------------------


def test_history_interviews_and_conflicts_with_any_other_company_are_no() -> None:
    for label in (
        "HISTORY WITH ACME",
        "Have you ever interviewed at Acme before?",
        "Have you interned for Acme before?",
        "Have you been employed by Acme before?",
        "Are you currently employed by Acme?",
        "Are you a current contractor for Acme, or any of its entities?",
        "Are you a current or previous Acme employee?",
        "CONFLICT OF INTEREST",
        "Do you have any family members or close relationships who work for Acme?",
        "Are you related to any current Acme employees?",
        "Do you currently work for a partner or reseller of Acme?",
    ):
        assert _fill(_q(label, options=YN))[0] == "No", label


def test_history_with_one_of_my_own_employers_is_not_the_blanket_no() -> None:
    c = replace(_ctx(), company="Globex")
    assert _fill(_q("HISTORY WITH GLOBEX", options=YN), c)[0] == "Yes"


def test_the_english_level_is_the_highest_on_the_form() -> None:
    assert (
        _fill(_q("What is your English level?", options=("A1", "A2", "B1", "B2", "C1", "C2")))[0]
        == "C2"
    )
    assert _fill(_q("What is your English level?", options=("A1", "B2", "C1")))[0] == "C1"
    assert (
        _fill(
            _q(
                "English proficiency",
                options=("Basic", "Intermediate", "Fluent", "Native or bilingual"),
            )
        )[0]
        == "Native or bilingual"
    )


def test_total_years_of_experience_counts_internships_and_lecturing_only_when_asked() -> None:
    assert _fill(_q("Total years of experience"))[0] == "0"
    assert (
        _fill(_q("Total years of experience you have that are relevant for this role."))[0] == "0"
    )
    assert (
        _fill(
            _q("How many years of experience do you have in this specific job or a related field?")
        )[0]
        == "0"
    )
    assert _fill(_q("Total years of experience (including internships)"))[0] == "1"
    assert _fill(_q("Total years of experience, part-time work included"))[0] == "1"
    # a named skill is the skills rule's, not this one
    assert decide(_q("Total years of Python experience"), _ctx()).source != "constant:total-years"
    assert (
        decide(_q("How many years of experience do you have with AWS?"), _ctx()).source
        != "constant:total-years"
    )


def test_a_relative_start_choice_is_the_tightest_that_covers_my_date() -> None:
    today = dt.date(2026, 12, 15)
    c = replace(
        _ctx(
            logistics={
                **ME["logistics"],
                "earliest_start_internship": "2027-01-01",
                "earliest_start_date": "2027-05-24",
            }
        ),
        today=today,
    )
    assert (
        _fill(
            _q(
                "When would you be available to start?",
                options=(
                    "Immediately",
                    "Within 1 week",
                    "Within 2 weeks",
                    "Within 1 month",
                    "Other",
                ),
            ),
            c,
        )[0]
        == "Within 1 month"
    )
    assert (
        _fill(
            _q(
                "When are you available to start?",
                options=(
                    "Immediately",
                    "Within 1 week of hire",
                    "Within 2 weeks of hire",
                    "Within 3 weeks of hire",
                    "Within 4 weeks of hire",
                    "Other",
                ),
            ),
            c,
        )[0]
        == "Within 3 weeks of hire"
    )
    full = replace(c, title="Software Engineer")
    assert (
        _fill(
            _q(
                "Earliest full-time start date",
                options=(
                    "Within 30 days",
                    "1\u20133 months",
                    "3\u20136 months",
                    "6\u20139 months",
                    "9\u201312 months",
                    "More than 12 months",
                ),
            ),
            full,
        )[0]
        == "3\u20136 months"
    )
    assert (
        _fill(
            _q(
                "When would you be available to start your internship?",
                options=("Winter/January", "Spring/April", "Summer/July", "Fall/September"),
            ),
            c,
        )[0]
        == "Winter/January"
    )


def test_a_transcript_box_gets_the_transcript_file_and_other_uploads_stay_mine() -> None:
    c = replace(_ctx(), transcript_path="/p/transcript.pdf")
    box = _q("Transcript", Kind.FILE, key="transcript", required=False, types=("input_file",))
    assert _fill(box, c) == ("/p/transcript.pdf", "document:transcript")
    other = _q("Writing Sample A (Required): PDF File", Kind.FILE, key="w", types=("input_file",))
    assert decide(other, c).outcome is Outcome.REVIEW
    # no transcript in the profile: the box is left to me, as before
    assert decide(box, _ctx()).outcome is Outcome.BLANK


def test_a_required_box_with_only_an_agree_choice_is_agreed() -> None:
    for label, option in (
        ("Affirmation", "I agree"),
        ("GDPR Disclosure", "Acknowledge/Confirm"),
        ("GDPR Acknowledgement", "I Acknowledge/Accept this Statement"),
        ("Interview Work Product and Confidential Information Acknowledgment",
         "I acknowledge and agree to the above."),
        ("In any materials you submit, you may redact age-identifying information.",
         "I Acknowledge"),
    ):  # fmt: skip
        assert _fill(_q(label, Kind.CHOICE, options=(option,)))[0] == option, label
    # an optional one is still never agreed unasked
    box = _q("Some notice", Kind.CHOICE, required=False, options=("I agree",))
    assert decide(box, _ctx()).outcome is Outcome.BLANK


def test_consent_to_be_considered_for_other_roles_is_yes() -> None:
    q = _q(
        "I authorize the Acme Talent Acquisition team to consider me for other job opportunities"
        " within Acme in addition to the specific job I am applying for.",
        Kind.ELIGIBILITY,
        options=YN,
    )
    assert _fill(q)[0] == "Yes"


# --- said 2026-12-15: places, offices, travel, and the rest of the long tail -----------------

_HOME = {**ME["personal"], "address": {**ME["personal"]["address"], "city": "New Brunswick",
                                       "metro_areas": ["New York"]}}  # fmt: skip


def _home() -> FillContext:
    return _ctx(personal=_HOME)


def test_where_i_live_is_yes_and_every_other_place_is_no_or_no_but_willing_to_relocate() -> None:
    home = _home()
    assert _fill(_q("Do you currently reside in Houston, TX?", options=YN), home)[0] == "No"
    assert _fill(_q("Are you based in SF?", options=YN), home)[0] == "No"
    assert _fill(_q("Do you live in New Brunswick, NJ?", options=YN), home)[0] == "Yes"
    assert _fill(_q("Are you located in Brooklyn?", options=YN), home)[0] == "Yes"
    relocate = ("Yes", "No", "No, but I am willing to relocate")
    q = _q(
        "Do you currently reside within 50 miles of San Francisco, California?", options=relocate
    )
    assert _fill(q, home)[0] == "No, but I am willing to relocate"
    # a country is not a place: left to the other rules
    q = _q("Are you currently located in the United States?", options=YN)
    assert decide(q, home).source != "profile:personal.address"


def test_the_office_i_would_rather_work_from_follows_my_order_and_avoids_remote() -> None:
    offices = ("Austin, Texas", "London, United Kingdom", "New York, New York",
               "San Francisco, California", "Phoenix, Arizona", "Seattle, Washington",
               "N/A - This is a remote role")  # fmt: skip
    one = _q("Office Location", options=offices)
    assert _fill(one)[0] == "San Francisco, California"
    only = _q("Office Location", options=("N/A - This is a remote role", "London, United Kingdom"))
    assert _fill(only)[0] == "London, United Kingdom"  # (anywhere beats remote)
    many = _q("Office Location", options=offices, types=("multi_value_multi_select",))
    got = decide(many, _ctx()).values
    assert list(got)[:4] == ["San Francisco, California", "New York, New York",
                             "Seattle, Washington", "Austin, Texas"]  # fmt: skip
    assert got[-1].startswith("N/A")  # (remote only where it is a multi-choice, and last)


def test_an_office_question_with_a_disability_only_in_its_exception_is_the_office_one() -> None:
    q = _q(
        "Are you willing to work at least four days in the office per week, unless you require "
        "an accommodation for a disability?",
        Kind.ELIGIBILITY,
        options=YN,
    )
    d = decide(q, _ctx())
    assert (d.outcome, d.value, d.source) == (Outcome.FILL, "Yes", "profile:logistics.onsite_ok")
    mine = ("Yes, I have a disability", "No, I do not", "I do not wish to answer")
    own = decide(_q("Do you have a disability?", Kind.ELIGIBILITY, options=mine), _ctx())
    assert own.source == "profile:eeo.disability_status"


def test_authorized_and_not_authorized_are_the_answers_when_the_list_has_no_yes_or_no() -> None:
    q = _q("Are you legally authorized to work in the United States?",
           options=("Authorized", "Not Authorized"))  # fmt: skip
    assert _fill(q) == ("Authorized", "profile:work_authorization.authorized_us")


def test_a_list_of_countries_with_a_no_option_is_answered_by_my_own_citizenship() -> None:
    options = ("No, I am not a citizen of the countries below.", "Afghanistan", "Belarus", "Cuba",
               "North Korea", "Sudan or South Sudan")  # fmt: skip
    q = _q("Are you a Citizen of any of the countries below?", options=options)
    assert _fill(q)[0] == "No, I am not a citizen of the countries below."
    mine = _q("Are you a Citizen of any of the countries below?",
              options=(*options, "Testland"))  # fmt: skip
    assert _fill(mine)[0] == "Testland"  # (listed: say so)


def test_how_soon_could_you_join_is_the_open_ended_choice_for_a_start_months_away() -> None:
    q = _q("If offered, how soon could you join Acme?",
           options=("Immediate", "15 days", "30 days", "60 days", "60+ days"))  # fmt: skip
    got = decide(q, replace(_ctx(), today=dt.date(2026, 12, 20)))
    assert (got.outcome, got.value) == (Outcome.FILL, "60+ days")


def test_a_location_preference_ticks_the_offices_never_remote_only_or_not_open() -> None:
    options = ("Austin", "Charlotte", "Santa Monica", "Remote only", "Not open to relocation")
    label = "If this opportunity is available in multiple locations, please indicate your location"
    q = _q(f"{label} preference.", options=options, types=("multi_value_multi_select",))
    assert list(decide(q, _ctx()).values) == ["Santa Monica", "Austin", "Charlotte"]


def test_the_state_of_a_remote_posting_is_not_applicable_for_an_office_job() -> None:
    options = ("Remote - Texas", "Remote - California", "NA \u2013 Did not Select Remote",
               "In-Territory - Sales only")  # fmt: skip
    q = _q(
        "If this opportunity is listed as 'Remote' or 'In-Territory Eligible,' please "
        "confirm the US state where you will be working.",
        options=options,
    )
    assert _fill(q) == ("NA \u2013 Did not Select Remote", "rule:not-remote")
    remote = replace(_ctx(), location="Remote")
    assert decide(q, remote).outcome is not Outcome.FILL  # (the state is mine to say)


def test_a_two_option_citizen_or_none_list_is_answered_whatever_its_question_says() -> None:
    options = ("I am a U.S. Citizen, lawful permanent resident or conditional lawful permanent "
               "resident, Refugee or Asylee", "I am none of the above")  # fmt: skip
    q = _q("Please select one of the following:", options=options)
    assert _fill(q) == ("I am none of the above", "profile:work_authorization.us_citizen_or_lpr")


def test_a_standing_answer_for_one_employer_is_used_only_on_its_forms() -> None:
    mine = {"matches": "open to relocation", "answer": "Fixture City", "company": "Acme"}
    ctx = _ctx(standing_answers=[mine])  # (the test company is "Acme")
    cities = _q("Are you open to relocation?", options=("No", "Fixture City", "Elsewhere"))
    assert _fill(cities, ctx) == ("Fixture City", "standing:0")
    other = replace(ctx, company="Globex")
    plain = decide(_q("Are you open to relocation?", options=YN), other)
    assert plain.source != "standing:0"  # (the employer's own list is not Globex's Yes / No)


def test_travel_full_time_and_returning_to_a_degree() -> None:
    assert _fill(_q("Are you open to travel?", options=YN))[0] == "Yes"
    q = _q("Will you be able to work full-time during the listed dates of the program?",
           options=YN)  # fmt: skip
    assert _fill(q)[0] == "Yes"
    q = _q("Do you intend to return to a degree-seeking program at the conclusion of the "
           "internship for at least 1 more term?", options=YN)  # fmt: skip
    assert _fill(q)[0] == "No"


def test_a_start_choice_nothing_reaches_is_the_other_one() -> None:
    c = replace(_ctx(), title="Software Engineer", today=dt.date(2026, 12, 15))
    q = _q("If selected, when would you be available to start?",
           options=("Immediately", "Within 1 week", "Within 2 weeks", "Within 1 month",
                    "Other"))  # fmt: skip
    assert _fill(q, c)[0] == "Other"  # (my full-time date is months away)


def test_the_year_of_my_bachelors_is_not_the_year_of_my_masters() -> None:
    edu = [
        {"school": "A", "degree": "Bachelor of Technology", "major": "X", "end": "2024-05"},
        {"school": "B", "degree": "Master of Science", "major": "X", "end": "2027-05",
         "end_is_expected": True},
    ]  # fmt: skip
    q = _q("What year did you graduate with a Bachelor's degree?",
           options=("Earlier than 2020", "2023", "2024", "2025", "Not yet graduated"))  # fmt: skip
    assert _fill(q, _ctx(education=edu))[0] == "2024"


def test_state_military_status_and_the_work_authorization_choices() -> None:
    states = ("Not in the U.S.", "California", "New Jersey", "New York")
    assert _fill(_q("State", options=states))[0] == "New Jersey"
    status = ("I am on active duty", "I have never served in the military",
              "I identify as a protected veteran")  # fmt: skip
    assert _fill(_q("What is your military status?", options=status))[0] == status[1]
    auth = (
        "I am authorized to work in the US due to my nationality.",
        "I am authorized to work in the US based on a valid work permit and do NOT need a "
        "company to sponsor my visa.",
        "I am authorized to work in the US based on a valid work permit and require a company "
        "to sponsor my visa.",
        "I am not authorized to work in the US and require sponsorship.",
    )
    q = _q(
        "Your authorization to work in the country where you live:", Kind.ELIGIBILITY, options=auth
    )
    assert _fill(q)[0] == auth[2]


def test_military_status_is_never_the_veteran_who_is_not_a_protected_one() -> None:
    status = ("I identify as a Veteran, just not a Protected Veteran",
              "I identify as one or more of the classifications of protected veteran",
              "I am not a Veteran", "I do not wish to answer")  # fmt: skip
    assert _fill(_q("Please select your Military Status.", options=status))[0] == status[2]


def test_a_veteran_status_option_with_a_qualifier_is_never_the_answer() -> None:
    options = ("I identify as a Veteran, just not a Protected Veteran",
               "I am not a Veteran, but am a Military Spouse",
               "I am a Protected Veteran", "I am not a Veteran",
               "I choose not to disclose")  # fmt: skip
    q = _q("Please confirm your veteran status:", Kind.ELIGIBILITY, options=options)
    assert _fill(q)[0] == "I am not a Veteran"
    plain = ("Yes, I am a veteran", "No, I am not a protected veteran")
    assert _fill(_q("Veteran status", Kind.ELIGIBILITY, options=plain))[0] == plain[1]


def test_are_you_a_us_person_is_no_when_a_long_definition_comes_first() -> None:
    asked = _q(
        "A U.S. Person is a lawful permanent resident as defined in 8 U.S.C. 1101(a)(20). "
        "NOTE: Having an employment authorization document (EAD) to work in the United States "
        "(for example, an H1-B visa) does NOT qualify you as a U.S. Person in most cases. "
        "Are you a U.S. Person?",
        options=("Yes", "No"),
    )
    assert _fill(asked)[0] == "No"


def test_ever_served_in_the_armed_forces_is_no() -> None:
    label = "Have you ever served or are you currently serving in the United States Armed Forces?"
    assert _fill(_q(label, options=("Yes", "No")))[0] == "No"


def test_ever_served_over_a_list_of_veteran_classifications_is_the_not_a_veteran_one() -> None:
    options = (
        "I IDENTIFY AS ONE OR MORE OF THE CLASSIFICATIONS OF PROTECTED VETERANS LISTED ABOVE",
        "I IDENTIFY AS A VETERAN, JUST NOT A PROTECTED VETERAN",
        "I AM NOT A VETERAN",
        "I DO NOT WISH TO SELF-IDENTIFY",
    )
    assert _fill(_q("Have you ever served in the military?", options=options))[0] == options[2]


def test_a_status_list_with_f1_but_no_opt_or_cpt_gets_the_f1_row() -> None:
    options = ("E-3", "H-4", "F-1", "H-1B", "L-1", "O-1", "TN", "Not in the U.S.", "Other")
    q = _q("What is your current immigration status in the United States?", options=options)
    assert _fill(q)[0] == "F-1"


def test_contractors_outside_activities_whatsapp_and_a_typed_word() -> None:
    mine = ("Yes - I am a current contractor or contingent worker",
            "No - I am not a current contractor or contingent worker")  # fmt: skip
    q = _q("Are you currently working as a contract or contingent worker at Acme?", options=mine)
    assert _fill(q)[0] == mine[1]
    q = _q("Do you have: a) any Personal/Familial Relationships (current employees); b) any "
           "Outside Business Activities that you wish to continue; c) any investment that is "
           "greater than 5% of a publicly-traded company?", Kind.ELIGIBILITY,
           options=YN)  # fmt: skip
    assert _fill(q)[0] == "No"
    assert _fill(_q("Phone / Whatsapp", Kind.PROFILE))[0] == "555 010 7777"
    assert _fill(_q("What is your phone number?", Kind.PROFILE))[0] == "555 010 7777"
    q = _q("To prove you are a real person, please type Real below", Kind.HUMAN_CHECK)
    assert _fill(q) == ("Real", "rule:typed-word")
    # a real challenge is still never mine
    assert (
        decide(_q("Please solve the CAPTCHA", Kind.HUMAN_CHECK), _ctx()).outcome is Outcome.REVIEW
    )


def test_take_home_boxes_are_recognised_and_other_questions_are_not() -> None:
    from app.fillers.mapper import is_take_home

    for label in ("Exercise Submission (Shared URL)", "Writing Sample A (Required): PDF File",
                  "Please link your take-home coding challenge"):  # fmt: skip
        assert is_take_home(_q(label)), label
    for label in ("Why do you want to work here?", "Portfolio URL", "Transcript"):
        assert not is_take_home(_q(label)), label


def test_working_hours_commuting_background_checks_and_phds() -> None:
    q = _q("Are you able to work in alignment with US Pacific business hours?", options=YN)
    assert _fill(q)[0] == "Yes"
    q = _q("Are you/will you be located within a commutable distance to the required office?",
           options=YN)  # fmt: skip
    assert _fill(q)[0] == "Yes"
    assert (
        _fill(_q("Will you consent to a background check?", Kind.ELIGIBILITY, options=YN))[0]
        == "Yes"
    )
    drug = _q("Are you willing to submit to a drug test and a background check?",
              Kind.ELIGIBILITY, options=YN)  # fmt: skip
    assert decide(drug, _ctx()).outcome is Outcome.REVIEW  # (a drug test is its own question)
    for label in ("Do you have a PhD or are you completing one?",
                  "Are you currently in the process of obtaining your PhD?"):  # fmt: skip
        assert _fill(_q(label, options=YN))[0] == "No"


def test_a_standing_answer_finds_a_hyphenated_label() -> None:
    c = _ctx(standing_answers=[{"matches": "non compete", "answer": "No"}])
    q = _q("Have you entered into a non-compete agreement of any kind?", Kind.ELIGIBILITY,
           options=YN)  # fmt: skip
    assert _fill(q, c)[0] == "No"
    assert _fill(replace(q, label="Is there a non\u2011compete agreement?"), c)[0] == "No"


def test_the_accenture_reserves_family_indicted_california_student_and_dates_answers() -> None:
    cases = [
        ("At your current employer, are you currently working on a project with Acme or have "
         "you worked on a project with Acme in the past 24 months?", YN, "No"),
        ("Will you be serving as enlisted personnel in either the Reserves or the National "
         "Guard while working for Acme?", YN, "No"),
        ("Are any of your immediate family members practicing health care professionals that "
         "may use or purchase Acme products?", YN, "No"),
        ("2. Please indicate whether you ever been indicted for or convicted of violating any "
         "of the U.S. Criminal statutes enumerated in 22 CFR 120.6", YN, "No"),
        ("Will you be available through June 7th and August 13th for the program?", YN, "Yes"),
        ("Are you a current student enrolled in a college/university program or have graduated "
         "within the past 12 months?", YN, "Yes"),
    ]  # fmt: skip
    for label, options, wanted in cases:
        assert _fill(_q(label, options=options))[0] == wanted, label
    q = _q("Additional Information for California Residents:",
           options=("Accept", "Not a California Resident"))  # fmt: skip
    assert _fill(q)[0] == "Not a California Resident"
    # (the student answer needs an expected end date: the fixture's degree has one)


def test_a_years_band_is_the_one_my_number_is_in() -> None:
    q = _q("How many years of experience do you have in this specific job or a related field?",
           options=("Fewer than 2", "2 - 4", "5 - 9", "10+"))  # fmt: skip
    assert _fill(q)[0] == "Fewer than 2"
    from app.fillers.options import years_option

    bands = ("None", "1-2", "3-5", "6-9", "10+")
    assert years_option(bands, 0) == "None" and years_option(bands, 1) == "1-2"
    assert years_option(bands, 12) == "10+" and years_option(("2 - 4", "5 - 9"), 1) is None


def test_a_heading_over_the_real_question_is_read_with_its_question() -> None:
    q = Question(
        "k", "Employment Eligibility Information", Kind.ELIGIBILITY, True,
        ("multi_value_single_select",), YN,
        "Are you authorized to work in the United States for any employer? *",
    )  # fmt: skip
    assert _fill(q)[0] == "Yes"


def test_a_typed_signature_is_my_name_when_the_box_says_typing_it_is_the_consent() -> None:
    note = (
        'I understand that Acme is an "at-will" employer. By signing above, I certify that all the '
        "information on this application is accurate."
    )
    q = Question("k", "Affirmation", Kind.OTHER, True, ("input_text",), (), note)
    assert _fill(q)[0] == "Ada Lovelace-Fixture"
    optional = Question("k", "Affirmation", Kind.OTHER, False, ("input_text",), (), note)
    assert decide(optional, _ctx()).outcome is Outcome.BLANK


def test_a_school_with_several_campuses_is_always_the_main_one_never_another_campus() -> None:
    ask = "Which university are you currently attending or did you last attend?"
    for options in (
        ("Example State University-Camden", "Example State University-Newark",
         "Example State University-New Brunswick"),
        ("Example State University - Newark", "Example State University - New Brunswick"),
        ("Example State University Newark", "Example State University New Brunswick"),
    ):  # fmt: skip
        got = decide(_q(ask, options=options), _ctx())
        assert got.outcome is Outcome.FILL and "New Brunswick" in got.values[0]
    # the main campus is not in the list: another campus is not "close enough"
    only_others = ("Example State University-Newark", "Example State University-Camden")
    assert decide(_q(ask, options=only_others), _ctx()).outcome is not Outcome.FILL
    # a school that is just the one name still matches
    assert decide(_q(ask, options=("Example State University", "Elsewhere U")), _ctx()).values == (
        "Example State University",
    )


def test_a_required_consent_to_an_email_about_the_application_is_agreed() -> None:
    ask = (
        "I agree that Acme may contact me by email after the application process to "
        "participate in candidate experience surveys."
    )
    got = decide(_q(ask, Kind.ELIGIBILITY, options=("Yes", "No")), _ctx())
    assert got.outcome is Outcome.FILL and got.values == ("Yes",)
    optional = decide(_q(ask, Kind.ELIGIBILITY, options=("Yes", "No"), required=False), _ctx())
    assert optional.outcome is Outcome.BLANK  # never agreed to unasked


def test_previously_employed_or_a_student_at_another_university_is_no() -> None:
    ask = (
        "Have you previously been employed by Other State University, or were you previously "
        "associated with the University as a Student? If you are currently a student or "
        "employee, please apply through the internal site."
    )
    got = decide(_q(ask, Kind.ELIGIBILITY, options=("Yes", "No")), _ctx())
    assert got.outcome is Outcome.FILL and got.values == ("No",)


def test_may_we_contact_your_current_employer_is_always_yes() -> None:
    for ask in ("May we contact your current employer?", "Can we contact your present employer?"):
        got = decide(_q(ask, Kind.ELIGIBILITY, options=("Yes", "No")), _ctx())
        assert got.outcome is Outcome.FILL and got.values == ("Yes",)


def test_an_employers_ai_consent_and_the_basic_requirements_are_yes_even_when_optional() -> None:
    ai = (
        "As part of the recruiting process, Acme may use artificial intelligence to match your "
        "resume with job requirements."
    )
    basic = "Do you have at least the basic job requirements listed for this position?"
    for ask in (ai, basic):
        for required in (True, False):  # (a no or a blank would disqualify: said 2026-12-15)
            q = _q(ask, Kind.ELIGIBILITY, options=("Yes", "No"), required=required)
            got = decide(q, _ctx())
            assert got.outcome is Outcome.FILL and got.values == ("Yes",)


def test_a_list_of_states_gets_mine_or_none_of_these_and_the_posting_state_is_a_yes() -> None:
    states = ("California", "New Jersey", "Texas", "None of these listed")
    ask = "Do you live in any of the following states?"

    def lives_in(state: str) -> FillContext:
        personal = {**ME["personal"], "address": {**ME["personal"]["address"], "state": [state]}}
        return _ctx(personal=personal)

    got = decide(_q(ask, Kind.ELIGIBILITY, options=states), lives_in("NJ"))
    assert got.outcome is Outcome.FILL and got.values == ("New Jersey",)
    elsewhere = decide(_q(ask, Kind.ELIGIBILITY, options=states), lives_in("WI"))
    assert elsewhere.values == ("None of these listed",)  # (never a state I do not live in)
    where = "Do you intend to work in the state where this job was posted?"
    work = _q(where, options=("Yes", "No"))
    assert decide(work, _ctx()).values == ("Yes",)


def test_identify_your_current_status_is_cpt_for_an_internship_opt_for_full_time() -> None:
    from dataclasses import replace

    options = ("U.S. Citizen", "H-1B", "F-1 CPT", "F-1 OPT", "F-1 STEM OPT", "J-1")
    ask = _q("Identify Your Current Status", options=options)
    assert decide(ask, replace(_ctx(), title="Supply Chain AI Intern")).values == ("F-1 CPT",)
    assert decide(ask, replace(_ctx(), title="Software Engineer")).values == ("F-1 OPT",)


def test_a_required_i_understand_notice_with_yes_no_is_agreed_but_a_claim_about_me_is_not() -> None:
    notice = (
        "I understand that any offers of employment may be conditioned, where legally "
        "permissible, upon my satisfactory completion of pre-employment screening."
    )
    got = decide(_q(notice, Kind.ELIGIBILITY, options=("Yes", "No")), _ctx())
    assert got.outcome is Outcome.FILL and got.values == ("Yes",)
    claim = "I certify that I have never been convicted of a crime and I understand the form."
    assert decide(_q(claim, Kind.ELIGIBILITY, options=("Yes", "No")), _ctx()).outcome is (
        Outcome.REVIEW
    )


def test_a_professional_license_is_no_and_a_past_contractors_assignment_date_is_blank() -> None:
    for ask in (
        "Do you currently hold an active life/health insurance license (including annuities)?",
        "Do you currently hold an active FINRA securities license, real estate related license?",
    ):
        got = decide(_q(ask, Kind.ELIGIBILITY, options=("Yes", "No")), _ctx())
        assert got.outcome is Outcome.FILL and got.values == ("No",)
    date = _q("Please enter your assignment start date:", required=False)
    assert decide(date, _ctx()).outcome is Outcome.BLANK
    # a driver's license is not a professional one: this rule leaves it alone
    driver = _q("Do you hold a valid driver's license?", Kind.ELIGIBILITY, options=("Yes", "No"))
    assert decide(driver, _ctx()).values != ("No",) or decide(driver, _ctx()).source != (
        "constant:no-professional-license"
    )


def test_reasons_for_leaving_come_from_the_roles_that_ended() -> None:
    ask = _q("Please provide reasons for leaving previous employers. If none, state N/A.")
    ended = [
        {"company": "Initech", "title": "Software Intern", "current": False},
        {"company": "Hooli", "title": "Research Intern", "current": False},
        {"company": "Umbrella", "title": "Lecturer", "current": True},
    ]
    got = decide(ask, _ctx(experience=ended))
    assert got.outcome is Outcome.FILL and "internships" in got.value
    mixed = [{"company": "Initech", "title": "Engineer", "current": False}]
    assert decide(ask, _ctx(experience=mixed)).outcome is not Outcome.FILL  # not guessed
    assert decide(ask, _ctx(experience=[])).values == ("N/A",)


def test_contact_preferences_any_time_by_email_at_my_email() -> None:
    work = _q("What type of work are you looking for?", options=("Full-Time", "Part-Time"))
    got = decide(work, _ctx())  # (the made-up job is an internship)
    assert got.outcome is Outcome.FILL and got.values == ("Full-Time", "Part-Time")
    job = _ctx()
    job = FillContext(job.profile, "Acme", "Software Engineer", job.resume_path, {})
    assert decide(work, job).values == ("Full-Time",)
    time_q = _q(
        "What is the best time to contact you?",
        options=("Morning 9a-12pm CST", "Afternoon 1pm-5pm CST", "Anytime 9a-5pm CST"),
    )
    assert decide(time_q, _ctx()).values == ("Anytime 9a-5pm CST",)
    how = _q("Do you prefer to be contacted by phone or email?", options=("Phone", "Email"))
    assert decide(how, _ctx()).values == ("Email",)
    where = _q("Please provide the preferred contact phone number or email.")
    got = decide(where, _ctx())
    assert got.outcome is Outcome.FILL and got.values == (_ctx().profile.personal.email,)


def test_being_considered_for_other_similar_positions_is_yes() -> None:
    ask = "Are you interested in being considered for other similar positions open at Acme?"
    got = decide(_q(ask, options=("Yes", "No")), _ctx())
    assert got.outcome is Outcome.FILL and got.values == ("Yes",)


def test_pronoun_time_zone_nmls_and_a_minors_work_permit() -> None:
    zones = tuple(
        f"{z} Time Zone ({c})"
        for z, c in (("Eastern", "America/Detroit"), ("Central", "America/Dallas"))
    )
    got = decide(_q("Please select your time zone.", options=zones), _ctx())
    assert got.outcome is Outcome.FILL and got.values == (zones[0],)  # (the made-up me: Eastern)
    nmls = _q("Do you have an account with the National Mortgage Licensing System (NMLS)?",
              Kind.ELIGIBILITY, options=("Yes", "No"))  # fmt: skip
    assert decide(nmls, _ctx()).values == ("No",)
    ask = "If you are under the age of 18, and it is required, can you furnish a work permit?"
    permit = _q(ask, Kind.ELIGIBILITY, options=("Yes", "No", "N/A"))
    assert decide(permit, _ctx()).values == ("N/A",)
    pron = _q(
        "What is your pronoun?", options=("He/Him/His", "She/Her/Hers", "Prefer not to answer")
    )
    assert decide(pron, _ctx()).source == "profile:personal.pronouns"


def test_interview_travel_help_is_not_needed_and_the_student_year_end_question_has_its_option() -> (
    None
):
    ask = (
        "If invited for an in person interview in our office, would you require travel assistance?"
    )
    assert decide(_q(ask, options=("Yes", "No")), _ctx()).values == ("No",)
    stu = (
        "If you are currently a student, are you able to begin full time employment by the end "
        "of this academic year? If you are applying to an internship, answer N/A-Intern"
    )
    opts = ("Yes", "No", "N/A-Intern")
    assert decide(_q(stu, options=opts), _ctx()).values == ("N/A-Intern",)  # (an internship)
    job = FillContext(_ctx().profile, "Acme", "Software Engineer", "/p/r.pdf", {})
    assert decide(_q(stu, options=opts), job).values == ("Yes",)


def test_conflict_of_interest_and_disclosure_questions_are_no() -> None:
    asks = (
        "Is your spouse, domestic partner, dependent, child or sibling a current principal, "
        "shareholder or professional employee of Acme's current outside auditor, Big Audit?",
        "Within the preceding three years, did you participate in any manner in an external "
        "accounting audit of Acme?",
        "In the previous two years, have you been employed with the Federal government or the "
        "Federal Housing Finance Agency (FHFA)?",
        "Acme requires disclosure of certain activities. Do you intend to start or maintain any "
        "employment, volunteerism, and/or board memberships with an entity that does business "
        "with Acme or is in the housing industry?",
        "Do you intend to actively use a real estate or broker license that you possess?",
        "Do you have any confidential information, trade secrets or other proprietary "
        "information that you obtained as a result of your employment with another employer?",
    )
    for ask in asks:
        got = decide(_q(ask, Kind.ELIGIBILITY, options=("No", "Yes")), _ctx())
        assert got.outcome is Outcome.FILL and got.values == ("No",), ask[:40]


def test_more_about_the_source_picked_above_is_the_source_never_an_essay() -> None:
    heard = _q("How did you hear about Acme?", key="q1", options=("LinkedIn", "Other"))
    more = "Please share additional detail for each option you selected above"
    key = "cards[c][field0]"  # (the question a draft is stored for)
    _, got = decide_all([heard, _q(more, Kind.FOLLOW_UP, key=key)], _ctx())
    assert (got.value, got.source) == ("LinkedIn", "rule:source-detail")
    _, optional = decide_all([heard, _q(more, Kind.ESSAY, key=key, required=False)], _ctx())
    assert optional.outcome is Outcome.BLANK
    # after another question the box keeps its own handling
    _, other = decide_all([_q("Which offices?", key="q0"), _q(more, key="q2")], _ctx())
    assert other.outcome is Outcome.REVIEW


def test_questions_my_history_rules_already_answer() -> None:
    no = [
        "Did you engage with Acme through a university event, career fair, or networking event?",
        "Will you maintain any commitments to another employer, or be engaged in any other "
        "outside employment?",
        "Do you have any restrictive clauses with your current or any previous employer that "
        "would limit your employment with Acme?",
        "Did you previously work for Acme (including its predecessors) in any capacity?",
        "Are you currently an employee of Acme Resorts International?",
    ]
    for question in no:
        assert _fill(_q(question, options=YN))[0] == "No", question
    named = "If you answered yes, list your family member's name(s) and relationship(s)."
    assert _fill(_q(named))[0] == "N/A"
    question = "Which would be the preferred language of communication during recruitment?"
    assert _fill(_q(question, options=("Chinese", "English", "French")))[0] == "English"
    assert _fill(_q("Currency type"))[0] == "USD"


def test_a_clearance_i_do_not_hold_is_said_in_the_lists_own_words() -> None:
    options = ("I do not possess an active security clearance.", "DOD", "Other")
    asked = "If you currently possess an active security clearance, which agency sponsored it?"
    assert _fill(_q(asked, options=options))[0] == options[0]


@pytest.mark.parametrize(
    ("label", "options", "expected"),
    [
        ("Which school do you currently attend, or recently graduate from?",
         ("Other College", "Other"), "Other"),
        ("Will you maintain any commitments to another employer, or be engaged in any other "
         "outside employment for which you receive compensation?", ("Yes", "No"), "No"),
        ("Do you have any family, personal, or close relationships with a current Acme employee?",
         ("Yes", "No"), "No"),
        ("Do you have a relationship (dating or familial) with anyone who is employed by Acme?",
         ("No", "Yes"), "No"),
        ("To the best of your knowledge, is any member of your family a current Acme employee?",
         ("Yes", "Not to my knowledge"), "Not to my knowledge"),
        ("To the best of your knowledge, are you a current or former employee of a client?",
         ("Yes", "Not to my knowledge"), "Not to my knowledge"),
        ("Please select the statement applicable to you:",
         ("I am listed on the sanctions lists", "I am not listed on a sanctions list"),
         "I am not listed on a sanctions list"),
        ("Which of the following best describes your current status?",
         ("Recent Graduate (within 1 year)", "Current Student", "Other"), "Current Student"),
        ("Are you a Protected Veteran?",
         ("I am a Disabled Veteran", "Non Veteran", "I choose not to Self-Identify"),
         "Non Veteran"),
    ],
)  # fmt: skip
def test_questions_that_held_workday_forms(
    label: str, options: tuple[str, ...], expected: str
) -> None:
    kind = Kind.ELIGIBILITY if "Veteran" in label else Kind.OTHER
    assert _fill(_q(label, kind, options=options))[0] == expected


def test_a_no_to_federal_service_takes_the_never_sentence_and_credit_hours_are_mine() -> None:
    ctx = _ctx(standing_answers=[{"matches": "government employment", "answer": "No"}])
    federal = (
        "I have never been employed by the U.S. Federal Government.",
        "I am currently employed by the U.S. Federal Government.",
    )
    asked = _q("U.S. Federal Government Employment status", options=federal)
    assert _fill(asked, ctx)[0] == federal[0]
    anywhere = _q(  # (a public university is a government entity: not answered for me)
        "State Government Employment status",
        options=("I have never been employed by a Government Entity.", "I am employed by one."),
    )
    assert decide(anywhere, ctx).outcome is Outcome.REVIEW
    hours = _q("How many credit hours towards your degree will you have?", Kind.OTHER)
    assert decide(hours, ctx).outcome is Outcome.REVIEW


@pytest.mark.parametrize(
    ("label", "options", "expected"),
    [
        ("Do you have a relationship (dating or familial) with anyone who is employed by Acme? "
         "If yes, please identify the person with whom you have this relationship",
         ("No", "Yes"), "No"),
        ("If relocation is required, are you willing to relocate at your own cost?",
         ("Yes", "No", "I will not need to relocate for this opportunity."), "Yes"),
        ("Do you currently have a noncompete that may impact this job application?",
         ("Yes", "No"), "No"),
        ("Do you have any ownership interest, board position, or other role with a supplier?",
         ("Yes", "No"), "No"),
        ("Have you previously been considered for a role with Acme (contractor, internship)?",
         ("Yes", "No"), "No"),
    ],
)  # fmt: skip
def test_more_questions_that_held_workday_forms(
    label: str, options: tuple[str, ...], expected: str
) -> None:
    assert _fill(_q(label, options=options))[0] == expected


def test_a_permanent_address_box_gets_my_address() -> None:
    asked = _q('If you answered "Yes" to question 1, please provide your permanent address.')
    assert _fill(asked)[0] == "1 Test Way, Testville, NJ 07000"


def test_an_agreement_that_would_limit_me_in_the_role_is_no() -> None:
    asked = _q(
        "Do you have an agreement in place with a current or former employer that would "
        "prevent or limit your ability to do this role at Acme?",
        options=("Yes", "No"),
    )
    assert _fill(asked)[0] == "No"


def test_the_current_degree_program_is_the_degree_i_am_working_on() -> None:
    asked = _q(
        "What is your Current Degree Program?",
        options=("Associates", "Bachelors", "Masters", "Ph.D."),
    )
    assert _fill(asked)[0] == "Bachelors"  # (the fixture's degree is a Bachelor of Science)


def test_please_select_your_military_status_is_not_a_veteran() -> None:
    asked = _q(
        "Please select your Military Status.",
        options=(
            "I identify as one or more of the classifications of Protected Veterans",
            "I am not a Veteran or have any Military affiliation",
            "I am active duty military",
        ),
    )
    assert _fill(asked)[0] == "I am not a Veteran or have any Military affiliation"


def test_are_you_a_us_person_is_no_even_when_its_note_names_a_visa() -> None:
    asked = _q(
        "Are you a U.S. Person? NOTE: Having an employment authorization document (EAD) to work "
        "in the United States (for example, an H1-B visa) does NOT qualify you as a U.S. Person.",
        options=("Yes", "No"),
    )
    assert _fill(asked)[0] == "No"


def test_employment_type_desired_is_part_time_before_graduation_and_full_time_after() -> None:
    options = ("Full-time", "Part-time", "Full-time temporary", "Part-time temporary",
               "Internship or Coop")  # fmt: skip

    def pick(title: str) -> str:
        q = _q("Employment Type Desired", options=options)
        return _fill(q, replace(_ctx(), title=title))[0]

    assert pick("Java Software Engineer") == "Full-time"
    assert (
        pick("Software Engineer Intern - Summer 2027") == "Full-time"
    )  # (an internship after May)
    assert pick("Data Science Internship Spring 2027") == "Part-time"
    assert pick("Winter Co-op, Platform") == "Part-time"


def test_an_ethnicity_list_whose_question_mentions_hispanic_is_the_race_question() -> None:
    options = (
        "American Indian or Alaska Native (Not Hispanic or Latino) (United States of America)",
        "Asian (Not Hispanic or Latino) (United States of America)",
        "Hispanic or Latino (United States of America)",
        "Two or More Races (Not Hispanic or Latino) (United States of America)",
    )
    label = ("EEO Voluntary Self-Disclosure: You may only select one ethnicity category. Please "
             "select the ethnicity you identify with, however, if you identify with multiple "
             '(not Hispanic or Latino), you may select "Two or More Races".')  # fmt: skip
    q = _q(label, Kind.ELIGIBILITY, options=options)
    got = decide(q, _ctx())
    assert got.outcome is Outcome.FILL and got.source.endswith("race_ethnicity")
