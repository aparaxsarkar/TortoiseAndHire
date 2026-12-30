"""One decision per question of an application form (roadmap 3.3b). Pure.

`decide(question, context)` returns a `Decision`: `FILL` with the value(s) and where they
came from, `BLANK` (nothing to say, and the form doesn't insist) or `REVIEW` (the form
requires an answer and neither the profile nor a drafted answer gives one). Values come from
exactly three places, in this order: a **standing answer** I wrote in the profile, the
**profile's** structured fields, a **drafted answer** (essays, cover letters). Nothing is
inferred (ADR-0014 §4): work authorization, sponsorship, clearance, export and
self-identification answers are the profile's, verbatim; a question that doesn't map clearly
is blank if optional, review if required. An attestation ("I acknowledge...", "I consent...")
is only ever answered by a standing answer.

A `Decision` names the question's key and source - field names, never values - and keeps its
value out of `repr`, like `PlanField`.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any

from app.drafting.questions import DRAFTED, Kind
from app.fillers.options import (
    affirm_option,
    choose,
    choose_containing,
    choose_school,
    date_option,
    decline_option,
    first_day_from,
    gender_words,
    gpa_band,
    highest_level,
    month_name,
    norm,
    phone_type_option,
    relative_option,
    year_month,
    years_option,
    yes_no,
)
from app.profile.model import Profile


class Outcome(StrEnum):
    FILL = "fill"
    BLANK = "blank"
    REVIEW = "review"


@dataclass(frozen=True)
class Question:
    """A stored form question (`application_forms.questions`), as the mapper reads it."""

    key: str
    label: str
    kind: Kind
    required: bool = False
    field_types: tuple[str, ...] = ()
    options: tuple[str, ...] = ()
    description: str | None = None

    @property
    def multi(self) -> bool:
        return "multi_value_multi_select" in self.field_types

    @property
    def is_file(self) -> bool:
        return "input_file" in self.field_types and len(self.field_types) == 1


def question_from_stored(stored: Mapping[str, Any]) -> Question:
    return Question(
        key=str(stored["key"]),
        label=str(stored.get("label") or ""),
        kind=Kind(stored.get("kind") or Kind.OTHER),
        required=bool(stored.get("required")),
        field_types=tuple(stored.get("field_types") or ()),
        options=tuple(stored.get("options") or ()),
        description=stored.get("description"),
    )


@dataclass(frozen=True)
class FillContext:
    profile: Profile = field(repr=False)
    company: str
    title: str
    resume_path: str  # the file to attach: the resume chosen for this job
    drafted: Mapping[str, str] = field(default_factory=dict, repr=False)  # key -> answer to write
    ats: str = ""  # "lever" | "greenhouse": a few fixed fields are written differently
    location: str = ""  # where the posting is ("New York, NY"), for "where will you work?"
    employment_type: str = ""  # the posting's own word: "Full time", "Part time", "Intern"
    cover_text: str = field(default="", repr=False)  # the finished cover letter, if there is one
    cover_tried: bool = False  # a letter was tried for this job (and did not pass): don't wait
    today: dt.date = field(default_factory=dt.date.today)  # for a "date" beside a signature
    form_keys: frozenset[str] = frozenset()  # every question's key on this form (what it has)
    transcript_path: str = ""  # the transcript file, when the profile has one
    job_id: uuid.UUID | None = None  # which posting this is (a free-text answer is drafted for it)

    @property
    def internship(self) -> bool:
        return "intern" in self.title.lower()

    @property
    def part_time(self) -> bool:
        """Worked alongside studies (CPT): an internship, a co-op, a part-time role."""
        return self.internship or bool(
            re.search(r"part[ -]?time|co-?op", f"{self.title} {self.employment_type}", re.I)
        )


@dataclass(frozen=True)
class Decision:
    key: str
    outcome: Outcome
    source: str  # "profile:work_authorization.authorized_us" | "standing:3" | "drafted" | "-"
    values: tuple[str, ...] = field(default=(), repr=False)
    reason: str | None = None  # why blank / review: a short phrase, no values
    # other wordings of the same answer, best first, for a page that draws a list where the
    # stored form said text (Lever's university picker): never written into a text box
    alternatives: tuple[str, ...] = field(default=(), repr=False)

    @property
    def value(self) -> str:
        return "\n".join(self.values)


def _fill(q: Question, source: str, *values: str) -> Decision:
    return Decision(q.key, Outcome.FILL, source, tuple(values))


def _nothing(q: Question, reason: str) -> Decision:
    """No answer: blank when the form doesn't insist, otherwise review."""
    outcome = Outcome.REVIEW if q.required else Outcome.BLANK
    return Decision(q.key, outcome, "-", (), reason)


def _review(q: Question, reason: str) -> Decision:
    return Decision(q.key, Outcome.REVIEW, "-", (), reason)


_PRIVACY_TEXT = re.compile(r"privacy (notice|policy|statement)", re.I)


def is_privacy_accept(q: Question) -> bool:
    """A privacy notice with one "I Accept" box. Its long text can mention "automated" decision
    making, which is not a human check."""
    return len(q.options) == 1 and bool(_PRIVACY_TEXT.search(q.label))


COVER_SOURCE = "cover:letter"
WAITING_FOR_LETTER = "waiting for its cover letter"


_TAKE_HOME = re.compile(
    r"exercise submission|take[- ]?home|coding (exercise|challenge|test|assessment|assignment)"
    r"|assignment submission|submit your (exercise|solution|assignment)"
    r"|(exercise|assignment|challenge|case study)\b[^?]{0,40}\b(url|link|upload|submission)"
    r"|work sample|writing sample"
)


def is_take_home(q: Question) -> bool:
    """A box for work I would have to do first (an exercise's link, a writing sample): never
    filled. A form whose only open questions are such boxes is still filled as far as it goes
    and left open for me (said 2026-12-15), instead of waiting among the incomplete ones."""
    return bool(_TAKE_HOME.search(norm(q.label)))


def is_cover_letter_box(q: Question, ats: str) -> bool:
    """Is this question a cover letter box (required or optional)? By its kind - recognised from
    its label - or, on Greenhouse, by its own `cover_letter` key."""
    return q.kind is Kind.COVER_LETTER or (q.key == "cover_letter" and ats == "greenhouse")


def _cover(q: Question, c: FillContext) -> Decision:
    """Every cover letter box gets the job's letter, an optional one too (3.9b). The text is for
    a text box; for a file box `plan_fields` marks it by its source and the PDF is printed when
    the job is filled. No letter yet: the form waits for it (the scheduled run writes them
    first). A letter that was tried and failed its checks is never sent: an optional box stays
    empty, a required one is mine."""
    if c.cover_text:
        return _fill(q, COVER_SOURCE, c.cover_text)
    if c.cover_tried:
        if q.required:
            return _review(q, "a required cover letter: the one written did not pass its checks")
        return Decision(q.key, Outcome.BLANK, "-", (), "optional: no letter passed its checks")
    return _review(q, WAITING_FOR_LETTER)


# --- picking a value into the question's shape -----------------------------------------


def _pick(q: Question, source: str, wanted: Sequence[str]) -> Decision | None:
    """`wanted` (best first) as this question wants it: an option of a choice, or the text."""
    wanted = [w for w in wanted if w]
    if not wanted:
        return None
    if q.options:
        hit = choose(q.options, wanted)
        return _fill(q, source, hit) if hit else None
    return _fill(q, source, wanted[0])


def _pick_re(q: Question, source: str, pattern: str) -> Decision | None:
    """The first option that matches `pattern` (compared normalised), as this question's answer."""
    hit = next((o for o in q.options if re.search(pattern, norm(o))), None)
    return _fill(q, source, hit) if hit else None


def _yn(q: Question, source: str, truth: bool | None) -> Decision | None:
    value = yes_no(q.options, truth)
    return _fill(q, source, value) if value else None


# --- the rules ----------------------------------------------------------------------------

Rule = Callable[[Question, FillContext, str], Decision | None]
_RULES: list[tuple[re.Pattern[str], Rule]] = []


def _delegate(current: Rule, q: Question, c: FillContext, label: str) -> Decision | None:
    """The next rule (in order) whose pattern also names this question: for a rule that finds it
    is not about its own topic after all (the first rule to name a question owns it)."""
    seen = False
    for pattern, fn in _RULES:
        if fn is current:
            seen = True
        elif seen and pattern.search(label):
            return fn(q, c, label)
    return None


def rule(pattern: str) -> Callable[[Rule], Rule]:
    def register(fn: Rule) -> Rule:
        _RULES.append((re.compile(pattern), fn))
        return fn

    return register


_OTHER_COUNTRIES = re.compile(
    r"\b(canada|united kingdom|uk|india|germany|france|ireland|australia|israel|singapore|"
    r"mexico|netherlands|poland|spain|japan|china|brazil|switzerland)\b"
)


# Consents, by what they are about: letting an employer use my data to handle my application is a
# yes, and so (said 2026-12-15 - a no or a blank disqualifies) is letting it share my data onward
# or contact me by phone or text, asked or not; an optional consent of any other kind (a
# newsletter, marketing) is left alone. Anything else is not mine to guess.
_CONTACT = re.compile(r"text message|\bsms\b|phone call|call(ing)? (me|my)|whatsapp|text me")
_SHARING = re.compile(
    r"\b(shar(e|es|ed|ing)|disclos\w*|sell|sold|sale)\b"
    r"|\bwith\b[^.]{0,80}\b(partners?|affiliat\w*|subsidiar\w*|third[ -]part\w*|"
    r"external|other [\w ]{0,25}entit\w*)"
)
_TRUTHFUL = re.compile(r"\bcertif\w*\b.*\b(true|accurate|complete|correct|18)\b")
# said yes to by me, 2026-12-03/04: interview recording / transcription, arbitration, at-will,
# and "I meet the required qualifications" (even where it isn't true: they can decline me)
_AGREED_TOPICS = re.compile(
    r"acknowledge (and|or) agree|agree to (comply|abide|follow)|\bai policy\b|"
    r"record(ed|ing)|transcription|transcribe|notetaker|arbitrat|\bat will\b|safe sender|"
    r"(required|minimum|basic) qualifications|meet (all|the) [\w ]{0,30}qualifications|"
    r"have read.*export control|terms (and|&) conditions|terms of use"
    r"|^i agree to the above$"  # (the tick that closes a voluntary-disclosure notice)
    # an employer using AI on my application, and "do you have the basic requirements?": a yes,
    # because a no or a blank disqualifies (said 2026-12-15)
    r"|artificial intelligence|\bai\b[^.]{0,60}\b(match|screen|assess|review|evaluat|tool)"
    r"|(basic|minimum) (job )?requirements"
    # "I confirm I have read, reviewed and understood the guidelines ..." (said 2026-12-07: yes,
    # for every such box)
    r"|(read|reviewed)[^.]{0,40}understood|have read[^.]{0,80}guidelines|responsible use policy"
    r"|export (control|administration)"
    # identity verification for the application (Veriff, an ID check): yes (said 2026-12-08)
    r"|\bveriff\b|(identity|id) verification|verify (my|your) identity"
    r"|confirm (candidate|your) identity"
)
_PROCESSING = re.compile(
    r"privacy|personal (data|information)|data protection|processed for the purpose of|"
    r"managing my application|process(es|ed|ing)? (my|your) (data|information|application)"
    # contact by email about the application or a survey after it (not a phone or a text, which
    # have their own rule): a yes where the form requires it
    r"|\bcontact me by email\b|candidate experience survey"
)


@rule(r"clearance[^?]{0,60}\bagency\b|\bagency (that )?sponsored [^?]{0,30}clearance")
def _clearance_agency(q: Question, c: FillContext, label: str) -> Decision | None:
    # "which agency sponsored the clearance?" is about a clearance, not about visa sponsorship
    return _clearance(q, c, label)


@rule(
    r"\b(i acknowledge|i accept|i agree|i consent|i certify|i understand|i confirm|i have read)\b"
    r"|acknowledge (and|or) agree|agree to (comply|abide|follow)|\bai policy\b"
    r"|\bconsent\b|\bprivacy\b|terms (of|and)|ai notetaker|data protection"
    r"|\bsms\b|whatsapp|text messages?|mobile messages?|via text|text/sms"
    r"|\bshare my (resume|information|data)\b|\bsharing your (application|resume|information)\b"
    r"|\bcertif(y|ies|ying)\b|arbitrat|\bat will\b|transcription|transcribe|notetaker|safe sender"
    r"|\brecord(ed|ing)?\b.*\binterview|\binterview\b.*\brecord"
    r"|(required|minimum|basic) qualifications|meet (all|the) [\w ]{0,30}qualifications"
    r"|artificial intelligence|(basic|minimum) (job )?requirements"
)
def _attestation(q: Question, c: FillContext, label: str) -> Decision | None:
    if not q.options and re.search(r"^(phone|mobile|cell)[^?]{0,20}whatsapp", label):
        return _whatsapp_number(q, c, label)  # (a box for the number, not a consent to be texted)
    if q.options and re.search(r"background (check|screening)", label):
        checked = _background_check(q, c, label)
        if checked is not None:
            return checked  # ("Will you consent to a background check?": yes)
    if re.search(r"\bexport\b", label) and any(
        _US_PERSON_OPTION.search(norm(o)) for o in q.options
    ):
        return _us_person(q, c, label)  # ("I confirm I am:" a U.S. citizen / ... / none of these)
    if not q.required:
        if q.options and (
            _AGREED_TOPICS.search(label) or _CONTACT.search(label) or _SHARING.search(label)
        ):
            # what I said yes to even unasked (interview recording, AI, sharing, texts): a yes,
            # required or not
            yes = affirm_option(q.options)
            if yes:
                return _fill(q, "rule:consent-agreed", yes)
        # any other optional consent stays unchecked: I never agree to anything unasked
        return Decision(q.key, Outcome.BLANK, "-", (), "an optional consent: left unchecked")
    if not q.options:  # a typed signature or free text: not a choice I can make
        return _review(q, "a consent asked as text: add a standing answer in the profile")
    if _SHARING.search(label):
        yes = affirm_option(q.options)  # (onward too: said 2026-12-15 - a no disqualifies)
        if yes:
            return _fill(q, "rule:consent-required", yes)
        return _review(q, "a consent the form's options can't express")
    if _CONTACT.search(label):
        # SMS / WhatsApp / text: a yes (said 2026-12-15)
        yes = affirm_option(q.options)
        if yes:
            return _fill(q, "rule:consent-contact", yes)
        return _review(q, "a consent the form's options can't express")
    if _TRUTHFUL.search(label) or _AGREED_TOPICS.search(label) or _PROCESSING.search(label):
        yes = affirm_option(q.options)
        if yes:
            return _fill(q, "rule:consent-processing", yes)
    noticed = re.search(r"\b(i understand|i acknowledge|i accept|i agree)\b", label)
    if noticed and not _A_CLAIM.search(label):
        yes = affirm_option(q.options)  # (a notice with Yes / No choices: agreed, said 2026-12-15)
        if yes:
            return _fill(q, "rule:acknowledged", yes)
    return _review(q, "an attestation or consent: add a standing answer in the profile")


@rule(
    r"identify your current status|current (immigration|visa|work authorization) status"
    r"|your (immigration|visa) status"
)
def _current_status(q: Question, c: FillContext, label: str) -> Decision | None:
    # "Identify Your Current Status" over a list of visa types: CPT for an internship or a
    # part-time job, OPT for a full-time one, never STEM OPT (said 2026-12-07: my status).
    # A list with no OPT / CPT but an F-1 (USAA: E-3, H-1B, F-1 ...): F-1 - my visa
    got = _visa_status_option(q, c)
    if got is None and len(q.options) > 1:
        got = _pick_re(q, "profile:work_authorization.status", r"^f ?1\b(?!.*stem)")
    return got


@rule(r"\b(may|can|could) (we|i|the company) contact (your|my) (current|present) employer")
def _contact_current_employer(q: Question, c: FillContext, label: str) -> Decision | None:
    # "May we contact your current employer?": yes, always (said 2026-12-15)
    return _yn(q, "rule:contact-current-employer", True)


