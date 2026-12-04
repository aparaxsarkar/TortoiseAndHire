"""What an Ashby application's Education History asks for (roadmap 3.5).

Ashby's question list names the field (`_systemfield_education_history`) but not what is in
it: the page draws one entry per school - a school search, a degree, a field of study, start
and end month / year, "still a student" - with a "+ Add Education" button for more. The
profile's two most recent schools become `Extra`s, each marked as belonging to entry `n`
(the page's n-th entry block), written verbatim; a form that leaves out a box (many ask only
for school and degree) is skipped for that box, not failed.

Pure: profile in, fields out.
"""

from __future__ import annotations

from dataclasses import replace

from app.fillers.greenhouse import Extra
from app.fillers.options import month_name, year_month
from app.profile.model import Profile

SCHOOLS = 2  # the two most recent: master's and bachelor's
ENTRY = ".ashby-application-form-input-education-entry"
ADD_SCHOOL = ".ashby-application-form-input-education-add"
DEGREE, MAJOR, CURRENT = '[id$="-degree"]', '[id$="-major"]', '[id$="-isCurrent"]'


def entry_selector(n: int, inner: str) -> str:
    return f"{ENTRY} >> nth={n} >> {inner}"


def _search_text(school: str) -> str:
    return school.split(",")[0].split(" - ")[0]


def education_fields(profile: Profile) -> list[tuple[str, Extra]]:
    """(selector, field) for each box of the entries, in form order."""
    out: list[tuple[str, Extra]] = []
    for n, edu in enumerate(profile.education[:SCHOOLS]):
        src = f"profile:education[{n}]"
        schools = [*edu.school_dropdown_labels, edu.school]
        entry = [
            (
                entry_selector(n, "input[role=combobox]"),
                Extra(
                    f"school-{n}",
                    "School",
                    "combobox",
                    src,
                    schools[0],
                    tuple(schools[1:]),
                    search=_search_text(schools[0]),
                    searches=tuple(
                        dict.fromkeys(
                            s
                            for s in map(_search_text, schools[1:])
                            if s != _search_text(schools[0])
                        )
                    ),
                ),
            ),
            (entry_selector(n, DEGREE), Extra(f"degree-{n}", "Degree", "text", src, edu.degree)),
            (
                entry_selector(n, MAJOR),
                Extra(f"major-{n}", "Field of study", "text", src, edu.major),
            ),
        ]
        for i, (label, when) in enumerate((("Start", edu.start), ("End", edu.end))):
            ym = year_month(when)
            if ym is None or (label == "End" and edu.end_is_expected):
                continue
            year, month = ym
            if month:
                entry.append(
                    (
                        entry_selector(n, f"select >> nth={2 * i}"),
                        Extra(
                            f"{label.lower()}-month-{n}",
                            f"{label} month",
                            "select",
                            src,
                            month_name(month),
                        ),
                    )
                )
            entry.append(
                (
                    entry_selector(n, f"select >> nth={2 * i + 1}"),
                    Extra(f"{label.lower()}-year-{n}", f"{label} year", "select", src, str(year)),
                )
            )
        if edu.end_is_expected:  # still studying: "Still student?" rather than an end date
            entry.append(
                (
                    entry_selector(n, CURRENT),
                    Extra(f"current-{n}", "Still a student", "checkbox", src, "true"),
                )
            )
        for selector, extra in entry:
            first = selector.replace(f"nth={n}", "nth=0", 1) if n else ""
            out.append((selector, replace(extra, reveal=ADD_SCHOOL if n else "", base=first)))
    return out
