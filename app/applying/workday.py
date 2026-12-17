"""Workday's pure parts (roadmap 3.8): which employer an apply link belongs to, and the password
the worker makes for the account it creates there.

Workday has one candidate account per employer *site*, so an account is known by
`<tenant>/<site>`. The password never leaves memory except into the Keychain and the sign-up
form: it is not part of any result, log line or error.
"""

from __future__ import annotations

import random
import re
import string
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from urllib.parse import urlparse

from app.applying.mail import WORKDAY_SENDERS


class Stage(StrEnum):
    """Where an employer's Workday apply page is."""

    SIGN_IN = "sign_in"  # the sign-in / create-account page
    SIGNED_IN = "signed_in"  # past it: the application wizard (a session was still good)
    CHECK = "check"  # a human check (Cloudflare "Just a moment", a CAPTCHA): mine
    UNAVAILABLE = "unavailable"  # Workday's own maintenance page: nobody's fault, try later
    UNKNOWN = "unknown"  # something this code has not seen


class Liveness(StrEnum):
    """Is a stored Workday posting still there to apply to? Our database keeps them `open`
    forever (incremental discovery never sees one go), so this is asked before working one."""

    LIVE = "live"
    CLOSED = "closed"  # the posting is gone: certain
    UNAVAILABLE = "unavailable"  # Workday is in maintenance: say nothing about the posting
    UNKNOWN = "unknown"  # rate-limited, an error, an answer not seen before: assume nothing


class Result(StrEnum):
    """What a sign-in or a sign-up came to. Never carries a value."""

    OK = "ok"  # signed in
    NEEDS_VERIFICATION = "needs_verification"  # created: Workday emailed a link
    SENT = "sent"  # "forgot password": Workday emailed a link to set a new one
    UNVERIFIED = "unverified"  # sign-in refused: the account isn't verified yet
    BAD_CREDENTIALS = "bad_credentials"
    EXISTS = "exists"  # an account with this email is already there
    RULES = "rules"  # the password broke the site's rules
    CHECK = "check"  # a human check
    UNKNOWN = "unknown"


# Workday's maintenance page ("Workday is currently unavailable"): the API redirects to
# community.workday.com/maintenance-page, a browser ends on static.community.workday.com/...
MAINTENANCE_HOSTS = ("community.workday.com", "static.community.workday.com")


def is_maintenance(url: str, title: str = "") -> bool:
    """Is this Workday's own "we're down" page? (A closed job redirects elsewhere; this is the
    whole service being away, usually a weekend window.)"""
    parts = urlparse(url)
    host = (parts.hostname or "").lower()
    if host in MAINTENANCE_HOSTS and "maintenance" in parts.path.lower():
        return True
    return "currently unavailable" in title.lower()


def classify_posting(status: int | None, location: str | None, body: object) -> Liveness:
    """What the posting's own job-detail address answered (no redirects followed).

    Only a clear answer counts: 200 with the posting in it is live (unless it says it can't be
    applied to); 404 / 410 is closed. A redirect to Workday's maintenance page is Workday being
    down, not the posting being gone; any other redirect, a 429, a 5xx or a failed request is
    unknown - never "closed", because closing a job on a guess hides a real chance."""
    if status is None:
        return Liveness.UNKNOWN
    if status == 200:
        info = body.get("jobPostingInfo") if isinstance(body, dict) else None
        if not isinstance(info, dict):
            return Liveness.UNKNOWN
        return Liveness.CLOSED if info.get("canApply") is False else Liveness.LIVE
    if status in (404, 410):
        return Liveness.CLOSED
    if 300 <= status < 400:
        if is_maintenance(location or ""):
            return Liveness.UNAVAILABLE
        return Liveness.UNKNOWN
    return Liveness.UNKNOWN


_LOCALE = re.compile(r"^[a-z]{2}([-_][A-Za-z]{2})?$")
SPECIALS = "!#%*+-=?@^_"  # characters every sign-up form accepts, none that need quoting
PASSWORD_LENGTH = 24  # long enough for every tenant's rules; random, never reused across sites


def account_key(url: str) -> str | None:
    """`<tenant>/<site>` for a Workday careers URL, or None when it isn't one.

    `https://acme.wd5.myworkdayjobs.com/en-US/External/job/...` -> `acme/external`;
    `https://wd5.myworkdaysite.com/recruiting/acme/External/job/...` -> `acme/external`.
    """
    parts = urlparse(url)
    host = (parts.hostname or "").lower()
    segments = [s for s in parts.path.split("/") if s]
    if segments and _LOCALE.match(segments[0]):
        segments = segments[1:]
    if host.endswith(".myworkdayjobs.com"):
        tenant = host.split(".")[0]
        site = segments[0] if segments else ""
    elif host.endswith(".myworkdaysite.com") and segments[:1] == ["recruiting"]:
        tenant, site = (segments[1:2] or [""])[0], (segments[2:3] or [""])[0]
    else:
        return None
    if not tenant or not site or site in ("job", "apply"):
        return None
    return f"{tenant.lower()}/{site.lower()}"


