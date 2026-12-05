"""HTML for the review page: pure functions from the service's cards to a page.

Every value is escaped; the page loads nothing from anywhere else (inline CSS,
one inline script allowed by a per-response nonce). The script sends changes
with the per-run token in a header the server checks.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from html import escape
from pathlib import Path

from app.resume_choice.evaluation import SUSPECT_KINDS
from app.services.judge_eval import EITHER, NO_RESUME, LabelCard
from app.services.review import Card, CoverView, Digest, DraftView

_STATIC = Path(__file__).parent / "static"
_CSS = (_STATIC / "review.css").read_text(encoding="utf-8")
_JS = (_STATIC / "review.js").read_text(encoding="utf-8")


_TABS = (
    ("queue", "/", "Queue"),
    ("applied", "/applied", "Applied"),
    ("skipped", "/skipped", "Skipped"),
    ("label", "/label", "Label resumes"),
)


def _ago(when: dt.datetime | None, now: dt.datetime) -> str:
    if when is None:
        return "never"
    seconds = max(0.0, (now - when).total_seconds())
    if seconds < 3_600:
        return f"{int(seconds // 60)}m ago"
    if seconds < 86_400:
        return f"{int(seconds // 3_600)}h ago"
    return f"{int(seconds // 86_400)}d ago"


def _eligibility_chip(card: Card) -> str:
    kind = {"ok": "ok", "unverified": "warn", "unchecked": "", "blocked": "bad"}.get(
        card.eligibility, ""
    )
    label = {"unchecked": "eligibility: nothing stated"}.get(
        card.eligibility, f"eligibility: {card.eligibility}"
    )
    tips = {
        "ok": "Citizenship, clearance and sponsorship requirements match your profile",
        "unchecked": "The posting states no citizenship, clearance or sponsorship requirement",
        "unverified": "A requirement your profile can't confirm - see the eligibility notes",
        "blocked": "A requirement your profile doesn't meet",
    }
    tip = escape(tips.get(card.eligibility, ""))
    return f'<span class="chip {kind}" title="{tip}">{escape(label)}</span>'


def _draft(d: DraftView) -> str:
    text = d.final_answer if d.final_answer is not None else (d.answer or "")
    if d.approved_at is not None:
        state = "approved ✓"
    elif d.final_answer is not None:
        state = "edited, not approved"
    elif d.status == "review":
        state = "draft - check the flags"
    elif d.status == "failed":
        state = "no draft - write it yourself"
    else:
        state = "draft"
    flags = [*d.details.get("unsupported", []), *d.details.get("problems", [])]
    flag_html = ""
    if flags and d.approved_at is None:
        items = "".join(f"<li>{escape(str(f))}</li>" for f in flags)
        flag_html = (
            f'<ul class="flags" title="Not found in your resume, notes or the posting">{items}</ul>'
        )
    hint = ""
    if "[name]" in text:
        hint = ' <span class="count">· "[name]" is your name - fill it in when you paste</span>'
    revert = (
        '<button data-act="revert">Revert to draft</button>'
        if d.final_answer is not None or d.approved_at is not None
        else ""
    )
    kind = (
        "cover letter" if d.kind == "cover_letter" else ("required" if d.required else "optional")
    )
    return (
        f'<div class="answer" data-id="{d.id}">'
        f'<div class="q">{escape(d.label)} <span class="count">· {escape(kind)}</span></div>'
        f"{flag_html}"
        f'<textarea aria-label="{escape(d.label)}">{escape(text)}</textarea>'
        f'<div class="row"><span class="count wc"></span>'
        f'<span class="count state">{escape(state)}</span>{hint}'
        f'<span class="actions"><button data-act="copy">Copy</button>{revert}'
        f'<button data-act="save">Save</button>'
        f'<button class="primary" data-act="approve">Approve</button></span></div></div>'
    )


def _cover_chip(cover: CoverView) -> str:
    if cover.sent:
        label, kind = (
            ("cover letter: yours, edited" if cover.edited else "cover letter: ready"),
            "ok",
        )
    else:
        label, kind = "cover letter: failed its checks, not sent", "warn"
    tip = "The form carries this letter" if cover.sent else "The letter never passed its checks"
    return f'<span class="chip {kind}" title="{escape(tip)}">{escape(label)}</span>'


def _cover(cover: CoverView) -> str:
    body = "".join(f"<p>{escape(p)}</p>" for p in (cover.salutation, *cover.paragraphs))
    return (
        '<div class="answer cover"><div class="q">Cover letter '
        '<span class="count">· your letterhead and sign-off are added when the form is filled'
        f'</span></div><div class="letter">{body}</div></div>'
    )


def _card(card: Card, now: dt.datetime, mode: str) -> str:
    rank = f'<span class="rank">#{card.rank}</span>' if card.rank else ""
    meta = [card.location or "location not given", f"posted {_ago(card.posted, now)}"]
    if mode == "applied" and card.applied_at:
        meta.append(f"applied {_ago(card.applied_at, now)}")
    if mode == "skipped" and card.skipped_at:
        meta.append(f"skipped {_ago(card.skipped_at, now)}")
    chips = [
        f'<span class="chip">fit {card.fit_score} · {escape(card.fit_band)}</span>',
        f'<span class="chip">resume: <b>{escape(card.resume)}</b> '
        f"({escape(card.resume_basis)})</span>",
        _eligibility_chip(card),
    ]
    if card.drafts:
        waiting = card.to_approve
        chips.append(
            f'<span class="chip {"warn" if waiting else "ok"}" title="Answers drafted for this '
            f"form's open questions. Approve one once you have read it and it says what you "
            f'want.">{len(card.drafts)} drafted answer(s) · '
            + (f"{waiting} not approved yet" if waiting else "all approved")
            + "</span>"
        )
    if card.cover is not None:
        chips.append(_cover_chip(card.cover))
    apply = (
        f'<a class="btn primary" href="{escape(card.apply_url)}" target="_blank" '
        f'rel="noopener noreferrer">Apply on {escape(card.apply_source or "site")} ↗</a>'
        if card.apply_url
        else '<span class="count">no link</span>'
    )
    if mode == "queue":
        buttons = (
            '<button data-act="applied" title="Click after you have submitted the application '
            'yourself">Mark applied</button>'
            '<button data-act="skip" title="Take it out of the queue">Skip</button>'
        )
    elif mode == "applied":
        buttons = '<button data-act="unapply">Not applied after all</button>'
    else:
        buttons = '<button data-act="unskip">Back to the queue</button>'
    why = ""
    if card.resume_reason:
        why = f'<div class="quote">Why {escape(card.resume)}: {escape(card.resume_reason)}</div>'
    notes = "".join(
        f'<div class="quote"><b>{escape(f.family.replace("_", " "))}</b> '
        f"({escape(f.verdict)}): {escape(f.quote)}</div>"
        for f in card.findings
    )
    details = ""
    if why or notes or card.excerpt:
        excerpt = f'<div class="excerpt">{escape(card.excerpt)}</div>' if card.excerpt else ""
        summary = "<summary>Resume choice, eligibility notes, the posting</summary>"
        details = f"<details>{summary}{why}{notes}{excerpt}</details>"
    drafts = "".join(_draft(d) for d in card.drafts) if mode == "queue" else ""
    if mode == "queue" and card.cover is not None:
        drafts = _cover(card.cover) + drafts
    return (
        f'<article class="card" id="job-{card.job_id}" data-id="{card.job_id}">'
        f'<div class="top"><div><h3>{rank}{escape(card.company)} · {escape(card.title)}</h3>'
        f'<div class="meta">{escape(" · ".join(meta))}</div></div>'
        f'<div class="actions">{apply}{buttons}</div></div>'
        f'<div class="chips">{"".join(chips)}</div>{details}{drafts}</article>'
    )


def _shell(title: str, tab: str, body: str, *, token: str, nonce: str) -> str:
    nav = "".join(
        f'<a href="{href}" class="{"on" if key == tab else ""}">{label}</a>'
        for key, href, label in _TABS
    )
    return (
        "<!doctype html><html lang=en><head><meta charset=utf-8>"
        '<meta name=viewport content="width=device-width,initial-scale=1">'
        f'<meta name="review-token" content="{escape(token)}">'
        f"<title>{escape(title)}</title><style>{_CSS}</style></head><body>"
        f'<header><div class="bar"><strong>TortoiseAndHire</strong><nav>{nav}</nav></div></header>'
        f'<main>{body}</main><div class="toast" id="toast"></div>'
        '<div class="undo" id="undo" role="status"><span></span>'
        '<button type="button">Undo</button></div>'
        f'<script nonce="{escape(nonce)}">{_JS}</script></body></html>'
    )


def _digest(d: Digest) -> str:
    tiles = [
        (f"{d.queue_size:,}", "in the queue"),
        (f"{d.new_today:,}", "new today"),
        (f"{d.to_approve:,}", "answers to approve"),
        (f"{d.applied_today:,} / {d.applied_total:,}", "applied today / in all"),
        (_ago(d.last_discovery, d.now), f"last discovery ({d.last_discovery_status or '-'})"),
    ]
    tile_html = "".join(
        f'<div class="tile"><b>{escape(v)}</b><span>{escape(k)}</span></div>' for v, k in tiles
    )
    new = ""
    if d.new:
        items = "".join(
            f"<li>{escape(c.company)} · {escape(c.title)} "
            f"<span class='count'>fit {c.fit_score}</span>"
            + (
                f' · <a href="{escape(c.apply_url)}" target="_blank" '
                'rel="noopener noreferrer">apply ↗</a>'
                if c.apply_url
                else ""
            )
            + "</li>"
            for c in d.new
        )
        more = f" (best {len(d.new)} of {d.new_today})" if d.new_today > len(d.new) else ""
        new = f'<section class="new"><h2>New today{more}</h2><ul>{items}</ul></section>'
    how = (
        '<p class="how">Nothing is submitted for you yet - the auto-filler is Phase 3. '
        "For each job: <b>Apply ↗</b> opens the employer's form; fill it in with the resume "
        "named on the card and the answers below it (Copy), submit it there, then click "
        "<b>Mark applied</b> here. <b>Approve</b> records that you have checked an answer.</p>"
    )
    return f'<div class="tiles">{tile_html}</div>{how}{new}'


def queue_page(
    digest: Digest, cards: Sequence[Card], *, page: int, pages: int, token: str, nonce: str
) -> str:
    body = _digest(digest) if page == 1 else ""
    if cards:
        body += "".join(_card(c, digest.now, "queue") for c in cards)
    else:
        body += (
            '<p class="empty">Nothing in the queue. '
            "Run <code>make prepare</code> after discovery.</p>"
        )
    prev = f'<a class="btn" href="/?page={page - 1}">← Previous</a>' if page > 1 else ""
    nxt = f'<a class="btn" href="/?page={page + 1}">Next →</a>' if page < pages else ""
    body += f'<div class="pager">{prev}<span class="count">page {page} of {pages}</span>{nxt}</div>'
    return _shell("Review queue", "queue", body, token=token, nonce=nonce)


def list_page(mode: str, cards: Sequence[Card], now: dt.datetime, *, token: str, nonce: str) -> str:
    title = "Applied" if mode == "applied" else "Skipped"
    body = (
        "".join(_card(c, now, mode) for c in cards)
        if cards
        else f'<p class="empty">Nothing {title.lower()} yet.</p>'
    )
    return _shell(title, mode, body, token=token, nonce=nonce)


def _label_card(card: LabelCard) -> str:
    def button(value: str, shown: str) -> str:
        on = " primary" if card.choice == value else ""
        return (
            f'<button class="pick{on}" data-act="label" data-choice="{escape(value)}">'
            f"{escape(shown)}</button>"
        )

    buttons = "".join(button(k, k) for k in card.options)
    buttons += "".join(button(k, shown) for k, shown in NO_RESUME.items())
    buttons += button(EITHER, "Either - no preference")
    tag = ""
    if card.hint:
        what = card.hint.replace("_", " ")
        warn = ""
        if card.choice == EITHER:
            warn = f" You chose Either - if you meant no {what} resume yet, pick that."
        elif card.choice and card.choice not in NO_RESUME and card.hint in SUSPECT_KINDS:
            warn = f" You picked {card.choice} - is that right?"
        tag = f'<div class="chip warn">title looks like {what}.{escape(warn)}</div>'
    meta = card.location or "location not given"
    excerpt = f'<div class="excerpt">{escape(card.excerpt)}</div>' if card.excerpt else ""
    return (
        f'<article class="card label{" done" if card.choice else ""}" data-id="{card.job_id}">'
        f"<h3>{escape(card.company)} · {escape(card.title)}</h3>"
        f'<div class="meta">{escape(meta)}</div>{tag}{excerpt}'
        f'<div class="row"><span class="count">Which resume would you send?</span>'
        f'<span class="actions">{buttons}</span></div></article>'
    )


def label_page(
    cards: Sequence[LabelCard] | None,
    *,
    token: str,
    nonce: str,
    available: bool = True,
    notes: Sequence[str] = (),
    hinted: int = 0,
    only_hinted: bool = False,
) -> str:
    if not available or cards is None:
        body = (
            '<p class="empty">Labelling needs your resumes: start the page with '
            "<code>make review</code> after <code>make check-profile</code> passes.</p>"
        )
    elif not cards:
        body = (
            '<p class="empty">No test set yet. Run '
            '<code>make judge-eval a="--sample 60"</code>, then reload.</p>'
        )
    else:
        done = sum(1 for c in cards if c.choice)
        extra = "".join(f" {escape(n)}" for n in notes)
        extra += (
            " Roles that need a resume you haven't made (data science, quant, robotics, "
            'anything else): use the "no resume yet" buttons - a role like that is left '
            "out of the scoring and counted on its own."
        )
        if hinted:
            link = (
                '<a href="/label">Show all</a>'
                if only_hinted
                else f'<a href="/label?only=hinted">Show only the {hinted} whose title looks '
                "like data science, quant or robotics</a>"
            )
            extra += f" {link}."
        body = (
            '<p class="how">For each posting, pick the resume you would send - any of the '
            "four, judged as a recruiter would. The judge's and the rules' picks are hidden "
            f"on purpose.{extra} "
            f'<b><span id="labelled">{done}</span> of {len(cards)}</b> labelled; '
            "every click saves.</p>" + "".join(_label_card(c) for c in cards)
        )
    return _shell("Label resumes", "label", body, token=token, nonce=nonce)