@rule(
    r"(authorize|allow|permit|consent)[^?]{0,80}"
    r"consider me for other (job |role |position )?opportunit"
)
def _consider_for_others(q: Question, c: FillContext, label: str) -> Decision | None:
    # "I authorize ... to consider me for other job opportunities": yes (said 2026-12-15)
    return _yn(q, "rule:consent-other-roles", True)


@rule(r"\b(at least|over|older than) (the age of )?18\b|\b18 (years|yrs)\b|\b18 or (older|over)\b")
def _adult(q: Question, c: FillContext, label: str) -> Decision | None:
    return _yn(q, "rule:adult", True)


@rule(r"final internship")
def _final_internship(q: Question, c: FillContext, label: str) -> Decision | None:
    # "Will this be your final internship before graduating?" - yes for an internship posting
    # (I said so, 2026-12-03: getting it would be my last one before I graduate)
    return _yn(q, "rule:final-internship", True) if c.internship else None


def _visa_status_option(q: Question, c: FillContext) -> Decision | None:
    """Any question whose options include my status (OPT / CPT): that option. A full-time job
    is worked under OPT, a part-time one (an internship, a co-op) under CPT - "or equivalent";
    never "STEM OPT" (I am not on it yet). I will need the company's sponsorship, so a list that
    offers this beats a plain Yes / No."""
    if len(q.options) < 2 or not any(re.search(r"\bopt\b|\bcpt\b", norm(o)) for o in q.options):
        return None
    order = ("cpt", "opt") if c.part_time else ("opt", "cpt")
    for word in order:
        got = _pick_re(q, "profile:work_authorization.status", rf"^(?!.*stem).*\b{word}\b")
        if got is not None:
            return got
    return None


_EXPLAIN = re.compile(r"explain|describe|details|specify|elaborate|please provide|comments?\b")


def _status_note(q: Question, c: FillContext, label: str) -> Decision | None:
    """A text box that asks me to explain my work authorization / sponsorship: my own note."""
    note = c.profile.work_authorization.status_note
    if note and not q.options and _EXPLAIN.search(label):
        return _fill(q, "profile:work_authorization.status_note", note)
    return None


# A question about the employer *starting an immigration case* ("commence an immigration case
# ... for example H-1B", "will you require us to file a petition?") is not the general "will
# you need sponsorship for employment authorization?": what I need is the employer behind my
# OPT / CPT, not a petition - unless it also asks about the future (yes: a case will be
# needed after OPT). A question that also speaks of visa sponsorship or work
# authorization in general stays the general one.
_PETITION = re.compile(r"\bh ?1b\b|immigration (case|petition)|\bpetition\b")
_GENERAL_SPONSORSHIP = re.compile(
    r"employment authori[sz]ation|work authori[sz]ation|work visa|visa sponsor|\b(opt|cpt|stem)\b"
)


@rule(r"sponsor|\bvisa|h ?1b|work permit|\bpetition|immigration")
def _sponsorship(q: Question, c: FillContext, label: str) -> Decision | None:
    if re.search(r"\bare you an? u s person\b", label):
        # ("... NOTE: an H1-B visa does not make you a U.S. Person": the note is not the question;
        # the answer is no, always - said 2026-12-16)
        return _us_person(q, c, label)
    if re.search(r"(become|became) a permanent resident (in|of) (any )?other country", label):
        # "Since obtaining your most recent citizenship, did you afterwards become a permanent
        # resident in any other country?" - only if the profile names a country beyond my own
        wa = c.profile.work_authorization
        home = {norm(x) for x in [wa.citizenship or ""] if x}
        others = [x for x in wa.other_countries if norm(x) not in home]
        return _yn(q, "profile:work_authorization.other_countries", bool(others))
    if re.search(r"under the age of 18|\bminor\b|under 18", label):
        # a work permit for a minor: I am an adult, so it does not apply
        return _pick_re(q, "constant:adult", r"^(n a|not applicable)\b") or _yn(
            q, "constant:adult", False
        )
    if (note := _status_note(q, c, label)) is not None:
        return note
    if (status := _visa_status_option(q, c)) is not None:
        return status
    wa = c.profile.work_authorization
    if _PETITION.search(label) and not _GENERAL_SPONSORSHIP.search(label):
        if re.search(r"future|\bnow or\b|\bever\b", label):
            # "now or in the future": a case will be needed later (the H-1B after my OPT) -
            # said 2026-12-18; asked about now alone it stays the petition's own fact
            return _yn(
                q,
                "profile:work_authorization.require_sponsorship_now_or_future",
                wa.require_sponsorship_now_or_future,
            )
        return _yn(q, "profile:work_authorization.require_h1b_petition", wa.require_h1b_petition)
    if "without" in label.split():
        # "Eligible to work ... without sponsorship?": yes = no sponsorship needed
        need = wa.require_sponsorship_now_or_future
        return _yn(
            q,
            "profile:work_authorization.require_sponsorship_now_or_future",
            None if need is None else not need,
        )
    if re.search(r"in the future|future|now or|ever", label):
        pairs = [
            ("require_sponsorship_now_or_future", wa.require_sponsorship_now_or_future),
            ("require_sponsorship_future", wa.require_sponsorship_future),
        ]
    elif re.search(r"currently|right now|at this time|presently|\bnow\b", label):
        pairs = [
            ("require_sponsorship_now", wa.require_sponsorship_now),
            ("require_sponsorship_now_or_future", wa.require_sponsorship_now_or_future),
        ]
    else:
        pairs = [("require_sponsorship_now_or_future", wa.require_sponsorship_now_or_future)]
    for name, value in pairs:
        if value is not None:
            got = _yn(q, f"profile:work_authorization.{name}", value)
            if (
                got is None and q.options
            ):  # "I do need sponsorship" / "I do not need any sponsorship"
                got = _pick_re(
                    q,
                    f"profile:work_authorization.{name}",
                    r"\b(do|will) need\b|(?<!not )\bneed (any )?sponsorship|will require"
                    r"|(?<!not )\brequire sponsorship"
                    if value
                    else r"\b(do|will) not need\b|\bno sponsorship|not require|\bdo not require",
                )
            return got
    return None


@rule(r"cuba|north korea|syria|crimea|embargo|sanctioned (country|countr)")
def _embargo(q: Question, c: FillContext, label: str) -> Decision | None:
    wa = c.profile.work_authorization
    ties = wa.embargoed_country_ties
    # my own country in the list is a yes whatever the stored "no" says
    home = [norm(x) for x in (wa.citizenship, *wa.other_countries) if x]
    if ties is False and any(re.search(rf"\b{re.escape(h)}\b", label) for h in home):
        ties = True
    return _yn(q, "profile:work_authorization.embargoed_country_ties", ties)


@rule(
    r"(list|name|state|which|what|tell us|provide|give|enter)\b.*\bcountr(y|ies)\b.*"
    r"\b(citizen|permanent resident|national)"
)
def _countries_of_citizenship(q: Question, c: FillContext, label: str) -> Decision | None:
    """ "Please list any countries of which you are a citizen or permanent resident, and when you
    obtained such status" (export-control screening): a text box, answered with my own words
    for it - never the yes / no of the U.S.-person question the section is headed with."""
    wa = c.profile.work_authorization
    if q.options:
        # "In which country/region do you have citizenship?" from a list of countries: mine,
        # verbatim - asked, so answered (never volunteered where it isn't asked)
        if not wa.citizenship or len(q.options) < 10:
            return None
        hit = choose(q.options, [wa.citizenship])
        return _fill(q, "profile:work_authorization.citizenship", hit) if hit else None
    if not wa.citizenship_statement:
        return None
    return _fill(q, "profile:work_authorization.citizenship_statement", wa.citizenship_statement)


_US_PERSON_OPTION = re.compile(
    r"u s (citizen|national|person)|citizen (of|or national of) the united states"
    r"|united states citizen"
    r"|lawful(ly)? (admitted|permanent)|permanent resid|green ?card|refugee|asylee|asylum"
    r"|protected individual"
)


@rule(
    r"u s person|\bitar\b|export (control|licen|law|regulation|administration|compliance)"
    r"|deemed export"
)
def _us_person(q: Question, c: FillContext, label: str) -> Decision | None:
    if re.search(r"^(what is )?(your )?(current )?military (status|service)\b", label):
        return _military_status(q, c, label)  # ("What is your military status?")
    """Export-control screening: am I a "U.S. person" (citizen, national, green card holder,
    refugee, asylee)? The profile says no - so "I am not a U.S. person", or "None of the above"
    / "Other" where the options list the categories. An option naming the embargoed countries
    follows the profile's embargo answer; a lone "I acknowledge" is acknowledged (I export
    nothing, said 2026-12-07). Whether the deemed-export rule affects my employment is not a fact
    the profile holds: left for me."""
    wa = c.profile.work_authorization
    us = wa.us_person_itar
    if "deemed export" in label:
        return None
    got = _yn(q, "profile:work_authorization.us_person_itar", us)
    if got is not None or not q.options:
        return got
    if len(q.options) == 1 and _ACK_OPTION.search(norm(q.options[0])):
        return _fill(q, "rule:export-acknowledged", q.options[0])
    if us is not False:
        return None
    embargo = re.compile(r"cuba|iran|north korea|syria")
    ties = bool(wa.embargoed_country_ties)
    for option in q.options:  # "I am not a U.S. person, and I am not a citizen of Cuba, Iran..."
        n = norm(option)
        if re.search(r"\bnot (a )?u s person", n):
            if embargo.search(n) and bool(re.search(r"\band i am not\b", n)) == ties:
                continue
            return _fill(q, "profile:work_authorization.us_person_itar", option)
    if any(_US_PERSON_OPTION.search(norm(o)) for o in q.options):
        home = [norm(x) for x in (wa.citizenship, *wa.other_countries) if x]
        for option in q.options:
            n = norm(option)
            if any(h and re.search(rf"\b{re.escape(h)}\b", n) for h in home):
                return _fill(q, "profile:work_authorization.citizenship", option)
        return _pick_re(
            q, "profile:work_authorization.us_person_itar", r"^(none of the above|other)\b"
        )
    return None


@rule(r"citizen of any country that is not included in the following list")
def _not_on_the_list(q: Question, c: FillContext, label: str) -> Decision | None:
    """ "Are you a citizen of any country NOT included in the following list: Argentina, ...?"
    - yes when one of my countries is missing from the list the question names."""
    wa = c.profile.work_authorization
    home = [norm(x) for x in (wa.citizenship, *wa.other_countries) if x]
    if not home or not q.options:
        return None
    listed = label.split("following list", 1)[1]
    outside = any(not re.search(rf"\b{re.escape(h)}\b", listed) for h in home)
    return _pick_re(q, "profile:work_authorization.citizenship", r"^yes\b" if outside else r"^no\b")


@rule(
    r"did you (engage|connect|meet|interact|speak) with .{0,80}"
    r"(university event|campus|career fair|information session|networking)"
)
def _met_them_before(q: Question, c: FillContext, label: str) -> Decision | None:
    # history with a company, of any kind, is a no (2026-12-15)
    return _yn(q, "constant:no-history", False)


@rule(r"\bif\b[^?]{0,30}\byes\b[^?]{0,90}(family member|relative|relationship)")
def _relatives_named(q: Question, c: FillContext, label: str) -> Decision | None:
    # the follow-up of a question whose answer is always no (relatives at the company)
    if q.options:  # (the Yes / No question itself, with "if yes, identify ..." after it)
        return _delegate(_relatives_named, q, c, label)
    return _fill(q, "constant:no-conflict-of-interest", "N/A")


@rule(
    r"preferred language (of|for) (communication|correspondence)|language of communication"
    r"|preferred communication language"
)
def _contact_language(q: Question, c: FillContext, label: str) -> Decision | None:
    if not q.options:
        return _fill(q, "constant:english", "English")
    return _pick_re(q, "constant:english", r"^english\b")


@rule(r"statement applicable|sanctions? lists?")
def _sanctions(q: Question, c: FillContext, label: str) -> Decision | None:
    # "I am not listed on a sanctions list ..." against "I am listed": not listed
    if not any("sanction" in norm(o) for o in q.options):
        return None
    return _pick_re(q, "constant:not-sanctioned", r"\bi am not (listed|on)\b")


@rule(r"describes your current status")
def _student_status(q: Question, c: FillContext, label: str) -> Decision | None:
    # "Current Student / Recent Graduate / Other": a student until the profile's end date
    edu = _education(c)
    if edu is None or not edu.end_is_expected:
        return None
    return _pick_re(q, "profile:education.end_is_expected", r"^current student\b")


@rule(r"credit hours?")
def _credit_hours(q: Question, c: FillContext, label: str) -> Decision | None:
    # a count the profile does not hold: the degree's name is no answer to it
    return _review(q, "credit hours: mine to give")


@rule(r"^currency( type)?$")
def _currency(q: Question, c: FillContext, label: str) -> Decision | None:
    if not q.options:
        return _fill(q, "constant:usd", "USD")
    return _pick_re(q, "constant:usd", r"\busd\b|\bus dollars?\b|united states dollar")


@rule(r"clearance")
def _clearance(q: Question, c: FillContext, label: str) -> Decision | None:
    wa = c.profile.work_authorization
    if re.search(r"obtain|eligible|able to|willing|maintain|apply for|qualify", label):
        return _yn(q, "profile:work_authorization.can_obtain_clearance", wa.can_obtain_clearance)
    held = wa.hold_clearance
    if held is None:
        return None
    none_held = held is False or (isinstance(held, str) and norm(held) in ("no", "none", "n a"))
    if none_held and q.options and not yes_no(q.options, False):
        return _pick_re(
            q,
            "profile:work_authorization.hold_clearance",
            r"never held|not applicable|^none|no clearance"
            r"|(do not|don t) (currently )?(possess|hold|have)",
        )
    if isinstance(held, str) and norm(held) in ("no", "none", "n a"):
        held = False
    elif isinstance(held, str):
        return None  # a clearance level: the form's own wording must match - review
    return _yn(q, "profile:work_authorization.hold_clearance", bool(held))


@rule(
    r"(indicate|select|state) (your )?(current )?(citizenship |immigration )?status"
    r"|your current status"
)
def _status_category(q: Question, c: FillContext, label: str) -> Decision | None:
    """ "Please indicate your current status": U.S. citizen / permanent resident / refugee, or
    "All others, including: Visa Holder ..." - the profile says which of the two I am."""
    wa = c.profile.work_authorization
    others = next((o for o in q.options if norm(o).startswith("all others")), None)
    citizen = any("citizen" in norm(o) for o in q.options)
    if others is None or not citizen or wa.us_citizen is not False or wa.us_citizen_or_lpr:
        return None
    return _fill(q, "profile:work_authorization.us_citizen", others)


def _countries_listed(q: Question, wa: Any) -> Decision | None:
    """ "Are you a citizen of any of the countries below?" over "No, I am not a citizen of the
    countries below" and a list of countries: my own country when it is listed, else the No."""
    none = next(
        (o for o in q.options if re.match(r"(no|none)\b", norm(o)) and "citizen" in norm(o)), None
    )
    countries = [o for o in q.options if o != none]
    if none is None or len(countries) < 2 or any("citizen" in norm(o) for o in countries):
        return None
    if len(q.options) >= 3 and all(len(norm(o).split()) <= 6 for o in countries):
        mine = norm(wa.citizenship or "")
        if not mine:
            return None
        listed = next((o for o in countries if mine in norm(o) or norm(o) in mine), None)
        return _fill(q, "profile:work_authorization.citizenship", listed or none)
    return None


