"""The emailed security code (roadmap 3.6, the part deferred from 3.4).

Greenhouse sometimes answers Submit with eight one-character boxes and an email: "enter the
code we sent". The pure rules for finding that code live here; reading the mailbox is a port
(`Mailbox`, implemented over the Gmail tab in the dedicated browser) so none of this knows Gmail.

What may be read is narrow (ADR-0014): only mail **from the ATS's own sender**, only mail that
arrived **after Submit** (the rows already there when Submit was pressed are `seen`), and only
the one that is about **this company**. The message is read for its code and nothing else; the
code and the text are never stored, logged or sent to a model - results carry reasons, not values.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass

# a sender is allowed when its address ends with one of these domains
SENDERS: tuple[str, ...] = ("greenhouse-mail.io", "greenhouse.io")
# Workday's own mail (3.8): the verification of an account the worker created
WORKDAY_SENDERS: tuple[str, ...] = ("myworkday.com", "myworkdayjobs.com", "workday.com")

CODE_WAIT = 120.0  # seconds to wait for the email: it usually takes seconds, sometimes a minute
CODE_POLL = 5.0
MAX_ENTRIES = 2  # a refused code is tried once more with a fresh email, then it is mine


class MailUnavailable(Exception):
    """The mailbox can't be read now (not signed in, no tab, Gmail changed)."""


@dataclass(frozen=True)
class MailRow:
    key: str  # whatever tells one message from another (a row's id and time)
    sender: str  # the address
    subject: str


def sender_allowed(address: str, senders: Sequence[str] = SENDERS) -> bool:
    domain = address.strip().lower().rpartition("@")[2]
    return any(domain == s or domain.endswith("." + s) for s in senders)


_WORDS = re.compile(r"[a-z0-9]+")
_LEGAL = {"inc", "llc", "ltd", "corp", "co", "the", "and", "company", "technologies", "labs"}


def _tokens(text: str) -> set[str]:
    return {w for w in _WORDS.findall(text.lower()) if len(w) >= 3 and w not in _LEGAL}


def about_company(subject: str, company: str) -> bool:
    """Is this email's subject about the company? ("Security code for your application to
    Acme" - any real word of the company's name in it); no company named: any."""
    wanted = _tokens(company)
    return not wanted or bool(wanted & _tokens(subject))


def fresh(
    rows: Sequence[MailRow],
    seen: Collection[str],
    company: str,
    senders: Sequence[str] = SENDERS,
) -> list[MailRow]:
    """The rows that came after Submit, from an allowed sender, about this company - newest
    first (the order the mailbox listed them in)."""
    return [
        row
        for row in rows
        if row.key not in seen
        and sender_allowed(row.sender, senders)
        and about_company(row.subject, company)
    ]


_RECEIPT = re.compile(
    r"thank(s| you) for applying|thank you for (your )?application|application (was |has been )?"
    r"(received|submitted)|(received|submitted) your application|successfully submitted"
)


def receipt_for(subject: str, title: str, company: str) -> bool:
    """Is this email's subject the employer's receipt for an application to this job? It must
    say it is a receipt ("Thank you for applying"), name the company and carry most of the job's
    title - a receipt that names no job is never matched to one (two jobs at one company would be
    mistaken for each other): such a job is left for the confirmation page."""
    if not _RECEIPT.search(subject.lower()):
        return False
    words = _tokens(title)
    return (
        about_company(subject, company)
        and bool(words)
        and len(words & _tokens(subject)) >= max(1, round(len(words) * 0.8))
    )


# the code comes straight after a colon ("... on your application:" then the code); anything
# else with eight letters - "resubmit" - is not it
_AFTER_COLON = re.compile(r":\s*([A-Za-z0-9]+)\b")


def extract_code(text: str, length: int) -> str | None:
    """The code of exactly `length` characters that follows a colon, or None. Never guesses
    from loose words."""
    if length < 4:
        return None
    for found in _AFTER_COLON.finditer(text):
        if len(found.group(1)) == length:
            return found.group(1)
    return None
