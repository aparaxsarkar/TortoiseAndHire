"""Ashby's Education History: the profile's two latest schools, box by box (roadmap 3.5)."""

from __future__ import annotations

from app.fillers.ashby import education_fields
from app.profile.model import Profile
from app.services.filling import us_date
from tests.unit.fillers.test_mapper import ME


def _two_schools() -> Profile:
    second = {
        "school": "Far Away Institute",
        "school_dropdown_labels": ["Far Away Institute", "Far Away Univ"],
        "degree": "BTech",
        "major": "Maths",
        "start": "2018-08",
        "end": "2022-05",
    }
    third = {"school": "Third", "degree": "Diploma", "major": "Art"}
    return Profile.model_validate({**ME, "education": [*ME["education"], second, third]})


def test_two_schools_become_entries_with_their_boxes_and_the_add_button() -> None:
    fields = {e.key: (sel, e) for sel, e in education_fields(_two_schools())}
    assert "school-2" not in fields  # the two most recent only
    sel0, school0 = fields["school-0"]
    assert sel0.endswith("nth=0 >> input[role=combobox]") and school0.reveal == ""
    sel1, school1 = fields["school-1"]
    assert "nth=1" in sel1 and school1.reveal and school1.base == sel0  # made by "+ Add Education"
    assert school1.searches == ("Far Away Univ",)  # its other name, searched next
    # the first school is still being studied: "still a student", no end date; the second has one
    assert fields["current-0"][1].kind == "checkbox" and "end-year-0" not in fields
    assert fields["end-year-1"][1].value == "2022" and fields["end-month-1"][1].value == "May"
    assert fields["start-month-0"][1].value == "September"
    assert fields["start-year-1"][0].endswith("select >> nth=1")
    assert fields["end-year-1"][0].endswith("select >> nth=3")


def test_a_date_is_typed_the_way_ashbys_box_takes_it() -> None:
    assert us_date("2027-05-17") == "05/17/2027"
    assert us_date("2027-05") == "05/01/2027"
    assert us_date("May 2027") == "05/01/2027"
    assert us_date("ASAP") == "ASAP"
