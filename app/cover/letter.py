"""The shape of a cover letter, and how it is written out (roadmap 3.9).

    NAME
    email | phone | city, state | links          <- the letterhead: from the profile, by code
    Month D, YYYY

    Re: <role> at <company>

    Dear <company> Hiring Team,                  <- the model writes the greeting ...

    <why this company>                           <- ... and these three paragraphs
    <the technical fit>
    <thanks, and stop>

    Sincerely,
    NAME                                         <- the sign-off: by code

Three short paragraphs, nothing else. The model never sees the header's values (the applicant's
name and contact details stay on the laptop); `render_*` put them on at the end.
"""

from __future__ import annotations

import html
from dataclasses import dataclass

PARAGRAPHS = 3
# words in the three paragraphs together: short on purpose
TOTAL_WORDS = (150, 250)
# (min, max) words for paragraph 1, 2 and 3
PARAGRAPH_WORDS = ((40, 90), (65, 120), (20, 45))


@dataclass(frozen=True)
class Letter:
    """What the model writes: a greeting and the three paragraphs."""

    salutation: str
    paragraphs: tuple[str, str, str]

    @property
    def body(self) -> str:
        return "\n\n".join(self.paragraphs)

    @property
    def words(self) -> int:
        return len(self.body.split())


@dataclass(frozen=True)
class Header:
    """What the program adds: the letterhead, the date, the line saying what it is for."""

    name: str
    contact: tuple[str, ...]  # email, phone, place, links - already chosen, in order
    date: str  # "December 5, 2026"
    company: str
    role: str

    @property
    def letterhead(self) -> str:
        return f"{self.name}\n" + " | ".join(self.contact)


def render_text(header: Header, letter: Letter) -> str:
    """The whole letter as plain text - for a form's cover letter box."""
    return (
        f"{header.letterhead}\n\n{header.date}\n\nRe: {header.role}\n\n"
        f"{letter.salutation}\n\n{letter.body}\n\nSincerely,\n{header.name}\n"
    )


_STYLE = """
@page { size: Letter; margin: 1in; }
body { font-family: Georgia, 'Times New Roman', serif; font-size: 11.5pt; line-height: 1.45;
       color: #111; }
.name { font-size: 15pt; font-weight: 600; letter-spacing: 0.02em; }
.contact { font-size: 10pt; color: #444; margin-bottom: 1.4em;
           border-bottom: 1px solid #bbb; padding-bottom: 0.6em; }
p { margin: 0 0 0.9em 0; }
.sign { margin-top: 1.4em; }
"""


def render_html(header: Header, letter: Letter) -> str:
    """The same letter as a one-page document, to be printed to a PDF for a form's file box."""
    esc = html.escape
    paragraphs = "\n".join(f"<p>{esc(p)}</p>" for p in letter.paragraphs)
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<title>{esc(header.name)} - cover letter</title><style>{_STYLE}</style></head><body>"
        f"<div class='name'>{esc(header.name)}</div>"
        f"<div class='contact'>{esc(' | '.join(header.contact))}</div>"
        f"<p>{esc(header.date)}</p><p>Re: {esc(header.role)}</p>"
        f"<p>{esc(letter.salutation)}</p>\n{paragraphs}\n"
        f"<p class='sign'>Sincerely,<br>{esc(header.name)}</p></body></html>"
    )
