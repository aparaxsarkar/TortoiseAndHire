"""The entries of Workday's My Experience step: work history and education (roadmap 3.8c).

Workday draws each job and each school as its own panel (`workExperience-<n>`,
`education-<n>`, each with the same field names). What goes into them is the profile, never
inferred: all of the jobs and the two most recent schools, most recent first - the same ones
the Greenhouse form gets. Pure: it says, for panel `n` of a section and one field of it, what to
write (best wording first) and where the answer came from; the page code writes it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.fillers.options import year_month
from app.profile.model import Education, Experience, Profile

WORK = "workExperience"
SCHOOL = "education"
WEBSITE = "webAddress"  # the "Websites" section: one URL a panel
JOBS = 3  # how many jobs go on a form: all of mine
SCHOOLS = 2  # how many schools: the two most recent


@dataclass(frozen=True)
class EntryAnswer:
    candidates: tuple[str, ...]  # the wording to write, best first (a list takes the first it has)
    source: str  # "profile:experience[0]" - never the value


def websites(profile: Profile) -> list[tuple[str, str]]:
    """The links that go into a "Websites" list, best first: my portfolio, my GitHub, my Google
    Scholar (the same links as the other ATSs; LinkedIn has its own box on these forms)."""
    mine = profile.links
    named = (("portfolio", mine.portfolio), ("github", mine.github),
             ("google_scholar", mine.google_scholar))  # fmt: skip
    return [(name, url) for name, url in named if url]


def wanted(section: str, profile: Profile) -> int:
    """How many panels of this section the form should hold."""
    if section == WEBSITE:
        return len(websites(profile))
    if section == WORK:
        return min(len(profile.experience), JOBS)
    if section == SCHOOL:
        return min(len(profile.education), SCHOOLS)
    return 0


def _month_year(text: str | None) -> str | None:
    when = year_month(text)
    if when is None or when[1] is None:
        return None
    return f"{when[1]:02d}/{when[0]}"


def _job(job: Experience, key: str, src: str) -> EntryAnswer | None:
    if key == "jobTitle":
        return EntryAnswer((job.title,), src)
    if key == "companyName":
        return EntryAnswer((job.company,), src)
    if key == "location":
        return EntryAnswer((job.location,), src) if job.location else None
    if key == "currentlyWorkHere":
        return EntryAnswer(("true",), src) if job.current or not job.end else None
    if key == "startDate":
        got = _month_year(job.start)
        return EntryAnswer((got,), src) if got else None
    if key == "endDate":
        got = None if job.current else _month_year(job.end)
        return EntryAnswer((got,), src) if got else None
    if key == "roleDescription":
        return (
            EntryAnswer(("\n".join(f"- {b}" for b in job.bullets),), src) if job.bullets else None
        )
    return None


_FILLER_WORDS = {"of", "in", "the", "degree", "and"}


def _initials(wordings: tuple[str, ...]) -> list[str]:
    """The short code a list may use for a degree - "Bachelor of Science" is "BS", "Master of
    Science" "MS" - for the wordings the profile already accepts, never invented."""
    out: list[str] = []
    for wording in wordings:
        words = [w for w in wording.replace("'", " ").split() if w.lower() not in _FILLER_WORDS]
        if len(words) >= 2 and words[0].lower().rstrip("s") in _LEVELS:
            code = "".join(w[0] for w in words).upper()
            if code not in out:
                out.append(code)
    return out


_LEVELS = {"bachelor", "master", "associate", "doctor"}

# the government's names for a field (the CIP list some employers draw their choices from)
_FORMAL = (
    (r"^computer science\b", ("Computer and Information Science",
                              "Computer and Information Sciences, General",
                              "Computer Science or Computer Engineering")),
    (r"\belectri|\belectronic", ("Electrical and Electronics Engineering",)),
)  # fmt: skip


def _formal_names(major: str) -> tuple[str, ...]:
    return tuple(
        name for pattern, names in _FORMAL if re.search(pattern, major.lower()) for name in names
    )


def _school(edu: Education, key: str, src: str) -> EntryAnswer | None:
    if key in ("schoolName", "school"):  # (a text box on some forms, a search list on others)
        # (a school the list does not have is the list's "Other" - Airbus says so on the page)
        other = edu.school_if_none or "Other"
        return EntryAnswer((edu.school, *edu.school_dropdown_labels, other), src)
    if key == "degree":
        first = edu.degree.lower().split(" ")[0] if edu.degree else ""
        stems = [first, first + "s", first + "'s"] if first else []
        named = (*edu.degree_dropdown_labels, edu.degree)
        return EntryAnswer((*named, *_initials(named), *stems), src)
    if key == "fieldOfStudy":
        return EntryAnswer((*edu.major_dropdown_labels, edu.major, *_formal_names(edu.major)), src)
    if key == "gradeAverage":
        gpa = edu.gpa_4_scale or edu.gpa
        return EntryAnswer((str(gpa),), src) if gpa else None
    if key in ("firstYearAttended", "lastYearAttended"):
        when = year_month(edu.start if key == "firstYearAttended" else edu.end)
        return EntryAnswer((str(when[0]),), src) if when else None
    return None


def entry_answer(section: str, n: int, key: str, profile: Profile) -> EntryAnswer | None:
    """What goes into field `key` of panel `n` of `section`, or None (nothing to say)."""
    if section == WEBSITE:
        links = websites(profile)
        if key == "url" and n < len(links):
            name, url = links[n]
            return EntryAnswer((url,), f"profile:links.{name}")
        return None
    if section == WORK and n < len(profile.experience):
        return _job(profile.experience[n], key, f"profile:experience[{n}]")
    if section == SCHOOL and n < len(profile.education):
        return _school(profile.education[n], key, f"profile:education[{n}]")
    return None
