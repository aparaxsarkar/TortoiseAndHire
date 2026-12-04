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

from dataclasses import dataclass, field

from app.fillers.mapper import _STATES  # state name -> abbreviation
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
    kind: str  # "combobox"
    source: str
    value: str = field(repr=False)
    alternatives: tuple[str, ...] = field(default=(), repr=False)
    search: str = ""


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


def standard_extras(profile: Profile) -> list[Extra]:
    out: list[Extra] = []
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
