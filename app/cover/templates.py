"""The cover letter as a letter with blanks (roadmap 3.9).

Most of every letter is written once by the applicant, in their own words: the model never
writes a sentence of it. It fills a few short blanks - the sector, one concrete thing the company
has done that is worth respecting (optional), a product name - and code checks each one
(`prompts.check_slots`). Which projects to mention is decided by the kind of role (the resume the
job gets), and the tools to name by what the resume and the job text share.

**The sentences are personal data** - they say where the applicant has worked and what they did -
so they are not in this repository. They live in the applicant's private folder
(`cover-letter.yml`, next to `profile.yml`) and are read here, validated, at run time. What is in
the repository is the engine and `EXAMPLE_YAML`: a fictional applicant's file, the starting point
(`make cover a=--init-template`) and what the tests use.

Three kinds of company:

* ``domain`` - the business is a field where the work is critical because mistakes are costly or
  dangerous (space, defense, finance, health, energy ...): the letter is about that field.
* ``everyday`` - the company makes things people use every day (consumer products, retail, food,
  travel, home services): the letter is about building things people actually use.
* ``tech`` - the product is technology itself (developer tools, infrastructure, AI platforms,
  large software companies): the letter is about moving from applying technology to working on it.

A job picks its variant of each paragraph from its id, so a letter is the same every time it is
written but different companies do not all read the same.
"""

from __future__ import annotations

import re
import string
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

import yaml

from app.cover.letter import Letter

TEMPLATE_FILE = "cover-letter.yml"


class Family(StrEnum):
    DOMAIN = "domain"
    EVERYDAY = "everyday"
    TECH = "tech"


class Track(StrEnum):
    SDE = "sde"  # a software role
    ML = "ml"  # a machine learning / research / vision role


def track_for(resume_key: str) -> Track:
    """The kind of role, from the resume the job was given."""
    return Track.ML if resume_key in ("ml", "research", "cv") else Track.SDE


@dataclass(frozen=True)
class Slots:
    """The blanks, as the model filled them (and code checked them)."""

    family: Family
    respect: str = ""  # one thing the company has done ("reusable rockets"); empty: none found
    sector: str = ""  # the field, whatever the kind of company: "space", "education"
    product: str = ""  # tech: the company's named product or platform, if there is one
    skills: tuple[str, ...] = ()  # tools in both the resume and the job text (chosen by code)


# the sentence on why work in a field matters, unless the field has its own (`matters:`)
MATTERS = "Work in {sector} is critical, and it has to be done right the first time."


@dataclass(frozen=True)
class PastSector:
    """A field the applicant has already worked in, and where."""

    name: str
    pattern: re.Pattern[str]
    where: str  # "at Initech"
    matters: str = MATTERS  # ("critical" fits space; education is "crucial")


@dataclass(frozen=True)
class TemplateSet:
    version: str
    past: tuple[PastSector, ...]
    domain_new: tuple[str, ...]  # a field the applicant has not worked in
    domain_same: tuple[str, ...]  # one they have
    everyday: tuple[str, ...]
    tech: tuple[str, ...]
    fit: Mapping[Track, tuple[str, ...]]  # paragraph 2, by kind of role
    skills: tuple[str, ...]  # the sentence naming the shared tools
    close: tuple[str, ...]
    # the pieces the first paragraph is built from (see `compose`)
    # "What {employer} has done with {respect} is ..." (said only when there is a respect)
    respect_line: str = ""
    named_line: str = ""  # names the employer when there is no respect line
    # why the applicant would be good at the work, by kind of company: testing ideas (a field
    # where mistakes are costly), curiosity (education, consumer products), brainstorming new
    # ideas (technology itself)
    stress_line: str = ""
    curious_line: str = ""
    innovate_line: str = ""
    curious: re.Pattern[str] | None = None  # the sectors that get `curious_line` whatever the kind

    @property
    def voice(self) -> str:
        """All of the applicant's own sentences: a word in them is theirs, not a stock word."""
        parts = [*self.domain_new, *self.domain_same, *self.everyday, *self.tech, *self.skills]
        parts += [self.respect_line, self.named_line, self.stress_line, self.curious_line]
        parts += [self.innovate_line]
        parts += [*self.close, *(p.matters for p in self.past)]
        parts += [text for texts in self.fit.values() for text in texts]
        return "\n".join(parts)


