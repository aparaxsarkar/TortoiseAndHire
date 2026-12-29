"""Workday's wizard (roadmap 3.8c): the fixed fields, and a step filled through a scripted tab.
Everything here is made up."""

from __future__ import annotations

from dataclasses import replace

import pytest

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
    assert decide(_q("phone-sms-opt-in", "Text me"), c).outcome is Outcome.FILL  # (texts: yes)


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

    def clear_duplicates(self, errors: list[str]) -> bool:
        return False

    def entry_count(self, section: str) -> int:
        return 0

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


def test_the_group_of_a_tree_list_to_go_down_into_is_where_a_job_is_seen() -> None:
    from app.browser.workday_wizard import _group

    names = ["Career Fair", "Employee Referral", "Job Sites", "Word of Mouth"]
    assert _group(names, set()) == 2
    assert _group(["Facebook", "Word of Mouth"], set()) is None
    # a site in a list that has "job" in its name is not a group; a group gone into is not again
    assert _group(["104 Job Bank", "Campus"], set()) is None
    assert _group(["Job Sites", "Social Network"], {"Job Sites"}) == 1
    # LinkedIn is a social network: that group is looked in before the job boards
    assert _group(["Campus", "Job Board", "Social Network"], set()) == 2
    assert _group(["Campus", "Internet Posting", "Job Board"], set()) == 2  # job boards, then web


def test_a_wording_is_plain_when_it_names_no_place() -> None:
    from app.browser.workday_wizard import _generic

    for plain in ("Other", "Internet posting", "Website", "Job board", "Company careers page"):
        assert _generic(plain)
    for named in ("LinkedIn", "Indeed", "Handshake", "Glassdoor"):
        assert not _generic(named)


def test_the_phone_type_is_the_forms_own_word_for_a_personal_mobile() -> None:
    c = _ctx()
    for options, want in [
        (("Select One", "Fax", "Landline", "Mobile", "Pager"), "Mobile"),
        (("Cellular", "Corporate Cellular", "Phone"), "Cellular"),
        (("Cell / Mobile", "Landline"), "Cell / Mobile"),
        (("CELL", "HOME"), "CELL"),
        (("Cellphone", "Fax", "Landline"), "Cellphone"),
        (("Landline", "Personal Mobile", "Work Mobile"), "Personal Mobile"),
    ]:
        got = decide(_q("phoneType", "Phone Device Type", options), c)
        assert got.outcome is Outcome.FILL and got.values == (want,)
    # no mobile word in the list: not guessed
    assert decide(_q("phoneType", "Phone Device Type", ("Home", "Work")), c).outcome is not (
        Outcome.FILL
    )
    assert decide(_q("phoneType", "Phone Device Type"), c).values == ("Mobile",)  # (no list read)


def test_an_email_box_beside_the_phone_gets_the_profile_email() -> None:
    got = decide(_q("emailAddress", "Email"), _ctx())
    assert got.outcome is Outcome.FILL and got.source == "profile:personal.email"


def test_how_heard_offers_every_honest_wording_best_first_on_workday() -> None:
    got = decide(_q("source", "How Did You Hear About Us?"), _ctx())
    assert got.outcome is Outcome.FILL
    assert got.values[:3] == ("LinkedIn", "Indeed", "Handshake")
    assert "Internet posting" in got.values and got.values[-1] == "Other"


def test_the_self_identification_form_and_the_terms_are_answered() -> None:
    import datetime as dt
    from dataclasses import replace

    c = replace(_ctx(), today=dt.date(2026, 12, 6))
    assert decide(_q("dateSignedOn", "Date"), c).value == "12/06/2026"
    assert decide(_q("disabilityForm", "Language"), c).value == "English"
    assert decide(_q("employeeId", "Employee ID (if applicable)"), c).outcome is Outcome.BLANK
    disability = _q(
        "disabilityStatus",
        "Please check one of the boxes below:",
        ("Yes, I have a disability, or have had one", "No, I do not have a disability",
         "I do not want to answer"),
    )  # fmt: skip
    assert decide(disability, c).outcome is Outcome.FILL  # per the profile's answer
    terms = "I willingly accept the Terms and Conditions for submitting an application."
    got = decide(_q("acceptTermsAndAgreements", terms, (terms,)), c)
    assert got.outcome is Outcome.FILL and got.source == "rule:consent-processing"


