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

import math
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
    r"|thank you for your interest in"  # Marmon: "...interest in the <job> position at <company>"
)

# What Gmail is asked for when the employer's receipt is looked for (said 2026-12-15, after DTNA
# and KLA): Workday's own system mail, whichever domain it is sent from - an employer's receipt
# comes from "MyWorkday@<employer>.com" or "<employer>HR@workday.<employer>.com", not only from
# Workday's own domains - with a receipt's words in the subject (so a day of Greenhouse
# receipts does not fill the rows).
RECEIPT_QUERY = (
    '(from:workday OR from:myworkday) (subject:"application received" OR '
    'subject:"thank you for applying" OR subject:"thank you for your application" OR '
    'subject:"application submitted" OR subject:"received your application" OR '
    'subject:"thank you for your interest")'
)


def receipt_sender(address: str) -> bool:
    """Is this address Workday's system mail (the word is in the address, whatever the domain)?
    Any other sender is dropped before anyone sees the row."""
    return "workday" in address.lower()


_GENERIC = {
    "thank", "thanks", "you", "for", "your", "our", "application", "applying", "received",
    "submitted", "successfully", "has", "been", "was", "have", "this", "with", "the", "applied",
}  # fmt: skip


def _requisition(url: str) -> str:
    """The job's requisition number, as the posting's address ends with it:
    ".../Software-Intern_DT-21054" -> "dt-21054" (a "-1" a second posting adds is dropped)."""
    last = url.split("?")[0].split("#")[0].rstrip("/").rpartition("/")[2]
    number = last.rpartition("_")[2] if "_" in last else ""
    number = re.sub(r"-\d$", "", number.lower())
    return number if len(number) >= 4 and any(c.isdigit() for c in number) else ""


# the words every Workday system address carries, whoever the employer is
_PLATFORM = {"workday", "myworkday"}


def receipt_for(subject: str, title: str, company: str, sender: str = "", url: str = "") -> bool:
    """Is this email the employer's receipt for an application to this job? It must say it is a
    receipt ("Thank you for applying") and then one of three things holds: it carries the job's
    requisition number (Daimler Truck: "Application Received - DT-21054 ..."); or it names the
    company and most of the job's title; or it names **no job at all** ("Thank you for your
    application!", KLA) and the sender's address names the company. The last is the loosest, so
    a caller must leave it alone when it fits two jobs - a receipt that names a different job is
    never matched to this one."""
    lowered = subject.lower()
    if not _RECEIPT.search(lowered):
        return False
    number = _requisition(url)
    if number and re.search(rf"(?<![a-z0-9]){re.escape(number)}(?![a-z0-9])", lowered):
        return True
    words = _tokens(title)
    said = _tokens(subject)
    if words and len(words & said) >= math.ceil(len(words) * 0.8):
        return about_company(subject, company)
    # (the employer Workday itself has no name an address can show: KLA's receipt, from
    # workday.kla.com, marked a Workday application as sent, 2026-12-16)
    named = _tokens(company) - _PLATFORM
    from_company = bool(named & _tokens(sender))
    leftover = said - _GENERIC - named - _tokens(sender)
    return from_company and not leftover  # (nothing in the subject but the receipt's own words)


def page_names_job(text: str, title: str, url: str) -> bool:
    """Does this page - the candidate's "My Applications" list - show the job: its requisition
    number, or most of its title? (An untagged confirmation tab is matched to its job by this.)"""
    lowered = text.lower()
    number = _requisition(url)
    if number and re.search(rf"(?<![a-z0-9]){re.escape(number)}(?![a-z0-9])", lowered):
        return True
    words = _tokens(title)
    return bool(words) and len(words & _tokens(text)) >= math.ceil(len(words) * 0.8)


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
