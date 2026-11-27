"""Find work-eligibility requirements in a job description (roadmap 2.1).

Deterministic: regular expressions over sentences, tuned on the descriptions
of ~7,000 real postings. Each mention carries the sentence it came from,
verbatim, so a person can check every decision.

What is deliberately *not* a requirement:

- equal-opportunity boilerplate ("without regard to ... citizenship status"),
  I-9 / E-Verify notices;
- conditional statements ("certain positions require ...", "may require ...");
- export-control text that offers an alternative ("... or be eligible to
  obtain the required authorizations") - the company *can* apply for a
  license, so it's recorded as `EXPORT_LICENSE`, which never blocks;
- clearances that are "preferred" / "a plus";
- explanations of who can get a clearance ("only US citizens are eligible for
  a security clearance") - the clearance requirement itself is caught on its own;
- rules for other countries ("For Canada roles: ...").
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum


class Family(StrEnum):
    CITIZENSHIP = "citizenship"  # US citizens only
    US_PERSON = "us_person"  # citizen, permanent resident, refugee or asylee (ITAR / EAR)
    EXPORT_LICENSE = "export_license"  # US person, or someone the company gets a license for
    CLEARANCE_ACTIVE = "clearance_active"  # must already hold a clearance
    CLEARANCE_OBTAINABLE = "clearance_obtainable"  # must be able to get one
    NO_SPONSORSHIP = "no_sponsorship"  # the employer won't sponsor a work visa
    SPONSORSHIP_OFFERED = "sponsorship_offered"  # the employer says it sponsors


@dataclass(frozen=True)
class Mention:
    family: Family
    quote: str  # the sentence, verbatim (whitespace collapsed)


def _rx(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


# "US" must be upper case - "us" is a pronoun ("join us").
_US = r"(?:(?-i:U\.?\s?S\.?(?:A\.?)?)|united\s+states(?:\s+of\s+america)?)"

# --- sentences ----------------------------------------------------------------

# Dots inside "U.S.", "e.g.", "8 U.S.C." must not end a sentence.
_ABBREVIATION = re.compile(r"\b(?:[A-Za-z]\.){2,}")
_HIDDEN_DOT = "\x00"
_INVISIBLE = re.compile(r"[​‌‍⁠﻿]")
_BREAK = re.compile(r"(?<=[.!?;])\s+|\s*\n\s*|\s+[•▪●◦]\s+|\s+[-–]\s+(?=[A-Z])")
_LABEL_MAX = 80  # "Security Clearance:" / "Is role eligible for Immigration Sponsorship?"
_MAX_QUOTE = 500


def sentences(text: str) -> list[str]:
    """Split into sentences; a short "Label:" line is joined with the line after it."""
    hidden = _ABBREVIATION.sub(
        lambda m: m.group(0).replace(".", _HIDDEN_DOT), _INVISIBLE.sub(" ", text)
    )
    parts = []
    for raw in _BREAK.split(hidden):
        part = re.sub(r"\s+", " ", raw.replace(_HIDDEN_DOT, ".")).strip(" \t-–•*")
        if part:
            parts.append(part)
    out: list[str] = []
    i = 0
    while i < len(parts):
        part = parts[i]
        if part.endswith((":", "?")) and len(part) <= _LABEL_MAX and i + 1 < len(parts):
            part = f"{part} {parts[i + 1]}"
            i += 1
        out.append(part[:_MAX_QUOTE])
        i += 1
    return out


# --- what rules a sentence out --------------------------------------------------

_EEO = _rx(
    r"without\s+regard|regardless\s+of|discriminat|equal\s+(?:employment\s+)?opportunit"
    r"|on\s+the\s+basis\s+of|protected\s+(?:veteran|characteristic|class|status)"
    r"|fair\s+employment|national\s+origin|e-?verify|\bI-9\b"
    r"|citizenship\s+and\s+immigration\s+services"
)
_CONDITIONAL = _rx(
    r"\b(?:certain|some|specific|select)\s+(?:[\w&/-]+\s+){0,4}?"
    r"(?:positions|roles|jobs|programs|projects|contracts|job\s+profiles)"
    r"|\bpositions\s+(?:that|which|with|requiring)\b|\bcleared\s+roles"
    r"|\bmay\s+(?:also\s+)?(?:be\s+)?(?:a\s+)?(?:requir|expected|need)|\bmight\s+requir"
    rf"|\bif\s+(?:the|this|a|your)\s+(?:position|role|job)(?!\s+is\s+based\s+in\s+(?:the\s+)?{_US})"
    r"|\b(?:where|if)\s+(?:required|applicable)|\bfor\s+(?:all\s+)?(?:positions|roles)\b"
    r"|depending\s+on|based\s+on\s+(?:project|program|assignment)"
)
_OTHER_COUNTRY = _rx(
    r"\bcanad|\bU\.?K\.?\s+(?:roles|regulations|security)|united\s+kingdom|australia|germany"
)
_NOT_REQUIRED = _rx(
    r"\bnot\s+(?:be\s+)?(?:required|necessary|needed|a\s+requirement)\b"
    r"|\b(?:is|are)\s+not\s+(?:\w+\s+){0,2}?(?:required|necessary|needed)\b"
    r"|\bdoes\s+not\s+require\b|\bnot\s+(?:need|have)\s+to\s+be\b|\bno\s+(?:\w+\s+){0,2}required\b"
)
_PREFERRED = _rx(
    r"prefer|\ba\s+plus\b|\bbonus\b|nice\s+to\s+have|desir(?:ed|able)|advantage|helpful|\bideal"
)
_REQUIRED = _rx(
    r"\b(?:must|required|requires?|requirement|mandatory|necessary|only|need(?:s|ed)?\s+to\s+be"
    r"|eligible\s+to\s+(?:apply|be\s+considered))\b"
)
_HEADER_ONLY = re.compile(r"[:?]$")

# --- citizenship and "US person" (export control) -------------------------------

_CITIZEN = _rx(rf"{_US}\s+citizen(?:ship|s)?\b|\bcitizen(?:ship|s)?\s+of\s+the\s+{_US}")
_PERSON = _rx(
    rf"{_US}\s+persons?\b|permanent\s+residen|green[\s-]*card|\bLPR\b|refugee|asylee"
    r"|protected\s+individual|(?:,|\bor)\s+(?:a\s+)?(?:lawful\s+)?resident\b"
)
_LICENSE_ALTERNATIVE = _rx(
    r"licen[cs]|export\s+authori[sz]ation|(?:obtain|secure)\s+(?:the\s+)?(?:required\s+"
    r"|necessary\s+)?"
    r"(?:government\s+)?authori[sz]ations?|deemed\s+export"
)
_WITHOUT_LICENSE = _rx(r"without\s+(?:an?\s+)?(?:export\s+)?licen[cs]")
# "Only US citizens are eligible for a security clearance" explains; it doesn't add a rule.
_EXPLAINS_CLEARANCE = _rx(
    r"citizens\s+(?:are|may|can)\b[^.]{0,30}?\b(?:eligible|granted)"
    r"|clearances?\s+(?:may|can)\s+only\s+be\s+granted|may\s+not\s+be\s+eligible"
    r"|adjudicat"
)
_STATES_CITIZENSHIP_RULE = _rx(
    rf"citizenship\s+(?:is\s+|status\s+is\s+)?(?:required|mandatory)"
    rf"|\bmust\s+be\s+(?:a\s+)?{_US}\s+citizen"
)

# --- security clearance -----------------------------------------------------------

_CLEARANCE = _rx(
    r"(?:(?:top[\s-]+)?secret|\bTS(?:/SCI)?|\bSCI|security|government|federal|\bDoD|\bDOE"
    r"|public[\s-]+trust|\bQ|active|current|interim|necessary|required|appropriate)"
    r"[\s/-]+(?:[\w.]+[\s/-]+)?clearances?\b"
)
_CLEARANCE_LABEL = _rx(r"\bclearance\b[^:?]{0,40}[:?]\s*(?P<value>.+)$")
_NO_VALUE = _rx(r"^(?:none|no|n/?a|not\s+(?:required|applicable)|no\s+clearance)\b")
_CLEARED_VALUE = _rx(
    r"^(?:yes|active|current|interim|fully\s+cleared|(?:top\s+)?secret|TS|SCI|\bQ\b|DoD|DOE"
    r"|public\s+trust)"
)
_OBTAIN = _rx(
    r"\b(?:obtain|obtaining|be\s+granted|acquire|secure|eligib(?:le|ility)|ability\s+to\s+get"
    r"|able\s+to\s+get|willing(?:ness)?\s+to\s+(?:undergo|apply)|post-start|investigation)\b"
)
_HOLDS = _rx(
    r"\b(?:active|current|existing)\s+(?:[\w/.-]+\s+){0,5}?clearance"
    r"|\b(?:hold|holds|possess|possesses)\s+(?:[\w/.-]+\s+){0,6}?clearance"
)
_HOLD = _rx(
    r"\b(?:active|current|existing|hold|holds|holding|possess|possession|maintain|in\s+place"
    r"|already\s+have|must\s+have)\b|clearance\s+(?:is\s+)?required|required\s+clearance"
)
# A list item that is nothing but a clearance:
# "Secret clearance", "TS/SCI clearance with a polygraph".
_BARE_CLEARANCE = _rx(
    r"^(?:an?\s+)?(?:active\s+)?(?:(?:top[\s-]+)?secret|TS(?:/SCI)?|SCI|DoD|DOE"
    r"|Q)\b[^.;]{0,60}?clearance"
)
_BARE_MAX = 80
_OR_OBTAIN = _rx(r"\bor\s+(?:the\s+)?(?:ability|be\s+able|able|eligib\w*)\b")
_CLEARANCE_NOISE = _rx(r"differential|opportunity|considered\s+active|will\s+receive|compensation")

# --- visa sponsorship ---------------------------------------------------------------

_VISA = _rx(
    r"visa|immigra|H-?1-?B|work\s+authori[sz]|employment\s+authori[sz]|authori[sz]ed\s+to\s+work"
    r"|work\s+permit|\bOPT\b|\bCPT\b|\bTN\b|green\s+card|sponsorship"
)
_EXPORT = _rx(r"\bexport\b")
_SPONSOR_NOISE = _rx(
    r"every\s+(?:role|candidate|position)|all\s+(?:roles|positions|candidates)"
    r"|case[\s-]+by[\s-]+case"
    r"|details|information\s+(?:was|were)|may\s+but"
)
_NO_SPONSOR = _rx(
    r"(?:\b(?:will|do|does|can|could|are|is|be)\s+(?:not|unable\s+to|not\s+able\s+to)|\bcannot"
    r"|\b(?:won|can|don|doesn|aren|isn)['’]t|\bunable\s+to|\bnot\s+able\s+to"
    r"|\bnot\s+in\s+a\s+position\s+to"
    r"|\bnot\s+intend\s+to)"
    r"\s+(?:[\w/-]+[\s,]+){0,4}?(?:sponsor|support|provide|offer|consider)"
    r"|sponsorship\s+(?:[\w,()/-]+\s+){0,12}?(?:is|are|will\s+be)\s+(?:not|n['’]t)\s+"
    r"(?:\w+\s+)?(?:available|offered|provided|possible|supported)"
    r"|sponsorship\s+(?:\w+\s+){0,3}?not\s+(?:available|offered|provided)"
    r"|\b(?:not\s+(?:be\s+)?(?:eligible\s+for|offering|offered|provide|providing)"
    r"|ineligible\s+for)\b"
    r"[\w,\s/.-]{0,60}?sponsorship"
    r"|\bno\s+(?:[\w/-]+[\s,]+){0,6}?sponsorship\b"
    r"|without\s+(?:the\s+need\s+for\s+|requiring\s+|needing\s+"
    r"|any\s+)?(?:[\w-]+\s+){0,4}?sponsorship"
    r"|(?:does\s+not|doesn['’]t|not|never|will\s+not)\s+(?:now\s+or\s+in\s+the\s+future\s+)?"
    r"(?:require|need)\s+(?:\w+\s+){0,3}?sponsorship"
    r"|(?:do|should)\s+not\s+apply\b.{0,80}?sponsor"
    r"|requir\w*\s+(?:\w+\s+){0,2}?sponsorship.{0,60}?(?:not|n['’]t)\s+(?:be\s+)?(?:eligible"
    r"|considered)"
    r"|sponsorship(?:\s+available)?\s*[:?]\s*(?:no|none|not\s+available)\b"
)
_SPONSORS = _rx(
    r"\b(?:we|will|do|does|can|may|company|happy\s+to|able\s+to|willing\s+to|consider|open\s+to)\s+"
    r"(?:\w+\s+){0,2}?sponsor(?:s|ing)?\b"
    r"|\bsponsor(?:s|ing)?\s+(?:[\w-]+\s+){0,4}?(?:H-?1-?B|TN|visas?|work\s+authori|O-?1|E-?3)"
    r"|sponsorship\s+(?:is\s+)?(?:available|offered|provided)|(?:eligible\s+for"
    r"|offer)\s+(?:\w+\s+){0,2}sponsorship"
    r"|support\s+available|take\s+over\s+sponsorship|transfer\s+(?:of\s+)?(?:your\s+)?(?:H-?1-?B"
    r"|visa)"
    r"|sponsorship(?:\s+available)?\s*[:?]\s*yes\b"
)
_NEGATION = _rx(r"\bnot\b|n['’]t\b|\bcannot\b|\bunable\b|\bno\b|\bineligible\b")
_VISA_STRICT = _rx(
    r"visa|immigra|H-?1-?B|work\s+authori[sz]|employment\s+authori[sz]|green\s+card|\bOPT\b"
)


# --- classification --------------------------------------------------------------------


_LEADING_LABEL = re.compile(rf"^[^:]{{1,{_LABEL_MAX}}}:\s+")


def _citizenship_family(sentence: str) -> Family | None:
    # "U.S. Citizen, U.S. Person, or Immigration Status Requirements: <the rule>" - the
    # label names the topic; only the rule after it says what's required.
    s = _LEADING_LABEL.sub("", sentence, count=1)
    if not _CITIZEN.search(s) and not _PERSON.search(s):
        return None
    if (
        _EEO.search(s)
        or _CONDITIONAL.search(s)
        or _NOT_REQUIRED.search(s)
        or _OTHER_COUNTRY.search(s)
    ):
        return None
    if _HEADER_ONLY.search(s) or not _REQUIRED.search(s):
        return None
    if _PERSON.search(s):
        if _LICENSE_ALTERNATIVE.search(s) and not _WITHOUT_LICENSE.search(s):
            return Family.EXPORT_LICENSE
        return Family.US_PERSON
    if _EXPLAINS_CLEARANCE.search(s) and not _STATES_CITIZENSHIP_RULE.search(s):
        return None
    return Family.CITIZENSHIP


_NONE = "none"  # the posting says no clearance is needed


def _clearance_from_label(s: str) -> Family | str | None:
    """ "Clearance: <value>" - a family, `_NONE` for "None"/"No", or None if no such label."""
    label = _CLEARANCE_LABEL.search(s)
    if label is None:
        return None
    value = label.group("value").strip()
    if _NO_VALUE.match(value):
        return _NONE
    if _OBTAIN.search(s):
        return Family.CLEARANCE_OBTAINABLE
    if _CLEARED_VALUE.match(value):
        return Family.CLEARANCE_ACTIVE
    return None


def _clearance_family(s: str) -> Family | None:
    if _CONDITIONAL.search(s) or _PREFERRED.search(s) or _OTHER_COUNTRY.search(s):
        return None
    if _EXPLAINS_CLEARANCE.search(s) or _CLEARANCE_NOISE.search(s):
        return None
    labelled = _clearance_from_label(s)
    if labelled == _NONE:
        return None
    if isinstance(labelled, Family):
        return labelled
    if not _CLEARANCE.search(s) or _NOT_REQUIRED.search(s) or _HEADER_ONLY.search(s):
        return None
    holds, obtain = _HOLDS.search(s), _OBTAIN.search(s)
    either = _OR_OBTAIN.search(s)  # "an active clearance or the ability to obtain one"
    if obtain and (either or not (holds and holds.start() < obtain.start())):
        return Family.CLEARANCE_OBTAINABLE
    if _HOLD.search(s) or _REQUIRED.search(s):
        return Family.CLEARANCE_ACTIVE
    item = s.rsplit(": ", 1)[-1]  # "You Have: TS/SCI clearance" -> the list item
    if len(item) <= _BARE_MAX and _BARE_CLEARANCE.search(item):
        return Family.CLEARANCE_ACTIVE
    return None


def _sponsorship_family(s: str) -> Family | None:
    if (
        not _VISA.search(s)
        or _EXPORT.search(s)
        or _SPONSOR_NOISE.search(s)
        or _OTHER_COUNTRY.search(s)
    ):
        return None
    if _NO_SPONSOR.search(s):
        return Family.NO_SPONSORSHIP
    if _SPONSORS.search(s) and _VISA_STRICT.search(s) and not _NEGATION.search(s):
        return Family.SPONSORSHIP_OFFERED
    return None


# "Nice if you have:" / "Bonus points if you have:" opens a list of non-requirements;
# the next "Something:" label closes it.
_WISH_LIST = _rx(
    r"^[\w\s'’,-]{0,30}?\b(?:bonus|nice|prefer\w*|desir\w*|pluses|plus|ideal\w*)\b[^:]{0,40}:"
)
_ANY_LABEL = re.compile(r"^[A-Z][^.:]{0,60}:(?:\s|$)")
# Families that never block a job may come from anywhere in the posting.
_ALWAYS_COUNTED = frozenset({Family.NO_SPONSORSHIP, Family.SPONSORSHIP_OFFERED})

_CLASSIFIERS: tuple[Callable[[str], Family | None], ...] = (
    _citizenship_family,
    _clearance_family,
    _sponsorship_family,
)


def find_mentions(text: str) -> list[Mention]:
    """The first sentence of each family, in family order."""
    first: dict[Family, str] = {}
    wish_list = False
    for sentence in sentences(text):
        if _WISH_LIST.search(sentence):
            wish_list = True
        elif _ANY_LABEL.search(sentence):
            wish_list = False
        for classify in _CLASSIFIERS:
            family = classify(sentence)
            if family is None or family in first:
                continue
            if wish_list and family not in _ALWAYS_COUNTED:
                continue
            first[family] = sentence
    return [Mention(family, first[family]) for family in Family if family in first]