def _citizen_or_none(q: Question, c: FillContext) -> Decision | None:
    """Two options: "I am a U.S. citizen, lawful permanent resident ..." and "I am none of the
    above" - chosen by the profile's own fact, whatever the question above them says."""
    yes = [o for o in q.options if re.match(r"(i am )?an? (u s |us )?citizen\b", norm(o))]
    no = [o for o in q.options if re.match(r"(i am )?none of the above\b", norm(o))]
    if len(q.options) != 2 or len(yes) != 1 or len(no) != 1:
        return None
    wa = c.profile.work_authorization
    mine = wa.us_citizen_or_lpr if wa.us_citizen_or_lpr is not None else wa.us_citizen
    if mine is None:
        return None
    return _fill(q, "profile:work_authorization.us_citizen_or_lpr", yes[0] if mine else no[0])


@rule(r"citizen|permanent resident|green card|\blpr\b|national of")
def _citizenship(q: Question, c: FillContext, label: str) -> Decision | None:
    wa = c.profile.work_authorization
    if (got := _countries_listed(q, wa)) is not None:
        return got
    if len(q.options) >= 3 and any("citizen" in norm(o) for o in q.options):
        # "Citizenship Status": (a) U.S. citizen, (b) permanent resident, ... (f) Other (please
        # explain) - the profile says which of the first two I am, else it is "Other"
        if wa.us_citizen:
            return _pick_re(q, "profile:work_authorization.us_citizen", r"citizen or national")
        if wa.us_citizen is False and wa.us_citizen_or_lpr is not True:
            return _pick_re(
                q, "profile:work_authorization.us_citizen", r"^none of the above\b|\bother\b"
            )
        return None
    if re.search(
        r"citizen or (a )?(lawful )?permanent resident|citizen or lpr|citizen/lpr|lawful permanent",
        label,
    ):
        if wa.us_citizen_or_lpr is not None:
            return _yn(q, "profile:work_authorization.us_citizen_or_lpr", wa.us_citizen_or_lpr)
        if wa.us_citizen:
            return _yn(q, "profile:work_authorization.us_citizen", True)
        return None
    if re.search(r"\bu s\b|united states|american|us citizen", label):
        return _yn(q, "profile:work_authorization.us_citizen", wa.us_citizen)
    return None


@rule(
    r"authori[sz]ed to work|authori[sz]ation to work|eligible to work|right to work"
    r"|legally (able|allowed|authori)"
    r"|work authori[sz]ation|permitted to work|legal right|authori[sz]ed to be employed"
)
def _authorized(q: Question, c: FillContext, label: str) -> Decision | None:
    if q.options and any("sponsor" in norm(o) for o in q.options):
        joined = _authorization_choices(q, c, label)
        if joined is not None:  # (choices that join "authorized to work" and "sponsorship")
            return joined
    if _OTHER_COUNTRIES.search(label):
        return None
    if (note := _status_note(q, c, label)) is not None:
        return note
    wa = c.profile.work_authorization
    if (status := _visa_status_option(q, c)) is not None:
        return status
    if len(q.options) >= 3 and any("sponsorship" in norm(o) for o in q.options):
        # "I am authorized for any employer / present employer only / I require sponsorship /
        # I am not authorized": the profile's own two facts pick the option, nothing is inferred
        if wa.authorized_us and wa.require_sponsorship_now_or_future:
            return _pick_re(
                q,
                "profile:work_authorization.require_sponsorship_now_or_future",
                r"require sponsorship|require[s]? (a company|an employer|the company) to sponsor"
                r"|need[s]? (a company|an employer) to sponsor",
            )
        if wa.authorized_us and wa.require_sponsorship_now_or_future is False:
            return _pick_re(q, "profile:work_authorization.authorized_us", r"for any employer")
        return None
    if q.options and wa.authorized_us is not None and yes_no(q.options, True) is None:
        # "Authorized" / "Not Authorized" (no yes or no in the list): the profile's own fact
        return _pick_re(
            q,
            "profile:work_authorization.authorized_us",
            r"^authori[sz]ed\b" if wa.authorized_us else r"^not authori[sz]ed\b",
        )
    return _yn(q, "profile:work_authorization.authorized_us", wa.authorized_us)


@rule(r"^\W*if \(?[a-f]\)? ?other|\(f\) other")
def _citizenship_other(q: Question, c: FillContext, label: str) -> Decision | None:
    """ "If (f) Other, please explain": the follow-up to a citizenship list whose answer was
    "Other" - the authorization note from the profile, nothing more (never a country nobody
    asked for)."""
    wa = c.profile.work_authorization
    if q.options or wa.us_citizen is not False or wa.us_citizen_or_lpr is True:
        return None
    note = wa.status_note
    return _fill(q, "profile:work_authorization.status_note", note) if note else None


_ALL_LOCATIONS = (
    r"^(all|any|every|each|no (location )?preference|indifferent|flexible|open to (all|any)|"
    r"either|apply to all|i am open|i m open|i am flexible|i m flexible)\b"
)


_LIMIT = re.compile(
    r"(?:up to|at most|no more than|maximum of|max(?:imum)?(?: of)?|limit(?: of)?|select|choose"
    r"|pick)"
    r"\s+(?:up to\s+)?(\d+|one|two|three|four|five)\b"
)
_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
# where I would rather work, best first (said 2026-12-07, and 2026-12-15: San Francisco first):
# San Francisco, then New York, then the rest of California, then the big US cities (Seattle,
# Chicago, Pittsburgh, New Jersey, Austin, Phoenix, Texas, Atlanta) - then any other place
# (London, ...), and "remote / N/A" last of all
_METROS = (
    r"san francisco|bay area|silicon valley|\bsf\b",
    r"new york|\bnyc\b|manhattan|brooklyn|queens|\bny\b",
    r"california|\bca\b|palo alto|mountain view|sunnyvale"
    r"|san jose|oakland|menlo park|redwood city|santa clara|los angeles|san diego"
    r"|irvine|santa monica|san mateo|burlingame|cupertino|berkeley",
    r"seattle|bellevue|redmond",
    r"chicago",
    r"pittsburgh",
    r"jersey city|new jersey|\bnj\b",
    r"austin",
    r"phoenix|arizona",
    r"dallas|houston|texas|\btx\b",
    r"atlanta",
)
_REMOTE_OPTION = re.compile(r"\bremote\b|\bn/?a\b|not applicable|work from home|anywhere")


def _office_rank(option: str) -> int:
    text = norm(option)
    rank = next((i for i, p in enumerate(_METROS) if re.search(p, text)), len(_METROS))
    return rank + 1 if rank == len(_METROS) and _REMOTE_OPTION.search(text) else rank


def _best_office(options: Sequence[str]) -> str | None:
    """The office I would rather work from, by `_METROS`; the first one when none is ranked."""
    if not options:
        return None
    return min(options, key=_office_rank)  # (stable: the list's own order within a rank)


def _offices(q: Question) -> Decision | None:
    """A multi-select of offices: all of them, or - when the form caps how many - the
    biggest metros first, as many as it allows."""
    said = _LIMIT.search(norm(f"{q.label} {q.description or ''}"))
    cap = None
    if said:
        cap = int(said.group(1)) if said.group(1).isdigit() else _NUMBERS[said.group(1)]

    # ("Not open to relocation" and "Remote only" are not offices: never ticked beside them)
    places = [o for o in q.options if not re.match(r"(not open|remote only|none)\b", norm(o))]
    ordered = sorted(places or q.options, key=_office_rank)  # (stable within a rank)
    chosen = ordered[:cap] if cap else ordered
    return _fill(q, "rule:every-office", *chosen)


_LIVES = r"\b(currently )?(live|living|reside|residing|based|located)\b"


def _lives_in_named_area(q: Question, c: FillContext) -> Decision | None:
    """An option that says "I am currently living in the San Francisco Bay or New York areas":
    mine when one of the metro areas the profile lists is named in it (said 2026-12-07: I live
    in the New York metropolitan area). Options that start "I do not" are never it."""
    areas = [norm(a) for a in c.profile.personal.address.metro_areas]
    if not areas:
        return None
    for option in q.options:
        text = norm(option)
        if re.match(r"(i )?(do not|don t|am not)\b", text) or not re.search(_LIVES, text):
            continue
        if any(re.search(rf"\b{re.escape(a)}\b", text) for a in areas):
            return _fill(q, "profile:personal.address.metro_areas", option)
    return None


@rule(
    rf"{_LIVES}.*\b(area|areas|metro|metropolitan|region)\b"
    rf"|\b(area|areas|metro|metropolitan)\b.*{_LIVES}"
)
def _lives_in_area(q: Question, c: FillContext, label: str) -> Decision | None:
    """ "Are you currently living in the Bay Area or New York area?" - yes when the profile's
    metro areas include one the question names. (Anything else is left to the other rules.)"""
    areas = [norm(a) for a in c.profile.personal.address.metro_areas]
    named_mine = any(re.search(rf"\b{re.escape(a)}\b", label) for a in areas)
    if not named_mine and re.search(r"relocat", label):
        return _relocate(q, c, label)  # ("based in the Bay Area, or ready to relocate?")
    if areas and not named_mine:
        # "Do you currently live in the San Francisco Bay Area?" - not one of mine: no (a
        # question that also offers relocating is the relocation rule's)
        if re.search(r"relocat", label):
            return _relocate(q, c, label)
        if not yes_no(q.options, False):
            return None
        return _yn(q, "profile:personal.address.metro_areas", False)
    if not areas:
        return None
    if q.options and not yes_no(q.options, True):
        return _lives_in_named_area(q, c)
    return _yn(q, "profile:personal.address.metro_areas", True)


_STATE_CODE = re.compile(r",\s*[A-Z]{2}\b")  # (on the label as written: "Houston, TX")
_NY_AREA = r"new york|\bnyc\b|manhattan|brooklyn|queens|hoboken|jersey city|newark"


def _lives_there(c: FillContext, label: str) -> bool:
    """The place a question names is where I live: my city, my state, or one of my metro areas
    (said 2026-12-15: New Brunswick NJ or the New York metropolitan area)."""
    where = c.profile.personal.address
    mine = [norm(a) for a in where.metro_areas]
    if where.city:
        mine.append(norm(where.city))
    if state_name(c.profile):
        mine.append(norm(state_name(c.profile) or ""))
    mine += [norm(s) for s in (where.state or []) if len(s.strip()) > 2]
    if re.search(rf"\b({_NY_AREA})\b", label) and any("new york" in m for m in mine):
        return True
    return any(m and re.search(rf"\b{re.escape(m)}\b", label) for m in mine)


def _lives_in_listed_state(q: Question, c: FillContext) -> Decision | None:
    """A list of states to pick mine from: the state I live in when it is there, else the list's
    "none of these" (never a state I do not live in)."""
    mine = state_name(c.profile)
    hit = choose(q.options, [mine]) if mine else None
    if hit:
        return _fill(q, "profile:personal.address.state", hit)
    none = choose_containing(q.options, ("none of these", "none of the above", "none", "other"))
    return _fill(q, "rule:no-listed-state", none) if none else None


@rule(r"intend to work in the state|plan to work in the state where (this|the) (job|role|position)")
def _intend_to_work_in_state(q: Question, c: FillContext, label: str) -> Decision | None:
    # "Do you intend to work in the state where this job was posted?": yes - the location is the
    # posting's (said 2026-12-15: where I would work is wherever the job is)
    return _yn(q, "rule:work-where-posted", True)


@rule(
    r"\b(currently )?(live|living|reside|residing|based|located)\b[^?]{0,30}"
    r"\b(in|near|around|within|from|at)\b"
)
def _resides_in_place(q: Question, c: FillContext, label: str) -> Decision | None:
    """ "Do you currently reside in Houston, TX?" / "Are you based in SF?": yes only where I live
    (New Brunswick NJ or the New York area), else no - and where the form has a "no, but willing
    to relocate" choice, that one (said 2026-12-15). A country ("in the US") is not a place here."""
    if re.search(r"(any|one) of the following (states|locations)", label) and q.options:
        return _lives_in_listed_state(q, c)  # ("Do you live in any of the following states?")
    if not (_US_PLACE.search(label) or _STATE_CODE.search(q.label)):
        return _delegate(_resides_in_place, q, c, label)  # ("... in the United States?")
    if re.search(r"relocat", label):
        return _relocate(q, c, label)
    if _lives_there(c, label):
        got = _yn(q, "profile:personal.address", True)
        return got or _lives_in_named_area(q, c)
    if c.profile.logistics.willing_to_relocate:
        for option in q.options:
            n = norm(option)
            if n.startswith(("no", "i do not", "not currently")) and re.search(r"relocat", n):
                return _fill(q, "profile:logistics.willing_to_relocate", option)
    return _yn(q, "profile:personal.address", False)


@rule(
    r"where in the (united states|u s|us|usa)\b.*(work|located|based|live)"
    r"|preferred (office |work )?location|(which|what) (of our )?(offices?|locations?)\b"
    r"|office (you )?(would )?(prefer|work)|work location"
    r"|locations? (are )?you('re| are) (applying|interested)|applying (to|for) .*locations?"
    r"|^office locations?$|^(your )?(preferred )?office$|\blocation preference\b"
)
def _posting_location(q: Question, c: FillContext, label: str) -> Decision | None:
    """ "Where in the US will you be working from?" / "Preferred office location": where the
    posting is - New York for a New York posting, California for a California one."""
    if q.options:  # "all locations" / "no preference" beats any one place
        anywhere = _pick_re(q, "rule:any-location", _ALL_LOCATIONS)
        if anywhere is not None:
            return anywhere
    if q.options and q.multi:  # "select all that apply": I don't mind where - every office
        return _offices(q)
    lives = _lives_in_named_area(q, c)
    if lives is not None:
        return lives
    where = c.location.strip()
    if not where or re.fullmatch(r"remote|anywhere|us|usa|united states", norm(where)):
        # the posting names no office: the one I would rather work from (said 2026-12-15) - unless
        # the choices say where I live ("I am currently living in ..."), which is another matter
        if any(re.search(r"\b(live|living|reside)\b", norm(o)) for o in q.options):
            return None
        best = _best_office(q.options)
        return _fill(q, "rule:office-order", best) if best else None
    if not q.options:
        return _fill(q, "posting:location", where)
    if any(re.search(r"\b(live|living|reside)\b", norm(o)) for o in q.options):
        # options that say where I live ("I do not currently live in New York or San
        # Francisco - but I am willing to relocate"): the profile's willingness decides
        if c.profile.logistics.willing_to_relocate:
            return _pick_re(
                q, "profile:logistics.willing_to_relocate", r"do not .*live.*willing to relocate"
            )
        return None
    city = where.split(",")[0].strip()
    region = where.split(",")[1].strip() if "," in where else ""
    hit = choose_containing(q.options, [where, city, *([region] if region else [])])
    if hit is None:  # the posting's place is not among them: the one I would rather work from
        best = _best_office(q.options)
        return _fill(q, "rule:office-order", best) if best else None
    return _fill(q, "posting:location", hit)


@rule(
    r"listed as ['\u2019]?remote|in territory eligible"
    r"|confirm the (us|u s) state where you will be working"
)
def _remote_state(q: Question, c: FillContext, label: str) -> Decision | None:
    """ "If this opportunity is listed as 'Remote' ... confirm the US state where you will be
    working": a posting with an office is not remote - the option that says so ("NA - Did not
    Select Remote"). A remote posting is left for me (the state is my own)."""
    if re.search(r"\bremote\b", norm(c.location)):
        return None
    return _pick_re(q, "rule:not-remote", r"^n/?a\b|did not select remote|not remote")


@rule(r"relocat")
def _relocate(q: Question, c: FillContext, label: str) -> Decision | None:
    willing = c.profile.logistics.willing_to_relocate
    # (a plain "Yes" beside "I will not need to relocate" is still a yes / no)
    spelled = any(re.search(r"relocat", norm(o)) for o in q.options) and not any(
        norm(o) == "yes" for o in q.options
    )
    got = None if spelled else _yn(q, "profile:logistics.willing_to_relocate", willing)
    if got is None and q.options and willing:
        # "Yes - I'm in the Bay Area" / "No - but can relocate within 1-2 months" / "will not":
        # the option that says I can relocate - never the one that says I already live there
        for option in q.options:
            n = norm(option)
            if re.search(r"relocat", n) and not re.search(
                r"\b(not|unable|won t|cannot|can t|will not)\b[^.]{0,30}relocat", n
            ):
                return _fill(q, "profile:logistics.willing_to_relocate", option)
    return got


