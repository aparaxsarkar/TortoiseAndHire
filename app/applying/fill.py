"""Fill a plan on a page and check every field (roadmap 3.1): write, read back, audit.

For each `PlanField` the page writes the value, then reads what the element now holds;
`verify` says whether that is what was meant. A field that can't be written, can't be found
or reads back differently is recorded as such - with a short reason (the exception's type,
never a value) - and the rest are still tried, so one broken field doesn't hide the others.
The result is the audit (`FieldAudit`, no values).
"""

from __future__ import annotations

import contextlib
from collections.abc import Sequence

from app.applying.ports import FormPage
from app.applying.types import FieldAudit, PlanField, ValueTooLong, verify


def fill_form(page: FormPage, plan: Sequence[PlanField]) -> list[FieldAudit]:
    """Write every field in order, reading each back at once - then read them all back again at
    the end: a page may rewrite earlier fields later (Lever fills name, email and links from
    an uploaded resume a few seconds after it lands), and a value that changed is a field that
    didn't hold. A field's `settle` is a pause after writing it, so such a page finishes first."""
    audits: list[FieldAudit] = []
    written: dict[int, PlanField] = {}
    for item in plan:
        if item.optional and not _present(page, item):
            continue  # a field only some forms have, and this one doesn't
        try:
            page.fill(item)
        except ValueTooLong as exc:  # (its words hold the limit, never the answer)
            audits.append(_audit(item, written=False, verified=False, problem=str(exc)))
            continue
        except Exception as exc:  # a missing element, a timeout: this field only
            audits.append(_audit(item, written=False, verified=False, problem=type(exc).__name__))
            continue
        if item.settle > 0:
            page.wait(item.settle)
        try:
            got = page.read_back(item)
        except Exception as exc:
            audits.append(_audit(item, written=True, verified=False, problem=type(exc).__name__))
            continue
        ok = verify(item, got)
        problem = (
            None if ok else ("not found after filling" if got is None else "read back differs")
        )
        audits.append(_audit(item, written=True, verified=ok, problem=problem))
        if ok or item.kind == "autocomplete":
            written[len(audits) - 1] = item
    for index, item in written.items():  # the second look
        still = _holds(page, item)
        if not still and item.kind == "autocomplete":
            # the pick didn't take, or the page dropped it (a resume read late): pick once more
            with contextlib.suppress(Exception):
                page.fill(item)
            still = _holds(page, item)
        if still != audits[index].verified:
            problem = None if still else "changed after it was written"
            audits[index] = _audit(item, written=True, verified=still, problem=problem)
    return audits


def _holds(page: FormPage, item: PlanField) -> bool:
    try:
        return verify(item, page.read_back(item))
    except Exception:
        return False


def _present(page: FormPage, item: PlanField) -> bool:
    try:
        return page.present(item)
    except Exception:
        return False


def _audit(item: PlanField, *, written: bool, verified: bool, problem: str | None) -> FieldAudit:
    return FieldAudit(
        key=item.key,
        label=item.label,
        kind=item.kind,
        source=item.source,
        written=written,
        verified=verified,
        length=len(item.value)
        if item.kind in ("text", "textarea", "select", "choice", "phone")
        else None,
        problem=problem,
    )