def test_a_veteran_who_is_not_one_picks_i_am_not_a_veteran() -> None:
    options = (
        "I identify as one or more of the classifications of protected veterans listed above",
        "I identify as a veteran, just not a protected veteran",
        "I am not a veteran",
        "I do not wish to self-identify",
    )
    q = Question(
        "veteranStatus", "Please indicate whether you identify as a protected veteran.",
        Kind.ELIGIBILITY, False, ("multi_value_single_select",), options,
    )  # fmt: skip
    assert decide(q, _ctx()).values == ("I am not a veteran",)


def test_a_clean_run_ends_at_review_filled_and_presses_nothing_after_it() -> None:
    from app.services.workday_fill import WorkdayFillService

    class Wizard(_Tab):
        steps = ["My Information", "Review"]

        def next(self) -> bool:
            self.pressed += 1
            self.name = "Review"
            return True

    tab = Wizard([_wd("city", "City")])
    service = WorkdayFillService(loaded=None, sleep=lambda _: None)  # type: ignore[arg-type]
    out = service.run(tab, _ctx())  # type: ignore[arg-type]
    assert out.steps == ["My Information", "Review"] and out.stopped is None
    assert out.status.value == "filled" and tab.pressed == 1  # Save and Continue once, never Submit


# --- My Experience: work history and school entries --------------------------------------


class _Panels:
    """A scripted My Experience step: "Add" makes a panel with the page's own fields; ticking
    "I currently work here" takes the end date away, as the page does."""

    FIELDS = {
        "workExperience": [
            ("jobTitle", "Job Title", "text", True),
            ("companyName", "Company", "text", True),
            ("location", "Location", "text", False),
            ("currentlyWorkHere", "I currently work here", "checkbox", False),
            ("startDate", "From", "date", True),
            ("endDate", "To", "date", True),
            ("roleDescription", "Role Description", "textarea", False),
        ],
        "webAddress": [("url", "URL", "text", False)],
        "education": [
            ("schoolName", "School or University", "text", True),
            ("degree", "Degree", "dropdown", True),
            ("fieldOfStudy", "Field of Study", "search", False),
            ("gradeAverage", "Overall Result (GPA)", "text", False),
            ("firstYearAttended", "From", "date", False),
            ("lastYearAttended", "To (Actual or Expected)", "date", False),
        ],
    }

    def __init__(self, *, cannot_add: bool = False, fields_of_study: tuple[str, ...] = ()) -> None:
        self.panels: list[tuple[str, int]] = []  # (section, id)
        self.values: dict[tuple[str, str], str] = {}
        self.added: list[str] = []
        self.cannot_add = cannot_add
        self.without: set[str] = set()  # sections this employer's step does not show
        self.fields_of_study = fields_of_study
        self.counter = 40

    def step(self) -> str:
        return "My Experience"

    def has_section(self, section: str) -> bool:
        return section not in self.without

    def entry_count(self, section: str) -> int:
        return sum(1 for s, _ in self.panels if s == section)

    def add_entry(self, section: str) -> int:
        if not self.cannot_add:
            self.counter += 1
            self.panels.append((section, self.counter))
            self.added.append(section)
        return self.entry_count(section)

    def fields(self) -> list[WdField]:
        out = []
        for section, n in self.panels:
            group = f"{section}-{n}"
            ticked = self.values.get((group, "currentlyWorkHere")) == "true"
            for key, label, control, required in self.FIELDS[section]:
                if key == "endDate" and ticked:
                    continue
                options = ("BA", "BS", "MS", "PhD") if key == "degree" else ()
                out.append(
                    WdField(
                        key,
                        label,
                        required,
                        control,
                        f"{group}--{key}",
                        options,
                        self.values.get((group, key), ""),
                        group,
                    )  # fmt: skip
                )
        return out

    def options(self, item: WdField) -> tuple[str, ...]:
        return item.options

    def search_options(self, item: WdField) -> tuple[str, ...]:
        return self.fields_of_study

    def write(self, item: WdField, value: str) -> None:
        if item.control == "search" and value not in self.fields_of_study:
            raise LookupError("no such option")  # (a search list takes only what it has)
        self.values[(item.group, item.key)] = value

    def read(self, item: WdField) -> str:
        return self.values.get((item.group, item.key), "")


def _two_and_two() -> Profile:
    from tests.unit.fillers.test_workday_entries import PROFILE

    return Profile.model_validate(PROFILE)


