"""A resume's text with the contact header taken off - what a model may see (roadmap 2.5b).

Decided 2026-11-28 (ADR-0014 addendum): the AI gets the resume chosen for a
job, but not the applicant's name and contact details. Done on the laptop,
before anything is sent:

1. `extract_text(path)` - the PDF's text, page by page (pypdf).
2. `redact(text, contacts)`:
   - **The contact header goes**: every line above the first section heading
     ("EDUCATION", "EXPERIENCE", ...). Locations inside the education and job
     entries stay - they say where a school or a job was, and the school's
     name says as much (decided 2026-11-28).
   - **Below it**, the name, email, phone (any formatting), street, postal
     code and profile links are replaced with placeholders wherever they
     still appear.
   - **Then an independent check** looks for each of them again in a squashed
     form (case, spacing and punctuation ignored). Anything found is a
     *problem*, and a resume with a problem must not be sent.

`load_notes(loaded)` does the same for the applicant's own notes,
`about-me.md` next to `profile.yml` (ADR-0014 addendum, 2026-11-30): why they
chose the field, what they want, what they're proudest of - the reasons and
motives a resume doesn't hold. Sent with drafting calls only. Its headings are
the notes' own, so nothing is cut from the top; `<!-- comments -->` stay home.

Privacy rule, as in `loader.py`: nothing here returns, raises or logs a
profile value. Results name fields (`personal.email`), never what's in them.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from app.profile.loader import LoadedProfile
from app.profile.model import RESUME_KEYS, Profile

# A section heading: a short line that starts with one of these words.
_SECTION = re.compile(
    r"^(?:education|(?:work |professional |relevant |research |industry )?experiences?"
    r"|employment|projects?|(?:technical )?skills|publications?|research|summary|objective"
    r"|leadership|awards|honou?rs|certifications?|coursework|activities|achievements)\b",
    re.IGNORECASE,
)
# The contact header is at the top; a heading further down than this isn't its end.
MAX_HEADER_LINES = 12
NOTES_FILENAME = "about-me.md"
_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)

PLACEHOLDERS = {
    "name": "[name]",
    "email": "[email]",
    "phone": "[phone]",
    "address": "[address]",
    "link": "[link]",
}


@dataclass(frozen=True)
class ContactDetails:
    """The values to keep from a model, each with the profile field it came from."""

    names: tuple[tuple[str, str], ...] = ()  # (field, value)
    email: str | None = None
    phone: str | None = None
    address: tuple[tuple[str, str], ...] = ()  # street, postal code
    links: tuple[tuple[str, str], ...] = ()

    @classmethod
    def from_profile(cls, profile: Profile) -> ContactDetails:
        p = profile.personal
        names = (
            ("personal.full_name", p.full_name),
            ("personal.first_name", p.first_name),
            ("personal.last_name", p.last_name),
            ("personal.preferred_name", p.preferred_name),
        )
        address = (
            ("personal.address.street", p.address.street),
            ("personal.address.postal_code", p.address.postal_code),
        )
        links = (
            ("links.linkedin", profile.links.linkedin),
            ("links.github", profile.links.github),
            ("links.portfolio", profile.links.portfolio),
            ("links.google_scholar", profile.links.google_scholar),
        )
        return cls(
            names=_present(names),
            email=p.email or None,
            phone=p.phone or None,
            address=_present(address),
            links=_present(links),
        )


def _present(pairs: Iterable[tuple[str, str | None]]) -> tuple[tuple[str, str], ...]:
    return tuple((field, value.strip()) for field, value in pairs if value and value.strip())


@dataclass(frozen=True)
class RedactedResume:
    text: str
    header_lines: int  # lines removed from the top (0: no section heading was found)
    replaced: tuple[str, ...]  # fields found below the header and replaced
    problems: tuple[str, ...]  # why this text must not be sent; empty when it may

    @property
    def safe(self) -> bool:
        return not self.problems

    @property
    def approx_tokens(self) -> int:
        return len(self.text) // 4


def extract_text(path: Path) -> str:
    """The text of a PDF, pages joined by newlines. Raises `PyPdfError` / `OSError`."""
    reader = PdfReader(path)
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def load_resume(path: Path, contacts: ContactDetails) -> RedactedResume:
    """Read a resume PDF and redact it; an unreadable file is a problem, not an exception."""
    try:
        text = extract_text(path)
    except (PyPdfError, OSError, ValueError):
        return RedactedResume("", 0, (), ("not a readable PDF",))
    return redact(text, contacts)


def _is_section_heading(line: str) -> bool:
    text = line.strip(" \t:•-|")
    return 0 < len(text.split()) <= 4 and bool(_SECTION.match(text))


def _squash(text: str) -> str:
    return re.sub(r"[^a-z0-9@]", "", text.lower())


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def _phone_core(phone: str) -> str:
    """The national number: the last ten digits (a country code is optional in the text)."""
    digits = _digits(phone)
    return digits[-10:] if len(digits) > 10 else digits


def _link_core(link: str) -> str:
    core = re.sub(r"^(?:https?://)?(?:www\.)?", "", link.strip(), flags=re.IGNORECASE)
    return core.rstrip("/")


def _patterns(contacts: ContactDetails) -> Iterator[tuple[str, re.Pattern[str], str]]:
    """(field, pattern, placeholder), whole values first: an email or a link usually
    contains the name, and must go as one before the name's words are replaced."""
    if contacts.email:
        email = re.compile(re.escape(contacts.email), re.IGNORECASE)
        yield "personal.email", email, PLACEHOLDERS["email"]
    for field, value in contacts.links:
        core = _link_core(value)
        if core:
            link = rf"(?:https?://)?(?:www\.)?{re.escape(core)}/?"
            yield field, re.compile(link, re.IGNORECASE), PLACEHOLDERS["link"]
    if contacts.phone and len(core := _phone_core(contacts.phone)) >= 7:
        spaced = r"[\s().-]*".join(core)
        phone = re.compile(rf"(?<!\d)(?:\+?\d{{1,3}}[\s.-]*)?\(?{spaced}(?!\d)")
        yield "personal.phone", phone, PLACEHOLDERS["phone"]
    for field, value in contacts.address:
        bounded = rf"(?<![\w]){re.escape(value)}(?![\w])"
        yield field, re.compile(bounded, re.IGNORECASE), PLACEHOLDERS["address"]
    # Longest names first, so a full name goes as one.
    for field, value in sorted(contacts.names, key=lambda pair: -len(pair[1])):
        if len(value) >= 2:
            words = r"\s+".join(re.escape(w) for w in value.split())
            yield field, re.compile(rf"(?<!\w){words}(?!\w)", re.IGNORECASE), PLACEHOLDERS["name"]


