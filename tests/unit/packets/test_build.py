"""The packet: what each check found, and the status decided from it."""

from __future__ import annotations

import json

import pytest

from app.fit import FitProfile
from app.models.enums import PacketStatus, values
from app.packets import (
    CURRENT,
    MAX_REQUIRED_YEARS,
    PacketProfile,
    Status,
    build_packet,
    skip_reasons,
)
from app.profile.model import Profile, WorkAuthorization

# A made-up profile.
FIT = FitProfile.of(["Python", "SQL"], ["B.S."])
NOT_A_CITIZEN = PacketProfile(FIT, WorkAuthorization(us_citizen=False))
UNANSWERED = PacketProfile(FIT, WorkAuthorization())

CITIZENS_ONLY = "You must be a U.S. citizen to apply."
FIVE_YEARS = "Requirements:\n- 5+ years of professional software experience"


def test_the_status_values_match_the_schema() -> None:
    assert tuple(s.value for s in Status) == values(PacketStatus)


@pytest.mark.parametrize(
    ("title", "description", "profile", "status"),
    [
        ("Software Engineer", "Python and SQL.", NOT_A_CITIZEN, Status.READY),
        ("Software Engineer", CITIZENS_ONLY, NOT_A_CITIZEN, Status.BLOCKED),
        ("Software Engineer", CITIZENS_ONLY, UNANSWERED, Status.REVIEW),
        ("Software Engineer II", "Python.", NOT_A_CITIZEN, Status.SKIPPED),
        ("Software Engineer", FIVE_YEARS, NOT_A_CITIZEN, Status.SKIPPED),
        # blocked outranks skipped, skipped outranks review
        ("Software Engineer III", CITIZENS_ONLY, NOT_A_CITIZEN, Status.BLOCKED),
        ("Software Engineer III", CITIZENS_ONLY, UNANSWERED, Status.SKIPPED),
        ("Software Engineer", None, UNANSWERED, Status.READY),  # nothing to check
    ],
)
def test_status(
    title: str, description: str | None, profile: PacketProfile, status: Status
) -> None:
    assert build_packet(title, description, profile).status is status


@pytest.mark.parametrize(
    ("title", "description", "reasons"),
    [
        ("Software Engineer II", None, ('title is mid level: "Engineer II"',)),
        ("Software Developer 3", None, ('title is above level: "Developer 3"',)),
        ("Full Stack Engineer 4", None, ('title is above level: "Engineer 4"',)),
        ("Mid-Level Software Engineer", None, ('title is mid level: "Mid-Level"',)),
        (
            "Software Engineer",
            FIVE_YEARS,
            ('requires 5+ years: "- 5+ years of professional software experience"',),
        ),
        (
            "Data Engineer 4",
            FIVE_YEARS,
            (
                'title is above level: "Engineer 4"',
                'requires 5+ years: "- 5+ years of professional software experience"',
            ),
        ),
        # not skipped
        ("Software Engineer", f"{MAX_REQUIRED_YEARS}+ years of experience required.", ()),
        ("Software Engineer", "5+ years of experience preferred.", ()),
        ("Software Engineer", "Preferred qualifications:\n- 6+ years of experience", ()),
        ("Software Engineer Intern", FIVE_YEARS, ()),  # entry level: never skipped on years
        ("Software Engineer I", FIVE_YEARS, ()),
        ("Software Engineer (Associate or Experienced)", None, ()),
        ("Software Engineer", None, ()),
    ],
)
def test_skip_reasons(title: str, description: str | None, reasons: tuple[str, ...]) -> None:
    assert skip_reasons(title, description) == reasons


def test_a_packet_records_every_part_and_is_json() -> None:
    packet = build_packet(
        "Machine Learning Engineer II", f"{CITIZENS_ONLY}\nPython, PyTorch.", UNANSWERED
    )
    assert (packet.resume, packet.shortlist[0]) == ("ml", "ml")
    assert packet.eligibility == "unverified"
    assert packet.fit_band in {"strong", "good", "moderate", "weak", "poor"}
    assert packet.versions == CURRENT
    reasons = json.loads(json.dumps(packet.reasons))  # stored as JSONB
    assert set(reasons) == {"resume", "fit", "eligibility", "skip"}
    assert reasons["resume"]["signals"][0] == {
        "track": "ml", "rule": "machine learning", "where": "title", "quote": "Machine Learning",
    }  # fmt: skip
    assert [d["name"] for d in reasons["fit"]["dimensions"]] == ["skills", "level", "function"]
    assert reasons["fit"]["have"] == ["python"]
    assert reasons["eligibility"]["findings"][0]["family"] == "citizenship"
    assert reasons["eligibility"]["findings"][0]["compared_with"] == "work_authorization.us_citizen"
    assert reasons["skip"] == ['title is mid level: "Engineer II"']


def test_packet_profile_from_profile() -> None:
    profile = Profile.model_validate(
        {
            "version": 1,
            "personal": {
                "first_name": "Test", "last_name": "Person",
                "email": "test@example.com", "phone": "555-0100",
            },
            "work_authorization": {"us_citizen": True},
            "skills": {"languages": ["Python"]},
            "resumes": {
                "sde": "a.pdf", "ml": "b.pdf", "cv": "c.pdf", "research": "d.pdf",
                "master": "e.pdf",
            },
        }
    )  # fmt: skip
    packet_profile = PacketProfile.from_profile(profile)
    assert [t.name for t in packet_profile.fit.skills] == ["python"]
    assert packet_profile.work_authorization.us_citizen is True
