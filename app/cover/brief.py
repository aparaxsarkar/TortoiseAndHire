"""What is known about a company, and where each thing came from (roadmap 3.9).

The model has no reason to know a start-up that is a year old, so a company is looked up on the
web first. The answer is kept as `Fact`s: a plain sentence, the page it came from, and the
passage of that page the search returned (`evidence`, the page's own words, not the model's). A
sentence the search did not back with a passage is dropped here and never reaches the letter.
Later, the letter's claims about the company are checked against `evidence`, in code.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from urllib.parse import urlparse

from app.llm.types import Segment

MAX_FACTS = 10
MIN_CLAIM_CHARS = 20
_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s*")


@dataclass(frozen=True)
class Fact:
    claim: str  # one plain sentence about the company
    url: str  # the page it came from (https)
    title: str
    evidence: str  # what that page said, as the search returned it

    def as_dict(self) -> dict[str, str]:
        return {
            "claim": self.claim,
            "url": self.url,
            "title": self.title,
            "evidence": self.evidence,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, str]) -> Fact:
        return cls(raw["claim"], raw["url"], raw.get("title", ""), raw["evidence"])


@dataclass(frozen=True)
class CompanyBrief:
    company: str
    facts: tuple[Fact, ...]

    @property
    def thin(self) -> bool:
        """Nothing usable was found: the letter then leans on the posting alone."""
        return not self.facts

    def evidence_text(self) -> str:
        """The pages' own words, for checking the letter against."""
        return "\n".join(f.evidence for f in self.facts)

    def numbered(self) -> str:
        """For the writer: each fact with a number it can cite, and where it came from."""
        return "\n".join(
            f"[{i}] {f.claim} (source: {urlparse(f.url).hostname})\n    the page said: {f.evidence}"
            for i, f in enumerate(self.facts)
        )


def _clean(text: str) -> str:
    return " ".join(_BULLET.sub("", text).split())


def facts_from(segments: Sequence[Segment], *, limit: int = MAX_FACTS) -> tuple[Fact, ...]:
    """The cited sentences of a research answer, as facts. A sentence with no citation, a short
    scrap, a duplicate and a link that is not https are left out."""
    seen: set[str] = set()
    out: list[Fact] = []
    for segment in segments:
        claim = _clean(segment.text)
        if len(claim) < MIN_CLAIM_CHARS:
            continue
        cites = [
            c for c in segment.citations if c.url.startswith("https://") and c.cited_text.strip()
        ]
        if not cites:
            continue
        key = re.sub(r"[^a-z0-9]", "", claim.lower())
        if key in seen:
            continue
        seen.add(key)
        evidence = " ... ".join(dict.fromkeys(c.cited_text.strip() for c in cites))
        out.append(Fact(claim, cites[0].url, cites[0].title, evidence))
        if len(out) >= limit:
            break
    return tuple(out)