class TemplateError(ValueError):
    """The template file is missing or wrong; the message says what to fix."""


# the blanks each kind of sentence may use
_ALLOWED: dict[str, frozenset[str]] = {
    "domain_new": frozenset({"employer", "respect_line", "named", "personal", "sector"}),
    "domain_same": frozenset(
        {"employer", "respect_line", "named", "personal", "sector", "past", "where", "matters"}
    ),
    "everyday": frozenset({"employer", "respect_line", "named", "personal", "sector"}),
    "tech": frozenset({"employer", "respect_line", "named", "personal", "sector", "where_tech"}),
    "fit": frozenset({"skills_sentence"}),
    "skills": frozenset({"skills", "are", "stack"}),
    "close": frozenset({"employer"}),
}
_REQUIRED: dict[str, frozenset[str]] = {
    "domain_new": frozenset({"respect_line", "named", "personal", "sector"}),
    "domain_same": frozenset({"respect_line", "named", "personal", "past"}),
    "everyday": frozenset({"respect_line", "named", "personal"}),
    "tech": frozenset({"respect_line", "named", "personal"}),
    "fit": frozenset({"skills_sentence"}),
    "skills": frozenset({"skills"}),
    "close": frozenset(),
}


def _variants(data: Mapping[str, Any], section: str, where: str) -> tuple[str, ...]:
    raw = data.get(section)
    if (
        not isinstance(raw, list)
        or not raw
        or not all(isinstance(s, str) and s.strip() for s in raw)
    ):
        raise TemplateError(f"{where}: needs a list of one or more sentences")
    for text in raw:
        names = {name for _, name, _, _ in string.Formatter().parse(text) if name}
        extra = names - _ALLOWED[section]
        missing = _REQUIRED[section] - names
        if extra:
            raise TemplateError(
                f"{where}: unknown blank {{{sorted(extra)[0]}}} (allowed: "
                f"{', '.join(sorted(_ALLOWED[section]))})"
            )
        if missing:
            raise TemplateError(f"{where}: every variant must have {{{sorted(missing)[0]}}}")
    return tuple(" ".join(text.split()) for text in raw)


def _line(data: Mapping[str, Any], key: str, allowed: set[str], required: set[str]) -> str:
    """One sentence of the file (not a list), with the blanks it may and must have."""
    raw = data.get(key)
    if not isinstance(raw, str) or not raw.strip():
        raise TemplateError(f"{key}: needs a sentence")
    names = {name for _, name, _, _ in string.Formatter().parse(raw) if name}
    if names - allowed:
        raise TemplateError(
            f"{key}: unknown blank {{{sorted(names - allowed)[0]}}} "
            f"(allowed: {', '.join(sorted(allowed)) or 'none'})"
        )
    if required - names:
        raise TemplateError(f"{key}: needs {{{sorted(required - names)[0]}}}")
    return " ".join(raw.split())


def parse_templates(data: object) -> TemplateSet:
    if not isinstance(data, dict):
        raise TemplateError("the file must be a YAML mapping")
    fit = data.get("fit")
    if not isinstance(fit, dict):
        raise TemplateError("fit: needs `sde:` and `ml:` lists of sentences")
    past: list[PastSector] = []
    for item in data.get("past_sectors") or []:
        try:
            pattern = re.compile(str(item["pattern"]), re.I)
            matters = str(item.get("matters") or MATTERS)
            if {n for _, n, _, _ in string.Formatter().parse(matters) if n} - {"sector"}:
                raise TemplateError("past_sectors: `matters` may only use {sector}")
            past.append(PastSector(str(item["name"]), pattern, str(item["where"]), matters))
        except (KeyError, TypeError, re.error) as exc:
            raise TemplateError(f"past_sectors: each needs name, pattern, where ({exc})") from exc
    sections = {
        name: _variants(data, name, name)
        for name in ("domain_new", "domain_same", "everyday", "tech", "skills", "close")
    }
    try:
        wanted = data.get("curious_sectors")
        curious = re.compile(str(wanted), re.I) if wanted else None
    except re.error as exc:
        raise TemplateError(f"curious_sectors: not a valid pattern ({exc})") from exc
    tracks = {}
    for track in Track:
        raw = fit.get(track.value)
        tracks[track] = _variants({"fit": raw}, "fit", f"fit.{track.value}")
    return TemplateSet(
        version=str(data.get("version") or "1"),
        past=tuple(past),
        domain_new=sections["domain_new"],
        domain_same=sections["domain_same"],
        everyday=sections["everyday"],
        tech=sections["tech"],
        fit=tracks,
        skills=sections["skills"],
        close=sections["close"],
        respect_line=_line(data, "respect_line", {"employer", "respect"}, {"employer", "respect"}),
        named_line=_line(data, "named_line", {"employer"}, {"employer"}),
        stress_line=_line(data, "stress_line", {"sector"}, set()),
        curious_line=_line(data, "curious_line", {"sector"}, set()),
        innovate_line=_line(data, "innovate_line", {"sector"}, set()),
        curious=curious,
    )


