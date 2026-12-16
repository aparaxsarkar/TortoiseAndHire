"""Filling a plan and checking each field (roadmap 3.1), against a fake page."""

from __future__ import annotations

from app.applying import FieldKind, PlanField, fill_form
from app.applying.types import ValueTooLong
from tests.unit.applying.fakes import FakePage

SECRET = "ada.example.secret@mail.test"


def _f(key: str, selector: str, value: str, kind: FieldKind = "text") -> PlanField:
    return PlanField(key, key.title(), selector, kind, f"profile:{key}", value)


def test_every_field_is_written_read_back_and_audited_without_its_value() -> None:
    page = FakePage()
    plan = [_f("email", "#email", SECRET), _f("why", "#why", "Because robots.", "textarea")]
    audits = fill_form(page, plan)
    assert [(a.key, a.written, a.verified, a.problem) for a in audits] == [
        ("email", True, True, None),
        ("why", True, True, None),
    ]
    assert [a.length for a in audits] == [len(SECRET), len("Because robots.")]
    assert SECRET not in str([a.as_dict() for a in audits])


def test_one_broken_field_does_not_hide_the_rest() -> None:
    page = FakePage(
        missing={"#phone"}, mangled={"#last_name": "Lovelace-Byron"}, no_readback={"#why"}
    )
    plan = [
        _f("first_name", "#first_name", "Ada"),
        _f("phone", "#phone", "555"),
        _f("last_name", "#last_name", "Lovelace"),
        _f("why", "#why", "Because.", "textarea"),
    ]
    got = {a.key: (a.written, a.verified, a.problem) for a in fill_form(page, plan)}
    assert got == {
        "first_name": (True, True, None),
        "phone": (False, False, "LookupError"),  # the exception's type, never a message
        "last_name": (True, False, "read back differs"),
        "why": (True, False, "not found after filling"),
    }


def test_a_page_that_fails_on_reading_back_is_recorded() -> None:
    class Flaky(FakePage):
        def read_back(self, plan: PlanField) -> str | None:
            raise TimeoutError("waiting for locator")

    [audit] = fill_form(Flaky(), [_f("email", "#email", SECRET)])
    assert (audit.written, audit.verified, audit.problem) == (True, False, "TimeoutError")


def test_a_place_pick_the_page_dropped_is_picked_once_more() -> None:
    class Drops(FakePage):
        drops = 1  # how many picks the page forgets

        def fill(self, plan: PlanField) -> None:
            super().fill(plan)
            self.picks = getattr(self, "picks", 0) + 1

        def read_back(self, plan: PlanField) -> str | None:
            return "" if self.picks <= self.drops else super().read_back(plan)

    plan = [_f("location", "#location", "Testville, NJ", "autocomplete")]
    once = Drops()
    [audit] = fill_form(once, plan)
    assert (audit.verified, audit.problem, once.picks) == (True, None, 2)
    always = Drops()
    always.drops = 9
    [audit] = fill_form(always, plan)
    assert (audit.verified, audit.problem, always.picks) == (False, "read back differs", 2)


def test_an_answer_longer_than_its_box_is_not_typed_and_says_so() -> None:
    class Short(FakePage):
        def fill(self, plan: PlanField) -> None:
            raise ValueTooLong(255)

    [audit] = fill_form(Short(), [_f("why", "#why", SECRET, "textarea")])
    assert (audit.written, audit.verified) == (False, False)
    assert audit.problem == "longer than the box takes (255 characters)"


def test_files_and_checkboxes_have_no_length() -> None:
    page = FakePage()
    audits = fill_form(
        page, [_f("resume", "#r", "/x/sde.pdf", "file"), _f("box", "#b", "false", "checkbox")]
    )
    assert [a.length for a in audits] == [None, None]
    assert fill_form(page, []) == []
