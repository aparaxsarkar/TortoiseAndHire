"""Lever postings adapter.

Public, no auth: `api.lever.co/v0/postings/{account}?mode=json` returns a JSON
array. `account` is the slug in `SourceQuery.targets`. Lever gives us plain-text
descriptions directly (`descriptionPlain`), which is nice.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
from collections.abc import AsyncIterator
from html.parser import HTMLParser
from typing import Any, ClassVar

from app.core.rate_limit import TokenBucket
from app.schemas.canonical import CanonicalPosting, RawPosting
from app.schemas.forms import FormQuestion
from app.sources._html import html_to_text
from app.sources.base import BaseSource, SourceQuery
from app.sources.errors import SourcePayloadError
from app.sources.http import HttpClient

_BASE = "https://api.lever.co/v0/postings"
_APPLY = "https://jobs.lever.co"

_WORKPLACE_REMOTE = {"remote": True, "on-site": False}


def _parse_ms(value: object) -> dt.datetime | None:
    if not isinstance(value, (int, float)):
        return None
    try:
        return dt.datetime.fromtimestamp(value / 1000, tz=dt.UTC)
    except (OverflowError, OSError, ValueError):
        return None


# The form's fixed fields, by input name. Lever's page labels them with its own widgets; these
# are the plain words, so the classifier (`app.drafting.questions`) can tell what they are.
_FIXED_LABELS = {
    "name": "Full name",
    "email": "Email",
    "phone": "Phone",
    "location": "Current location",
    "org": "Current company",
    "resume": "Resume/CV",
    "comments": "Additional information",
    "pronouns": "Pronouns",
    "eeo[gender]": "Gender",
    "eeo[genderIdentity]": "Gender identity",
    "eeo[race]": "Race",
    "eeo[ethnicity]": "Ethnicity",
    "eeo[veteran]": "Veteran status",
    "eeo[disability]": "Disability status",
    "eeo[disabilitySignature]": "Disability self-identification signature",
    "eeo[disabilitySignatureDate]": "Disability self-identification date",
    "eeo[orientation]": "Sexual orientation",
}
# Inputs that are plumbing, not questions.
_PLUMBING = frozenset(
    {
        "origin", "referer", "timezone", "socialSource", "linkedInData", "accountId",
        "selectedLocation", "resumeStorageId", "h-captcha-response", "g-recaptcha-response",
        "socialReferralKey", "ip", "opportunityId", "postingId", "source", "eeo",
    }
)  # fmt: skip
_CARD_TYPES = {
    "text": "input_text",
    "textarea": "textarea",
    "dropdown": "multi_value_single_select",
    "multiple-choice": "multi_value_single_select",
    "multiple-select": "multi_value_multi_select",
}


class _Controls(HTMLParser):
    """The form controls of a Lever apply page: name -> (tag/type, required, option labels)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.controls: dict[str, dict[str, Any]] = {}
        self.templates: list[tuple[str, dict[str, Any]]] = []  # (card name, its JSON)
        self._select: str | None = None
        self._in_option = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        name = a.get("name", "")
        if tag == "option" and self._select is not None:
            self._in_option = True
            self.controls[self._select]["options"].append("")
            return
        if tag not in ("input", "select", "textarea") or not name:
            return
        kind = a.get("type", "text") if tag == "input" else tag
        if kind == "hidden":
            if name.startswith("cards[") and name.endswith("[baseTemplate]"):
                with contextlib.suppress(ValueError):
                    self.templates.append((name, json.loads(a.get("value", ""))))
            return
        if kind in ("submit", "button"):
            return
        entry = self.controls.setdefault(
            name, {"kind": kind, "required": False, "options": [], "label_for": a.get("id")}
        )
        entry["required"] = entry["required"] or "required" in a
        if kind in ("radio", "checkbox") and a.get("value"):
            entry["options"].append(a["value"])
        if tag == "select":
            self._select = name

    def handle_endtag(self, tag: str) -> None:
        if tag == "select":
            self._select = None
        if tag == "option":
            self._in_option = False

    def handle_data(self, data: str) -> None:
        if self._in_option and self._select is not None:
            self.controls[self._select]["options"][-1] += data


