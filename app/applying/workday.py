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


class Result(StrEnum):
    """What a sign-in or a sign-up came to. Never carries a value."""

    OK = "ok"  # signed in
    NEEDS_VERIFICATION = "needs_verification"  # created: Workday emailed a link
    UNVERIFIED = "unverified"  # sign-in refused: the account isn't verified yet
    BAD_CREDENTIALS = "bad_credentials"
    EXISTS = "exists"  # an account with this email is already there
    RULES = "rules"  # the password broke the site's rules
    CHECK = "check"  # a human check
    UNKNOWN = "unknown"


# Workday's maintenance page ("Workday is currently unavailable") lives on its own static host
MAINTENANCE_HOST = "static.community.workday.com"


def is_maintenance(url: str, title: str = "") -> bool:
    """Is this Workday's own "we're down" page? (A closed job redirects elsewhere; this is the
    whole service being away, usually a weekend window.)"""
    host = (urlparse(url).hostname or "").lower()
    return host == MAINTENANCE_HOST or "currently unavailable" in title.lower()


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


def verification_link(links: Sequence[str], key: str) -> str | None:
    """The link in Workday's email that verifies *this* account, or None when it isn't clearly
    there (then the job pauses for me, never a guess): on a Workday domain, naming this employer
    (`key` is `<tenant>/<site>`), and looking like an activation (not "unsubscribe", not a
    privacy page)."""
    tenant = key.split("/")[0]
    for link in links:
        parts = urlparse(link)
        host = (parts.hostname or "").lower()
        if parts.scheme != "https" or not any(
            host == d or host.endswith("." + d) for d in WORKDAY_SENDERS
        ):
            continue
        where = (parts.path + "?" + parts.query).lower()
        if tenant in host + where and _VERIFY_HINT.search(where):
            return link
    return None
