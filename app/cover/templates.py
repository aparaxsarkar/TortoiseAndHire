"""The cover letter as a letter with blanks (roadmap 3.9).

Most of every letter is written once by the applicant, in their own words: the model never
writes a sentence of it. It fills a few short blanks - the sector, what the company does, a
product name - and code checks each one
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
    hook: str  # what the company does, after its name: "designs and builds satellites"
    sector: str = ""  # domain: "space", "finance"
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

    @property
    def voice(self) -> str:
        """All of the applicant's own sentences: a word in them is theirs, not a stock word."""
        parts = [*self.domain_new, *self.domain_same, *self.everyday, *self.tech, *self.skills]
        parts += [*self.close, *(p.matters for p in self.past)]
        parts += [text for texts in self.fit.values() for text in texts]
        return "\n".join(parts)


class TemplateError(ValueError):
    """The template file is missing or wrong; the message says what to fix."""


# the blanks each kind of sentence may use
_ALLOWED: dict[str, frozenset[str]] = {
    "domain_new": frozenset({"employer", "hook", "sector"}),
    "domain_same": frozenset({"employer", "hook", "sector", "past", "where", "matters"}),
    "everyday": frozenset({"employer", "hook"}),
    "tech": frozenset({"employer", "hook", "where_tech"}),
    "fit": frozenset({"skills_sentence"}),
    "skills": frozenset({"skills", "are", "stack"}),
    "close": frozenset({"employer"}),
}
_REQUIRED: dict[str, frozenset[str]] = {
    "domain_new": frozenset({"hook", "sector"}),
    "domain_same": frozenset({"hook", "past"}),
    "everyday": frozenset({"hook"}),
    "tech": frozenset({"hook"}),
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
domain_new:
  - >-
    {employer} {hook}. I have already worked in energy and in education, and I am looking for my
    next challenge, which happens to be {sector}. Work in {sector} is critical, and it has to be
    done right the first time. I love working on things that actually matter, and this is one of
    them.
  - >-
    Work in {sector} is critical, and it has to be done right the first time. I love working on
    things that actually matter, and this is one of them. {employer} {hook}, and after energy and
    education it is the next challenge I want.
domain_same:
  - >-
    {employer} {hook}. I have already worked in {past}, {where}, and I want to keep working in it.
    {matters} I love working on things that actually matter, and this is one of them.
  - >-
    {matters} I have already worked in {past}, {where}, and I love working on things that
    actually matter. {employer} {hook}, and I would like to be part of that.
everyday:
  - >-
    {employer} {hook}. I have already worked in energy and in education, and I am looking for my
    next challenge. I love working on things that people actually use, and this is one of them.
  - >-
    I love working on things that people actually use. I have already worked in energy and in
    education, and {employer} {hook}, which makes it the next challenge I want.
tech:
  - >-
    {employer} {hook}. My internships and hackathons have been the applied work, in energy, in
    education and in care. Now I want to work on the technology itself, and {where_tech} is where
    I would like to do that.
  - >-
    I have spent my internships and hackathons using technology to solve other people's problems,
    in energy, in education and in care. {employer} {hook}, and that is the technology I want to
    work on directly.
fit:
  sde:
    - >-
      At Initech I built a Java API that made report retrieval five times faster, and my entry in
      the company hackathon won third place. Since then I have won two more hackathons, so I know
      how to work in a team and ship something that runs by the deadline.{skills_sentence}
    - >-
      Three hackathon wins taught me to work in a team and to ship something that works by the
      deadline. At Initech I also built a Java API that made report retrieval five times
      faster.{skills_sentence}
  ml:
    - >-
      At Fixture Labs I worked on parameter-efficient fine-tuning of language models. I was able
      to cut the training time of models by 40 percent using adapters, and to retain 96 percent of
      the accuracy using LoRA with 90 times fewer parameters. I have also won three hackathons,
      building in teams against a deadline, which taught me to ship something that works under
      pressure and tight time constraints.{skills_sentence}
    - >-
      I have won three hackathons, each one a team building against a deadline. At Fixture Labs I
      then worked on fine-tuning language models efficiently. I was able to cut the training time
      of models by 40 percent using adapters, and to retain 96 percent of the accuracy using LoRA
      with 90 times fewer parameters.{skills_sentence}
skills:
  - I have worked extensively with {skills}, so I can take ownership of projects quickly.
  - I have worked extensively with {skills}, and I can take ownership of projects quickly.
close:
  - >-
    Thank you for your time. I hope to hear from you soon, and I would be glad to talk about the
    role.
  - >-
    Thank you for reading. I hope to hear back from you soon, and I would be glad to talk about
    the role at {employer}.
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


def role_name(title: str) -> str:
    """The role as a letter says it: no season or year in brackets, nothing after a long dash."""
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
    past: PastSector | None = None
    if slots.family is Family.DOMAIN:
        past = past_sector(sector, templates)
        variants = templates.domain_same if past else templates.domain_new
    elif slots.family is Family.EVERYDAY:
        variants = templates.everyday
    else:
        variants = templates.tech
    p1 = variants[seed % len(variants)].format(
        employer=employer,
        hook=slots.hook.strip().rstrip("."),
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
