"""Dates as an employer's form takes them. Pure: no browser, no profile."""

from __future__ import annotations

import calendar
import re

_MONTHS = {name.lower(): n for n, name in enumerate(calendar.month_name) if name}
_MONTHS |= {name.lower(): n for n, name in enumerate(calendar.month_abbr) if name}

Parts = tuple[int, int | None, int | None]  # year, month, day


def date_parts(text: str) -> Parts | None:
    """The year, month and day a date is written with, in any of the forms the profile and the
    forms use: "2027-05-24", "2027-05", "05/24/2027", "05/2027", "May 2027", "2027". The month
    and the day are None when the text does not have them; None when it is not a date."""
    said = text.strip().lower().replace(",", " ")
    if m := re.fullmatch(r"(\d{4})-(\d{1,2})(?:-(\d{1,2}))?", said):
        return int(m.group(1)), int(m.group(2)), int(m.group(3)) if m.group(3) else None
    if m := re.fullmatch(r"(\d{1,2})/(?:(\d{1,2})/)?(\d{4})", said):
        return int(m.group(3)), int(m.group(1)), int(m.group(2)) if m.group(2) else None
    if m := re.fullmatch(r"([a-z]+)\.?\s+(\d{4})", said):
        month = _MONTHS.get(m.group(1))
        return (int(m.group(2)), month, None) if month else None
    if m := re.fullmatch(r"(\d{4})", said):
        return int(m.group(1)), None, None
    return None


def same_date(wanted: str, shown: str) -> bool:
    """Is the date the page shows the one meant? A part the wanted date leaves out (the day of
    "May 2027") is whatever the page filled in."""
    a, b = date_parts(wanted), date_parts(shown)
    if a is None or b is None:
        return " ".join(wanted.split()) == " ".join(shown.split())
    return all(x is None or y is None or x == y for x, y in zip(a, b, strict=True)) and (
        a[0] == b[0]
    )
