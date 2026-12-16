"""Attempt statuses, the fill plan and the audit (roadmap 3.1): values never leave the plan."""

from __future__ import annotations

import dataclasses

import pytest

from app.applying import AttemptStatus, FieldAudit, PlanField, can_move, verify
from app.models.enums import AttemptStatus as DbStatus
from app.models.enums import values

SECRET = "ada.example.secret@mail.test"


def _plan(kind: str = "text", value: str = SECRET) -> PlanField:
    return PlanField("email", "Email", "#email", kind, "profile:personal.email", value)  # type: ignore[arg-type]


def test_the_statuses_mirror_the_database() -> None:
    assert tuple(s.value for s in AttemptStatus) == values(DbStatus)


@pytest.mark.parametrize(
    ("now", "then", "allowed"),
    [
        (AttemptStatus.QUEUED, AttemptStatus.FILLED, True),
        (AttemptStatus.QUEUED, AttemptStatus.SUBMITTED, False),  # never without being filled
        (AttemptStatus.FILLED, AttemptStatus.SUBMITTED, True),
        (AttemptStatus.NEEDS_REVIEW, AttemptStatus.FILLED, True),  # I fixed it
        (AttemptStatus.NEEDS_REVIEW, AttemptStatus.SUBMITTED, True),  # I pressed Submit
        (AttemptStatus.SUBMITTED, AttemptStatus.QUEUED, False),  # what went out stays out
        (AttemptStatus.SUBMITTED, AttemptStatus.FAILED, False),
        (AttemptStatus.FAILED, AttemptStatus.QUEUED, True),  # a retry
        (AttemptStatus.SKIPPED, AttemptStatus.QUEUED, True),
        (AttemptStatus.FAILED, AttemptStatus.SUBMITTED, False),
    ],
)
def test_which_moves_are_allowed(now: AttemptStatus, then: AttemptStatus, allowed: bool) -> None:
    assert can_move(now, then) is allowed


def test_a_plan_field_keeps_its_value_out_of_its_repr() -> None:
    plan = _plan()
    assert SECRET not in repr(plan) and SECRET not in str(plan)
    assert plan.value == SECRET  # still there for the page to type


def test_an_audit_has_no_place_for_a_value() -> None:
    audit = FieldAudit("email", "Email", "text", "profile:personal.email", True, True, len(SECRET))
    assert "value" not in {f.name for f in dataclasses.fields(audit)}
    assert SECRET not in str(audit.as_dict()) and audit.as_dict()["length"] == len(SECRET)


@pytest.mark.parametrize(
    ("plan", "got", "ok"),
    [
        (_plan(value="Ada  Lovelace"), "Ada Lovelace", True),  # whitespace may fold
        (_plan(value="Ada\nLovelace"), "Ada Lovelace", True),
        (_plan(value="Ada"), "Ade", False),
        (_plan(value="Ada"), None, False),  # the element is gone
        (_plan("select", "Job board"), "job board", True),
        (_plan("select", "Job board"), "Referral", False),
        (_plan("checkbox", "true"), "true", True),
        (_plan("checkbox", "false"), "true", False),
        (_plan("file", "/private/resumes/sde.pdf"), "sde.pdf", True),
        (_plan("file", "/private/resumes/sde.pdf"), "ml.pdf", False),
        (_plan("phone", "+15550107777"), "+1 555-010-7777", True),  # the box reformats it
        (_plan("phone", "+15550107777"), "+1 555-010-7778", False),
        (_plan("phone", "+15550107777"), "", False),
        (_plan("combobox", "Yes"), "yes", True),
        (_plan("combobox", "Yes"), "", False),  # nothing chosen
        (_plan("combobox", "Yes"), "No", False),
        (_plan("combobox", "Bachelor's"), "Bachelor's Degree", True),  # the page's wording
        (_plan("combobox", "Yes"), "Yesterday", False),
        (
            _plan("combobox", "Electrical and Computer Engineering"),
            "Electrical & Computer Engineering",
            True,
        ),
        (_plan("combobox", "Arts & Letters"), "Arts and  Letters", True),
        (_plan("combobox", "Electronics"), "Electrical & Computer Engineering", False),
        (_plan("comboboxes", "A\nB"), "B\nA", True),
        (_plan("comboboxes", "A\nB"), "A", False),
        (_plan("autocomplete", "Testville, NJ"), "Testville, NJ, USA", True),  # its wording
        (_plan("autocomplete", "Testville, NJ"), "", False),  # emptied on blur: not kept
        (_plan("autocomplete", "Testville, NJ"), "Othertown, NJ, USA", False),
    ],
)
def test_verify(plan: PlanField, got: str | None, ok: bool) -> None:
    assert verify(plan, got) is ok


def test_a_hyphen_between_words_is_only_a_gap_when_a_read_back_is_compared() -> None:
    plan = PlanField("s", "School", "#s", "pick", "profile", "Example University - North Campus")
    assert verify(plan, "Example University-North Campus")
    assert not verify(plan, "Example University-South Campus")