def load_templates(base_dir: Path) -> TemplateSet:
    """The applicant's template file from their private folder."""
    path = base_dir / TEMPLATE_FILE
    if not path.is_file():
        raise TemplateError(
            f"no {TEMPLATE_FILE} in {base_dir}: run `make cover a=--init-template` to start from "
            "the example, then put your own experience in it"
        )
    try:
        return parse_templates(yaml.safe_load(path.read_text(encoding="utf-8")))
    except yaml.YAMLError as exc:
        raise TemplateError(f"{TEMPLATE_FILE} is not valid YAML: {exc}") from exc


# A fictional applicant's file - nobody real. The starting point for a new one, and what the tests
# and the documentation use. The real one is in the private folder.
EXAMPLE_YAML = """\
version: "example.1"
past_sectors:
  - {name: energy, pattern: '\\b(energy|oil|gas|power|utilit\\w+|renewable\\w*|grid|solar)\\b',
     where: at Initech}
  - {name: education, pattern: '\\b(educat\\w+|edtech|school\\w*|teaching|universit\\w+)\\b',
     where: as a lecturer at Springfield College,
     matters: "Work in {sector} is crucial, and it has to be done well."}
curious_sectors: '\\b(educat\\w+|edtech|school\\w*|learning|teaching|universit\\w+)\\b'
respect_line: "What {employer} has done with {respect} is the kind of work I want to be part of."
named_line: "I would like to do that work at {employer}."
stress_line: >-
  I love stress testing ideas and working on things that actually matter, so I feel I would have
  a knack for this work.
curious_line: >-
  I am curious to learn and I love coming up with creative solutions, so I feel I would have a
  knack for this work.
innovate_line: >-
  I love to brainstorm new ideas and challenge the way things are done, so I feel I would have a
  knack for this work.
domain_new:
  - >-
    {respect_line} Work in {sector} is critical, and it has to be done right the first time.
    {personal} {named}
domain_same:
  - >-
    {respect_line} I have already worked in {past}, {where}, and I want to keep working in it.
    {matters} {personal} {named}
everyday:
  - "{respect_line} I love working on things that people actually use. {personal} {named}"
tech:
  - "{respect_line} {personal} {named}"
fit:
  sde:
    - >-
      At Initech I built a Java API that made report retrieval five times faster, and my entry in
      the company hackathon won third place. Since then I have won two more hackathons, which taught
      me to work in a team and ship something that works under pressure and tight time
      constraints.{skills_sentence}
  ml:
    - >-
      At Fixture Labs I worked on parameter-efficient fine-tuning of language models. I was able
      to cut the training time of models by 40 percent using adapters, and to retain 96 percent of
      the accuracy using LoRA with 90 times fewer parameters. I have also won three hackathons,
      building in teams against a deadline, which taught me to ship something that works under
      pressure and tight time constraints.{skills_sentence}
skills:
  - I have worked extensively with {skills}, so I can take ownership of projects quickly.
  - I have worked extensively with {skills}, and I can take ownership of projects quickly.
close:
  - >-
    Thank you for your time. I hope to hear from you soon, and I would be glad to discuss this
    role at {employer} further.
"""

EXAMPLE: TemplateSet = parse_templates(yaml.safe_load(EXAMPLE_YAML))

