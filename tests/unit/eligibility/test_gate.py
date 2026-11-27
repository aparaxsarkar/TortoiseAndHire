"""The gate: posting requirements vs. made-up profile answers."""

from __future__ import annotations

from typing import Any

import pytest

from app.eligibility import RULES_VERSION, Eligibility, Family, Status, Verdict, check
from app.profile.model import WorkAuthorization

CITIZENS_ONLY = "You must be a U.S. citizen to apply."
US_PERSONS_ONLY = 'All candidates must be a "U.S. Person".'
LICENSABLE = (
    "Applicants must be a U.S. citizen, lawful permanent resident, or eligible to obtain the "
    "required "
    "authorizations from the U.S. Department of State."
)
ACTIVE_CLEARANCE = "Secret clearance is required."
OBTAINABLE_CLEARANCE = "Ability to obtain a Secret clearance"
NO_SPONSORSHIP = "We will not sponsor work visas for this position."
SPONSORS = "Visa sponsorship is available."


def _auth(**answers: Any) -> WorkAuthorization:
    return WorkAuthorization(**answers)


def _verdict(result: Eligibility, family: Family) -> Verdict:
    finding = result.finding(family)
    assert finding is not None
    return finding.verdict


@pytest.mark.parametrize(
    ("answers", "status"),
    [
        ({"us_citizen": True}, Status.OK),
        ({"us_citizen": False}, Status.BLOCKED),
        ({}, Status.UNVERIFIED),
    ],
)
def test_citizenship(answers: dict[str, Any], status: Status) -> None:
    assert check(CITIZENS_ONLY, _auth(**answers)).status is status


@pytest.mark.parametrize(
    ("answers", "status"),
    [
        ({"us_person_itar": True}, Status.OK),
        (
            {"us_person_itar": False, "us_citizen_or_lpr": True},
            Status.BLOCKED,
        ),  # the direct answer wins
        ({"us_citizen_or_lpr": True}, Status.OK),
        ({"us_citizen_or_lpr": False}, Status.BLOCKED),
        ({"us_citizen": True}, Status.OK),
        ({"us_citizen": False}, Status.UNVERIFIED),  # could still be a permanent resident
        ({}, Status.UNVERIFIED),
    ],
)
def test_us_person(answers: dict[str, Any], status: Status) -> None:
    assert check(US_PERSONS_ONLY, _auth(**answers)).status is status


@pytest.mark.parametrize(
    ("answers", "status"),
    [
        ({"hold_clearance": True}, Status.OK),
        ({"hold_clearance": False}, Status.BLOCKED),
        ({"hold_clearance": "none"}, Status.BLOCKED),
        ({"hold_clearance": "Secret"}, Status.UNVERIFIED),  # a level is compared by hand
        ({}, Status.UNVERIFIED),
    ],
)
def test_clearance_held(answers: dict[str, Any], status: Status) -> None:
    assert check(ACTIVE_CLEARANCE, _auth(**answers)).status is status


@pytest.mark.parametrize(
    ("answers", "verdict"),
    [
        ({"can_obtain_clearance": True}, Verdict.MET),
        ({"can_obtain_clearance": False}, Verdict.NOT_MET),
        ({"can_obtain_clearance": False, "hold_clearance": "Top Secret"}, Verdict.MET),
        ({}, Verdict.UNKNOWN),
    ],
)
def test_clearance_to_be_obtained_never_blocks(answers: dict[str, Any], verdict: Verdict) -> None:
    """Decided 2026-11-27: apply anyway - only a clearance already held blocks."""
    result = check(OBTAINABLE_CLEARANCE, _auth(**answers))
    assert result.status is Status.OK
    assert _verdict(result, Family.CLEARANCE_OBTAINABLE) is verdict
    finding = result.finding(Family.CLEARANCE_OBTAINABLE)
    assert finding is not None and not finding.blocks


def test_a_clearance_held_now_still_blocks_alongside_one_to_obtain() -> None:
    text = "Active Secret clearance is required. Ability to obtain TS/SCI."
    result = check(text, _auth(hold_clearance=False, can_obtain_clearance=True))
    assert result.status is Status.BLOCKED


@pytest.mark.parametrize(
    ("answers", "verdict"),
    [
        ({"require_sponsorship_now_or_future": True}, Verdict.NOT_MET),
        ({"require_sponsorship_future": True}, Verdict.NOT_MET),
        ({"require_sponsorship_now_or_future": False}, Verdict.MET),
        ({"require_sponsorship_now": False, "require_sponsorship_future": False}, Verdict.MET),
        ({"require_sponsorship_now": False}, Verdict.UNKNOWN),
    ],
)
def test_no_sponsorship_never_blocks(answers: dict[str, Any], verdict: Verdict) -> None:
    """Decided 2026-11-26: apply anyway - an interview is worth having."""
    result = check(NO_SPONSORSHIP, _auth(**answers))
    assert result.status is Status.OK
    assert _verdict(result, Family.NO_SPONSORSHIP) is verdict
    finding = result.finding(Family.NO_SPONSORSHIP)
    assert finding is not None and not finding.blocks


def test_notes_never_block() -> None:
    nobody = _auth(us_citizen=False, us_person_itar=False, require_sponsorship_now_or_future=True)
    for text, family in (
        (LICENSABLE, Family.EXPORT_LICENSE),
        (SPONSORS, Family.SPONSORSHIP_OFFERED),
    ):
        result = check(text, nobody)
        assert result.status is Status.OK
        assert _verdict(result, family) is Verdict.NOTE


def test_blocked_beats_unverified() -> None:
    result = check(f"{CITIZENS_ONLY} {ACTIVE_CLEARANCE}", _auth(us_citizen=False))
    assert result.status is Status.BLOCKED
    assert _verdict(result, Family.CLEARANCE_ACTIVE) is Verdict.UNKNOWN


@pytest.mark.parametrize("description", [None, "", "   \n "])
def test_no_description_is_unchecked(description: str | None) -> None:
    result = check(description, _auth(us_citizen=False))
    assert result.status is Status.UNCHECKED
    assert result.findings == ()


def test_a_posting_without_requirements_is_ok() -> None:
    result = check("Build distributed systems in Go. Hybrid in Austin, TX.", _auth())
    assert result.status is Status.OK
    assert result.findings == ()


def test_finding_quotes_the_posting_and_names_the_field_never_its_value() -> None:
    auth = _auth(us_citizen=False, citizenship="Atlantis", status="F-1 OPT")
    result = check(f"We build rockets. {CITIZENS_ONLY}", auth)
    [finding] = result.findings
    assert finding.quote == CITIZENS_ONLY
    assert finding.compared_with == "work_authorization.us_citizen"
    assert "Atlantis" not in repr(result) and "OPT" not in repr(result)
    assert finding.blocks
    assert result.rules_version == RULES_VERSION
