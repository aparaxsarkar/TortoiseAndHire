"""My Experience's work history and school entries, from the profile (roadmap 3.8c). Made-up."""

from __future__ import annotations

from typing import Any

from app.fillers.workday_entries import SCHOOL, WORK, _formal_names, entry_answer, wanted
from app.profile.model import Profile
from tests.unit.fillers.test_mapper import ME

PROFILE: dict[str, Any] = {
    **ME,
    "experience": [
        {
            "company": "Initech",
            "title": "Software Intern",
            "location": "Testville, NJ",
            "start": "2026-06",
            "end": "present",
            "current": True,
            "bullets": ["Built a thing.", "Fixed another."],
        },
        {"company": "Globex", "title": "Research Assistant", "start": "2025-01", "end": "2025-08"},
    ],
    "education": [
        {
            "school": "Example State University",
            "school_dropdown_labels": ["Example State University - Campus"],
            "degree": "Master of Science",
            "degree_dropdown_labels": ["Master of Science", "Master's Degree", "M.S."],
            "major": "Computer Science",
            "gpa": "3.9",
            "start": "2025-09",
            "end": "2027-05-15",
            "end_is_expected": True,
        },
        {
            "school": "Sample Institute of Technology",
            "degree": "Bachelor of Technology",
            "degree_dropdown_labels": ["B.Tech", "Bachelor of Science"],
            "major": "Electronics",
            "major_dropdown_labels": ["Electronics", "Other"],
            "gpa": "8.1",
            "gpa_4_scale": "3.5",
            "start": "2020-08",
            "end": "2024-05",
        },
    ],
}


def _p() -> Profile:
    return Profile.model_validate(PROFILE)


def _one(section: str, n: int, key: str) -> tuple[str, ...] | None:
    got = entry_answer(section, n, key, _p())
    return got.candidates if got else None


def test_all_the_jobs_and_the_two_most_recent_schools_go_on_the_form() -> None:
    assert wanted(WORK, _p()) == 2 and wanted(SCHOOL, _p()) == 2
    assert wanted("skills", _p()) == 0


def test_a_current_job_is_ticked_and_has_no_end_date() -> None:
    assert _one(WORK, 0, "jobTitle") == ("Software Intern",)
    assert _one(WORK, 0, "companyName") == ("Initech",)
    assert _one(WORK, 0, "location") == ("Testville, NJ",)
    assert _one(WORK, 0, "currentlyWorkHere") == ("true",)
    assert _one(WORK, 0, "startDate") == ("06/2026",)
    assert _one(WORK, 0, "endDate") is None
    assert _one(WORK, 0, "roleDescription") == ("- Built a thing.\n- Fixed another.",)


def test_a_past_job_has_an_end_date_and_nothing_it_does_not_have() -> None:
    assert _one(WORK, 1, "currentlyWorkHere") is None
    assert _one(WORK, 1, "endDate") == ("08/2025",)
    assert _one(WORK, 1, "location") is None  # not in the profile: left empty, never guessed
    assert _one(WORK, 1, "roleDescription") is None


def test_a_school_gives_its_wordings_best_first_and_the_years() -> None:
    assert _one(SCHOOL, 0, "schoolName") == (
        "Example State University",
        "Example State University - Campus",
        "Other",
    )  # fmt: skip  (a school the list does not have is its "Other": last)
    assert _one(SCHOOL, 0, "fieldOfStudy")[0] == "Computer Science"  # formal names after
    assert _one(SCHOOL, 0, "gradeAverage") == ("3.9",)
    assert _one(SCHOOL, 0, "firstYearAttended") == ("2025",)
    assert _one(SCHOOL, 0, "lastYearAttended") == ("2027",)
    assert _one(SCHOOL, 1, "gradeAverage") == ("3.5",)  # the 4-point figure


def test_a_degree_list_of_short_codes_is_met_with_the_codes_of_wordings_i_accept() -> None:
    degrees = _one(SCHOOL, 0, "degree")
    assert degrees is not None and "MS" in degrees  # "Master of Science" -> MS
    assert degrees.index("Master of Science") < degrees.index("MS")  # the full wording first
    bachelor = _one(SCHOOL, 1, "degree")
    assert bachelor is not None and "BS" in bachelor
    assert bachelor.index("Bachelor of Science") < bachelor.index("BS")


def test_a_panel_the_profile_has_no_entry_for_gets_nothing() -> None:
    assert _one(WORK, 2, "jobTitle") is None
    assert _one(SCHOOL, 2, "schoolName") is None
    assert _one(WORK, 0, "somethingElse") is None


def test_a_school_searched_for_in_a_list_is_asked_for_by_name_like_a_text_box() -> None:
    profile = Profile.model_validate(PROFILE)
    text_box = entry_answer(SCHOOL, 0, "schoolName", profile)
    search_list = entry_answer(SCHOOL, 0, "school", profile)  # the same school, another key
    assert search_list is not None and text_box is not None
    assert search_list.candidates == text_box.candidates
    assert search_list.candidates[0] == "Example State University"


def test_a_field_of_study_is_also_offered_by_its_formal_name() -> None:
    assert _formal_names("Computer Science")[0] == "Computer and Information Science"
    assert _formal_names("Electronics and Communication") == (
        "Electrical and Electronics Engineering",
    )
    assert _formal_names("History") == ()


def test_computer_science_may_be_a_lists_combined_computer_science_or_engineering_row() -> None:
    assert "Computer Science or Computer Engineering" in _formal_names("Computer Science")
    assert "Computer Science or Computer Engineering" not in _formal_names("History")