def parse_form(html: str) -> list[FormQuestion]:
    """The questions on a Lever apply page (`jobs.lever.co/<account>/<id>/apply`), in form order.

    The page is plain HTML. Its custom questions travel as JSON in a hidden `baseTemplate`
    input per card (the question, its type, whether it's required, its options); the fixed
    fields (name, email, phone, links, resume, ...) and the voluntary self-identification
    selects are plain controls. A question's `key` is its input's `name` -
    `cards[<card id>][field<n>]` for a custom one - so the filler can find it again.
    """
    parser = _Controls()
    parser.feed(html)
    out: list[FormQuestion] = []
    for name, control in parser.controls.items():
        if name.startswith("cards["):
            continue  # described by the card's template, below
        if name in _PLUMBING:
            continue
        if name.startswith("urls["):
            label = name[len("urls[") : -1] + " URL"
        elif name in _FIXED_LABELS:
            label = _FIXED_LABELS[name]
        else:
            label = name
        kind = control["kind"]
        types = (
            "input_file"
            if kind == "file"
            else "textarea"
            if kind == "textarea"
            else "multi_value_single_select"
            if kind in ("select", "radio")
            else "multi_value_multi_select"
            if kind == "checkbox"
            else "input_text"
        )
        options = tuple(
            o.strip() for o in control["options"] if o.strip() and o.strip() != "Select ..."
        )
        out.append(
            FormQuestion(
                key=name,
                label=label,
                required=bool(control["required"]),
                field_types=(types,),
                options=options,
            )
        )
    for card_name, card in parser.templates:
        base = card_name[: -len("[baseTemplate]")]
        for i, field in enumerate(card.get("fields") or []):
            options = tuple(
                str(o.get("text")) for o in field.get("options") or [] if isinstance(o, dict)
            )
            out.append(
                FormQuestion(
                    key=f"{base}[field{i}]",
                    label=str(field.get("text") or card.get("text") or "").strip(),
                    required=bool(field.get("required")),
                    field_types=(_CARD_TYPES.get(str(field.get("type")), "input_text"),),
                    description=str(field.get("description") or "").strip() or None,
                    options=options,
                )
            )
    return out


class LeverSource(BaseSource):
    slug: ClassVar[str] = "lever"

    def _make_http(self) -> HttpClient:
        return HttpClient(rate_limit=TokenBucket(rate=5.0, capacity=10.0))

    async def fetch(self, query: SourceQuery) -> AsyncIterator[RawPosting]:
        for account in query.targets:
            postings = await self._http.get_json(f"{_BASE}/{account}", params={"mode": "json"})
            for posting in postings:
                yield RawPosting(
                    source_slug=self.slug,
                    fetched_at=dt.datetime.now(tz=dt.UTC),
                    source_url=posting.get("hostedUrl") or posting.get("applyUrl") or "",
                    payload={**posting, "_account": account},
                )

    async def fetch_form(self, account: str, posting_id: str) -> list[FormQuestion]:
        html = await self._http.get_text(f"{_APPLY}/{account}/{posting_id}/apply")
        questions = parse_form(html)
        if not questions:
            raise SourcePayloadError(f"lever form {account}/{posting_id}: no questions found")
        return questions

    def parse(self, raw: RawPosting) -> CanonicalPosting:
        p = raw.payload
        posting_id = p.get("id")
        url = p.get("hostedUrl") or p.get("applyUrl")
        if not posting_id or not url:
            raise SourcePayloadError(f"lever posting missing id/url: {p.get('text')!r}")

        cats = p.get("categories") or {}
        description_html = (
            " ".join(part for part in (p.get("description"), p.get("additional")) if part) or None
        )
        description_text = "\n\n".join(
            part for part in (p.get("descriptionPlain"), p.get("additionalPlain")) if part
        ) or html_to_text(description_html)

        return CanonicalPosting(
            source_slug=self.slug,
            source_job_id=str(posting_id),
            url=url,
            company_name=str(p.get("_account") or "").replace("-", " ").title(),
            title=p.get("text") or "",
            location_raw=cats.get("location"),
            department=cats.get("department") or cats.get("team"),
            employment_type=cats.get("commitment"),
            remote=_WORKPLACE_REMOTE.get(str(p.get("workplaceType") or "").lower()),
            description_html=description_html,
            description_text=description_text,
            posted_at=_parse_ms(p.get("createdAt")),
            source_metadata={
                "lever_account": p.get("_account"),
                "categories": cats,
                "lists": [entry.get("text") for entry in (p.get("lists") or [])],
            },
        )