def test_panels_are_added_and_every_field_is_written_from_the_profile() -> None:
    from app.services.workday_fill import fill_entries

    tab = _Panels(fields_of_study=("Computer Engineering", "Electrical Engineering"))
    audits, problems = fill_entries(tab, _two_and_two(), sleep=lambda _: None)  # type: ignore[arg-type]
    assert problems == []
    assert tab.added == [
        "workExperience", "workExperience", "education", "education", "webAddress",
    ]  # fmt: skip
    groups = list(dict.fromkeys(f.group for f in tab.fields()))
    site = next(g for g in groups if g.startswith("webAddress"))
    assert tab.values[(site, "url")] == "https://github.example/ada"  # (the profile's one link)
    first, second = list(dict.fromkeys(f.group for f in tab.fields()))[:2]
    assert tab.values[(first, "jobTitle")] == "Software Intern"
    assert tab.values[(first, "currentlyWorkHere")] == "true"
    assert (first, "endDate") not in tab.values  # a current job: the end date is gone
    assert tab.values[(first, "startDate")] == "06/2026"
    assert tab.values[(second, "endDate")] == "08/2025"
    school = next(g for g in dict.fromkeys(f.group for f in tab.fields()) if g.startswith("edu"))
    assert tab.values[(school, "degree")] == "MS"  # the list's own short code
    assert tab.values[(school, "lastYearAttended")] == "2027"
    # "Computer Science" is not in the list: the optional box stays empty, and says so
    missing = [a for a in audits if a.key.endswith("fieldOfStudy")]
    assert len(missing) == 2 and all(a.problem == "no such option" and a.verified for a in missing)
    assert all(a.verified for a in audits)
    assert "Initech" not in repr(audits)  # audits carry names and sources, never values


def test_a_row_the_page_chooses_late_in_a_list_that_had_no_wording_is_taken_back() -> None:
    from app.services.workday_fill import fill_entries

    class Late(_Panels):
        def __init__(self) -> None:
            super().__init__(fields_of_study=("Archaeology", "Electrical Engineering"))
            self.cleared: list[str] = []

        def write(self, item: WdField, value: str) -> None:
            try:
                super().write(item, value)
            except LookupError:
                # (the page picks a row of its own a moment after a search that found nothing)
                self.values[(item.group, item.key)] = "Archaeology"
                raise

        def clear(self, item: WdField) -> None:
            self.cleared.append(item.key)
            self.values[(item.group, item.key)] = ""

    tab = Late()
    fill_entries(tab, _two_and_two(), sleep=lambda _: None)  # type: ignore[arg-type]
    held = [v for (g, k), v in tab.values.items() if k == "fieldOfStudy"]
    assert "Archaeology" not in held
    assert tab.cleared  # (and the choice that was mine stays)


def test_a_panel_already_there_is_written_over_not_added_to() -> None:
    from app.services.workday_fill import fill_entries

    tab = _Panels()
    tab.add_entry("workExperience")
    tab.added.clear()
    fill_entries(tab, _two_and_two(), sleep=lambda _: None)  # type: ignore[arg-type]
    # (one job panel was there already)
    assert tab.added == ["workExperience", "education", "education", "webAddress"]


def test_a_panel_beyond_the_ones_i_want_is_left_alone() -> None:
    from app.services.workday_fill import fill_entries

    tab = _Panels()
    for _ in range(3):
        tab.add_entry("workExperience")
    tab.added.clear()
    fill_entries(tab, _two_and_two(), sleep=lambda _: None)  # type: ignore[arg-type]
    third = list(dict.fromkeys(f.group for f in tab.fields()))[2]
    assert not any(g == third for g, _ in tab.values)


def test_a_section_that_will_not_add_a_panel_is_a_stop() -> None:
    from app.services.workday_fill import fill_entries

    _, problems = fill_entries(_Panels(cannot_add=True), _two_and_two(), sleep=lambda _: None)  # type: ignore[arg-type]
    assert problems and "could not add" in problems[0]


def test_my_experience_runs_the_entries_before_the_rest_of_the_step() -> None:
    class Tab(_Panels):
        def next(self) -> bool:
            return True

        def errors(self) -> list[str]:
            return []

    tab = Tab()
    tab.add_entry(
        "workExperience"
    )  # (a step with nothing drawn is a stop: the first panel is there)
    ctx = FillContext(_two_and_two(), "Acme", "Intern", "", {}, "workday", "Madison, WI")
    result = fill_step(tab, ctx, sleep=lambda _: None, wait=0)  # type: ignore[arg-type]
    assert tab.entry_count("workExperience") == 2 and tab.entry_count("education") == 2
    assert result.problems == ()


