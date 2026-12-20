"""Choosing among a form's options by what the profile says (roadmap 3.3b). Pure helpers."""

from __future__ import annotations

import datetime as dt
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


_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "twelve": 12,
}  # fmt: skip
_UNIT_DAYS = {"day": 1, "week": 7, "month": 30, "year": 365}


def _within_days(option: str) -> float | None:
    """How many days from now an option allows ("Within 2 weeks", "Three weeks", "1-3 months" ->
    its upper end, "Immediately" -> 0); infinity for "More than 12 months" / "One month +";
    None when the option is not about a span of time."""
    low = option.lower().replace("\u2013", "-").replace("\u2014", "-")
    if re.search(r"\b(immediate|immediately|asap|right away|now)\b", low):
        return 0
    amounts = re.findall(
        r"(\d+(?:\.\d+)?|" + "|".join(_NUMBER_WORDS) + r")\+?\s*(day|week|month|year)s?\b", low
    )
    if not amounts:
        return None
    number, unit = amounts[-1]  # a range "1-3 months" has its end beside the unit
    n = float(number) if number[0].isdigit() else float(_NUMBER_WORDS[number])
    if re.search(r"more than|over|\+|or more|at least", low):
        return float("inf")
    return n * _UNIT_DAYS[unit]


def relative_option(options: Sequence[str], start: dt.date, today: dt.date) -> str | None:
    """For options that say how soon ("Within 2 weeks", "3-6 months"): the tightest one that still
    covers the days until `start` - or the open-ended one ("More than 12 months"). None when the
    options are not spans of time."""
    days = max((start - today).days, 0)
    spans = [(w, o) for o in options if (w := _within_days(o)) is not None]
    if not spans:
        return None
    covering = sorted((w, o) for w, o in spans if w >= days)
    return covering[0][1] if covering else None


_CEFR = ("a1", "a2", "b1", "b2", "c1", "c2")
_LEVEL_WORDS = (  # lowest to highest
    "beginner|basic|elementary", "limited", "intermediate",
    "advanced|professional working|full professional",
    "fluent|proficient", "native|bilingual|mother tongue",
)  # fmt: skip


def highest_level(options: Sequence[str]) -> str | None:
    """The top language level among the options: a CEFR code (A1 ... C2) or the highest word
    (basic < intermediate < advanced < fluent < native)."""
    cefr = [(i, o) for o in options for i, code in enumerate(_CEFR) if re.fullmatch(code, norm(o))]
    if cefr:
        return max(cefr)[1]
    ranked = [
        (i, o)
        for o in options
        for i, words in enumerate(_LEVEL_WORDS)
        if re.search(rf"\b({words})\b", norm(o))
    ]
    return max(ranked)[1] if ranked else None


def years_option(options: Sequence[str], years: int) -> str | None:
    """The band that holds a number of years: "Fewer than 2", "2 - 4", "5-9", "10+", "None"."""
    for option in options:
        low = option.lower().replace("\u2013", "-").replace("\u2014", "-")
        nums = [int(n) for n in re.findall(r"\d+", low)]
        if re.search(r"\bnone\b|\bno experience\b", low) and years == 0:
            return option
        if re.search(r"fewer than|less than|under|below|<", low) and nums:
            if years < nums[0]:
                return option
        elif len(nums) >= 2 and nums[0] <= years <= nums[1]:
            return option
        elif len(nums) == 1 and re.search(r"\+|or more|and over|at least|over", low):
            if years >= nums[0]:
                return option
        elif len(nums) == 1 and years == nums[0]:
            return option
    return None


_MOBILE = re.compile(r"\b(mobile|cell|cellular|cellphone)\b")
_NOT_PERSONAL = re.compile(r"\b(work|corporate|business|office|company|landline|fax|pager|mfa)\b")