@rule(
    r"(in|at) (the|our|an) (office|on ?site)|on ?site|in ?person|hybrid|days (a|per) week"
    r"|\bcommute\b|(come|work) (in|into|from) (the|our|one of our|either) .*office"
)
def _onsite(q: Question, c: FillContext, label: str) -> Decision | None:
    if re.search(
        r"\b(require|need)\b[^?]{0,30}\b(travel|relocation)\b[^?]{0,15}\b(assistance|support|reimburse)",
        label,
    ):
        # "would you require travel assistance to attend the interview?": I would not
        return _yn(q, "constant:no-travel-assistance", False)
    ok = c.profile.logistics.onsite_ok
    if ok is None or not q.options and "?" not in q.label:
        return None
    n = norm(ok)
    if n in ("yes", "ok", "okay", "any", "anywhere", "onsite", "on site", "hybrid", "flexible"):
        return _yn(q, "profile:logistics.onsite_ok", True)
    if n in ("no", "remote", "remote only"):
        return _yn(q, "profile:logistics.onsite_ok", False)
    return None


@rule(
    r"(what|which) (programming )?(languages|technologies|tools)\b.*\b(used|worked|know|proficient"
    r"|experience)|languages and technologies|tech(nical)? stack|programming languages"
)
def _skills_text(q: Question, c: FillContext, label: str) -> Decision | None:
    """A box asking which languages / technologies I know: the profile's own skills list."""
    skills = c.profile.skills
    if q.options or not skills:
        return None
    seen: dict[str, None] = {}
    for group in ("languages", "ml_ai", "backend", "data", "infra", "frontend"):
        for item in skills.get(group, []):
            seen.setdefault(item, None)
    return _fill(q, "profile:skills", ", ".join(seen)) if seen else None


@rule(
    r"salary|compensation|pay (rate|expect|range)|hourly (rate|wage)|desired pay|rate expect"
    r"|(expected|desired|target) base pay|base pay (expect|range)"
    r"|\bote\b|on target earnings"
)
def _salary(q: Question, c: FillContext, label: str) -> Decision | None:
    if re.search(r"outside employment|commitments? to another employer", label):
        return _delegate(_salary, q, c, label)  # ("... for which you receive compensation")
    pay = c.profile.compensation.salary_expectation
    got = _pick(q, "profile:compensation.salary_expectation", [pay] if pay else [])
    if got is None and pay and q.options:
        annual = _annual(pay)
        band = _salary_band(q.options, annual) if annual else None
        if band:
            return _fill(q, "profile:compensation.salary_expectation", band)
    return got


_MONEY = re.compile(r"\$?\s*(\d[\d,]*(?:\.\d+)?)\s*(k)?", re.I)


def _annual(pay: str) -> float | None:
    """The yearly figure in "120000", "$120,000" or "$40/hour" (hours: 2,080 a year)."""
    found = _MONEY.search(pay)
    if not found:
        return None
    value = float(found.group(1).replace(",", "")) * (1000 if found.group(2) else 1)
    return value * 2080 if re.search(r"hour|/hr|per hr", pay.lower()) else value


def _salary_band(options: Sequence[str], annual: float) -> str | None:
    """The option whose range holds a yearly figure: "$115,000-$124,999", "less than $25,000",
    "$150,000 or above". None when no option is a money range."""
    for option in options:
        nums = [
            float(m.group(1).replace(",", "")) * (1000 if m.group(2) else 1)
            for m in _MONEY.finditer(option)
        ]
        if not nums or max(nums) < 1000:
            continue
        low = option.lower()
        if re.search(r"less than|under|below|up to", low) and len(nums) == 1:
            hit = annual < nums[0]
        elif (
            re.search(r"or (above|more|higher|over)|\+|and (above|over)|at least|over", low)
            and len(nums) == 1
        ):
            hit = annual >= nums[0]
        elif len(nums) >= 2:
            hit = nums[0] <= annual <= nums[1] + 1
        else:
            continue
        if hit:
            return option
    return None


@rule(
    r"(able|available|willing|comfortable|ok|okay)\b[^?]{0,40}\b(business hours|time ?zones?"
    r"|pacific|pst|eastern hours)"
    r"|\b(business hours|time ?zones?)\b[^?]{0,40}\b(able|available|willing|comfortable|overlap)"
)
def _working_hours(q: Question, c: FillContext, label: str) -> Decision | None:
    return _yn(q, "constant:working-hours", True)  # (said 2026-12-15: yes)


@rule(r"commutable distance|within (a )?commut\w+ (distance|range)")
def _commutable(q: Question, c: FillContext, label: str) -> Decision | None:
    # willing to relocate anywhere in the US, so within reach of the office (said 2026-12-15)
    return _yn(q, "profile:logistics.willing_to_relocate", c.profile.logistics.willing_to_relocate)


@rule(
    r"(consent|willing|agree|able)\b[^?]{0,40}\b(background check|background screening)"
    r"|(undergo|submit)[^?]{0,30}background"
)
def _background_check(q: Question, c: FillContext, label: str) -> Decision | None:
    if re.search(r"drug|screening test|polygraph", label):
        return None  # (a drug test is a question of its own)
    return _yn(q, "rule:consent-background-check", True)


@rule(
    r"\b(have|obtain\w*|complet\w*|pursu\w*|earn\w*|hold|working (on|towards))\b[^?]{0,50}"
    r"\b(ph ?d|doctorate|doctoral)\b"
)
def _phd(q: Question, c: FillContext, label: str) -> Decision | None:
    # a PhD I have, am completing or am working towards: the profile's degrees say
    has = any(re.search(r"ph ?d|doctor", norm(e.degree or "")) for e in c.profile.education)
    return _yn(q, "profile:education", has)


@rule(r"\b(indicted|convicted)\b[^?]{0,80}\b(criminal statut|22 cfr|itar|export|violat)")
def _indicted(q: Question, c: FillContext, label: str) -> Decision | None:
    return _yn(q, "constant:never-indicted", False)  # (said 2026-12-15: no)


@rule(r"\bcalifornia residents?\b")
def _california_notice(q: Question, c: FillContext, label: str) -> Decision | None:
    """ "Additional Information for California Residents": "Not a California Resident" unless
    the profile's state is California."""
    states = [norm(s) for s in (c.profile.personal.address.state or [])]
    if not q.options or any(s in ("ca", "california") for s in states):
        return None
    return _pick_re(
        q, "profile:personal.address.state", r"not a california resident|not applicable"
    )


@rule(
    r"\b(open|willing|able|available|ok|okay|comfortable) (to|for) (travel|traveling|travelling)\b"
)
def _travel(q: Question, c: FillContext, label: str) -> Decision | None:
    return _yn(q, "constant:travel", True)  # (said 2026-12-15: yes)


@rule(
    r"\b(return|going back|go back) to (a |an |my )?"
    r"(degree|school|university|college|studies|program)"
)
def _return_to_degree(q: Question, c: FillContext, label: str) -> Decision | None:
    # "Do you intend to return to a degree program after the internship?": no (said 2026-12-15)
    return _yn(q, "constant:no-return-to-degree", False)


@rule(
    r"available (for|to work) .*(entire|full|whole|duration|summer|internship)"
    r"|(entire|full) (duration|length|period) of"
    r"|(able|available|willing) to work full[- ]?time (during|for|throughout)"
    r"|will you be available (through|until|from|between|for the program)"
)
def _available_throughout(q: Question, c: FillContext, label: str) -> Decision | None:
    # Availability promises are mine to make (decided 2026-12-01): yes.
    return _yn(q, "constant:availability", True) if q.options or "?" in q.label else None


_EASTERN = {
    "nj", "ny", "ct", "ma", "pa", "ri", "vt", "nh", "me", "de", "md", "dc", "va", "wv", "oh",
    "ga", "fl", "nc", "sc",
}  # fmt: skip


@rule(r"\btime ?zone\b")
def _time_zone(q: Question, c: FillContext, label: str) -> Decision | None:
    # where I live (the profile's state); only the Eastern states are known here - another
    # state is left for review, never guessed
    state = c.profile.personal.address.state
    named = [state] if isinstance(state, str) else list(state or [])
    if any(norm(s) in _EASTERN for s in named) or any(
        re.search(r"new jersey|new york|connecticut|massachusetts|pennsylvania", norm(s))
        for s in named
    ):
        return _pick_re(q, "profile:personal.address.state", r"^eastern")
    return None


@rule(r"begin full[- ]?time (employment|work)[^?]{0,40}(end of|by the end)[^?]{0,20}academic year")
def _full_time_by_year_end(q: Question, c: FillContext, label: str) -> Decision | None:
    # "If you are currently a student, can you begin full time by the end of this academic year?
    # (applying to an internship: N/A-Intern)": the internship's own answer, else yes
    if c.internship:
        got = _pick_re(q, "rule:internship", r"\bn a\b[^?]{0,6}intern|^intern")
        if got is not None:
            return got
    return _yn(q, "constant:begin-full-time", True)


@rule(
    r"(spouse|domestic partner|dependent|child|sibling)[^?]{0,60}\b(current|employee|principal|"
    r"shareholder|partner)\b[^?]{0,40}\b(auditor|accounting firm)\b"
    r"|\bparticipate[d]? in any manner in an? (external|internal)[^?]{0,20}audit"
    r"|employed (with|by) the federal government|federal housing finance"
    r"|(start|maintain)[^?]{0,10}(any )?(outside )?employment[^?]{0,80}(does business with|"
    r"housing industry|conflict)"
    r"|actively use an? (real estate|broker|insurance|securities)[^?]{0,20}license"
    r"|(trade secrets|proprietary information)[^?]{0,80}"
    r"(obtained|from) [^?]{0,40}(another|previous|prior)"
    r"|(current or former|former or current) employee of [^?]{0,60}(auditor|accounting firm)"
    r"|(maintain|continue)[^?]{0,30}commitments? (to|with) (an|any )?other employer"
    r"|engaged in any (other )?outside employment"
    r"|restrictive (clauses?|covenants?)[^?]{0,90}(employer|limit)"
    r"|currently (have|subject to|bound by) (a |an |any )?non ?compete"
    r"|agreement[^?]{0,40}(current or former|former or current|previous|prior) employer"
    r"[^?]{0,40}(prevent|limit|restrict)"
    r"|ownership interest[^?]{0,80}(board position|supplier|vendor|does business)"
)
def _conflicts(q: Question, c: FillContext, label: str) -> Decision | None:
    # conflict-of-interest and disclosure questions (an employer's auditor, federal service,
    # outside business, a licence, another employer's secrets): none of them applies to me
    return _yn(q, "constant:no-conflict", False)


@rule(
    r"(interested in|open to|willing to) (being )?(considered|consider(ation)?)[^?]{0,30}"
    r"\bother\b[^?]{0,30}(positions?|roles?|jobs?|opportunit)"
    r"|considered for other (similar )?(positions?|roles?|jobs?|opportunit)"
)
def _other_positions(q: Question, c: FillContext, label: str) -> Decision | None:
    # more chances, not fewer: yes (the same spirit as the talent-community asks)
    return _yn(q, "constant:other-positions", True)


@rule(
    r"what type of work are you looking for"
    r"|type of (work|employment) (are you|you are) (looking|seeking)"
)
def _type_of_work(q: Question, c: FillContext, label: str) -> Decision | None:
    # Full-Time and/or Part-Time boxes: an internship is both (a summer full-time one, or part
    # time beside classes); any other role is full-time (said 2026-12: OPT full-time, CPT part)
    full = [o for o in q.options if re.search(r"full[- ]?time", o, re.I)]
    part = [o for o in q.options if re.search(r"part[- ]?time", o, re.I)]
    wanted = [*full, *part] if c.internship else full
    return _fill(q, "rule:type-of-work", *wanted) if wanted else None


@rule(r"^(employment|job) type( desired)?$|^(desired|preferred) (employment|job) type$")
def _employment_type_desired(q: Question, c: FillContext, label: str) -> Decision | None:
    # one list: a role that starts before the May graduation (a spring or winter internship) is
    # part time beside classes; anything later - an internship too - is full time (said 2026-12-18)
    beside_classes = bool(
        re.search(r"spring|winter|part[ -]?time|co-?op", f"{c.title} {c.employment_type}", re.I)
    )
    word = r"^part time$" if beside_classes else r"^full time$"
    return _pick_re(q, "rule:employment-type", word)


@rule(
    r"best time (to|for us to) (contact|reach|call)|(preferred|good) time to (contact|reach|call)"
)
def _best_time_to_contact(q: Question, c: FillContext, label: str) -> Decision | None:
    # any time works for me: the box that says so, else every box
    anytime = [o for o in q.options if re.search(r"any ?time", o, re.I)]
    wanted = anytime or list(q.options)
    return _fill(q, "rule:contact-any-time", *wanted) if wanted else None


@rule(
    r"prefer(red)?\b[^?]{0,40}\bcontacted by (phone|email|e-mail)"
    r"|(phone|email) or (phone|email)[^?]{0,30}\bprefer|preferred (method|way|means) of contact"
)
def _contact_by(q: Question, c: FillContext, label: str) -> Decision | None:
    return _pick_re(q, "rule:contact-by-email", r"e-?mail") if q.options else None


@rule(r"preferred contact (phone|number|email|information|details)|contact phone number or email")
def _contact_detail(q: Question, c: FillContext, label: str) -> Decision | None:
    # the form asks for how to reach me, having asked which way: my email
    return _fill(q, "profile:personal.email", c.profile.personal.email)


@rule(r"assignment start date|start date (of|for) (your )?(contract|assignment|temporary)")
def _contract_assignment_date(q: Question, c: FillContext, label: str) -> Decision | None:
    # the date of a past contract or temporary assignment with this employer (PNC: "If yes,
    # please enter your assignment start date"); I have none, and a start date of mine is wrong
    return _nothing(q, "only for a past contractor")


_PROFESSIONAL_LICENSE = (
    r"insurance|annuit|finra|securities|real estate|broker|notary|\bcpa\b|series \d+|mortgage"
    r"|nmls|financial (advisor|planner)|nursing|medical|\bbar (admission|license)"
)


@rule(
    r"\b(hold|have|possess|maintain)\b[^?]{0,40}\b(active|current|valid)\b[^?]{0,80}"
    r"\b(license|licence)s?\b"
    r"|\b(active|current|valid)\b[^?]{0,60}\b(license|licence)s?\b"
    r"|\bnmls\b|national mortgage licensing"
)
def _professional_license(q: Question, c: FillContext, label: str) -> Decision | None:
    # a professional license (insurance, FINRA, real estate...): none on my resume, so no. A
    # driver's license or any other kind is not decided here.
    if not re.search(_PROFESSIONAL_LICENSE, label):
        return _delegate(_professional_license, q, c, label)
    return _yn(q, "constant:no-professional-license", False)


@rule(r"reasons? for leaving (your |any )?(previous|prior|past|former|earlier) (employers?|jobs?)")
def _reasons_for_leaving(q: Question, c: FillContext, label: str) -> Decision | None:
    # said by the job history itself: the roles that ended. All internships: each ended on its
    # date. Anything else is not mine to explain by guess.
    ended = [e for e in c.profile.experience if not e.current]
    if not ended:
        return _fill(q, "profile:experience", "N/A")
    if all("intern" in e.title.lower() for e in ended):
        return _fill(
            q,
            "profile:experience",
            "All of my previous roles were internships with fixed end dates, and each one ended "
            "when the internship was over.",
        )
    return None