def test_a_source_list_without_linkedin_gets_the_next_honest_source() -> None:
    class Search(_Tab):
        def search_options(self, item: WdField) -> tuple[str, ...]:
            return ("Contacted by Company Recruiter", "Internet Job Board /\xa0 Job Search",
                    "Referred by Employee")  # fmt: skip

        def write(self, item: WdField, value: str) -> None:
            if value not in self.search_options(item):
                raise LookupError("no such option")
            super().write(item, value)

    tab = Search([WdField("source", "How Did You Hear About Us?", True, "search", "x")])
    result = fill_step(tab, _ctx(), sleep=lambda _: None, wait=0)  # type: ignore[arg-type]
    assert result.problems == () and all(a.verified for a in result.audits)
    assert tab.read(tab.fields()[0]).startswith("Internet Job Board")


def test_a_step_without_the_entry_sections_is_not_a_failure() -> None:
    from app.services.workday_fill import fill_entries

    tab = _Panels(cannot_add=True)
    tab.without = {"workExperience", "education", "webAddress"}  # (the resume only)
    audits, problems = fill_entries(tab, _two_and_two(), sleep=lambda _: None)  # type: ignore[arg-type]
    assert audits == [] and problems == []


def test_the_skills_box_gets_my_skills_the_list_has_languages_first() -> None:
    class Skills(_Tab):
        asked: list[str] = []

        def add_skills(self, item: WdField, names: list[str], limit: int) -> list[str]:
            self.asked = names
            return [n for n in names if n != "Zig"][:limit]  # the list has no "Zig"

    profile = Profile.model_validate(
        {**ME, "skills": {"ml_ai": ["PyTorch"], "languages": ["Zig", "Python"]}}
    )
    ctx = FillContext(profile, "Acme", "Intern", "", {}, "workday", "Madison, WI")
    tab = Skills([WdField("skills", "Type to Add Skills", True, "search", "skills--skills")])
    result = fill_step(tab, ctx, sleep=lambda _: None, wait=0)  # type: ignore[arg-type]
    assert tab.asked == ["Zig", "Python", "PyTorch"] and result.problems == ()
    assert result.audits[0].verified and result.audits[0].length == 2


def test_a_required_skills_box_with_nothing_found_stops_the_step() -> None:
    class Nothing(_Tab):
        def add_skills(self, item: WdField, names: list[str], limit: int) -> list[str]:
            return []

    profile = Profile.model_validate({**ME, "skills": {"languages": ["Python"]}})
    ctx = FillContext(profile, "Acme", "Intern", "", {}, "workday", "Madison, WI")
    tab = Nothing([WdField("skills", "Type to Add Skills", True, "search", "skills--skills")])
    result = fill_step(tab, ctx, sleep=lambda _: None, wait=0)  # type: ignore[arg-type]
    assert result.problems and result.problems[0].startswith("needs an answer")


def test_a_step_split_in_parts_is_the_same_step() -> None:
    from app.services.workday_fill import _base

    assert _base("Application Questions 1 of 2") == "application questions"
    assert _base("My Experience") == "my experience"


def test_a_step_that_will_not_move_on_is_read_again_for_questions_an_answer_revealed() -> None:
    from app.services.workday_fill import WorkdayFillService

    class Reveals(_Tab):
        def __init__(self) -> None:
            super().__init__([_wd("city", "City")])
            self.presses = 0

        def next(self) -> bool:
            self.presses += 1
            if self.presses == 1:  # the first press shows a new question and does not move on
                self._fields["legalName--firstName"] = _wd("legalName--firstName", "First Name")
                return False
            self.name = "Review"
            return True

    tab = Reveals()
    service = WorkdayFillService(loaded=None, sleep=lambda _: None)  # type: ignore[arg-type]
    out = service.run(tab, _ctx())  # type: ignore[arg-type]
    assert out.stopped is None and tab.presses == 2
    assert [a.key for a in out.audits] == ["city", "legalName--firstName"]


def test_the_tick_that_closes_a_voluntary_disclosure_notice_is_agreed() -> None:
    got = decide(_q("agreement", "I agree to the above", ("I agree to the above",)), _ctx())
    assert got.outcome is Outcome.FILL and got.source == "rule:consent-processing"


def test_the_sex_question_of_voluntary_disclosures_is_answered_from_the_profile() -> None:
    options = ("Do not wish to disclose", "Female", "Male", "Non-binary")
    got = decide(_q("gender", "Please select your sex:", options), _ctx())
    assert got.outcome is Outcome.FILL and got.source == "profile:eeo.gender"
    assert got.values[0] in options  # (one of the form's own words, whichever the profile says)


