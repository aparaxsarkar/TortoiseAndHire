"""Pick the resume for a posting from its title and description (roadmap 2.2).

`choose(title, description)` is deterministic and always says why:

1. **The title names an area** -> the highest-tier title word wins
   (`signals.Tier`): "Machine Learning Engineer, 3D Perception" -> cv,
   "Research Scientist, Robot Learning" -> research, "Software Engineer, Backend" ->
   sde. The description is not consulted - except for two titles it can mislead
   (changed 2026-12-02 against 72 titles I labelled by hand): "research engineer"
   means research only if the description says "research" at least `RESEARCH_MIN`
   times and doesn't read like engineering for researchers - "researchers" at least
   `RESEARCHERS_SERVED` times, or `SHIPPING_MIN` mentions of shipping / production
   work, drop it (else the other title words and the description decide) - and a vision word
   in a title that also says "software" ("Software Engineer, Perception") gives sde
   unless the description has `VISION_STRONG_MIN` strong vision groups. A research
   role whose title says "vision" or "3D" goes to `cv` - the CV Research resume - when
   the description has `RESEARCH_VISION_STRONG_MIN` strong vision group(s).
2. **The title is generic** ("Software Engineer", "Member of Technical
   Staff", "Software Engineering Intern") -> the description decides, but only
   when one area is clearly the work: at least `DESCRIPTION_MIN` keyword groups
   of ml, cv or research, at least one of them *strong* (a tool or technique,
   not just the topic), and at least as many of them as of sde. A company blurb
   names topics, not techniques, so on its own it doesn't switch the resume.
3. **Otherwise** -> sde, the default.

The description is the weakest evidence here. Read by hand over the 8,724
stored jobs (2026-11-27), about one description-based pick in eight is wrong
and one in four debatable - usually a technique named in a nice-to-have list or
in a list of the company's problems - so it always has sde on its shortlist.

Every `Choice` also carries a `shortlist` - the pick, then the next resumes with
evidence for them, with sde (the general resume) always on it. A later step
(an LLM acting as the ATS) can score just those against the posting; until
then, and whenever that judge is unavailable, the deterministic pick stands.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from enum import StrEnum

from app.profile.model import RESUME_KEYS, ResumeKey
from app.resume_choice.signals import (
    Signal,
    Tier,
    Where,
    description_signals,
    has_software_role,
    research_mentions,
    researcher_mentions,
    ship_mentions,
    title_signals,
)

# Bump when a signal or the decision changes; stored next to every result.
# .a: a research engineer and a "software ... vision" title go by the JD; .b: + engineering gates,
# + a research role in vision goes to the CV Research resume
RULES_VERSION = "2026-12-02.b"

DEFAULT: ResumeKey = "sde"
# Keyword groups an ml / cv / research description needs to switch a generic title.
DESCRIPTION_MIN = 3
# Groups that put a resume on the shortlist when the title doesn't name it.
SHORTLIST_MIN = 2
SHORTLIST_SIZE = 3
# A "research engineer" title means research only if the description says "research" this often.
RESEARCH_MIN = 3
# ... and not when it reads like engineering for researchers: "researchers" (the customers) this
# often, or this many mentions of shipping / production work, make it an engineering role.
RESEARCHERS_SERVED = 4
SHIPPING_MIN = 4
# A research role whose title says vision / 3D goes to the `cv` resume (my CV Research resume) when
# the description has at least this many *strong* vision groups (techniques, calibration).
RESEARCH_VISION_STRONG_MIN = 1
# A vision word in a title that also says "software" gives sde unless at least this many
# *strong* vision groups (techniques, calibration) are in the description.
VISION_STRONG_MIN = 2
# The title rules that are about seeing (not robotics / autonomy / graphics).
_VISION_NAMES = {
    "vision",
    "perception",
    "imaging",
    "3D / mapping",
    "sensors",
    "video understanding",
}


class Basis(StrEnum):
    TITLE = "title"  # the title names the area
    DESCRIPTION = "description"  # generic title; the description is clearly one area
    DEFAULT = "default"  # nothing decisive -> sde
    SOFTWARE_ROLE = "software role"  # a vision word in a software-titled role -> sde


@dataclass(frozen=True)
class Choice:
    resume: ResumeKey
    basis: Basis
    signals: tuple[Signal, ...]
    shortlist: tuple[ResumeKey, ...]  # the pick first, then the runners-up
    rules_version: str = RULES_VERSION
    note: str = ""  # why the description overrode or confirmed the title, when it did

    def matched(self, where: Where) -> tuple[Signal, ...]:
        return tuple(s for s in self.signals if s.where is where)

    def description_groups(self) -> Counter[ResumeKey]:
        return Counter(s.track for s in self.matched(Where.DESCRIPTION))

    @property
    def reason(self) -> str:
        """One line a person can check, e.g. `title "Perception" (perception) -> cv`."""
        text = self._reason()
        return f"{text}; {self.note}" if self.note else text

    def _reason(self) -> str:
        groups = self.description_groups()
        if self.basis is Basis.TITLE:
            winner = next(s for s in self.matched(Where.TITLE) if s.track == self.resume)
            text = f'title "{winner.quote}" ({winner.name}) -> {self.resume}'
            beaten = [s for s in self.matched(Where.TITLE) if s.track != self.resume]
            if beaten:
                text += "; outranks " + ", ".join(f'"{s.quote}" ({s.track})' for s in beaten)
            return text
        if self.basis is Basis.DESCRIPTION:
            names = ", ".join(
                s.name for s in self.matched(Where.DESCRIPTION) if s.track == self.resume
            )
            return (
                f"generic title; description: {names} "
                f"({groups[self.resume]} {self.resume} vs {groups['sde']} sde) -> {self.resume}"
            )
        if self.basis is Basis.SOFTWARE_ROLE:
            topic = ", ".join(f'"{s.quote}"' for s in self.matched(Where.TITLE))
            return f"title is a software role with a vision topic ({topic}) -> {self.resume}"
        counts = ", ".join(f"{key} {groups[key]}" for key in RESUME_KEYS)
        return f"generic title; description not decisive ({counts}) -> {DEFAULT} (default)"


def _title_tiers(signals: list[Signal]) -> dict[ResumeKey, Tier]:
    tiers: dict[ResumeKey, Tier] = {}
    for signal in signals:
        assert signal.tier is not None  # title signals always carry one
        tiers[signal.track] = max(tiers.get(signal.track, signal.tier), signal.tier)
    return tiers


def _shortlist(
    resume: ResumeKey, tiers: dict[ResumeKey, Tier], groups: Counter[ResumeKey]
) -> tuple[ResumeKey, ...]:
    others = [
        key
        for key in RESUME_KEYS
        if key != resume and (key in tiers or groups[key] >= SHORTLIST_MIN)
    ]
    others.sort(key=lambda key: (tiers.get(key, 0), groups[key]), reverse=True)
    ranked = [resume, *others][:SHORTLIST_SIZE]
    if DEFAULT not in ranked:  # the general resume is always worth weighing
        ranked = [*ranked[: SHORTLIST_SIZE - 1], DEFAULT]
    return tuple(ranked)


def choose(title: str, description: str | None) -> Choice:
    found_title = title_signals(title)
    found_description = description_signals(description)
    tiers = _title_tiers(found_title)
    groups = Counter(s.track for s in found_description)
    mentions = research_mentions(description)
    note = ""

    # A "research engineer" title is research only when the description reads like research;
    # otherwise the title is a weak hint and the other title words and the description decide.
    if tiers.get("research") == Tier.RESEARCH_ENGINEER:
        served = researcher_mentions(description)
        shipping = ship_mentions(description)
        if mentions < RESEARCH_MIN:
            del tiers["research"]
            note = (
                f'"research engineer" in the title but "research" appears only {mentions} '
                "time(s) in the description"
            )
        elif served >= RESEARCHERS_SERVED or shipping >= SHIPPING_MIN:
            del tiers["research"]
            why = (
                f'"researchers" {served} times - they are the customers'
                if served >= RESEARCHERS_SERVED
                else f"{shipping} mentions of shipping / production work"
            )
            note = f'"research engineer" in the title but the work reads like engineering: {why}'
        else:
            note = f'"research" appears {mentions} times in the description'

    resume: ResumeKey
    if tiers:
        # One tier belongs to one track, so the highest tier names one resume.
        resume = max(RESUME_KEYS, key=lambda key: tiers.get(key, 0))
        basis = Basis.TITLE
    else:
        strong = {s.track for s in found_description if s.strong}
        best = max((key for key in RESUME_KEYS if key != DEFAULT), key=lambda key: groups[key])
        if groups[best] >= DESCRIPTION_MIN and best in strong and groups[best] >= groups[DEFAULT]:
            resume, basis = best, Basis.DESCRIPTION
        else:
            resume, basis = DEFAULT, Basis.DEFAULT

    # A vision word in a title that also says "software" ("Software Engineer, Perception") is a
    # software role unless the description is strongly vision work.
    if basis is Basis.TITLE and resume == "cv" and max(tiers.values()) == Tier.CV_TOPIC:
        seeing = all(s.name in _VISION_NAMES for s in found_title if s.track == "cv")
        strong_cv = sum(1 for s in found_description if s.track == "cv" and s.strong)
        if seeing and has_software_role(title) and strong_cv < VISION_STRONG_MIN:
            resume, basis = DEFAULT, Basis.SOFTWARE_ROLE
            note = (
                f"{strong_cv} strong vision group(s) in the description, {VISION_STRONG_MIN} needed"
            )

    # A research role in computer vision ("Research Scientist - 3D Vision") is for the CV Research
    # resume, not the general research one - when the description is about vision techniques.
    if basis is Basis.TITLE and resume == "research":
        vision_words = [
            s for s in found_title if s.track == "cv" and s.name in ("vision", "3D / mapping")
        ]
        strong_cv = sum(1 for s in found_description if s.track == "cv" and s.strong)
        if vision_words and strong_cv >= RESEARCH_VISION_STRONG_MIN:
            resume = "cv"
            note = (
                f'research role in vision (title "{vision_words[0].quote}"; {strong_cv} strong '
                "vision group(s) in the description) -> the CV Research resume"
            )

    evidence = Counter(groups)
    if mentions >= RESEARCH_MIN:  # a research-like description puts research on the shortlist
        evidence["research"] = max(evidence["research"], SHORTLIST_MIN)
    return Choice(
        resume=resume,
        basis=basis,
        signals=(*found_title, *found_description),
        shortlist=_shortlist(resume, tiers, evidence),
        note=note,
    )