def generate_password(rng: random.Random | None = None) -> str:
    """A random password with upper case, lower case, digits and special characters (two of
    each at least), the mix Workday's rules ask for."""
    rng = rng or random.SystemRandom()
    classes = (string.ascii_uppercase, string.ascii_lowercase, string.digits, SPECIALS)
    chars = [rng.choice(c) for c in classes for _ in range(2)]
    everything = "".join(classes)
    chars += [rng.choice(everything) for _ in range(PASSWORD_LENGTH - len(chars))]
    rng.shuffle(chars)
    return "".join(chars)


_VERIFY_HINT = re.compile(r"activat|verif|confirm|validate")
_RESET_HINT = re.compile(r"reset|forgot|recover|new-?password|change-?password")


def verification_link(links: Sequence[str], key: str) -> str | None:
    """The link in Workday's email that verifies *this* account, or None when it isn't clearly
    there (then the job pauses for me, never a guess): on a Workday domain, naming this employer
    (`key` is `<tenant>/<site>`), and looking like an activation (not "unsubscribe", not a
    privacy page)."""
    return _link_for(links, key, _VERIFY_HINT)


def reset_link(links: Sequence[str], key: str) -> str | None:
    """The same for the "forgot password" email: this employer's link that sets a new password."""
    return _link_for(links, key, _RESET_HINT)


def _link_for(links: Sequence[str], key: str, hint: re.Pattern[str]) -> str | None:
    tenant = key.split("/")[0]
    for link in links:
        parts = urlparse(link)
        host = (parts.hostname or "").lower()
        if parts.scheme != "https" or not any(
            host == d or host.endswith("." + d) for d in WORKDAY_SENDERS
        ):
            continue
        where = (parts.path + "?" + parts.query).lower()
        if tenant in host + where and hint.search(where):
            return link
    return None


# "How did you hear about us?" when the list has none of the wordings I gave: any place that
# completes the question and claims nothing about me (said 2026-12-05: "or whatever")
_CLAIMS = re.compile(
    r"referr|employee|friend|recruit|event|\bfair\b|campus|universit|school|college|agency"
    r"|professor|faculty|family|colleague|alumni|networking|veteran|military|\bhire an?\b|women"
    r"|woman|black|hispanic|latin|asian|indigenous|native|disab|lgbt|pride|diversity|conference"
    r"|association|society|\bclub\b|staffing|headhunt|contact|word of mouth|former|current"
    r"|\bintern(ship)?\b|previous|rehire|return"
)
# (best first: the employer's own site, a job board, somewhere online)
_PLACES = tuple(
    re.compile(pattern)
    for pattern in (
        r"career(s)? ?(web ?site|site|page|portal)|\bcareers\b",
        r"web ?site|\.com\b",
        r"job ?(board|site|search)",
        r"internet|online",
        r"social (media|network)|search engine|google|glassdoor|indeed|ziprecruiter|\bother\b"
        r"|\bmedia\b",
    )
)


def source_rank(name: str, *, in_place: bool = False) -> int | None:
    """How good a last-resort answer to "how did you hear" this row is (0 best), or None when
    choosing it would say something about me that may not be true. `in_place`: a row inside a
    group that is itself a place ("Job Board" > a site's name), where any site will do."""
    words = " ".join(name.lower().split())
    if _CLAIMS.search(words):
        return None
    for rank, pattern in enumerate(_PLACES):
        if pattern.search(words):
            return rank
    return len(_PLACES) if in_place else None


# the entry sections of My Experience: the panel id prefix -> the headings its Add button can sit
# under (employers word the same section differently: "Websites", "Portfolio / Website")
ENTRY_TITLES: dict[str, tuple[str, ...]] = {
    "workExperience": ("Work Experience",),
    "education": ("Education",),
    "webAddress": ("Websites", "Portfolio / Website"),
}


@dataclass(frozen=True)
class WdField:
    """One question on a step of Workday's application wizard, as the page shows it."""

    key: str  # the page's own name for it (`formField-<key>`: "legalName--firstName")
    label: str  # the words, without the asterisk
    required: bool
    control: str  # text | textarea | radio | dropdown | search | checkbox | file | other
    element: str  # the id of the control inside it (where there is one)
    options: tuple[str, ...] = ()  # radios: what they say; lists: read when asked
    value: str = field(default="", repr=False)  # what it holds now (may be pre-filled)
    group: str = ""  # the entry panel it belongs to ("workExperience-26"); "" when on the step