def test_a_degree_is_the_option_with_its_key_words_never_the_first_of_several() -> None:
    from app.fillers.options import choose_degree

    kla = (
        "High School", "Associates of Arts or Science (Associates)",
        "Bachelors of Arts or Science (Bachelors)", "Masters of Technology (Masters)",
        "Masters of Arts or Science or Business Administration (Masters)",
        "Doctor of Philosophy or Juris Doctor (Doctorate)",
    )  # fmt: skip
    ms = ("Master of Science", "Master's Degree", "M.S.", "MS", "master", "masters")
    assert choose_degree(kla, ms) == kla[4]  # (Arts or Science or Business Administration)
    bt = ("Bachelor of Technology", "B.Tech", "Bachelor of Science", "bachelor", "bachelors")
    assert choose_degree(kla, bt) == "Bachelors of Arts or Science (Bachelors)"
    # two Masters and no Science in either: a bare "Masters" is ambiguous, so nothing is chosen
    two = ("Masters of Technology (Masters)", "Masters of Business Administration (Masters)")
    assert choose_degree(two, ms) is None
    assert choose_degree(("BA", "BS", "MA", "MS"), ms) == "MS"  # (a short code is an equal one)


def test_a_degree_matches_across_possessives_dotted_codes_and_an_or_equivalent_tail() -> None:
    from app.fillers.options import choose_degree

    ms = ("Master of Science", "Master's Degree", "M.S.", "MS")
    bt = ("Bachelor of Technology", "B.Tech", "Bachelor of Science", "Bachelor's Degree", "BS")
    levels = (
        "Associates Degree or Equivalent", "Bachelors Degree or Equivalent",
        "Bachelors Degree with Honours or Equivalent", "Masters Degree or Equivalent",
        "Masters of Business Administration or Equivalent",
    )  # fmt: skip
    assert choose_degree(levels, ms) == "Masters Degree or Equivalent"  # (not the MBA)
    assert choose_degree(levels, bt) == "Bachelors Degree or Equivalent"  # (not "with Honours")
    codes = ("EdD", "B.S.", "B.A.", "MBA", "M.S.", "M.A.", "M.S.B.A.")
    assert choose_degree(codes, bt) == "B.S." and choose_degree(codes, ms) == "M.S."


def test_a_degree_with_its_code_in_brackets_is_still_the_degree() -> None:
    from app.fillers.options import choose_degree

    ms = ("Master of Science", "Master's Degree", "M.S.", "MS")
    bt = ("Bachelor of Technology", "B.Tech", "Bachelor of Science", "Bachelor's Degree")
    healthcare = (
        "Bachelor's Degree (BA / BS)",
        "Master's Degree (MA / MS)",
        "Master of Technology",
    )
    assert choose_degree(healthcare, ms) == "Master's Degree (MA / MS)"
    csi = ("Bachelor of Computer Science (BCompSc)", "Bachelor of Science (BS)",
           "Master of Arts (MA)", "Master of Science (MS)")  # fmt: skip
    assert choose_degree(csi, bt) == "Bachelor of Science (BS)"  # (not the Computer Science one)
    assert choose_degree(csi, ms) == "Master of Science (MS)"


def test_a_step_the_page_refuses_over_a_duplicate_is_cleared_and_pressed_again() -> None:
    """The account already held the links / skills from an earlier application (PNC): the page
    says "duplicate", a panel goes, and Save and Continue is pressed until the page takes it; the
    panels that went are on the record."""
    from app.services.workday_fill import WorkdayFillService

    class Wizard(_Tab):
        steps = ["My Information", "Review"]

        def __init__(self) -> None:
            super().__init__([_wd("city", "City")])
            self.cleared: list[str] = []
            self.panels = 2

        def entry_count(self, section: str) -> int:
            return self.panels

        def errors(self) -> list[str]:
            return ["Error-URL You can't add duplicate website URLs."]

        def clear_duplicates(self, errors: list[str]) -> bool:
            self.cleared.extend(errors)
            self.panels -= 1
            return True

        def next(self) -> bool:
            self.pressed += 1
            if self.pressed == 3:
                self.name = "Review"
            return self.pressed == 3

    tab = Wizard()
    service = WorkdayFillService(loaded=None, sleep=lambda _: None)  # type: ignore[arg-type]
    out = service.run(tab, _ctx())  # type: ignore[arg-type]
    assert out.stopped is None and out.status.value == "needs_review"  # (no website is left)
    assert tab.pressed == 3 and len(tab.cleared) == 2
    assert [a.problem for a in out.audits if a.key == "webAddress.removed"] == [
        "2 website panel(s) removed: the page called them duplicates"
    ]


