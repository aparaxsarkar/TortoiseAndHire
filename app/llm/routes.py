"""Which model does which job (decided 2026-11-27, docs/reference/llm-provider-roi-2026-11.md).

Mid tier, mixed per task: the drafting and fact-checking that a recruiter's
reading depends on go to Claude Sonnet 5.5; the resume judge - a small,
constrained choice - to Claude Haiku 5.5. Tailoring (4.2) is decided when it
is built, after a measured comparison.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.llm.types import Effort, Purpose

HAIKU = "claude-haiku-5-5"
SONNET = "claude-sonnet-5-5"


@dataclass(frozen=True)
class Route:
    model: str
    effort: Effort


ROUTES: dict[Purpose, Route] = {
    Purpose.JUDGE: Route(HAIKU, "low"),
    Purpose.DRAFT: Route(SONNET, "medium"),
    Purpose.FACTCHECK: Route(SONNET, "medium"),
    # looking a company up: cheap model, the facts are checked against their cited text anyway
    Purpose.RESEARCH: Route(HAIKU, "low"),
    Purpose.COVER: Route(SONNET, "medium"),
    Purpose.SMOKE: Route(HAIKU, "low"),
}


def route(purpose: Purpose) -> Route:
    """The model and effort for a purpose; a purpose with no route yet is an error."""
    try:
        return ROUTES[purpose]
    except KeyError as exc:
        raise LookupError(f"no model chosen yet for {purpose.value!r}") from exc
