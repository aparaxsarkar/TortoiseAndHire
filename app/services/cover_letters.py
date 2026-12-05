"""Writing a cover letter for every application (roadmap 3.9).

Per job, best-ranked first:

1. **Research** the company on the web (once per company, kept for `BRIEF_DAYS`): what it builds
   and a distinctive thing or two, each with the passage of a page it came from. Nothing about
   the applicant goes into a search.
2. **Write** the greeting and three paragraphs from the resume chosen for the job (contact header
   removed), the applicant's own notes, the posting and those company facts.
3. **Check** it, in code first (`cover.style.lint`: the tells of machine-made writing, the
   length, copying the posting) and then with a fresh fact-check whose quotes are verified in
   code (`ground_letter`). A letter that fails is rewritten with exactly what was wrong, up to
   `MAX_ROUNDS` times; one that still fails is kept as `review` and never sent.

The letterhead, the date and the sign-off hold the applicant's name and contact details: they are
added by `render` on the laptop and the model never sees them. The AI spend stops at the client's
own daily and monthly caps.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from decimal import Decimal

import structlog
from sqlalchemy.orm import Session

from app.cover.brief import CompanyBrief, Fact, facts_from
from app.cover.letter import Header, Letter, render_text
from app.cover.prompts import (
    CHECK_VERSION,
    RESEARCH_VERSION,
    WRITE_VERSION,
    check_request,
    ground_letter,
    parse_claims,
    parse_letter,
    research_request,
    write_request,
)
from app.cover.style import lint
from app.db.repositories.cover import CoverRepository
from app.db.repositories.drafts import DraftRepository, DraftWork
from app.db.session import session_scope
from app.drafting.answers import Claim, DraftAnswerError
from app.fit.excerpt import relevant_excerpt
from app.llm import LLMClient, SpendCapReached
from app.profile.model import Profile
from app.profile.resume_text import RedactedResume

log = structlog.get_logger(__name__)

SessionFactory = Callable[[], AbstractContextManager[Session]]

VERSION = f"{WRITE_VERSION}+{CHECK_VERSION}"
MAX_ROUNDS = 3  # writes per letter: the first, and two rewrites
BRIEF_DAYS = 30  # a company's facts are looked up again after this
THIN_DAYS = 7  # ... and a company nothing was found about, sooner
USE_A_FACT = (
    "Paragraph 1 must rest on one of the numbered company facts: use one and list its number in "
    "facts_used. (Only if none of them is usable may it rest on the job text alone.)"
)


@dataclass
class CoverReport:
    letters: list[tuple[str, str, str]] = field(default_factory=list)  # company, title, status
    job_ids: list[uuid.UUID] = field(default_factory=list)  # the jobs written this run
    cost_usd: Decimal = Decimal(0)
    searches: int = 0
    not_sent: int = 0  # a job whose resume can't be sent
    stopped: str | None = None  # the AI spend cap, say

    @property
    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for _, _, status in self.letters:
            out[status] = out.get(status, 0) + 1
        return out


def _aliases(title: str) -> tuple[str, ...]:
    """A posting under a program or a staffing page names its employer in the title: "ProFound
    Therapeutics: AI/ML Engineering - ..." - the letter may name either."""
    head, colon, _ = title.partition(":")
    return (head.strip(),) if colon and 3 <= len(head.strip()) <= 60 else ()


def has_cover_letter_box(work: DraftWork) -> bool:
    """Does this posting's form have a place for a cover letter (required or optional)?"""
    return any(q.get("kind") == "cover_letter" for q in work.questions)


def build_header(profile: Profile, company: str, role: str, today: dt.date) -> Header:
    """The letterhead, from the profile: this is where the applicant's details are added."""
    who = profile.personal
    name = who.full_name or f"{who.first_name} {who.last_name}".strip()
    place = ", ".join(x for x in (who.address.city, (who.address.state or [""])[0]) if x)
    links = profile.links
    contact = tuple(
        x
        for x in (
            who.email,
            who.phone,
            place,
            _short(links.linkedin) if links.linkedin else "",
            _short(links.github) if links.github else "",
        )
        if x
    )
    return Header(name, contact, f"{today:%B} {today.day}, {today.year}", company, role)