def test_a_date_kept_as_iso_is_typed_in_the_boxes_the_page_has() -> None:
    from app.browser.workday_wizard import _date_digits

    assert _date_digits("2027-05-24", 3) == "05242027"
    assert _date_digits("2027-05", 3) == "05012027"
    assert _date_digits("2027-05-24", 2) == "052027"
    assert _date_digits("2027-05-24", 1) == "2027"
    assert _date_digits("05/24/2027", 3) == "05242027"  # (already as the page writes it)


def test_a_profile_date_is_written_and_verified_as_the_page_shows_it() -> None:
    from app.services.workday_fill import _page_date

    assert _page_date("2027-05-24") == "05/24/2027"
    assert _page_date("2027-5") == "05/2027"
    assert _page_date("05/24/2027") == "05/24/2027"


def test_a_required_assessment_step_stops_the_run_for_me_to_take_it() -> None:
    from app.services.workday_fill import WorkdayFillService

    class Wizard(_Tab):
        def __init__(self) -> None:
            super().__init__([])
            self.name = "Take Assessment"

    tab = Wizard()
    service = WorkdayFillService(loaded=None, sleep=lambda _: None)  # type: ignore[arg-type]
    out = service.run(tab, _ctx())  # type: ignore[arg-type]
    assert out.stopped is not None and "assessment test" in out.stopped and tab.pressed == 0


@pytest.mark.parametrize(
    ("tree", "chosen"),
    [
        # the lone row of a group is taken only when it claims nothing about me
        (
            {"Job Board": {"Hire A Veteran": None}, "Website": {"Acme Website": None}},
            "Acme Website",
        ),
        ({"Referral": {"A friend": None}, "Acme Careers": None, "Glassdoor": None}, "Acme Careers"),
        ({"Social Media": None, "Events": {"Career Fair": None}}, "Social Media"),
        ({"Referral": None, "Newspaper": None, "Job Board": {"Hire A Veteran": None}}, None),
    ],
)
def test_a_source_list_with_none_of_my_wordings_gives_an_honest_place_or_nothing(
    tree: dict[str, dict[str, None] | None], chosen: str | None
) -> None:
    from app.browser.workday_wizard import PlaywrightWorkdayWizard

    class Lists(PlaywrightWorkdayWizard):
        def __init__(self) -> None:
            self.open: dict[str, dict[str, None] | None] = tree
            self.chip = ""

        def _to_top(self, item: WdField) -> None:
            self.open = tree

        def _offered(self, item: WdField) -> list[str]:
            return list(self.open)

        def _press_named(self, wording: str) -> str | None:
            if wording not in self.open:
                return None
            inside = self.open[wording]
            if inside is None:
                self.chip = wording
            else:
                self.open = dict(inside)
            return wording

        def _selected(self, item: WdField) -> int:
            return int(bool(self.chip))

        def _unselect(self, item: WdField) -> None:
            self.chip = ""

        def _now(self, item: WdField) -> WdField | None:
            return _wd("source", "How did you hear about us?", value=self.chip)

        def _close_lists(self) -> None:
            pass

    lists = Lists()
    item = _wd("source", "How did you hear about us?")
    if chosen is None:
        with pytest.raises(LookupError):
            lists._any_place(item)
        assert lists.chip == ""
    else:
        assert lists._any_place(item) == chosen


def test_a_source_already_chosen_as_a_last_resort_is_not_written_over() -> None:
    tab = _Tab([_wd("source", "How Did You Hear About Us?", "search", value="Company Website")])
    result = fill_step(tab, _ctx(), sleep=lambda _: None, wait=0)  # type: ignore[arg-type]
    assert not tab.written and not result.problems
    claimed = _Tab([_wd("source", "How Did You Hear About Us?", "search", value="Career Fair")])
    fill_step(claimed, _ctx(), sleep=lambda _: None, wait=0)  # type: ignore[arg-type]
    assert claimed.written == ["source"]