@rule(
    r"start date|when (can|could|would) you (start|begin|join)|available to start|earliest"
    r"|how soon (can|could|would|will) you (be able to )?(start|begin|join)"
    r"|notice period|start working|date available|when are you available|availability"
)
def _start(q: Question, c: FillContext, label: str) -> Decision | None:
    lg = c.profile.logistics
    first, second = (
        (lg.earliest_start_internship, lg.earliest_start_date)
        if c.internship
        else (lg.earliest_start_date, lg.earliest_start_internship)
    )
    when = first or second
    if not when:
        return None
    parsed = year_month(when)
    if q.options:
        hit = date_option(q.options, parsed) if parsed else None
        hit = hit or (first_day_from(q.options, parsed) if parsed else None)
        if not hit and parsed:  # "Within 2 weeks", "3-6 months": how soon from today
            hit = (
                relative_option(q.options, _start_date(when, parsed), c.today)
                or _season_option(q.options, parsed)
                or _later_option(q.options)
            )
        return _fill(q, "profile:logistics.earliest_start", hit) if hit else None
    return _fill(q, "profile:logistics.earliest_start", when)


def _start_date(when: str, parsed: tuple[int, int | None]) -> dt.date:
    """The day itself when the profile has one ("2027-05-24"), else the first of the month."""
    if m := re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", when.strip()):
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return dt.date(parsed[0], parsed[1] or 1, 1)


def _later_option(options: Sequence[str]) -> str | None:
    """No span reaches my date: the choice that says so ("Other", "Later", "More than ...")."""
    return next(
        (o for o in options if re.search(r"\b(other|later|more than|not sure)\b", norm(o))), None
    )


def _season_option(options: Sequence[str], parsed: tuple[int, int | None]) -> str | None:
    """ "Winter/January", "Winter (Jan - March)": the option naming that month or its season."""
    month = parsed[1] or 1
    name = month_name(month).lower()
    for option in options:
        if re.search(rf"\b({name}|{name[:3]})\b", option.lower()):
            return option
    season = {12: "winter", 1: "winter", 2: "winter", 3: "spring", 4: "spring", 5: "spring"}.get(
        month, "summer" if month < 9 else "fall"
    )
    hits = [o for o in options if season in o.lower()]
    return hits[0] if len(hits) == 1 else None


def _education(c: FillContext) -> Any:
    return c.profile.education[0] if c.profile.education else None


@rule(
    r"level of education|education level|highest (level|education)|highest (completed )?degree"
    r"|(what|which) degree|degree (are you|do you|you are)|current degree program"
)
def _degree(q: Question, c: FillContext, label: str) -> Decision | None:
    edu = _education(c)
    if edu is None:
        return None
    if not q.options:  # "highest completed degree, and in what field?": said in words, as I asked
        said = (
            f"{edu.degree} in {edu.major}, {edu.school}"
            if re.search(r"field|major|subject|what", label)
            else edu.degree
        )
        return _fill(q, "profile:education.degree", said)
    first = norm(edu.degree).split(" ")[0] if edu.degree else ""
    stems = [first, first + "s", first + "'s"] if first else []
    wanted = [*edu.degree_dropdown_labels, edu.degree, *stems]
    return _pick(q, "profile:education.degree", wanted)


@rule(
    r"\b(year|when)\b[^?]*\bgraduat\w*[^?]*\bbachelor|\bbachelor\w*[^?]*\b(graduat\w*|complet\w*)"
    r"[^?]*\byear\b"
)
def _bachelor_year(q: Question, c: FillContext, label: str) -> Decision | None:
    """ "What year did you graduate with a Bachelor's degree?": the year of my bachelor's degree,
    not of the one I am working on."""
    for edu in c.profile.education:
        if re.search(r"bachelor|b\.? ?s|b\.? ?e\b|b\.? ?tech", norm(edu.degree or "")):
            when = year_month(edu.end)
            if when is None:
                return None
            if q.options:
                hit = date_option(q.options, when)
                return _fill(q, "profile:education.end", hit) if hit else None
            return _fill(q, "profile:education.end", str(when[0]))
    return None


@rule(  # (a "GPA (Graduate)" question is about the GPA, which has its own rule)
    r"^(?!.*\bgpa\b).*(graduat|completion date|expected (end|completion)|degree (date|completion))"
)
def _graduation(q: Question, c: FillContext, label: str) -> Decision | None:
    if re.search(r"^(which|what) (school|university|college)\b", label):
        return _delegate(_graduation, q, c, label)  # "which school did you graduate from?"
    if q.options and re.match(r"(are|is|do|have|did) you\b", label):
        # a yes / no ("... or have graduated within the past 12 months?") is not a date: the next
        # rule that names it (enrolled, ...) decides
        return _delegate(_graduation, q, c, label)
    edu = _education(c)
    if edu is None or "high school" in label:
        return None
    when = year_month(edu.end)
    if when is None:
        return None
    year, month = when
    if q.options:
        hit = date_option(q.options, when)
        return _fill(q, "profile:education.end", hit) if hit else None
    if re.search(r"\byear\b", label) and not re.search(r"month|date|when", label):
        return _fill(q, "profile:education.end", str(year))
    if month is not None:
        return _fill(q, "profile:education.end", f"{month_name(month)} {year}")
    return _fill(q, "profile:education.end", str(year))


@rule(
    r"^(are|is|do) you .*(currently (enrolled|a student|attending|studying)|a current student"
    r"|enrolled in (a |an )?(college|university|degree))"
)
def _enrolled(q: Question, c: FillContext, label: str) -> Decision | None:
    edu = _education(c)
    if edu is None or not edu.end_is_expected:
        return None
    # "... enrolled as a student at Northeastern University?" asks about that school only:
    # yes when it is one of mine, otherwise no (a generic "a college or university" is a yes)
    named = re.search(
        r"\b(?:at|in|with) (?:the )?"
        r"((?!an? )[a-z0-9 ]*(?:university|college|institute)\b[a-z0-9 ]*)$",
        label,
    )
    if named:
        asked = named.group(1).strip()
        mine = [norm(n) for e in c.profile.education for n in (e.school, *e.school_dropdown_labels)]
        here = any(asked in m or m in asked for m in mine if m)
        return _yn(q, "profile:education.school", here)
    return _yn(q, "profile:education.end_is_expected", True)


@rule(r"school|university|college|institution|alma mater")
def _school(q: Question, c: FillContext, label: str) -> Decision | None:
    if re.search(r"\bgpa\b|grade point", label):
        return _gpa(q, c, label)  # "High school GPA" is about the GPA, not the school
    edu = _education(c)
    if edu is None:
        return None
    if re.search(r"high school|secondary|^(are|do|have|is|will|did) you", label):
        # ("Have you previously been employed by Acme University ...?" is about employment)
        return _delegate(_school, q, c, label)
    wanted = [*edu.school_dropdown_labels, edu.school]
    if q.options:
        hit = choose_school(q.options, wanted)  # (never another campus: Newark is not mine)
        if hit is None:  # a list without my school: its "Other" (2026-12-15)
            hit = choose(
                q.options, [*([edu.school_if_none] if edu.school_if_none else []), "Other"]
            )
        return _fill(q, "profile:education.school", hit) if hit else None
    got = _fill(q, "profile:education.school", edu.school)
    others = tuple(
        w
        for w in dict.fromkeys([*wanted, *([edu.school_if_none] if edu.school_if_none else [])])
        if w != edu.school
    )
    return replace(got, alternatives=others)


@rule(r"\bmajor\b|field of study|discipline|area of study|course of study")
def _major(q: Question, c: FillContext, label: str) -> Decision | None:
    edu = _education(c)
    if edu is None:
        return None
    got = _pick(q, "profile:education.major", [*edu.major_dropdown_labels, edu.major])
    if got is None and q.options:  # broad categories: "Engineering - Computer Science & Tech"
        hit = choose_containing(q.options, [*edu.major_dropdown_labels, edu.major])
        got = _fill(q, "profile:education.major", hit) if hit else None
    return got


def _degree_entry(c: FillContext, label: str) -> Any:
    """The education entry a "GPA (Undergraduate)" / "GPA (Graduate)" question is about."""
    entries = c.profile.education
    want = None
    if re.search(r"doctor|ph\.? ?d\b", label):
        want = r"ph\.? ?d|doctor"  # (none in the profile: the form's "not applicable")
    elif re.search(r"high school|secondary school|associate", label):
        want = r"high school|associate"
    elif "undergrad" in label:
        want = r"bachelor|b\.? ?(tech|s|e|a)\b|undergrad"
    elif "graduate" in label or "master" in label:
        want = r"master|m\.? ?(tech|s|e|a)\b|ph\.? ?d|doctor"
    if want is None:
        return entries[0] if entries else None
    return next((e for e in entries if re.search(want, e.degree.lower())), None)


@rule(r"seniority( level)?|career level|level of experience|experience level")
def _seniority(q: Question, c: FillContext, label: str) -> Decision | None:
    """I am a fresher (said 2026-12-07): the entry level as the list calls it - trainee / intern
    for an internship."""
    if not q.options:
        return _fill(q, "rule:fresher", "Entry level") if not c.internship else None
    patterns = (
        (
            r"\b(intern|internship|trainee)\b",
            r"\b(entry|junior|new grad|graduate|fresher|associate)\b",
        )
        if c.internship
        else (r"\b(entry|new grad|fresher)\b", r"\bjunior\b", r"\b(associate|graduate|trainee)\b")
    )
    for pattern in patterns:
        hit = _pick_re(q, "rule:fresher", pattern)
        if hit is not None:
            return hit
    return None


@rule(r"(current )?(student )?classification|class standing|(current )?year in (school|college)")
def _classification(q: Question, c: FillContext, label: str) -> Decision | None:
    """ "Freshman ... Senior / Graduate / Master's Candidate": a master's student not yet
    graduated is a master's candidate (else the graduate level); a bachelor's year is not
    inferred."""
    edu = _education(c)
    if edu is None or not q.options or not edu.end_is_expected:
        return None
    if not re.search(r"master|m\.? ?s\b|\bmba\b", edu.degree.lower()):
        return None
    after = re.search(
        r"end of|by the end|upon graduation|after (the )?(this )?(academic )?year", label
    )
    patterns = (
        (
            r"master s graduate|master graduate",
            r"^graduate\b",
            r"master s candidate|master candidate",
        )
        if after  # (a master's student finishing this year is a graduate by its end)
        else (r"master s candidate|master candidate", r"graduate student|^graduate\b")
    )
    for pattern in patterns:
        got = _pick_re(q, "profile:education.degree", pattern)
        if got is not None:
            return got
    return None


_GPA_AT_LEAST = re.compile(
    r"(\d(?:\.\d+)?) ?(?:\+|or (?:higher|above|better|more|greater))"
    r"|(?:at least|minimum(?: of)?|above|higher than|greater than) (\d(?:\.\d+)?)"
)


@rule(r"\bgpa\b|grade point|overall average|cumulative (average|gpa)")
def _gpa(q: Question, c: FillContext, label: str) -> Decision | None:
    edu = _degree_entry(c, label)
    if edu is None:
        return (
            _pick_re(q, "profile:education", r"not applicable|n a\b|other") if q.options else None
        )
    on_ten = any("out of 10" in norm(o) for o in q.options)
    four = (
        None
        if on_ten
        else (edu.gpa_4_scale or (edu.gpa if edu.gpa_scale in ("4", "4.0") else None))
    )
    value = four or edu.gpa
    if not value:
        return None
    if not q.options:
        return _fill(q, "profile:education.gpa", value)
    try:
        number = float(value)
    except ValueError:
        return None
    asked = _GPA_AT_LEAST.search(q.label.lower())
    if asked and yes_no(q.options, True) and yes_no(q.options, False):
        # "Do you have a cumulative GPA of 3.0 or higher?": a yes / no against the number
        floor = float(asked.group(1) or asked.group(2))
        return _yn(q, "profile:education.gpa", number >= floor)
    got = _pick(
        q,
        "profile:education.gpa",
        [value, f"{number:.1f} out of 4.0", f"{number:.2f}", f"{number:.1f}"],
    )
    if got is None and not on_ten:  # "3.75+", "3.41 - 3.74", "Below 3.4": the range it falls in
        band = gpa_band(q.options, number)
        got = _fill(q, "profile:education.gpa", band) if band else None
    return got


_EXAMS = {"sat": "SAT", "act": "ACT", "gre": "GRE"}


@rule(r"^(sat|act|gre)\b|\b(sat|act|gre) (score|composite|total|result)|score.*\b(sat|act|gre)\b")
def _exam(q: Question, c: FillContext, label: str) -> Decision | None:
    exam = next((e for e in _EXAMS if re.search(rf"\b{e}\b", label)), None)
    score = getattr(c.profile.exam_scores, exam) if exam else None
    if not score:
        return None
    source = f"profile:exam_scores.{exam}"
    if norm(score) in ("none", "never took", "did not take", "n a"):
        if not q.options:
            return _fill(q, source, "Did not take")
        return _pick_re(q, source, r"did not take|never took")
    if not q.options:
        return _fill(q, source, score)
    return _pick_re(q, source, rf"^{re.escape(norm(score))} out of")


@rule(r"essential functions")
def _essential(q: Question, c: FillContext, label: str) -> Decision | None:
    # "Can you perform the essential functions of the job, with or without accommodation?"
    # - yes for anyone applying (2026-12-04: say yes to what the form needs, they can decline me)
    return _yn(q, "rule:essential-functions", True)


@rule(r"employment history|ever worked (for|at)")
def _employment_history(q: Question, c: FillContext, label: str) -> Decision | None:
    """ "I have never worked for SpaceX ... / I am a former employee ...": the profile's
    previous employers say which; none of them named in the options means "never"."""
    names = {norm(n) for e in c.profile.previous_employers for n in e.names}
    asked = " ".join(norm(o) for o in q.options) + " " + label
    if any(n and n in asked for n in names):
        return None  # a company I did work for is in the question: mine to answer
    got = _pick_re(q, "profile:previous_employers", r"never worked|never been employed")
    return got or _previous(q, c, label)  # a plain "Have you ever worked at X?" is a yes / no


# "How did you hear about this job?": LinkedIn whenever the form has it (said by me,
# 2026-12-05), then the other job sites, then the generic ones, then "Other"
_HEARD_CANDIDATES = (
    "LinkedIn",
    "Indeed",
    "Handshake",
    "Job board",
    "Online job board",
    "Internet posting",
    "Job site",
    "Company website",
    "Company careers page",
    "Careers page",
    "Career site",
    "Website",
    "Internet",
    "Online",
    "Other",
)
# an option that names a person or an occasion, not a place I saw the posting: never ticked
# as a last resort, because it would be untrue
_NOT_A_SOURCE = re.compile(
    r"referr|employee|friend|recruit|event|fair|campus|universit|school|agency|professor"
    r"|family|colleague|alumni|networking|veteran|military|diversity|women|conference"
    r"|association|society"
)


_HEARD = (
    r"hear about|heard about|how did you (first |initially |originally )?(find|learn|come|hear)"
    r"|where did you (first |initially )?(find|see|learn|hear)|first learn(ed)? about"
    r"|source of (your )?application"
)


@rule(_HEARD)
def _heard(q: Question, c: FillContext, label: str) -> Decision | None:
    said = c.profile.logistics.how_heard
    wanted = [*([said] if said else []), *_HEARD_CANDIDATES]  # (what I said, then the others)
    source = "profile:logistics.how_heard" if said else "constant:how_heard"
    if not q.options and c.ats == "workday":
        # (Workday's source list shows its options only when opened, and may be a tree: every
        # wording, best first, goes to the page, which takes the best one it has)
        return _fill(q, source, *dict.fromkeys(wanted))
    if not q.options:
        return _fill(q, source, said or "LinkedIn")
    hit = choose(q.options, wanted)
    if hit is None:  # "Zoox Careers Page", "Company Career Site", "Indeed Job Board"
        hit = choose_containing(q.options, ("careers page", "career site", "career page",
            "company website", "job board", "job site", "website", "online"))  # fmt: skip
    if hit is None:  # still a required question: any place I could have seen it
        hit = next((o for o in q.options if not _NOT_A_SOURCE.search(norm(o))), None)
    return _fill(q, source, hit) if hit else None


