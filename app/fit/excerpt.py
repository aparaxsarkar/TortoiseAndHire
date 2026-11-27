"""The part of a posting worth sending to a model (roadmap 2.5, suggested 2026-11-27).

Choosing a resume, drafting answers and tailoring need the role: what the job
is, what you'd do, what's required, what's preferred. Benefits, pay, perks,
equal-opportunity text, work-authorization / clearance / export rules (the
eligibility gate reads those from the full text, 2.1), application logistics
and the company's "about us" don't help - they only cost tokens.

`relevant_excerpt(description)`:

1. Sections are found by their header lines (`skills.is_header`). A section
   under a *keep* header ("What you'll do", "Responsibilities", "About the
   role", "Basic / Preferred qualifications", "Nice to have", "Who you are")
   is kept; one under a *drop* header ("Benefits", "Compensation", "Pay
   range", "About us", "About OpenAI", "ITAR requirements", "Location",
   "Equal opportunity") is dropped. An unrecognised header continues the
   section it sits in - it's usually a sub-header. Text before the first
   header (the role summary, often) is kept.
2. Within what's kept, single sentences about pay, benefits, EEO,
   accommodation, sponsorship / authorization / clearance are removed.
3. If that leaves too little - under `MIN_SHARE` of the posting, or under
   `MIN_CHARS` - the headers were misread: the whole posting is used, minus
   the sentences in step 2.

The result says what it kept and dropped, so a person can check it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.fit.skills import is_header, segments

MIN_SHARE = 0.25
MIN_CHARS = 400

_KEEP = re.compile(
    r"what (?:you(?:'|’)?ll|you will|you'?d) (?:do|be doing|work on|own|build|bring|need)"
    r"|\bresponsibilit|\bduties\b|\bin this role\b|\byou will\b|\byou(?:'|’)?ll\b"
    r"|\babout (?:the |this )?(?:role|job|position|opportunity|team|work|you)\b"
    r"|^(?:the )?(?:role|opportunity|team|position|job)\b|\bjob (?:description|summary|duties)\b"
    r"|\b(?:role|position|job) (?:overview|summary|description)\b|^(?:overview|summary)\b"
    r"|\bqualifications?\b|\brequirements?\b|\bnice[\s-]to[\s-]haves?\b|\bbonus points\b"
    r"|\bpreferred\b|\bdesired\b|\bskills\b|\bexperience\b|\beducation\b|\bcertifications?\b"
    r"|\blooking for\b|\bwho you are\b|\babout you\b|\byou have\b|\byou bring\b|\bideal candidate\b"
    r"|\bthrive\b|\bneed to see\b|\btech(?:nology)? stack\b|\bday[\s-]to[\s-]day\b"
    r"|\bwhat we need\b",
    re.IGNORECASE,
)
# Checked first: "ITAR requirements", "Security clearance", "Language requirements"
# and "Benefits & perks" name a keep word but are not about the work.
_DROP = re.compile(
    r"\bbenefits?\b|\bperks?\b|\bcompensation\b|\bpay\b|\bsalary\b|\bwages?\b|\btotal rewards\b"
    r"|\bwhat (?:you(?:'|’)?ll|you will) get\b|\blove working\b|\byou(?:'|’)?ll love\b"
    r"|\bwhat we (?:can )?offer\b|\bwhy (?:join|work)\b|\blife at\b"
    r"|\bour (?:values|mission|story|culture)\b"
    r"|\bculture\b|^about (?!(?:the |this )?(?:role|job|position|opportunity|team|work|you)\b)"
    r"|\bwho we are\b|\bcompany\b|\blocation\b|\brelocation\b|\bshift\b|\btravel\b"
    r"|\bremote\b|\bhybrid\b"
    r"|\bclearance\b|\bitar\b|\bexport\b|\bvisa\b|\bsponsorship\b|\bcitizen|\bimmigration\b"
    r"|\bauthori[sz]ation\b|\bequal (?:employment )?opportunity\b|\beeo\b|\baffirmative action\b"
    r"|\baccommodations?\b|\bdrug[\s-]free\b|\bsafety sensitive\b|\bconflict of interest\b"
    r"|\bverify communications\b|\bstay connected\b|\boriginal posting\b|\bdate posted\b"
    r"|\bjob (?:family|level|posting title|details|id)\b|\bcountry\b|\brole type\b"
    r"|\badditional information\b|\btransparency\b|\bwhat you can expect\b|\bhow to apply\b"
    r"|\b(?:application|interview|hiring|recruiting) process\b|\bnext steps\b|\bprivacy\b"
    r"|\blanguage requirements?\b|\bphysical (?:requirements|demands)\b|\bdisclaimer\b|\bnotice\b",
    re.IGNORECASE,
)
_BOILERPLATE = re.compile(
    r"\bequal (?:employment )?opportunity\b|\bwithout regard to\b|\bregardless of (?:race|age|sex)"
    r"|\baffirmative action\b|\be-?verify\b|\breasonable accommodation"
    r"|\bdisability status\b|\b(?:individuals|persons?|people) with disabilities\b"
    r"|\bveteran status\b|\bwork authori[sz]ation\b|\bauthori[sz]ed to work\b"
    r"|\bsponsor(?:ship)?\b(?=.{0,60}\b(?:visas?|immigration|employment|work|h-?1b|status)\b)"
    r"|\b(?:visas?|immigration|h-?1b)\b.{0,40}\bsponsor"
    r"|\bcitizen(?:s|ship)?\b|\bpermanent resident\b|\bgreen card\b|\bexport control"
    r"|\bitar\b|\bsecurity clearance\b|\bclearance\b|\bsalary\b|\bcompensation\b"
    r"|\bpay (?:range|transparency|scale|rate)\b|\bbase pay\b|\$\s?\d|\b\d{2,3},\d{3}\b"
    r"|\bbenefits (?:include|package|program)|\b401\s?\(?k\)?|\bpaid time off\b|\bpto\b"
    r"|\bparental leave\b|\bhealth(?:care)? insurance\b|\bmedical, dental\b|\bdental\b"
    r"|\bstock options\b|\bequity (?:grant|package|award)|\bprivacy (?:notice|policy)\b"
    r"|\brecruit(?:ing|ment) (?:fraud|scams?)\b|\bbackground (?:check|investigation)\b"
    r"|\bdrug (?:test|screen)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Excerpt:
    text: str
    kept: tuple[str, ...]  # headers of the sections kept ("(intro)" for text before the first)
    dropped: tuple[str, ...]  # headers of the sections dropped
    sentences_removed: int  # boilerplate sentences taken out of kept sections
    original_chars: int
    fallback: bool = False  # the sections looked wrong; the whole posting minus boilerplate

    @property
    def share(self) -> float:
        return len(self.text) / self.original_chars if self.original_chars else 1.0


def _clean(header: str) -> str:
    return re.sub(r"\s+", " ", header.strip(" \t#*:-•")).strip()


_BULLET = re.compile(r"^\s*(?:[-–•*·▪●◦]|\d+[.)])\s")
_SMALL_WORDS = frozenset(
    {"a", "an", "and", "the", "of", "to", "for", "in", "on", "at", "&", "or", "with"}
)


def _section_header(line: str) -> bool:
    """A header line: what `is_header` finds, or a short Title-Case line in the section vocabulary.

    "Equal Opportunity", "ITAR Requirements", "Location" carry no colon and
    aren't shouted, so `is_header` alone misses them.
    """
    if is_header(line):
        return True
    if _BULLET.match(line):
        return False
    text = _clean(line)
    words = text.split()
    if not 0 < len(words) <= 6 or text.endswith((".", ",", ";")):
        return False
    big = [w for w in words if w.lower() not in _SMALL_WORDS]
    titled = sum(w[:1].isupper() for w in big) >= max(1, round(0.75 * len(big)))
    return titled and bool(_DROP.search(text) or _KEEP.search(text))


def _keep_header(header: str) -> bool | None:
    """True = keep, False = drop, None = not recognised (continue the current section)."""
    text = _clean(header)
    if _DROP.search(text):
        return False
    if _KEEP.search(text):
        return True
    return None


def _without_boilerplate(text: str) -> tuple[str, int]:
    """Drop the boilerplate sentences; keep everything else as written, line breaks included."""
    removed = 0
    out: list[str] = []
    last = 0
    for seg in segments(text):
        end = seg.start + len(seg.text)
        if _BOILERPLATE.search(seg.text):
            out.append(text[last : seg.start])
            removed += 1
            last = end
    out.append(text[last:])
    return "".join(out), removed


def _tidy(text: str) -> str:
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def relevant_excerpt(description: str | None) -> Excerpt:
    if not description or not description.strip():
        return Excerpt("", (), (), 0, 0)
    original = description
    kept_parts: list[str] = []
    kept: list[str] = []
    dropped: list[str] = []
    keeping, current = True, "(intro)"
    section: list[str] = []

    def close() -> None:
        body = "\n".join(section).strip()
        if body:
            if keeping:
                kept_parts.append(body)
                kept.append(current)
            else:
                dropped.append(current)

    for line in original.split("\n"):
        if _section_header(line):
            decision = _keep_header(line)
            if decision is not None:
                close()
                keeping, current, section = decision, _clean(line), []
        section.append(line)
    close()

    text, removed = _without_boilerplate("\n".join(kept_parts))
    text = _tidy(text)
    if len(text) < MIN_CHARS or len(text) < MIN_SHARE * len(original):
        whole, removed = _without_boilerplate(original)
        return Excerpt(
            _tidy(whole), ("(whole posting)",), (), removed, len(original), fallback=True
        )
    return Excerpt(text, tuple(kept), tuple(dropped), removed, len(original))