def test_another_option_that_starts_with_my_words_is_not_mine_and_is_written_over() -> None:
    options = ("I am a Protected Veteran", "I am not a Veteran",
               "I am not a Veteran, but am a Military Spouse")  # fmt: skip
    asked = WdField("v", "Please confirm your veteran status:", True, "dropdown", "v", options,
                    "I am not a Veteran, but am a Military Spouse")  # fmt: skip
    tab = _Tab([asked])
    result = fill_step(tab, _ctx(), sleep=lambda _: None, wait=0)  # type: ignore[arg-type]
    assert (
        tab.written == ["v"] and not result.problems
    )  # (the kept wrong one is not "already mine")
    assert tab.fields()[0].value == "I am not a Veteran"


def test_further_details_after_the_sponsorship_question_are_my_status_note() -> None:
    ctx = _ctx()
    wa = ctx.profile.work_authorization.model_copy(update={"status_note": "A status note."})
    ctx = replace(ctx, profile=ctx.profile.model_copy(update={"work_authorization": wa}))
    sponsor = WdField(
        "a", "Will you require sponsorship for an employment visa?", True, "dropdown", "a",
        ("Yes", "No"), "",
    )  # fmt: skip
    details = WdField("b", "Please provide us with further details.", True, "textarea", "b", (), "")
    tab = _Tab([sponsor, details])
    result = fill_step(tab, ctx, sleep=lambda _: None, wait=0)  # type: ignore[arg-type]
    assert tab.fields()[1].value == "A status note." and not result.problems
    alone = _Tab([details])  # details about I don't know what: mine
    assert fill_step(alone, ctx, sleep=lambda _: None, wait=0).problems  # type: ignore[arg-type]


def test_a_free_text_question_nothing_answers_is_drafted_only_when_a_drafter_is_given() -> None:
    why = WdField(
        "q", "In a few sentences, please share why you are interested in this role:", True,
        "textarea", "q", (), "",
    )  # fmt: skip
    asked: list[str] = []

    def draft(item: WdField) -> str | None:
        asked.append(item.key)
        return "A drafted answer."

    off = _Tab([why])
    assert fill_step(off, _ctx(), sleep=lambda _: None, wait=0).problems  # type: ignore[arg-type]
    assert asked == []  # (nothing is drafted unless asked for)

    on = _Tab([why])
    result = fill_step(on, _ctx(), sleep=lambda _: None, wait=0, draft=draft)  # type: ignore[arg-type]
    assert not result.problems and asked == ["q"]
    assert on.fields()[0].value == "A drafted answer."
    assert [a.source for a in result.audits] == ["drafted"]

    refused = _Tab([why])
    none = fill_step(refused, _ctx(), sleep=lambda _: None, wait=0, draft=lambda _: None)  # type: ignore[arg-type]
    assert none.problems  # (a drafter with nothing usable leaves it for me)


def test_free_text_is_drafted_only_when_it_is_all_that_is_left_open() -> None:
    from app.services.workday_fill import WorkdayFillService

    why = WdField(
        "q", "In a few sentences, please share why you are interested in this role:", True,
        "textarea", "q", (), "",
    )  # fmt: skip
    other = WdField(
        "o", "Which of these describes you best?", True, "dropdown", "o", ("A", "B"), ""
    )
    spent: list[str] = []

    def draft(item: WdField) -> str | None:
        spent.append(item.key)
        return "A drafted answer."

    service = WorkdayFillService(loaded=None, sleep=lambda _: None)  # type: ignore[arg-type]
    alone = _Tab([why])
    result = service._step(alone, _ctx(), draft, 0)  # type: ignore[arg-type]
    assert not result.problems and spent == ["q"]  # (free text was all that was left: drafted)

    spent.clear()
    blocked = _Tab([why, other])
    result = service._step(blocked, _ctx(), draft, 0)  # type: ignore[arg-type]
    assert result.problems and spent == []  # (something else would stop the form: no money spent)


def test_drafting_workday_free_text_is_earned_by_twenty_clean_submissions() -> None:
    from contextlib import contextmanager

    from app.services import workday_drafting as wd

    class Repo:
        def __init__(self, session: object) -> None:
            pass

        def clean_runs(self) -> dict[str, int]:
            return {"workday": 19, "greenhouse": 40}

    @contextmanager
    def session():  # type: ignore[no-untyped-def]
        yield object()

    original = wd.ApplyAttemptRepository
    wd.ApplyAttemptRepository = Repo  # type: ignore[misc,assignment]
    try:
        assert wd.drafting_earned(session) == (False, 19)  # (another ATS's runs do not count)
        assert wd.drafting_earned(session, needed=19) == (True, 19)
    finally:
        wd.ApplyAttemptRepository = original  # type: ignore[misc]