_SEASONS = ("summer", "fall", "autumn", "winter", "spring")
_DURATION = re.compile(r"(\d+)(?:\s*(?:-|to)\s*(\d+))?\s*(month|week)", re.I)


def _months(option: str) -> float | None:
    found = _DURATION.search(option)
    if not found:
        return None
    low, high = int(found[1]), int(found[2] or found[1])  # a range counts by its middle
    return (low + high) / 2 / (4.345 if found[3].lower().startswith("week") else 1)


@rule(
    r"(length|duration) of (the |your |an? )?(internship|co op)|internship (length|duration)"
    r"|how long .*(internship|co op)"
)
def _internship_length(q: Question, c: FillContext, label: str) -> Decision | None:
    """How long an internship I can do: what the internship offers - three months (a summer),
    six for a co-op (said by me, 2026-12-05). The option nearest to that."""
    if not q.options:
        return None
    target = 6.0 if re.search(r"co ?op", norm(c.title)) else 3.0
    sized = [(abs(m - target), o) for o in q.options if (m := _months(o)) is not None]
    if not sized:
        return None
    return _fill(q, "rule:internship-length", min(sized, key=lambda s: s[0])[1])


@rule(
    r"internship terms?\b|co op terms?\b|(terms?|seasons?|sessions?) (are )?you (are )?"
    r"(able|available)|which (terms?|seasons?|sessions?)|what (terms?|seasons?|sessions?)"
)
def _internship_terms(q: Question, c: FillContext, label: str) -> Decision | None:
    """Which terms I can work: the one the job offers (its title says "Summer 2027"), else - the
    posting not saying - every option the form lists."""
    if not q.options:
        return None
    offered = [s for s in _SEASONS if s in norm(c.title)]
    mine = [o for o in q.options if any(s in norm(o) for s in offered)]
    if not mine:
        mine = list(q.options)
    return _fill(q, "rule:internship-terms", *(mine if q.multi else mine[:1]))


_AGE_RANGE = re.compile(
    r"under (\d+)|(\d+)\s*(?:-|to)\s*(\d+)"
    r"|(\d+)\s*(?:\+|or (?:older|over|more)|and (?:older|over|above))|over (\d+)"
)


def _age_in(option: str, age: int) -> bool:
    found = _AGE_RANGE.search(norm(option).replace("–", "-"))
    if not found:
        return False
    under, low, high, plus, over = found.groups()
    if under:
        return age < int(under)
    if low and high:
        return int(low) <= age <= int(high)
    return age >= int(plus or over)


@rule(r"\b(current|your) age\b|age (range|group|bracket)|how old are you")
def _age(q: Question, c: FillContext, label: str) -> Decision | None:
    """ "What is your current age?": a box takes the number, a list the range that holds it."""
    age = c.profile.eeo.age
    if age is None:
        return None
    if not q.options:
        return _fill(q, "profile:eeo.age", str(age))
    hit = next((o for o in q.options if _age_in(o, age)), None)
    return _fill(q, "profile:eeo.age", hit) if hit else None


@rule(r"communit(y|ies).*\b(belong|identify|part of)\b|\b(belong|identify).*communit(y|ies)")
def _communities(q: Question, c: FillContext, label: str) -> Decision | None:
    """ "Which of the following communities do you belong to?": the ones I named, as they are
    worded in the list; none named, nothing ticked."""
    named = c.profile.eeo.communities
    if not q.options or not named:
        return None
    # (what I named is a word of the option: "immigrant" is in "Refugee or immigrant")
    hits = [h for n in named if (h := choose(q.options, [n]) or choose_containing(q.options, [n]))]
    return _fill(q, "profile:eeo.communities", *dict.fromkeys(hits)) if hits else None


@rule(
    r"referred by|referral|employee referral|know anyone"
    r"|\brelatives?\b.*\b(employed|works?|working|retired)\b|\b(employed|works?)\b.*\brelatives?\b"
)
def _referral(q: Question, c: FillContext, label: str) -> Decision | None:
    if q.options or "?" in q.label:
        got = _yn(q, "constant:no_referral", False)
        if got is None and q.options:  # a list of relations: "None of the above applies to me."
            got = _pick_re(
                q, "constant:no_referral", r"^none\b|not applicable|\bn a\b|no relatives?"
            )
        return got
    return None


@rule(
    r"(previously|ever|before) (worked|employed|been employed)|former (\w+ )?(employee|contractor)"
    r"|worked (here|for|at)"
    r"|(worked|employed) (with|by) us\b|\bwith us before\b"
    r"|(provided|performed) services (to|for)|(contract|temporary) (worker|employee)|consultant"
    r"|contingent worker|(contract|contractor) or contingent|working as a contract"
    # said 2026-12-15: any company but my own - history with them, interviewed / interned /
    # employed there before, a current employee or contractor - is a no
    r"|\bhistory with\b"
    r"|\b(interviewed|interned|employed|worked|applied)\b[^?]*\b(before|previously)\b"
    r"|\bpreviously (been )?(employed|associated|worked|a student)\b"  # (a university's own)
    r"|\bever (interviewed|interned|applied)\b|\bcurrently (employed|work(ing)?) (by|for|at)\b"
    r"|\bpreviously (been )?considered\b"
    r"|\b(current|previous) (employee|contractor|or previous)\b|\bcurrent contractor\b"
    r"|\bdid you (previously|ever) work (for|at)\b"
    r"|\bare you (currently |presently )?(an? )?employee of\b"
)
def _previous(q: Question, c: FillContext, label: str) -> Decision | None:
    p = c.profile
    mine = norm(c.company)
    for employer in p.previous_employers:
        if any(norm(n) == mine or (mine and mine in norm(n)) for n in employer.names):
            return _yn(q, "profile:previous_employers", employer.worked_here_before)
    source = "profile:worked_here_before_default"
    got = _yn(q, source, p.worked_here_before_default)
    if got is None and q.options and not p.worked_here_before_default:
        # "I have not worked at DoorDash" / "I have not previously been employed at Affirm": the
        # options are not a Yes / No, but one of them says no (said by me, 2026-12-05)
        got = _pick_re(
            q,
            source,
            r"\b(have not|haven t|never|not previously|not ever|none|not to my knowledge)\b",
        )
    return got


@rule(
    r"^(what is |what s |please (enter|provide|give) )?(your |the best )?(best )?"
    r"(mobile |cell |contact |phone )?(phone|telephone|mobile|cell)( number)?$"
)
def _phone_number_box(q: Question, c: FillContext, label: str) -> Decision | None:
    # "What is your phone number?" as a question of its own (Workday's extra questions)
    who = c.profile.personal
    if q.options or not who.phone:
        return None
    return _fill(q, "profile:personal.phone", who.phone)


@rule(r"^(phone|mobile|cell)[^?]{0,20}whatsapp|whatsapp (phone |mobile )?(number|no)\b")
def _whatsapp_number(q: Question, c: FillContext, label: str) -> Decision | None:
    # a box for the number itself (a yes/no about being texted is the consent rule's)
    who = c.profile.personal
    if q.options or not (who.phone or who.phone_e164):
        return None
    return _fill(q, "profile:personal.phone", who.phone or who.phone_e164 or "")


@rule(
    r"conflicts? of interest"
    r"|(related to|relationship with|relatives?|family members?|immediate family)\b[^?]*"
    r"\b(employ|work(s|ing)? (for|at|with)|official)"
    r"|close (personal )?relationships?\b[^?]*\bwork"
    r"|work(ing)? for or with (a|an) (dealer|partner|supplier|reseller)"
    r"|(partner|reseller) of\b"
    r"|outside business activit|investment[^?]{0,40}(5 |five )(percent|%)|familial relationship"
    r"|(working|worked|work) on a project (with|for)"
    r"|(family|relatives?)\b[^?]{0,50}\b(health ?care|physician|clinician|medical) "
    r"|(family|personal)\b[^?]{0,40}\brelationships? with\b[^?]*\bemployee"
    r"|have a relationship\b[^?]{0,40}\bwith (anyone|someone)\b[^?]*\b(employed|works?)\b"
    r"|to the best of your knowledge\b.*\bmember of your (immediate )?(family|household)"
    r"|to the best of your knowledge are you a (current or former|former or current) employee"
)
def _conflict(q: Question, c: FillContext, label: str) -> Decision | None:
    # said 2026-12-15: a conflict of interest, and any relative or close friend who works at the
    # company, is always no
    source = "constant:no-conflict-of-interest"
    got = _yn(q, source, False)
    return got or _pick_re(q, source, r"\b(no|none|not)\b")


@rule(
    r"english (level|proficiency|language|fluency|skills?)|level of english"
    r"|proficiency (level )?in english|how (well|good|fluent)[^?]*english"
)
def _english(q: Question, c: FillContext, label: str) -> Decision | None:
    # said 2026-12-15: always the highest level (C2 / C1 / native / fluent, whichever is on top)
    if not q.options:
        return _fill(q, "constant:english-level", "Fluent")
    top = highest_level(q.options)
    return _fill(q, "constant:english-level", top) if top else None


@rule(
    # general experience only: not "years of Python experience", "years of experience with AWS"
    r"(?:total|how many)(?: number of)? (?:years|yrs)(?: of)?"
    r"(?: (?:relevant|professional|work|industry|post college|full time|overall|related))*"
    r" experience(?!.*\b(?:with|using)\b)(?!.*\bin (?!this specific|a related|total|all))"
)
def _total_years(q: Question, c: FillContext, label: str) -> Decision | None:
    # said 2026-12-15: 1 when the question counts internships or my part-time lecturing, else 0
    counts_mine = re.search(r"intern|part[- ]?time|co-?op|lectur", label)
    years = 1 if counts_mine else 0
    if q.options:  # "Fewer than 2 | 2 - 4 | 5 - 9 | 10+": the band my number is in
        band = years_option(q.options, years)
        return _fill(q, "constant:total-years", band) if band else None
    return _fill(q, "constant:total-years", str(years))


_STATES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA",
    "colorado": "CO", "connecticut": "CT", "delaware": "DE", "florida": "FL", "georgia": "GA",
    "hawaii": "HI", "idaho": "ID", "illinois": "IL", "indiana": "IN", "iowa": "IA",
    "kansas": "KS", "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD",
    "massachusetts": "MA", "michigan": "MI", "minnesota": "MN", "mississippi": "MS",
    "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV", "new hampshire": "NH",
    "new jersey": "NJ", "new mexico": "NM", "new york": "NY", "north carolina": "NC",
    "north dakota": "ND", "ohio": "OH", "oklahoma": "OK", "oregon": "OR", "pennsylvania": "PA",
    "rhode island": "RI", "south carolina": "SC", "south dakota": "SD", "tennessee": "TN",
    "texas": "TX", "utah": "UT", "vermont": "VT", "virginia": "VA", "washington": "WA",
    "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
}  # fmt: skip

_US_PLACE = re.compile(
    r"\b(" + "|".join(sorted(_STATES, key=len, reverse=True)) + r"|san francisco|sf|bay area"
    r"|silicon valley|seattle|austin|boston|chicago|los angeles|nyc|denver|atlanta|houston|dallas"
    r"|phoenix|portland|san diego|san jose|miami|philadelphia|pittsburgh|washington dc"
    r"|new york city|brooklyn|manhattan|queens|hoboken|newark|jersey city|new brunswick"
    r"|princeton)\b"
)


_IN_US = re.compile(
    r"\b(based|located|living|residing|live|reside|resident)\b.* in the "
    r"(united states|u s|usa|us)\b"
)


@rule(
    r"(are you )?a resident of (the state of )?[a-z ]+\??$|reside in (the state of )?[a-z ]+"
    r"|(based|located|living|residing) in the (united states|u s|usa|us)\b"
)
def _resident(q: Question, c: FillContext, label: str) -> Decision | None:
    """ "Are you a resident of California?" against the address state in the profile; "Are you
    based in the United States?" against its country."""
    address = c.profile.personal.address
    if _IN_US.search(label) and not any(re.search(rf"\b{n}\b", label) for n in _STATES):
        country = norm(address.country or "united states")
        us = country in ("us", "usa", "u s", "u s a", "united states", "united states of america")
        return _yn(q, "profile:personal.address.country", us)
    states = c.profile.personal.address.state
    if not states:
        return None
    asked = next((abbr for name, abbr in _STATES.items() if re.search(rf"\b{name}\b", label)), None)
    if asked is None:
        return None
    mine = {norm(s) for s in states}
    lives = asked.lower() in mine or any(n in mine for n, a in _STATES.items() if a == asked)
    return _yn(q, "profile:personal.address.state", lives)


@rule(r"preferred (first |last |family )?name|what would you like us to call you|go by")
def _preferred(q: Question, c: FillContext, label: str) -> Decision | None:
    who = c.profile.personal
    if re.search(r"preferred (last|family) name", label):
        return _pick(q, "profile:personal.last_name", [who.last_name])
    return _pick(q, "profile:personal.preferred_name", [who.preferred_name or who.first_name])


@rule(r"pronunciation")
def _pronunciation(q: Question, c: FillContext, label: str) -> Decision | None:
    return None


@rule(r"pronouns?\b")
def _pronouns(q: Question, c: FillContext, label: str) -> Decision | None:
    said = c.profile.personal.pronouns or c.profile.eeo.pronouns
    return _pick(q, "profile:personal.pronouns", [said] if said else [])


def _link(q: Question, source: str, url: str | None) -> Decision | None:
    return _pick(q, source, [url] if url else [])


@rule(r"linkedin")
def _linkedin(q: Question, c: FillContext, label: str) -> Decision | None:
    return _link(q, "profile:links.linkedin", c.profile.links.linkedin)


@rule(r"github")
def _github(q: Question, c: FillContext, label: str) -> Decision | None:
    return _link(q, "profile:links.github", c.profile.links.github)


@rule(r"portfolio|personal (site|website)|\bwebsite\b|\bblog\b")
def _portfolio(q: Question, c: FillContext, label: str) -> Decision | None:
    return _link(q, "profile:links.portfolio", c.profile.links.portfolio)


@rule(r"scholar")
def _scholar(q: Question, c: FillContext, label: str) -> Decision | None:
    return _link(q, "profile:links.google_scholar", c.profile.links.google_scholar)


@rule(
    r"street address|mailing address|home address|^address"
    r"|(provide|enter|list) (your )?permanent (home |mailing )?address"
)
def _street(q: Question, c: FillContext, label: str) -> Decision | None:
    a = c.profile.personal.address  # (my permanent address is this one: said 2026-12-16)
    state = a.state[0] if a.state else None
    if not (a.street and a.city and state and a.postal_code):
        return None
    return _fill(q, "profile:personal.address", f"{a.street}, {a.city}, {state} {a.postal_code}")


@rule(r"zip|postal")
def _zip(q: Question, c: FillContext, label: str) -> Decision | None:
    return _pick(
        q, "profile:personal.address.postal_code", [c.profile.personal.address.postal_code or ""]
    )


_COUNTRY_WORDS = ("United States of America", "United States", "USA", "US")


@rule(
    r"^(what is your )?country( of (current )?residence| region| where you (live|reside))?$"
    r"|^country of current residence|^(current )?country$|^what is your country\b"
    r"|^in which country (do you|are you) (currently )?(live|reside|based)"
)
def _country(q: Question, c: FillContext, label: str) -> Decision | None:
    """The country I live in (said 2026-12-07: "United States of America", "USA", "United
    States" - whichever the list has)."""
    country = c.profile.personal.address.country
    if not country:
        return None
    us = norm(country) in ("us", "usa", "u s a", "united states", "united states of america")
    words = list(_COUNTRY_WORDS) if us else [country]
    if not q.options:
        return _fill(q, "profile:personal.address.country", words[0])
    hit = choose(q.options, words)
    return _fill(q, "profile:personal.address.country", hit) if hit else None


