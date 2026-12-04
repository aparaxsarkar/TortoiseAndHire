"""What a Greenhouse application page asks beyond the questions its API lists (roadmap 3.4).

The stored form (`application_forms`) holds the posting's own questions. The page itself also
shows a "Location (City)" box and the self-identification questions (gender, Hispanic / Latino,
veteran, disability), which the API doesn't carry, and which a given company may or may not
switch on. `standard_extras` turns the profile into those fields, each marked *optional*: the
filler writes the ones the page has and skips the ones it doesn't. Values are the profile's,
verbatim (ADR-0014 §4); the options of a company's dropdown are worded differently from one
to the next, so each answer comes with the other wordings it is known by.

Pure: profile in, fields out. A field with nothing in the profile to say is left out.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Literal

from app.fillers.mapper import _STATES  # state name -> abbreviation
from app.fillers.options import month_name, year_month
from app.profile.model import Profile

US = "United States"
_US_NAMES = {"us", "usa", "u s", "u s a", "united states", "united states of america"}

_NO_VETERAN = (
    "I am not a protected veteran",
    "I am not a veteran",
    "I am not a Veteran",
    "No",
)
_VETERAN = (
    "I identify as one or more of the classifications of protected veteran",
    "I am a protected veteran",
    "Yes",
)
_NO_DISABILITY = (
    "No, I do not have a disability and have not had one in the past",
    "No, I don't have a disability",
    "No, I do not have a disability",
    "No",
)
_DISABILITY = (
    "Yes, I have a disability, or have had one in the past",
    "Yes, I have a disability",
    "Yes",
)
_DECLINE = (
    "Decline To Self Identify",
    "I don't wish to answer",
    "I do not wish to answer",
    "I do not want to answer",
    "I decline to self-identify",
    "Decline to self identify",
)


@dataclass(frozen=True)
class Extra:
    key: str  # the element's id on the page
    label: str
    kind: Literal["combobox", "text", "checkbox"]
    source: str
    value: str = field(repr=False)
    alternatives: tuple[str, ...] = field(default=(), repr=False)
    search: str = ""
    reveal: str = ""  # the "add another" button that makes this field's entry (not the first)
    base: str = ""  # the same field in the first entry: a form without it doesn't ask for this
    fallback: str = ""  # what to search for when the first search found nothing ("Other")
    searches: tuple[str, ...] = field(default=(), repr=False)  # other names to search for first


def _state_name(profile: Profile) -> str | None:
    """The state spelled out ("New Jersey"), from whichever form the profile holds it in."""
    by_abbr = {abbr.lower(): name.title() for name, abbr in _STATES.items()}
    for state in profile.personal.address.state or []:
        s = state.strip()
        if s.lower() in _STATES:
            return s.title()
        if s.lower() in by_abbr:
            return by_abbr[s.lower()]
    return None


def _yes_no(truth: object, yes: tuple[str, ...], no: tuple[str, ...]) -> tuple[str, ...]:
    if truth == "decline":
        return _DECLINE
    return yes if truth is True else no if truth is False else ()


def _dated(month_id: str, year_id: str, label: str, when: str | None, source: str) -> list[Extra]:
    """A month dropdown and a year box for one date."""
    ym = year_month(when)
    if ym is None:
        return []
    year, month = ym
    out = [Extra(year_id, f"{label} year", "text", source, str(year))]
    if month:
        out.insert(0, Extra(month_id, f"{label} month", "combobox", source, month_name(month)))
    return out


JOBS = 3  # how many jobs go on a form: all of mine
SCHOOLS = 2  # how many schools: the two most recent (master's and bachelor's)
ADD_JOB = ".employment--container .add-another-button"
ADD_SCHOOL = ".education--container .add-another-button"


def _search_text(school: str) -> str:
    """What to type into the school box for this name: the name without the campus suffix."""
    return school.split(",")[0].split(" - ")[0]


def _entry(extra: Extra, add_button: str, n: int) -> Extra:
    """A field of entry `n`: past the first, it needs the section's "add another" - and only
    where the form asks for it at all (it has the same field in its first entry)."""
    if n == 0:
        return extra
    first = re.sub(r"(?<=-)\d+", "0", extra.key, count=1)
    return replace(extra, reveal=add_button, base=first)


def employment_and_education(profile: Profile) -> list[Extra]:
    """The page's Employment and Education entries, from the profile: the jobs and the two
    most recent degrees, most recent first. Entry 0 is on the page; each further one is made
    by the section's "add another" button (`reveal`). Ids are Greenhouse's own: `-N` for a
    job, `--N` for a school. A form leaves out what it doesn't ask for."""
    out: list[Extra] = []
    for n, job in enumerate(profile.experience[:JOBS]):
        src = f"profile:experience[{n}]"
        entry = [
            Extra(f"company-name-{n}", "Company name", "text", src, job.company),
            Extra(f"title-{n}", "Title", "text", src, job.title),
            *_dated(f"start-date-month-{n}", f"start-date-year-{n}", "Start date", job.start, src),
        ]
        if job.current or not job.end:
            entry.append(Extra(f"current-role-{n}_1", "Current role", "checkbox", src, "true"))
        else:
            entry += _dated(f"end-date-month-{n}", f"end-date-year-{n}", "End date", job.end, src)
        out += [_entry(e, ADD_JOB, n) for e in entry]
    for n, edu in enumerate(profile.education[:SCHOOLS]):
        src = f"profile:education[{n}]"
        schools = [*edu.school_dropdown_labels, edu.school]
        # a school the list doesn't have is the list's "Other" (or the profile's own wording)
        other = edu.school_if_none or "Other"
        schools.append(other)
        degrees = [*edu.degree_dropdown_labels, edu.degree]
        majors = [*edu.major_dropdown_labels, edu.major]
        entry = [
            Extra(
                f"school--{n}", "School", "combobox", src, schools[0], tuple(schools[1:]),
                search=_search_text(schools[0]),
                searches=tuple(
                    dict.fromkeys(
                        s for s in map(_search_text, schools[1:-1]) if s != _search_text(schools[0])
                    )
                ),
                fallback=other,
            ),
            Extra(f"degree--{n}", "Degree", "combobox", src, degrees[0], tuple(degrees[1:])),
            Extra(f"discipline--{n}", "Discipline", "combobox", src, majors[0], tuple(majors[1:])),
        ]  # fmt: skip
        entry += _dated(f"start-month--{n}", f"start-year--{n}", "Start", edu.start, src)
        entry += _dated(f"end-month--{n}", f"end-year--{n}", "End", edu.end, src)
        out += [_entry(e, ADD_SCHOOL, n) for e in entry]
    return out