def test_a_transcript_upload_box_on_a_questions_page_is_given_the_transcript() -> None:
    box = WdField(
        "upload-1", "Upload your most recent unofficial college transcript.", True,
        "file", "abc-FileUpload", (), "",
    )  # fmt: skip
    tab = _Tab([box])
    ctx = replace(_ctx(), transcript_path="/private/transcript/Transcript.pdf")
    result = fill_step(tab, ctx, sleep=lambda _: None, wait=0)  # type: ignore[arg-type]
    assert tab.written == ["upload-1"] and not result.problems
    # no transcript on file: the box is left for me, not skipped in silence
    none = fill_step(_Tab([box]), _ctx(), sleep=lambda _: None, wait=0)  # type: ignore[arg-type]
    assert none.problems


def test_a_list_question_is_never_drafted() -> None:
    picked = WdField(
        "p", "Which of these describes you best?", True, "dropdown", "p", ("A", "B"), ""
    )
    called: list[str] = []
    tab = _Tab([picked])
    fill_step(tab, _ctx(), sleep=lambda _: None, wait=0, draft=lambda i: called.append(i.key))  # type: ignore[arg-type,func-returns-value]
    assert called == []


def test_two_links_the_page_calls_duplicates_are_written_again_before_one_is_taken_away() -> None:
    from app.services.workday_fill import WorkdayFillService

    class Wizard(_Tab):
        def __init__(self) -> None:
            links = [
                WdField(
                    "url", "URL", False, "text", f"webAddress-{n}--url", (), "", f"webAddress-{n}"
                )
                for n in (1, 2)
            ]
            super().__init__([_wd("city", "City"), *links])
            self.retyped: list[str] = []
            self.cleared = 0

        def write(self, item: WdField, value: str) -> None:
            super().write(item, value)
            if item.key == "url":
                self.retyped.append(item.group)

        def errors(self) -> list[str]:
            return [] if self.retyped else ["Error-URL You can't add duplicate website URLs."]

        def clear_duplicates(self, errors: list[str]) -> bool:
            self.cleared += 1
            return True

        def next(self) -> bool:
            self.pressed += 1
            ok = bool(self.retyped)
            self.name = "Review" if ok else self.name
            return ok

    tab = Wizard()
    ctx = _ctx()
    assert ctx.profile.links.github or ctx.profile.links.portfolio
    service = WorkdayFillService(loaded=None, sleep=lambda _: None)  # type: ignore[arg-type]
    out = service.run(tab, ctx)  # type: ignore[arg-type]
    assert tab.cleared == 0 and tab.pressed >= 2  # (written again, pressed again, nothing deleted)
    assert not [a for a in out.audits if a.key == "webAddress.removed"]


def test_a_run_is_drafted_when_an_answer_the_ai_wrote_went_into_the_form() -> None:
    from app.applying.types import FieldAudit
    from app.services.workday_fill import WorkdayRun

    def audit(source: str) -> FieldAudit:
        return FieldAudit("k", "Why us?", "textarea", source, True, True)

    assert WorkdayRun(audits=[audit("profile:x"), audit("drafted")]).drafted
    assert not WorkdayRun(audits=[audit("profile:x"), audit("standing:3")]).drafted
    assert not WorkdayRun().drafted


def test_the_wizard_presses_the_footer_button_only_when_it_says_submit() -> None:
    from app.browser.workday_wizard import PlaywrightWorkdayWizard

    class _Button:
        def __init__(self, text: str) -> None:
            self.first = self
            self.text = text

        def inner_text(self) -> str:
            return self.text

    class Footer(PlaywrightWorkdayWizard):
        def __init__(self, text: str, step: str = "Review") -> None:
            self.button = _Button(text)
            self.pressed: list[str] = []
            self.on = step

        def step(self) -> str:
            return self.on

        def _aid(self, name: str):  # type: ignore[no-untyped-def]
            return self.button

        def _press(self, name: str) -> None:
            self.pressed.append(name)

        def _close_lists(self) -> None:
            pass

    review = Footer("  Submit ")
    assert review.submit_label() == "Submit"
    review.submit()
    assert review.pressed == ["pageFooterNextButton"]
    step = Footer("Save and Continue", "Application Questions")
    with pytest.raises(LookupError):
        step.submit()  # (a step's button is `next`, never a submission)
    elsewhere = Footer("Submit", "Application Questions")  # (even a button that says so)
    with pytest.raises(LookupError):
        elsewhere.submit()
    assert step.pressed == [] and elsewhere.pressed == []