def _short(url: str) -> str:
    return url.removeprefix("https://").removeprefix("http://").removeprefix("www.").rstrip("/")


class CoverLetterService:
    def __init__(
        self,
        resumes: Mapping[str, RedactedResume],
        client: LLMClient | None,
        *,
        notes: RedactedResume | None = None,
        session_factory: SessionFactory = session_scope,
        clock: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC),
    ) -> None:
        if notes is not None and not notes.safe:
            raise ValueError(f"the notes must not be sent: {', '.join(notes.problems)}")
        self._resumes = dict(resumes)
        self._client = client
        self._notes = notes.text if notes else ""
        self._session_factory = session_factory
        self._clock = clock

    # -- which jobs ------------------------------------------------------------------------

    def pending(
        self, *, redraft: bool = False, retry_failed: bool = True, retry_review: bool = False
    ) -> list[DraftWork]:
        """Jobs I may still apply to whose form has a cover letter box and that have no usable
        letter yet, best-ranked first."""
        with self._session_factory() as session:
            works = DraftRepository(session).with_forms()
            stored = CoverRepository(session).by_job()
        out: list[DraftWork] = []
        for work in works:
            if not has_cover_letter_box(work):
                continue
            have = stored.get(work.job_id)
            failed = have is not None and have[0] == "failed" and retry_failed
            failed = failed or (have is not None and have[0] == "review" and retry_review)
            stale = have is not None and redraft and have[1] != VERSION
            if have is None or failed or stale:
                out.append(work)
        return out

    def run(
        self,
        *,
        limit: int,
        redraft: bool = False,
        retry_review: bool = False,
        job_id: uuid.UUID | None = None,
    ) -> CoverReport:
        if self._client is None:
            raise RuntimeError("CoverLetterService.run needs an LLMClient")
        report = CoverReport()
        works = self.pending(redraft=redraft, retry_review=retry_review)
        if job_id is not None:
            works = [w for w in works if w.job_id == job_id]
        for work in works[:limit]:
            try:
                status = self.write_for(work, report)
            except SpendCapReached as exc:
                report.stopped = str(exc)
                break
            if status is not None:
                report.letters.append((work.company, work.title, status))
                report.job_ids.append(work.job_id)
        log.info("cover.done", cost=str(report.cost_usd), **report.counts)
        return report

    # -- one job ---------------------------------------------------------------------------

    def write_for(self, work: DraftWork, report: CoverReport) -> str | None:
        key = work.resume_key
        resume = self._resumes.get(key)
        if resume is None or not resume.safe:
            report.not_sent += 1
            return None
        assert self._client is not None
        excerpt = relevant_excerpt(work.description).text
        brief = self._brief(work, excerpt, report)
        letter, status, problems, claims, used, rounds, cost = self._write(
            work, excerpt, brief, resume.text
        )
        report.cost_usd += cost
        with self._session_factory() as session:
            CoverRepository(session).store_letter(
                work.job_id,
                status=status,
                salutation=letter.salutation if letter else "",
                paragraphs=list(letter.paragraphs) if letter else [],
                problems=problems,
                claims=[c.as_dict() for c in claims],
                facts_used=list(used),
                rounds=rounds,
                cost=cost,
                resume_key=key,
                version=VERSION,
            )
        return status

    def _brief(self, work: DraftWork, excerpt: str, report: CoverReport) -> CompanyBrief:
        assert work.company_id is not None and self._client is not None
        now = self._clock()
        with self._session_factory() as session:
            row = CoverRepository(session).research(work.company_id)
            if row is not None and row.version == RESEARCH_VERSION and row.status != "failed":
                days = THIN_DAYS if row.status == "thin" else BRIEF_DAYS
                if now - row.fetched_at < dt.timedelta(days=days):
                    return CompanyBrief(work.company, tuple(Fact.from_dict(f) for f in row.facts))
        response = self._client.complete(research_request(work.company, work.title, excerpt))
        report.cost_usd += response.cost_usd
        report.searches += response.usage.web_searches
        facts = facts_from(response.segments) if response.ok else ()
        status = "ok" if facts else ("thin" if response.ok else "failed")
        with self._session_factory() as session:
            CoverRepository(session).store_research(
                work.company_id,
                status=status,
                facts=[f.as_dict() for f in facts],
                searches=response.usage.web_searches,
                cost=response.cost_usd,
                version=RESEARCH_VERSION,
            )
        return CompanyBrief(work.company, facts)

    def _write(
        self, work: DraftWork, excerpt: str, brief: CompanyBrief, resume: str
    ) -> tuple[Letter | None, str, list[str], list[Claim], tuple[int, ...], int, Decimal]:
        """(the letter, its status, what still fails, the claims, the facts used, the rounds, the
        cost): written, checked and rewritten until it passes or the rounds run out."""
        assert self._client is not None
        cost = Decimal(0)
        feedback: list[str] = []
        letter: Letter | None = None
        used: tuple[int, ...] = ()
        claims: list[Claim] = []
        for round_ in range(1, MAX_ROUNDS + 1):
            request = write_request(
                work.company, work.title, excerpt, brief, resume, self._notes,
                feedback=feedback, previous=letter,
            )  # fmt: skip
            response = self._client.complete(request, job_id=work.job_id)
            cost += response.cost_usd
            if not response.ok:
                return letter, "failed", [response.error or "no answer"], claims, used, round_, cost
            try:
                letter, used = parse_letter(response.text, facts=len(brief.facts))
            except DraftAnswerError as exc:
                return None, "failed", [str(exc)], claims, used, round_, cost
            feedback = lint(
                letter,
                company=work.company,
                posting=excerpt,
                voice=self._notes,
                aliases=_aliases(work.title),
            )
            if brief.facts and not used and round_ < MAX_ROUNDS:
                feedback.append(USE_A_FACT)  # (not in the last round: the facts may be useless)
            if feedback:  # the cheap, certain check first: no fact-check for a letter to rewrite
                continue
            check = self._client.complete(
                check_request(
                    work.company, work.title, excerpt, brief, letter, resume, self._notes
                ),
                job_id=work.job_id,
            )
            cost += check.cost_usd
            try:
                claims = parse_claims(check.text) if check.ok else []
            except DraftAnswerError:
                claims = []
            if not check.ok or not claims:  # nothing was checked: that is not "supported"
                feedback = ["the claims in this letter could not be checked"]
                continue
            grounded = ground_letter(
                letter, claims, resume=resume, notes=self._notes, posting=excerpt, brief=brief
            )
            claims = list(grounded.claims)
            if grounded.ok:
                return letter, "ok", [], claims, used, round_, cost
            feedback = grounded.feedback()
        return letter, "review", feedback, claims, used, MAX_ROUNDS, cost

    # -- using a letter --------------------------------------------------------------------

    def render(
        self, job_id: uuid.UUID, profile: Profile, company: str, role: str, today: dt.date
    ) -> str | None:
        """The finished letter as text, for a form's box: the profile's letterhead and sign-off
        around the stored paragraphs; None when the job has no usable letter."""
        with self._session_factory() as session:
            found = CoverRepository(session).usable().get(job_id)
        if found is None:
            return None
        salutation, paragraphs = found
        letter = Letter(salutation, (paragraphs[0], paragraphs[1], paragraphs[2]))
        return render_text(build_header(profile, company, role, today), letter)

    def finished(
        self, profile: Profile, today: dt.date, *, only: set[uuid.UUID] | None = None
    ) -> list[tuple[str, str, str]]:
        """(company, role, the finished letter) for every job with a usable letter - or just
        those in `only` - best-ranked first: for the applicant to read."""
        with self._session_factory() as session:
            works = DraftRepository(session).with_forms()
            usable = CoverRepository(session).usable()
        out: list[tuple[str, str, str]] = []
        for work in works:
            found = usable.get(work.job_id)
            if found is None or (only is not None and work.job_id not in only):
                continue
            letter = Letter(found[0], (found[1][0], found[1][1], found[1][2]))
            header = build_header(profile, work.company, work.title, today)
            out.append((work.company, work.title, render_text(header, letter)))
        return out