@rule(
    r"^(what is your )?state ?(/|or)? ?(province|region)|^state (province|region)"
    r"|^(your )?state( of (residence|residency))?$"
)
def _state_text(q: Question, c: FillContext, label: str) -> Decision | None:
    """ "State / Province / Region": the state I live in, in full."""
    name = state_name(c.profile)
    if not name:
        return None
    if q.options:
        return _pick(
            q, "profile:personal.address.state", [name, *(c.profile.personal.address.state or [])]
        )
    return _fill(q, "profile:personal.address.state", name)


@rule(r"authori[sz]ation to work in the (country|u s|us|united states) where you (live|reside)")
def _authorization_choices(q: Question, c: FillContext, label: str) -> Decision | None:
    """Choices that join "authorized to work" and "sponsorship": authorized, and the one that
    says I need a company to sponsor me (the profile's answers, said 2026-12-15)."""
    w = c.profile.work_authorization
    if not q.options or w.authorized_us is not True:
        return None
    needs = w.require_sponsorship_now_or_future
    for option in q.options:
        n = norm(option)
        if not re.search(r"\bauthori[sz]ed\b", n) or "not authori" in n or "sponsor" not in n:
            continue
        no_need = re.search(r"\b(do not|don t|not|no)\b[^.]{0,20}\b(need|require)\b", n)
        if needs is True and not no_need and re.search(r"\b(require|need)", n):
            return _fill(q, "profile:work_authorization", option)
        if needs is False and no_need:
            return _fill(q, "profile:work_authorization", option)
    return None


@rule(r"\b(enlisted|reserves?|national guard)\b")
def _serving(q: Question, c: FillContext, label: str) -> Decision | None:
    """ "Will you be serving as enlisted personnel in the Reserves or National Guard?": no - I
    have never served (said 2026-12-15)."""
    if c.profile.eeo.veteran_status is not False:
        return None
    return _yn(q, "profile:eeo.veteran_status", False)


@rule(r"\b(ever )?served or (are you )?currently serving\b|\bhave you (ever )?served in the\b")
def _ever_served(q: Question, c: FillContext, label: str) -> Decision | None:
    """ "Have you ever served or are you currently serving in the United States Armed Forces?":
    no - I have never served (said 2026-12-15)."""
    if c.profile.eeo.veteran_status is not False:
        return None
    got = _yn(q, "profile:eeo.veteran_status", False)
    if got is None and q.options:  # a list of veteran classifications: "I am not a veteran"
        got = _pick_re(q, "profile:eeo.veteran_status", _NOT_A_VETERAN)
    return got


# An option that says plainly "I am not a veteran" - the whole option, nothing added: "not a
# veteran, but a military spouse" and "a veteran, just not a protected one" are other answers.
_NOT_A_VETERAN = (
    r"^(?!.*\b(spouse|but|just|however|except|dependent)\b)(?:"
    r"(?:i am |am |i m )?(?:not|no longer) (?:a )?(?:protected )?veterans?"
    r"(?: or have any military affiliation| or protected veteran| protected or otherwise)?"
    r"|(?:i am )?(?:a )?non ?veterans?"
    r"|i (?:have )?never served(?: in the (?:us |u s )?(?:military|armed forces))?"
    r"|i have no military service"
    r"|no|no (?:i|we) (?:am|do|have) not[a-z ]*"
    r")$"
)


@rule(
    r"^(what is )?(your )?(current )?military (status|service)\b"
    r"|\b(your|current) military (status|service)\b"
)
def _military_status(q: Question, c: FillContext, label: str) -> Decision | None:
    """ "What is your military status?": from the profile's veteran answer - not a veteran."""
    if c.profile.eeo.veteran_status is not False:
        return None
    return _pick_re(
        q,
        "profile:eeo.veteran_status",
        _NOT_A_VETERAN,
    )


@rule(r"\bveriff\b|(identity|id) verification|verify (my|your) identity|confirm candidate identity")
def _identity_check(q: Question, c: FillContext, label: str) -> Decision | None:
    """ "Do you agree to complete a quick ID verification (Veriff)?": yes, required or not
    (said 2026-12-08)."""
    got = _yn(q, "rule:identity-verification", True)
    if got is None and q.options:
        yes = affirm_option(q.options)
        got = _fill(q, "rule:identity-verification", yes) if yes else None
    return got


@rule(r"(select|choose) the location you (intend to|will|plan to|would) work from")
def _work_from(q: Question, c: FillContext, label: str) -> Decision | None:
    """Remote work "from a location listed below": the state I live in ("New Jersey (NJ)")."""
    name = state_name(c.profile)
    if not q.options or not name:
        return None
    hit = choose_containing(q.options, [name])
    return _fill(q, "profile:personal.address.state", hit) if hit else None


@rule(r"^(your )?legal (first|given|last|family) name$|personal e ?mail")
def _legal_name(q: Question, c: FillContext, label: str) -> Decision | None:
    """A form's own "Legal First Name" / "Legal Last Name" / "personal email ID" box."""
    who = c.profile.personal
    if q.options:
        return None
    if "mail" in label:
        return _fill(q, "profile:personal.email", who.email)
    if re.search(r"first|given", label):
        return _fill(q, "profile:personal.first_name", who.first_name)
    return _fill(q, "profile:personal.last_name", who.last_name)


@rule(r"which state|what state|\bstate\b.*(located|reside|live)|(located|reside|live).*\bstate\b")
def _state(q: Question, c: FillContext, label: str) -> Decision | None:
    return _pick(q, "profile:personal.address.state", list(c.profile.personal.address.state or []))


@rule(
    r"\bcity\b|where are you (currently )?(located|based|living)|current location|location \(city"
    r"|^location\??$|where do you (currently )?(live|reside)"
)
def _city(q: Question, c: FillContext, label: str) -> Decision | None:
    a = c.profile.personal.address
    state = a.state[0] if a.state else None
    if not a.city:
        return None
    # "City" alone wants the city; "City and State" / "City, State" wants both
    both = state and (not re.search(r"\bcity\b", label) or re.search(r"\bstate\b", label))
    where = f"{a.city}, {state}" if both else a.city
    got = _pick(q, "profile:personal.address", [where, a.city])
    if got is None and q.options:
        # regions the company lists ("Bay Area", "Boston metro", "Other US location (open to
        # relocation)"): mine is none of them, so the "other" one - open to relocating if I am
        willing = c.profile.logistics.willing_to_relocate
        for pattern in (
            r"other .*(us|united states).*(open to )?relocat" if willing else r"other .*remote",
            r"^other\b",
        ):
            got = _pick_re(q, "profile:personal.address", pattern)
            if got is not None:
                break
    return got


@rule(r"current (company|employer)|most recent (company|employer)")
def _employer(q: Question, c: FillContext, label: str) -> Decision | None:
    current = [e for e in c.profile.experience if e.current]
    return _pick(q, "profile:experience.current", [current[0].company] if current else [])


@rule(r"current (title|position|role)|job title")
def _job_title(q: Question, c: FillContext, label: str) -> Decision | None:
    current = [e for e in c.profile.experience if e.current]
    return _pick(q, "profile:experience.current", [current[0].title] if current else [])


# Voluntary self-identification (EEO): the profile's answer, never inferred.
def _eeo(q: Question, c: FillContext, label: str) -> Decision | None:
    e = c.profile.eeo
    src = "profile:eeo."

    def tri(truth: bool | str | None, yes: str, no: str, name: str) -> Decision | None:
        if truth is None:
            return None
        if truth == "decline":
            hit = decline_option(q.options)
            return _fill(q, src + name, hit) if hit else None
        pattern = yes if truth else no
        for option in q.options:
            if re.search(pattern, norm(option)):
                return _fill(q, src + name, option)
        return _yn(q, src + name, bool(truth))

    if "veteran" in label:
        return tri(
            e.veteran_status,
            r"identify as one or more|am a (protected )?veteran|^yes",
            _NOT_A_VETERAN,
            "veteran_status",
        )
    # ("... unless you require an accommodation for a disability" is the office question: the
    # word sits in its exception, so only the part before it says what is being asked)
    if "disabilit" in re.split(r"\b(?:unless|except|barring|absent)\b", label)[0]:
        return tri(
            e.disability_status,
            r"^yes|i have a disability",
            r"^no\b|do not have a disability",
            "disability_status",
        )
    if re.search(r"hispanic|\blatin[oax]", label):
        got = tri(e.hispanic_latino, r"^yes", r"^no\b", "hispanic_latino")
        # ("select the ethnicity you identify with ... (not Hispanic or Latino)" over a list of
        # categories is the race question, not the yes / no one)
        if got is not None or not re.search(r"\brace\b|ethnic", label):
            return got
    if re.search(r"lgbt|\blgb\b|lesbian|bisexual|sexual orientation|orientation", label):
        # ("Do you consider yourself a member of the LGB community?" is a yes / no question,
        # not the list of orientations: the profile's yes / no answers it)
        yes_no = any(re.match(r"(yes|no)\b", norm(o)) for o in q.options)
        if e.sexual_orientation and not (yes_no and e.lgbtq is not None):
            return _pick(q, src + "sexual_orientation", list(e.sexual_orientation))
        return tri(e.lgbtq, r"^yes", r"^no\b", "lgbtq")
    if re.search(r"transgender|trans experience|gender (identity )?(is )?different from", label):
        return tri(e.transgender, r"^yes", r"^no\b", "transgender")
    if re.search(r"gender|\bsex\b", label):
        return _pick(q, src + "gender", gender_words(e.gender))
    if re.search(r"\brace\b|ethnic|categories describe you", label):
        wanted = [*e.race_dropdown_labels, *([e.race_ethnicity] if e.race_ethnicity else [])]
        got = _pick(q, src + "race_ethnicity", wanted)
        if q.multi and e.race_ethnicity and "asian" in norm(e.race_ethnicity):
            # "select up to 2": Asian and South Asian, as the list spells them - never East or
            # Southeast Asian, never Pacific Islander
            mine = [
                o for o in q.options
                if re.search(r"\basian\b", norm(o))
                and not re.search(r"\b(east|southeast|south east|pacific)\b", norm(o))
            ]  # fmt: skip
            said = _LIMIT.search(label)
            cap = (
                (int(said.group(1)) if said.group(1).isdigit() else _NUMBERS[said.group(1)])
                if said
                else None
            )
            if mine:
                return _fill(q, src + "race_ethnicity", *(mine[:cap] if cap else mine))
        return got
    return None


# (the full state name -> its abbreviation: `_STATES`, above)
def state_name(profile: Profile) -> str | None:
    """The state spelled out ("New Jersey"), from whichever form the profile holds it in."""
    by_abbr = {abbr.lower(): name.title() for name, abbr in _STATES.items()}
    for state in profile.personal.address.state or []:
        s = state.strip()
        if s.lower() in _STATES:
            return s.title()
        if s.lower() in by_abbr:
            return by_abbr[s.lower()]
    return None


def place(profile: Profile) -> str | None:
    """ "City, State, United States" as a place search offers it - None unless the profile has a
    US city and state."""
    a = profile.personal.address
    state = state_name(profile)
    country = (a.country or "United States").lower().replace(".", " ").strip()
    us = {"us", "usa", "u s", "u s a", "united states", "united states of america"}
    if a.city and state and country in us:
        return f"{a.city}, {state}, United States"
    return None


_A_CLAIM = re.compile(r"\b(certify|attest|declare|swear|warrant)\b")
_TYPE_WORD = re.compile(
    r"\btype\s+(?:the\s+word\s+)?[\"\u201c'\u2018]?([A-Za-z0-9]{2,20})[\"\u201d'\u2019]?"
    r"\s+(?:below|here|in the (?:box|field)|to continue)",
    re.I,
)
_ACK_OPTION = re.compile(
    r"^i (willingly |hereby |freely )?(have read|acknowledge|accept|agree|understand|consent)"
    r"|^(acknowledge|accept|agree|confirm)\b"
)
_SELF_ID_KEYS = re.compile(r"^eeo\[")
_SIGNATURE = re.compile(r"signature|self[- ]identification date", re.I)

# "Do you have production experience with GenAI?" / "Have you used AWS Bedrock ...?" (said
# 2026-12-07: I am a fresher; anything on my resume I have done for 3+ years, anything else is
# not applicable). Registered last: every more particular rule is asked first.
_EXPERIENCE_Q = re.compile(
    r"^(do|have|did|are) you\b.{0,80}\b(experience|fluency|used|worked|shipped|built|deployed"
    r"|conducted|familiar|owned|led|designed|architected)\b"
    r"|\bat least \w+ (\+ )?years? of [^?]*experience"
)
# a form's word for a skill -> the words a resume uses for it
_SKILL_SYNONYMS = {
    "genai": ("llm", "rag", "generative ai", "large language model"),
    "generative ai": ("llm", "rag", "genai", "large language model"),
    "llm": ("large language model", "genai", "generative ai"),
    "large language model": ("llm",),
    "machine learning": ("ml",),
    "deep learning": ("pytorch", "tensorflow"),
}
_GENERIC_SKILLS = {"ai", "ml", "api", "apis", "cs", "it", "ui", "ux", "c", "r", "go"}