_LEGAL = re.compile(r",?\s+(inc|llc|ltd|corp|co|corporation|incorporated|limited)\.?$", re.I)
# what a job board adds to a company's name ("Tenstorrent University Jobs", "Acme Careers")
_BOARD = re.compile(
    r"\s+(university jobs|university recruiting|jobs|careers|recruiting|talent)$", re.I
)


def employer_name(name: str) -> str:
    """The company's name as a letter says it: no "Inc." or "Careers" at the end, no stray
    spaces."""
    name = _BOARD.sub("", _LEGAL.sub("", " ".join(name.split()))).strip()
    return _LEGAL.sub("", name).strip()


# words that make the part of a title before a colon a job, not an employer
JOB_WORDS = re.compile(
    r"engineer|intern|developer|scientist|manager|analyst|researcher|designer|architect|"
    r"associate|specialist|program|co-op|fellow|student",
    re.IGNORECASE,
)


def employer_in_title(title: str) -> str:
    """A posting under a program or a staffing page names its employer before a colon:
    "ProFound Therapeutics: AI/ML Engineering" - that employer, or "" when there is none."""
    head, colon, _ = title.partition(":")
    head = head.strip()
    return head if colon and 3 <= len(head) <= 60 and not JOB_WORDS.search(head) else ""


def role_name(title: str) -> str:
    """The role as a letter says it: no employer before a colon, no season or year in brackets,
    nothing after a long dash."""
    if employer_in_title(title):
        title = title.partition(":")[2].strip() or title
    short = re.sub(r"\s*\([^)]*\)", "", title)
    short = re.split(r"\s+[-–—]\s+", short)[0]
    return " ".join(short.split()).strip(" ,-") or title


def past_sector(sector: str, templates: TemplateSet) -> PastSector | None:
    """The field, if the sector is one the applicant has already worked in."""
    for item in templates.past:
        if item.pattern.search(sector):
            return item
    return None


def _list(items: tuple[str, ...]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def compose(
    slots: Slots, templates: TemplateSet, *, employer: str, track: Track, seed: int
) -> Letter:
    """The finished greeting and three paragraphs: the fixed sentences with the blanks filled."""
    employer = employer_name(employer)
    sector = slots.sector.strip().lower()
    where_tech = slots.product.strip() or employer
    respect = slots.respect.strip().rstrip(".")
    # one thing the company has done, said with respect - or, when the research found nothing
    # concrete, a sentence that only names the company (never a description of what it does)
    respect_line = (
        templates.respect_line.format(employer=employer, respect=respect) if respect else ""
    )
    named = "" if respect else templates.named_line.format(employer=employer)
    # energy and education come into a letter only for a company in that very field: then the
    # applicant has worked in it. Never as a general claim
    past = past_sector(sector, templates)
    if templates.curious is not None and templates.curious.search(sector):
        line = templates.curious_line  # education and the like: creative, not stress testing
    elif slots.family is Family.DOMAIN:
        line = templates.stress_line
    elif slots.family is Family.TECH:
        line = templates.innovate_line
    else:
        line = templates.curious_line
    personal = line.format(sector=sector)
    if past:
        variants = templates.domain_same
    elif slots.family is Family.DOMAIN:
        variants = templates.domain_new
    elif slots.family is Family.EVERYDAY:
        variants = templates.everyday
    else:
        variants = templates.tech
    p1 = variants[seed % len(variants)].format(
        employer=employer,
        respect_line=respect_line,
        named=named,
        personal=personal,
        sector=sector,
        past=past.name if past else "",
        where=past.where if past else "",
        matters=past.matters.format(sector=sector) if past else "",
        where_tech=where_tech,
    )
    chosen = slots.skills[:3]  # always three when the resume has them: two reads thin
    shared = templates.skills[seed % len(templates.skills)]
    skills = ""
    if chosen:
        many = len(chosen) > 1
        skills = " " + " ".join(
            shared.format(
                skills=_list(chosen),
                are="are" if many else "is",
                stack="this stack" if many else "it",
            ).split()
        )
    fit = templates.fit[track]
    p2 = fit[seed % len(fit)].format(skills_sentence=skills)
    p3 = templates.close[seed % len(templates.close)].format(employer=employer)
    return Letter(
        f"Dear {employer} Hiring Team,",
        (" ".join(p1.split()), " ".join(p2.split()), " ".join(p3.split())),
    )
