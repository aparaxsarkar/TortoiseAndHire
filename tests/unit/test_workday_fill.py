"""Workday's wizard (roadmap 3.8c): the fixed fields, and a step filled through a scripted tab.
Everything here is made up."""

from __future__ import annotations

from app.applying.workday import WdField
from app.drafting.questions import Kind
from app.fillers import FillContext, Outcome, Question, decide
from app.profile.model import Profile
from app.services.workday_fill import fill_step
from tests.unit.fillers.test_mapper import ME


def _ctx() -> FillContext:
    profile = Profile.model_validate(
        {
            **ME,
            "personal": {**ME["personal"], "phone": "555 010 7777", "phone_e164": "+15550107777"},
        }
    )
    return FillContext(profile, "Acme Power", "Software Intern", "", {}, "workday", "Madison, WI")


def _q(key: str, label: str, options: tuple[str, ...] = ()) -> Question:
    return Question(key, label, Kind.OTHER, True, ("input_text",), options)


def test_my_information_is_answered_from_the_profile_by_the_pages_own_names() -> None:
    c = _ctx()
    got = {
        key: decide(_q(key, label), c)
        for key, label in {
            "country": "Country",
            "legalName--firstName": "First Name",
            "legalName--lastName": "Last Name",
            "addressLine1": "Address Line 1",
            "city": "City",
            "countryRegion": "State",
            "postalCode": "Postal Code",
            "phoneType": "Phone Device Type",
            "countryPhoneCode": "Country Phone Code",
            "phoneNumber": "Phone Number",
        }.items()
    }
    assert {k: d.value for k, d in got.items()} == {
        "country": "United States of America",
        "legalName--firstName": "Ada",
        "legalName--lastName": "Lovelace-Fixture",
        "addressLine1": "1 Test Way",
        "city": "Testville",
        "countryRegion": "New Jersey",
        "postalCode": "07000",
        "phoneType": "Mobile",
        "countryPhoneCode": "United States of America (+1)",
        "phoneNumber": "5550107777",
    }
    for key in ("legalName--middleName", "legalName--social", "preferredCheck", "extension"):
        assert decide(_q(key, "Optional"), c).outcome is Outcome.BLANK
    assert decide(_q("phone-sms-opt-in", "Text me"), c).outcome is Outcome.BLANK


class _Tab:
    """A scripted wizard step: fields that hold what is written, and a Save and Continue."""

    def __init__(self, fields: list[WdField], *, wipes: frozenset[str] = frozenset()) -> None:
        self._fields = {f.key: f for f in fields}
        self.wipes = wipes  # keys the page never keeps (a write that does not hold)
        self.written: list[str] = []
        self.pressed = 0
        self.name = "My Information"

    def step(self) -> str:
        return self.name

    def fields(self) -> list[WdField]:
        return list(self._fields.values())

    def options(self, item: WdField) -> tuple[str, ...]:
        return item.options

    def write(self, item: WdField, value: str) -> None:
        self.written.append(item.key)
        if item.key not in self.wipes:
            self._fields[item.key] = WdField(
                item.key, item.label, item.required, item.control, item.element, item.options, value
            )

    def read(self, item: WdField) -> str:
        return self._fields[item.key].value

    def errors(self) -> list[str]:
        return []

    def next(self) -> bool:
        self.pressed += 1
        self.name = "My Experience"
        return True


def _wd(key: str, label: str, control: str = "text", value: str = "") -> WdField:
    return WdField(key, label, True, control, key, (), value)


def test_a_step_is_written_read_back_and_what_is_already_right_is_left_alone() -> None:
    tab = _Tab(
        [
            _wd("legalName--firstName", "First Name"),
            _wd("legalName--lastName", "Last Name", value="Lovelace-Fixture"),  # already there
            _wd("city", "City"),
        ]
    )
    result = fill_step(tab, _ctx(), sleep=lambda _: None, wait=0)  # type: ignore[arg-type]
    assert tab.written == ["legalName--firstName", "city"]
    assert not result.problems and all(a.verified for a in result.audits)
    assert [a.written for a in result.audits] == [True, False, True]
    assert "Ada" not in repr(result)  # an audit carries no value


def test_a_value_the_page_does_not_keep_stops_the_step() -> None:
    tab = _Tab([_wd("city", "City")], wipes=frozenset({"city"}))
    result = fill_step(tab, _ctx(), sleep=lambda _: None, wait=0)  # type: ignore[arg-type]
    assert result.problems == ("did not hold: City",)
    assert not result.audits[0].verified


def test_a_required_question_nothing_answers_stops_the_step() -> None:
    tab = _Tab([_wd("somethingNew", "Do you have a pet iguana?", "radio")])
    result = fill_step(tab, _ctx(), sleep=lambda _: None, wait=0)  # type: ignore[arg-type]
    assert result.problems and result.problems[0].startswith("needs an answer")
    assert tab.written == []


def test_nothing_drawn_is_a_stop_not_a_pass() -> None:
    result = fill_step(_Tab([]), _ctx(), sleep=lambda _: None, wait=0)  # type: ignore[arg-type]
    assert result.problems and "nothing drawn" in result.problems[0]


def test_the_best_branch_of_a_tree_list_is_where_a_job_is_seen() -> None:
    from app.browser.workday_wizard import _branch

    names = ["Career Fair", "Employee Referral", "Job Sites", "Word of Mouth"]
    assert _branch(names) == 2
    assert _branch(["Facebook", "Word of Mouth"]) is None