def _singular(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def _my_skills(c: FillContext) -> list[str]:
    """My skills as they may appear in a question: singular and plural, with their synonyms."""
    seen: dict[str, None] = {}
    for items in c.profile.skills.values():
        for item in items:
            n = norm(item)
            if len(n) < 3 or n in _GENERIC_SKILLS:
                continue
            one = " ".join(_singular(w) for w in n.split())
            for form in (n, one, one + "s"):
                seen.setdefault(form, None)
    for form in list(seen):
        for word, also in _SKILL_SYNONYMS.items():
            if form in also:
                seen.setdefault(word, None)
    return list(seen)


@rule(_EXPERIENCE_Q.pattern)
def _experience_with(q: Question, c: FillContext, label: str) -> Decision | None:
    if q.kind is Kind.ELIGIBILITY or re.search(
        r"gender|transgender|veteran|military|disabilit", label
    ):
        return None  # ("a person of transgender experience" is not a skill)
    if (
        not q.options
        or yes_no(q.options, True) is None
        and not any(norm(o).startswith(("yes", "no")) for o in q.options)
    ):
        return None  # (a box to write in is for a drafted answer)
    named = [s for s in _my_skills(c) if re.search(rf"\b{re.escape(s)}\b", label)]
    if named:
        modest = _pick_re(q, "profile:skills", r"^yes\b.*\b(once|some|1|one|few)\b")
        return modest or _pick_re(q, "profile:skills", r"^yes\b")
    na = _pick_re(q, "rule:not-on-resume", r"not applicable|^n a\b")
    return na or _pick_re(q, "rule:not-on-resume", r"^no\b")


# --- the decision ------------------------------------------------------------------------


_FIRST = re.compile(r"^(your )?(legal )?(first|given) name( \(.*\))?$")
_LAST = re.compile(r"^(your )?(legal )?(last|family|sur) ?name( \(.*\))?$")
_FULL = re.compile(r"^(your )?((legal|full|preferred) )*name$")
_PHONE = re.compile(r"^(your )?(mobile |cell |contact )?(phone|telephone|mobile|cell)( number)?$")
_EMAIL = re.compile(r"^(your )?(personal )?e ?mail( address)?$")
EDUCATION_KEY = "_systemfield_education_history"


def _ashby_fixed(q: Question, c: FillContext) -> Decision | None:
    """Ashby's fixed fields: its own `_systemfield_*` ids, and the plain boxes everyone has
    (name, phone, email) that a company adds as custom fields with ids of their own."""
    who = c.profile.personal
    label = norm(q.label)
    if q.key == "_systemfield_resume":
        return _fill(q, "resume:chosen", c.resume_path)
    if q.key == EDUCATION_KEY:  # written entry by entry (`app.fillers.ashby`)
        return _fill(q, "profile:education", "entries")
    if q.key == "_systemfield_location":
        where = place(c.profile)
        return _fill(q, "profile:personal.address", where) if where else None
    if q.key == "_systemfield_name":
        return _fill(
            q, "profile:personal.full_name", who.full_name or f"{who.first_name} {who.last_name}"
        )
    if q.key == "_systemfield_email":
        return _fill(q, "profile:personal.email", who.email)
    if q.options or q.is_file or "date" in q.field_types:
        return None
    if _FIRST.match(label):
        return _fill(q, "profile:personal.first_name", who.first_name)
    if _LAST.match(label):
        return _fill(q, "profile:personal.last_name", who.last_name)
    if _FULL.match(label):
        return _fill(
            q, "profile:personal.full_name", who.full_name or f"{who.first_name} {who.last_name}"
        )
    if _PHONE.match(label):
        return _fill(q, "profile:personal.phone", who.phone)
    if _EMAIL.match(label):
        return _fill(q, "profile:personal.email", who.email)
    return None


def _fixed(q: Question, c: FillContext) -> Decision | None:
    """Lever's fixed fields, by the input's own name."""
    who = c.profile.personal
    key = q.key
    if c.ats == "ashby":
        return _ashby_fixed(q, c)
    if key == "resume":
        return _fill(q, "resume:chosen", c.resume_path)
    if key == "first_name":
        return _fill(q, "profile:personal.first_name", who.first_name)
    if key == "last_name":
        return _fill(q, "profile:personal.last_name", who.last_name)
    if key == "preferred_name":
        if who.preferred_name:
            return _fill(q, "profile:personal.preferred_name", who.preferred_name)
        return Decision(key, Outcome.BLANK, "-", (), "optional: left empty")
    if key == "opportunityLocationId" and q.options:
        # Lever's "which of our offices?" list: my preference order (New York, California, the
        # big cities), else the first office there is - never left empty (said 2026-12-07)
        offices = [o for o in q.options if norm(o) not in ("select", "")]
        best = _best_office(offices)
        return _fill(q, "rule:office-preference", best) if best else None
    if key == "cover_letter":  # Greenhouse: a file or typed text; the letter isn't written yet
        if q.required:
            return _review(q, "a required cover letter: not drafted for Greenhouse forms yet")
        return Decision(key, Outcome.BLANK, "-", (), "optional: left empty")
    if key == "name":
        return _fill(
            q, "profile:personal.full_name", who.full_name or f"{who.first_name} {who.last_name}"
        )
    if key == "email":
        return _fill(q, "profile:personal.email", who.email)
    if key == "phone":
        if c.ats == "greenhouse" and who.phone_e164:  # its box picks the country from the +code
            return _fill(q, "profile:personal.phone_e164", who.phone_e164)
        return _fill(q, "profile:personal.phone", who.phone)
    if key == "comments":
        return Decision(key, Outcome.BLANK, "-", (), "optional: left empty")
    if key.startswith("urls["):
        site = key[5:-1].lower()
        link = {
            "linkedin": ("links.linkedin", c.profile.links.linkedin),
            "github": ("links.github", c.profile.links.github),
            "portfolio": ("links.portfolio", c.profile.links.portfolio),
            "website": ("links.portfolio", c.profile.links.portfolio),
            "google scholar": ("links.google_scholar", c.profile.links.google_scholar),
            "scholar": ("links.google_scholar", c.profile.links.google_scholar),
        }.get(site)
        if link and link[1]:
            return _fill(q, f"profile:{link[0]}", link[1])
        if site == "other":  # a link of mine the form has no box of its own for goes here
            for boxes, name, url in (
                (("portfolio", "website"), "links.portfolio", c.profile.links.portfolio),
                (
                    ("google scholar", "scholar"),
                    "links.google_scholar",
                    c.profile.links.google_scholar,
                ),
                (("github",), "links.github", c.profile.links.github),
            ):
                has_box = any(f"urls[{b}]" in {k.lower() for k in c.form_keys} for b in boxes)
                if url and not has_box:
                    return _fill(q, f"profile:{name}", url)
        return _nothing(q, f"no {site} link in the profile")
    return None


_NEVER_FEDERAL = re.compile(r"^i have never been employed by the (u s|us|united states) federal")


def _standing(q: Question, c: FillContext) -> Decision | None:
    label = q.label.lower()
    plain = norm(q.label)  # ("non compete" also finds "non-compete" and "non\u2011compete")
    for i, s in enumerate(c.profile.standing_answers):
        if s.company and norm(s.company) not in norm(c.company):
            continue  # (an answer for one employer's form only)
        if s.matches.lower() in label or norm(s.matches) in plain:
            source = f"standing:{i}"
            if q.options and s.choice:
                # `choice`: the options that say it, best first ("AI / ML; Machine Learning"):
                # a list takes the first that is there, a multi-select every one that is
                alts = [a.strip() for a in s.choice.split(";") if a.strip()]
                found = [h for a in alts if (h := choose(q.options, [a]))]
                if found:
                    return _fill(q, source, *(dict.fromkeys(found) if q.multi else found[:1]))
            if q.options and q.multi:  # several answers, separated by ";" or "|" or a new line
                parts = [p.strip() for p in re.split(r"[;|\n]", s.answer) if p.strip()]
                hits = [choose(q.options, [p]) for p in parts]
                if parts and all(hits):
                    return _fill(q, source, *[h for h in hits if h])
                return _review(q, "a standing answer matches but no option fits it")
            if q.options:
                hit = choose(q.options, [s.answer])
                if hit:
                    return _fill(q, source, hit)
                # "No" to federal service, where the choices are sentences: "I have never been
                # employed by the U.S. Federal Government". (State and local is not this: a
                # public university counts there.)
                never = [o for o in q.options if _NEVER_FEDERAL.search(norm(o))]
                if norm(s.answer) == "no" and len(never) == 1:
                    return _fill(q, source, never[0])
                return _review(q, "a standing answer matches but no option fits it")
            return _fill(q, source, s.answer)
    return None


NOT_APPLICABLE = "Not applicable"
_IMMIGRATION = re.compile(r"immigration|\bvisa|authori[sz]ation|work status|\bstatus\b|\bpetition")
_STATUS_ASKED = re.compile(
    r"own words|anything else|explain|describe|elaborate|comments?\b|^what\b.*(status|authori[sz])"
)


def _immigration_text(q: Question, c: FillContext, label: str) -> Decision | None:
    """A free-text question about my status: when it ends and any pending case are "not
    applicable" (I am working, nothing is filed); in my own words, or "anything else", it is
    the note I wrote in the profile. A yes / no or a list is the other rules' (it has options)."""
    if q.options or q.is_file or not _IMMIGRATION.search(label):
        return None
    if re.search(r"end date|expir|last day", label) and re.search(
        r"status|authori[sz]ation", label
    ):  # noqa: E501
        return _fill(q, "constant:not_applicable", NOT_APPLICABLE)
    if re.search(r"\bpetition|application", label) and re.search(r"pending|approved|filed", label):
        return _fill(q, "constant:not_applicable", NOT_APPLICABLE)
    note = c.profile.work_authorization.status_note
    if note and _STATUS_ASKED.search(label):
        return _fill(q, "profile:work_authorization.status_note", note)
    return None


WORKDAY = "workday"
_COUNTRY_NAMES = {"usa": "United States of America", "us": "United States of America",
                  "united states": "United States of America"}  # fmt: skip


def _workday_fixed(q: Question, c: FillContext) -> Decision | None:
    """Workday's own fields, by their stable names (`formField-<key>`; My Information)."""
    who = c.profile.personal
    a = who.address
    key = q.key
    if key == "country":
        said = norm(a.country or "")
        name = _COUNTRY_NAMES.get(said, a.country)
        return _fill(q, "profile:personal.address.country", name) if name else None
    if key == "legalName--firstName":
        return _fill(q, "profile:personal.first_name", who.first_name)
    if key == "legalName--lastName":
        return _fill(q, "profile:personal.last_name", who.last_name)
    if key in ("legalName--middleName", "legalName--social", "preferredCheck", "extension"):
        return Decision(q.key, Outcome.BLANK, "-", (), "optional: left empty")
    if key == "addressLine1":
        return _fill(q, "profile:personal.address.street", a.street) if a.street else None
    if key == "city":
        return _fill(q, "profile:personal.address.city", a.city) if a.city else None
    if key == "countryRegion":
        name = state_name(c.profile)
        return _fill(q, "profile:personal.address.state", name) if name else None
    if key == "postalCode":
        return (
            _fill(q, "profile:personal.address.postal_code", a.postal_code)
            if a.postal_code
            else None
        )
    if key == "phoneType":
        word = phone_type_option(q.options) if q.options else "Mobile"
        return _fill(q, "constant:mobile", word) if word else None
    if key == "countryPhoneCode":
        digits = re.sub(r"\D", "", who.phone_e164 or "")
        if digits.startswith("1") and len(digits) == 11:
            return _fill(q, "profile:personal.phone", "United States of America (+1)")
        return None
    if key == "emailAddress":  # (some employers ask for the email again, beside the phone)
        return _fill(q, "profile:personal.email", who.email) if who.email else None
    if key == "phoneNumber":
        digits = re.sub(r"\D", "", who.phone_e164 or who.phone)
        national = digits[-10:] if len(digits) >= 10 else digits
        return _fill(q, "profile:personal.phone", national) if national else None
    if key == "attachments":  # the Resume/CV box: the resume chosen for this job
        if c.resume_path:
            return _fill(q, "resume:chosen", c.resume_path)
        return None
    if key == "dateSignedOn":  # the date that closes a self-identification form: today
        return _fill(q, "constant:today", c.today.strftime("%m/%d/%Y"))
    if key == "disabilityForm":  # the form's language
        return _fill(q, "constant:english", "English")
    if key == "employeeId":
        return Decision(q.key, Outcome.BLANK, "-", (), "optional: left empty")
    if key == "disabilityStatus":  # (CC-305: the box's own words say nothing of "disability")
        return _eeo(q, c, "disability status")
    if key == "gender":  # ("Please select your sex:": the words say "sex", not "gender")
        return _eeo(q, c, "gender")
    if key == "hispanicOrLatino":
        return _eeo(q, c, "hispanic or latino")
    if key == "phone-sms-opt-in":  # texts: yes (said 2026-12-15 - it was a no before)
        return _fill(q, "rule:consent-contact", "true")
    return None


_TYPED_SIGNATURE = re.compile(
    r"by typing (my|your) (full |legal )?name|by signing (above|below)"
    r"|type your (full |legal )?name|electronic signature|typed name"
)


def decide(q: Question, c: FillContext) -> Decision:
    got = _decide(q, c)
    if got.outcome is not Outcome.FILL and (
        q.options and "?" not in q.label and q.description and "?" in q.description
    ):
        # a heading as the label ("Employment Eligibility Information") over the real question
        # ("Are you authorized to work in the United States for any employer?"): when the
        # heading alone answers nothing, ask that
        again = _decide(replace(q, label=f"{q.label} {q.description.strip()}"[:400]), c)
        if again.outcome is Outcome.FILL:
            return again
    return got


def _decide(q: Question, c: FillContext) -> Decision:
    if c.ats == WORKDAY and (fixed := _workday_fixed(q, c)) is not None:
        return fixed
    if is_cover_letter_box(q, c.ats):
        return _cover(q, c)
    fixed = _fixed(q, c)
    if fixed is not None:
        return fixed
    standing = _standing(q, c)
    if standing is not None:
        return standing
    if not q.options and (word := _TYPE_WORD.search(q.label)):
        # "To prove you are a real person, please type Real below": a plain text instruction, not
        # a challenge - typed as asked (said 2026-12-15: such questions must not hold a form up)
        return _fill(q, "rule:typed-word", word.group(1))
    if q.kind is Kind.HUMAN_CHECK and not is_privacy_accept(q):
        return _review(q, "a human-check question: always mine")
    if (
        not q.options
        and q.required
        and q.description
        and _TYPED_SIGNATURE.search(q.description.lower())
    ):
        # a box whose text says typing my name is the signature / consent ("Affirmation"): my
        # name (said 2026-12-15) - an optional one stays blank, as every unasked consent does
        who = c.profile.personal
        return _fill(
            q, "profile:personal.full_name", who.full_name or f"{who.first_name} {who.last_name}"
        )
    label = norm(q.label)
    if len(q.options) == 1 and _ACK_OPTION.search(norm(q.options[0])):
        got = _attestation(q, c, label)
        if got is not None and got.outcome is not Outcome.REVIEW:
            return got
        # a required box whose only choice is "I agree" / "I acknowledge" is agreed (said by me,
        # 2026-12-15: yes, to all of them) - an optional one stays unchecked, above
        yes = affirm_option(q.options)
        if yes and not _A_CLAIM.search(label):  # (a claim about me - "I certify I have never
            return _fill(q, "rule:acknowledged", yes)  # ... " - is a fact, not a notice: mine)
        return _review(q, "an acknowledgement")
    if _SELF_ID_KEYS.match(q.key) and _SIGNATURE.search(q.label):
        # the signature and date closing a self-identification form: my name, today's date
        if "date" in label:
            return _fill(q, "constant:today", c.today.strftime("%m/%d/%Y"))
        who = c.profile.personal
        return _fill(
            q, "profile:personal.full_name", who.full_name or f"{who.first_name} {who.last_name}"
        )
    # (a free-text question that is really a fixed one - my status - is not an essay to draft)
    if (got := _immigration_text(q, c, label)) is not None:
        return got
    if q.kind in DRAFTED:
        # (nor is "how did you learn about this opportunity?": LinkedIn, not a reason)
        if re.search(_HEARD, label) and (got := _heard(q, c, label)) is not None:
            return got
        if (
            re.search(r"highest (completed )?(degree|level of education)", label)
            and (got := _degree(q, c, label)) is not None
        ):
            return got
        if (
            re.search(
                r"how soon (can|could|would|will) you (be able to )?(start|begin|join)", label
            )
            and (got := _start(q, c, label)) is not None
        ):  # (a fixed fact, written in a text box)
            return got
        text = c.drafted.get(q.key)
        if text:
            return _fill(q, "drafted", text)
        return _nothing(q, "no usable drafted answer")
    if q.kind is Kind.NOTE:
        return Decision(q.key, Outcome.BLANK, "-", (), "optional: left empty")
    if q.is_file:
        if c.transcript_path and re.search(r"\btranscripts?\b", label):
            return _fill(q, "document:transcript", c.transcript_path)
        return _nothing(q, "an upload other than the resume")
    if q.kind is Kind.ELIGIBILITY or _SELF_ID_KEYS.match(q.key):
        got = _eeo(q, c, label)
        if got is not None:
            return got
    if q.options and (got := _citizen_or_none(q, c)) is not None:
        return (
            got  # (a question whose own words say nothing - "Please select one of the following")
        )
    for pattern, fn in _RULES:
        if pattern.search(label):
            got = fn(q, c, label)
            if got is not None:
                return got
            break  # the first rule that names the topic owns it: no looser rule may guess
    if q.kind is Kind.FOLLOW_UP and not q.required:
        return Decision(q.key, Outcome.BLANK, "-", (), "a follow-up: left empty")
    return _nothing(q, "nothing in the profile answers it")


# more about what was picked in the question just before
_MORE_ON_THE_PICK = re.compile(
    r"\b(option|choice)s? you (have )?(selected|chose|checked) above\b"
    r"|^(please )?(provide|share|give) (additional|more|further) (details?|information) "
    r"if (appropriate|applicable)$"
)


def decide_all(questions: Sequence[Question], c: FillContext) -> list[Decision]:
    """One decision a question, in form order. "Additional detail for the option you selected
    above" under "how did you hear about us" is just the source again (or nothing when
    optional) - never a drafted essay (said 2026-12-16)."""
    out: list[Decision] = []
    for before, q in zip([None, *questions], questions, strict=False):
        if (
            before is not None
            and _MORE_ON_THE_PICK.search(norm(q.label))
            and re.search(_HEARD, norm(before.label))
        ):
            if not q.required:
                out.append(Decision(q.key, Outcome.BLANK, "-", (), "a follow-up: left empty"))
            else:
                said = c.profile.logistics.how_heard
                out.append(_fill(q, "rule:source-detail", said or "LinkedIn"))
        else:
            out.append(decide(q, c))
    return out