def _still_present(text: str, contacts: ContactDetails) -> list[str]:
    """Fields whose value can still be found - checked differently from how they were removed."""
    squashed, digits = _squash(text), _digits(text)
    found: list[str] = []
    for field, value in contacts.names:
        if len(value) >= 2 and re.search(rf"(?<!\w){re.escape(value)}(?!\w)", text, re.I):
            found.append(field)
    if contacts.email and _squash(contacts.email) in squashed:
        found.append("personal.email")
    if contacts.phone and len(core := _phone_core(contacts.phone)) >= 7 and core in digits:
        found.append("personal.phone")
    for field, value in (*contacts.address, *contacts.links):
        core = _squash(_link_core(value))
        if len(core) >= 4 and core in squashed:
            found.append(field)
    return found


def redact(text: str, contacts: ContactDetails, *, drop_header: bool = True) -> RedactedResume:
    lines = text.splitlines()
    header = next(
        (i for i, line in enumerate(lines[:MAX_HEADER_LINES]) if _is_section_heading(line)), 0
    )
    if not drop_header:
        header = 0
    body = "\n".join(lines[header:])
    replaced: list[str] = []
    for field, pattern, placeholder in _patterns(contacts):
        body, count = pattern.subn(placeholder, body)
        if count and field not in replaced:
            replaced.append(field)
    body = body.strip()
    problems = [f"still contains {field}" for field in _still_present(body, contacts)]
    if not body:
        problems.append("no text could be read")
    return RedactedResume(body, header, tuple(replaced), tuple(problems))


def area_resumes(loaded: LoadedProfile) -> dict[str, RedactedResume]:
    """Each area resume (never the master), read and redacted - what the judge may send."""
    contacts = ContactDetails.from_profile(loaded.profile)
    return {key: load_resume(loaded.resume_path(key), contacts) for key in RESUME_KEYS}


def load_notes(loaded: LoadedProfile) -> RedactedResume | None:
    """The applicant's own notes, redacted like a resume but with nothing cut from the top.

    None when there is no `about-me.md`: drafting then works from the resume alone.
    """
    path = loaded.base_dir / NOTES_FILENAME
    if not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return RedactedResume("", 0, (), ("not a readable text file",))
    contacts = ContactDetails.from_profile(loaded.profile)
    return redact(_COMMENT.sub("", text), contacts, drop_header=False)
