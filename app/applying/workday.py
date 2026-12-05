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
from urllib.parse import urlparse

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