def standard_extras(profile: Profile) -> list[Extra]:
    out: list[Extra] = employment_and_education(profile)
    a = profile.personal.address
    state = _state_name(profile)
    if a.city and state and (a.country or US).lower().replace(".", " ").strip() in _US_NAMES | {""}:
        out.append(
            Extra(
                "candidate-location",
                "Location (City)",
                "combobox",
                "profile:personal.address",
                f"{a.city}, {state}, {US}",
                search=a.city,
            )
        )
    e = profile.eeo
    if e.gender:
        out.append(Extra("gender", "Gender", "combobox", "profile:eeo.gender", e.gender))
    if e.hispanic_latino is not None:
        wanted = _yes_no(e.hispanic_latino, ("Yes",), ("No",))
        out.append(
            Extra(
                "hispanic_ethnicity",
                "Are you Hispanic/Latino?",
                "combobox",
                "profile:eeo.hispanic_latino",
                wanted[0],
                wanted[1:],
            )
        )
    wanted_race = [*e.race_dropdown_labels, *([e.race_ethnicity] if e.race_ethnicity else [])]
    if wanted_race:
        out.append(
            Extra(
                "race",
                "Race",
                "combobox",
                "profile:eeo.race_ethnicity",
                wanted_race[0],
                tuple(wanted_race[1:]),
            )
        )
    for key, label, truth, yes, no in (
        ("veteran_status", "Veteran Status", e.veteran_status, _VETERAN, _NO_VETERAN),
        (
            "disability_status",
            "Disability Status",
            e.disability_status,
            _DISABILITY,
            _NO_DISABILITY,
        ),
    ):
        wanted = _yes_no(truth, yes, no)
        if wanted:
            out.append(Extra(key, label, "combobox", f"profile:eeo.{key}", wanted[0], wanted[1:]))
    return out
