"""Choosing among a form's options by what the profile says (roadmap 3.3b). Pure helpers."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

_MONTHS = [
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
]  # fmt: skip


def norm(text: str) -> str:
    """Lower case, punctuation and runs of space gone: the form to compare in."""
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9+#]+", " ", text.lower())).strip()


def choose(options: Sequence[str], wanted: Iterable[str]) -> str | None:
    """The option that equals one of `wanted` (best first) once normalised, else the first
    that *starts with* it as whole words. None when nothing fits - never a guess."""
    for want in wanted:
        n = norm(want)
        if not n:
            continue
        for option in options:
            if norm(option) == n:
                return option
        for option in options:
            if (norm(option) + " ").startswith(n + " "):
                return option
    return None


def choose_containing(options: Sequence[str], phrases: Iterable[str]) -> str | None:
    """The first option that contains one of `phrases` as whole words ("Zoox Careers Page"
    contains "careers page"); phrases are tried best first. None when nothing fits."""
    for phrase in phrases:
        n = norm(phrase)
        for option in options:
            if n and f" {n} " in f" {norm(option)} ":
                return option
    return None


def yes_no(options: Sequence[str], truth: bool | None) -> str | None:
    """ "Yes" / "No" for a stored boolean, as the form spells it ("Yes, I consent" counts for
    yes). With no options (a text box) the word itself. None when the profile doesn't know."""
    if truth is None:
        return None
    word = "yes" if truth else "no"
    if not options:
        return word.capitalize()
    for option in options:
        n = norm(option)
        if n == word or n.startswith(word + " "):
            return option
    return None


_AFFIRM = re.compile(
    r"^(yes|i (accept|acknowledge|agree|consent|understand|confirm|have read)|accept|acknowledge"
    r"|agree|confirm|consent|ok)\b"
)
_NEGATE = re.compile(r"^(no|deny|decline|disagree|i (do not|don t|decline|disagree))\b")


def affirm_option(options: Sequence[str]) -> str | None:
    """The option that says yes / I accept / I acknowledge. A lone option (a tick box) is it."""
    for option in options:
        if _AFFIRM.search(norm(option)):
            return option
    return options[0] if len(options) == 1 else None


def negate_option(options: Sequence[str]) -> str | None:
    """The option that says no / I do not consent / deny; None when the form offers none."""
    for option in options:
        if _NEGATE.search(norm(option)):
            return option
    return None


_DECLINE = re.compile(
    r"decline|prefer not|do not (?:want|wish)|don t (?:want|wish)|rather not|choose not"
    r"|not to (?:answer|disclose|say|identify)|not wish",
    re.I,
)


def decline_option(options: Sequence[str]) -> str | None:
    for option in options:
        if _DECLINE.search(norm(option)):
            return option
    return None


def year_month(text: str | None) -> tuple[int, int | None] | None:
    """(year, month) from "2027-05-15", "2027-05", "May 2027", "5/2027" or "2027"."""
    if not text:
        return None
    t = text.strip()
    if m := re.fullmatch(r"(\d{4})(?:-(\d{1,2})(?:-\d{1,2})?)?", t):
        month = int(m.group(2)) if m.group(2) else None
        return int(m.group(1)), month if month and 1 <= month <= 12 else None
    if m := re.fullmatch(r"(\d{1,2})[/-](\d{4})", t):
        return int(m.group(2)), int(m.group(1))
    low = t.lower()
    for i, name in enumerate(_MONTHS, start=1):
        if (name in low or name[:3] in re.findall(r"[a-z]+", low)) and (
            y := re.search(r"\d{4}", t)
        ):
            return int(y.group()), i
    return None


def month_name(month: int) -> str:
    return _MONTHS[month - 1].capitalize()


_SEASONS = {  # month -> the season a form may call it (graduation "Spring 2027", "Fall 2026")
    1: "winter", 2: "winter", 3: "spring", 4: "spring", 5: "spring", 6: "summer",
    7: "summer", 8: "summer", 9: "fall", 10: "fall", 11: "fall", 12: "winter",
}  # fmt: skip