def phone_type_option(options: Sequence[str]) -> str | None:
    """The form's own word for a personal mobile phone ("Mobile", "Cell / Mobile", "CELL",
    "Cellphone", "Cellular", "Personal Mobile"): never a work phone, a landline, a fax, a
    pager or a home phone. None when the list has no such word."""
    mine = [o for o in options if _MOBILE.search(norm(o)) and not _NOT_PERSONAL.search(norm(o))]
    plain = next((o for o in mine if norm(o) == "mobile"), None)
    personal = next((o for o in mine if "personal" in norm(o)), None)
    return plain or personal or (mine[0] if mine else None)


def choose_school(options: Sequence[str], wanted: Iterable[str]) -> str | None:
    """The option that is my school, never another campus of it. In order of trust: an option
    that equals a wording; one that names the same campus as a wording of the form "X - Campus"
    ("Example University-Main" for "Example University - Main"); one that starts
    with a wording. The last two count only when exactly one option qualifies - "Example
    University" starting three campuses ("-North", "-South", "-Main") is a guess, and
    the main campus is named in the wordings, so a guess is a miss. None when nothing fits."""
    names = [norm(o) for o in options]
    wordings = [w for w in wanted if norm(w)]
    for want in map(norm, wordings):
        for i, name in enumerate(names):
            if name == want:
                return options[i]
    for raw in wordings:
        school, sep, campus = raw.rpartition(" - ")
        if not sep:
            continue
        head, tail = norm(school).split(" ")[:1], norm(campus)
        hits = [
            i for i, n in enumerate(names) if n.endswith(" " + tail) and n.split(" ")[:1] == head
        ]
        if len(hits) == 1:
            return options[hits[0]]
    for want in map(norm, wordings):
        hits = [i for i, n in enumerate(names) if (n + " ").startswith(want + " ")]
        if len(hits) == 1:
            return options[hits[0]]
    return None


_DEGREE_FILLER = {"of", "in", "the", "degree", "and", "or", "a", "an", "equivalent"}


def _compact(text: str) -> str:
    return norm(text).replace(" ", "")


def _degree_words(text: str) -> set[str]:
    """The words that say which degree it is, plurals folded ("Masters" and "Master" the same)."""
    # (a lone letter is the "s" of "Master's" or a dotted code's letters: "B.S.")
    words = [w for w in norm(text).split() if w not in _DEGREE_FILLER and len(w) > 1]
    return {w[:-1] if w.endswith("s") and len(w) > 3 else w for w in words}


def choose_degree(options: Sequence[str], wanted: Iterable[str]) -> str | None:
    """The degree option that is my degree: an equal one; else the one that has every key word of
    a wording ("Master of Science" is "Masters of Arts or Science or Business Administration",
    never "Masters of Technology"), when exactly one does; last, one that has a bare level word
    ("Masters") when exactly one option does. Never the first of several: that is a wrong degree."""
    wordings = [w for w in wanted if norm(w)]
    for want in (_compact(w) for w in wordings):  # ("B.S." and "BS" are one code)
        for option in options:
            if _compact(option) == want:
                return option
    for wording in wordings:  # "Master's Degree" is "Masters Degree or Equivalent", not "Masters
        need = _degree_words(wording)  # of Business Administration or Equivalent"
        if need:  # (a code in brackets after the name is not part of it: "Master of Science (MS)")
            hits = [
                o
                for o in options
                if _degree_words(o) == need or _degree_words(re.sub(r"\([^)]*\)", " ", o)) == need
            ]
            if len(hits) == 1:
                return hits[0]
    for wording in wordings:
        need = _degree_words(wording)
        if len(need) < 2:
            continue  # (a short code or a bare level: the last step)
        hits = [o for o in options if need <= _degree_words(o)]
        if len(hits) == 1:
            return hits[0]
    for wording in wordings:
        need = _degree_words(wording)
        if len(need) == 1 and len(norm(wording)) > 3:
            hits = [o for o in options if need <= _degree_words(o)]
            if len(hits) == 1:
                return hits[0]
    return None
