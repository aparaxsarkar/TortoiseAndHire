"""Workday's My Experience entries in a real Chrome, on a made-up page shaped like a real
tenant's (roadmap 3.8c): a panel per job and per school made by "Add", month/year and year-only
dates typed into the first box, the "I currently work here" tick that takes the end date away,
a short-code degree list and a long search list drawn a few rows at a time. All made up."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.browser import ChromeLauncher, PlaywrightBrowser
from app.browser.fixture_server import FixtureServer
from app.profile.model import Profile
from app.services.workday_fill import fill_entries
from tests.integration.browser.test_fixture_attempt import chrome as chrome  # noqa: F401
from tests.unit.fillers.test_workday_entries import PROFILE

pytestmark = pytest.mark.browser

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "forms"


def test_jobs_and_schools_are_added_written_and_read_back(
    chrome: ChromeLauncher,  # noqa: F811
) -> None:
    with FixtureServer(FIXTURES) as server, PlaywrightBrowser.connect(chrome.endpoint) as browser:
        tab = browser.workday_wizard()
        try:
            tab._page.goto(server.url("workday_experience.html"))
            assert tab.step() == "My Experience"
            assert tab.entry_count("workExperience") == 0
            audits, problems = fill_entries(
                tab, Profile.model_validate(PROFILE), sleep=lambda _: None
            )
            assert problems == []
            assert tab.entry_count("workExperience") == 2 and tab.entry_count("education") == 2
            assert tab.entry_count("webAddress") == 1  # (the profile has one link: its GitHub)
            site = next(f for f in tab.fields() if f.key == "url")
            assert tab.read(site) == "https://github.example/ada"
            assert all(a.verified for a in audits), [a for a in audits if not a.verified]
            fields = {
                (f.group.rsplit("-", 1)[0], f.key, f.group): f for f in tab.fields() if f.group
            }
            jobs = sorted({g for s, _, g in fields if s == "workExperience"})
            first, second = jobs
            held = {k: f.value for (s, k, g), f in fields.items() if g == first}
            assert held["jobTitle"] == "Software Intern" and held["startDate"] == "06/2026"
            assert held["currentlyWorkHere"] == "true"
            assert "endDate" not in held  # the page took the end date away
            assert {k: f.value for (s, k, g), f in fields.items() if g == second}[
                "endDate"
            ] == "08/2025"
            school = sorted({g for s, _, g in fields if s == "education"})[0]
            held = {k: f.value for (s, k, g), f in fields.items() if g == school}
            assert held["degree"] == "MS" and held["lastYearAttended"] == "2027"
            assert held["fieldOfStudy"] == ""  # "Computer Science" is not in the list: left empty
        finally:
            tab.close()


def test_a_long_search_list_is_scrolled_to_find_an_option_that_is_below_the_fold(
    chrome: ChromeLauncher,  # noqa: F811
) -> None:
    with FixtureServer(FIXTURES) as server, PlaywrightBrowser.connect(chrome.endpoint) as browser:
        tab = browser.workday_wizard()
        try:
            tab._page.goto(server.url("workday_experience.html"))
            tab.add_entry("education")
            field = next(f for f in tab.fields() if f.key == "fieldOfStudy")
            assert "Computer Engineering" in tab.search_options(field)  # 40 rows, ~4 drawn at once
            tab.write(field, "Computer Engineering")
            assert tab.read(field) == "Computer Engineering"
        finally:
            tab.close()


def test_a_second_add_makes_a_second_panel_with_its_own_fields(
    chrome: ChromeLauncher,  # noqa: F811
) -> None:
    with FixtureServer(FIXTURES) as server, PlaywrightBrowser.connect(chrome.endpoint) as browser:
        tab = browser.workday_wizard()
        try:
            tab._page.goto(server.url("workday_experience.html"))
            assert tab.add_entry("workExperience") == 1
            assert tab.add_entry("workExperience") == 2
            titles = [f for f in tab.fields() if f.key == "jobTitle"]
            assert len({f.group for f in titles}) == 2
            tab.write(titles[1], "Second")
            assert tab.read(titles[1]) == "Second" and tab.read(titles[0]) == ""
        finally:
            tab.close()


def test_the_websites_section_is_found_under_the_other_heading_some_employers_use(
    chrome: ChromeLauncher,  # noqa: F811
) -> None:
    with FixtureServer(FIXTURES) as server, PlaywrightBrowser.connect(chrome.endpoint) as browser:
        tab = browser.workday_wizard()
        try:
            tab._page.goto(server.url("workday_experience.html"))
            tab._page.evaluate(
                "[...document.querySelectorAll('h4')].find(e => e.innerText === 'Websites')"
                ".innerText = 'Portfolio / Website'"
            )
            assert tab.has_section("webAddress")
            assert tab.add_entry("webAddress") == 1
        finally:
            tab.close()


def test_duplicate_skill_chips_go_and_website_panels_go_one_at_a_time(
    chrome: ChromeLauncher,  # noqa: F811
) -> None:
    pill = (
        '<div data-automation-id="selectedItem">{n}<div data-automation-id="DELETE_charm" '
        'onclick="this.parentElement.remove()">x</div></div>'
    )
    panel = (
        '<div><h5>Websites {i}</h5><input value="{url}">'
        '<button onclick="this.parentElement.parentElement.remove()">Delete</button></div>'
    )
    urls = ("https://a.example", "https://b.example", "https://a.example/")
    with PlaywrightBrowser.connect(chrome.endpoint) as browser:
        tab = browser.workday_wizard()
        try:
            tab._page.set_content(
                "<div>"
                + "".join(pill.format(n=n) for n in ("SQL", "Flask", "SQL", "Flask", "Docker"))
                + "</div>"
                + "".join(
                    f"<section>{panel.format(i=i, url=url)}</section>"
                    for i, url in enumerate(urls, 1)
                )
            )
            assert not tab.clear_duplicates(["Please enter a first name"])  # (not a duplicate)
            assert tab.clear_duplicates(
                ["You cannot enter duplicate skills.", "You can't add duplicate website URLs."]
            )
            chips = tab._page.evaluate(
                "[...document.querySelectorAll('[data-automation-id=selectedItem]')]"
                ".map(e => e.innerText.trim()[0])"
            )
            assert chips == ["S", "F", "D"]  # one of each stays

            def left() -> list[str]:
                return tab._page.evaluate(
                    "[...document.querySelectorAll('input')].map(e => e.value)"
                )

            assert left() == list(urls[:2])  # the repeat went, the two real ones stayed
            assert tab.clear_duplicates(["You can't add duplicate website URLs."])
            assert left() == [urls[0]]  # still refused, nothing repeated: the last one goes
        finally:
            tab.close()