_DAY_MONTH = re.compile(r"([a-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?\b,?\s+(\d{4})", re.I)


def dated_options(options: Sequence[str]) -> list[tuple[tuple[int, int, int], str]] | None:
    """Options that are each a day ("Monday, June 7th, 2027"), as (year, month, day) - None
    unless every option is one."""
    out: list[tuple[tuple[int, int, int], str]] = []
    for option in options:
        m = _DAY_MONTH.search(option)
        month = next(
            (
                i
                for i, name in enumerate(_MONTHS, 1)
                if m and m.group(1).lower() in (name, name[:3])
            ),
            None,
        )
        if not m or month is None:
            return None
        out.append(((int(m.group(3)), month, int(m.group(2))), option))
    return sorted(out) or None


def first_day_from(options: Sequence[str], when: tuple[int, int | None]) -> str | None:
    """Of options that are days, the earliest one in or after the month I can start - else the
    latest (the closest to my date): availability is never a reason to leave a question empty."""
    days = dated_options(options)
    if not days:
        return None
    year, month = when
    after = [o for (y, m, _), o in days if (y, m) >= (year, month or 1)]
    return after[0] if after else days[-1][1]


def date_option(options: Sequence[str], when: tuple[int, int | None]) -> str | None:
    """The option naming that year and month ("May 2027"), else its season ("Spring 2027"),
    else - when the options only have years - the year. None when none is clear."""
    year, month = when
    with_year = [o for o in options if str(year) in o]
    if month is None:
        return with_year[0] if with_year else None
    for option in with_year:
        low = option.lower()
        if _MONTHS[month - 1] in low or _MONTHS[month - 1][:3] in re.findall(r"[a-z]+", low):
            return option
    seasonal = [o for o in with_year if _SEASONS[month] in o.lower()]
    if len(seasonal) == 1:
        return seasonal[0]
    plain = [
        o
        for o in with_year
        if not re.search(r"[a-z]{3,}", re.sub(r"or (later|earlier)", "", o.lower()))
    ]
    return plain[0] if len(plain) == 1 else None


_BELOW = re.compile(r"^\s*(?:below|under|less than|<)\s*([\d.]+)", re.I)
_ABOVE = re.compile(r"^\s*(?:above|over|more than|>)\s*([\d.]+)", re.I)
_RANGE = re.compile(r"([\d.]+)\s*(?:-|\u2013|to)\s*([\d.]+)", re.I)
_AT_LEAST = re.compile(r"^\s*([\d.]+)\s*\+?\s*(?:or (?:above|higher|more|greater))?\s*$", re.I)


def gpa_band(options: Sequence[str], number: float) -> str | None:
    """The option whose range holds `number`: "3.75+" / "3.75" (that or more), "3.41 - 3.74",
    "Below 3.4", "Above 3.5". None when no option is a range or none holds it - never a guess."""
    for option in options:
        if m := _BELOW.match(option):
            hit = number < float(m[1])
        elif m := _ABOVE.match(option):
            hit = number > float(m[1])
        elif m := _RANGE.search(option):
            hit = float(m[1]) <= number <= float(m[2])
        elif m := _AT_LEAST.match(option):
            hit = number >= float(m[1])
        else:
            continue
        if hit:
            return option
    return None


_GENDER_SYNONYMS = {
    "male": ("Male", "Man", "Cisgender male", "Cisgender man", "Cis male", "Cis man"),
    "man": ("Male", "Man", "Cisgender male", "Cisgender man", "Cis male", "Cis man"),
    "female": ("Female", "Woman", "Cisgender female", "Cisgender woman", "Cis female", "Cis woman"),
    "woman": ("Female", "Woman", "Cisgender female", "Cisgender woman", "Cis female", "Cis woman"),
}


def gender_words(gender: str | None) -> list[str]:
    """The profile's gender first, then the other ways forms word it ("Man" for "Male")."""
    if not gender:
        return []
    return [gender, *_GENDER_SYNONYMS.get(gender.strip().lower(), ())]
