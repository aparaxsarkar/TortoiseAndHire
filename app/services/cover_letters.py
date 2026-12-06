"""Writing a cover letter for every application (roadmap 3.9).

The letter is the applicant's own approved sentences with a few blanks (`cover.templates`). Per
job, best-ranked first:

1. **Research** the company on the web (once per company, kept for `BRIEF_DAYS`): what it does and
   builds, each fact with the passage of a page it came from. A search carries only the company's
   name and the role.
2. **Fill the blanks**: one short call decides which of three kinds of company it is (a field
   where mistakes are costly, a maker of everyday things, a technology company) and writes a few
   phrases: what the company does, the sector, a product name. It never sees the applicant's
   name, resume or notes.
3. **Check** every blank in code (the company phrase must be backed by a real passage and say
   nothing more; the others short and plain), compose the letter, and run the wording check
   (`cover.style.lint`). A failure is fed back once; a letter that still fails is kept as
   `review` and never used.

The tools named in paragraph 2 are the ones the resume and the job text share, chosen by code. The
letterhead, the date and the sign-off hold the applicant's name and contact details: `render` adds
them on the laptop. The AI spend stops at the client's own daily and monthly caps.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Collection, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, field, replace
from decimal import Decimal

import structlog
from sqlalchemy.orm import Session

from app.cover.brief import CompanyBrief, Fact, facts_from
from app.cover.letter import Header, Letter, render_text
from app.cover.prompts import (
    FILL_VERSION,
    RESEARCH_VERSION,
    check_slots,
    common_skills,
    fill_request,
    parse_slots,
    research_request,
)
from app.cover.style import lint
from app.cover.templates import (
    TemplateSet,
    compose,
    employer_in_title,
    employer_name,
    role_name,
    track_for,
)
from app.db.repositories.cover import CoverRepository
from app.db.repositories.drafts import DraftRepository, DraftWork
from app.db.session import session_scope
from app.drafting.answers import DraftAnswerError
from app.fit.excerpt import relevant_excerpt
from app.llm import LLMClient, SpendCapReached
from app.profile.model import Profile
from app.profile.resume_text import RedactedResume

log = structlog.get_logger(__name__)

SessionFactory = Callable[[], AbstractContextManager[Session]]

MAX_ROUNDS = 3  # the blanks are asked for, and up to twice more with what was wrong
BRIEF_DAYS = 30  # a company's facts are looked up again after this
THIN_DAYS = 7  # ... and a company nothing was found about, sooner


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
    Therapeutics: AI/ML Engineering - ..." - the letter names that one."""
    head = employer_in_title(title)
    return (head,) if head else ()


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
            _short(links.portfolio) if links.portfolio else "",
        )
        if x
    )
    return Header(name, contact, f"{today:%B} {today.day}, {today.year}", company, role_name(role))


def _short(url: str) -> str:
    return url.removeprefix("https://").removeprefix("http://").removeprefix("www.").rstrip("/")


class CoverLetterService:
    def __init__(
        self,
        resumes: Mapping[str, RedactedResume],
        client: LLMClient | None,
        templates: TemplateSet,
        *,
        notes: RedactedResume | None = None,
        session_factory: SessionFactory = session_scope,
        clock: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC),
    ) -> None:
        if notes is not None and not notes.safe:
            raise ValueError(f"the notes must not be sent: {', '.join(notes.problems)}")
        self._resumes = dict(resumes)
        self._templates = templates
        # a letter is current while the prompts and the applicant's sentences are unchanged
        self.version = (
            f"{FILL_VERSION}+{RESEARCH_VERSION}+{templates.version}"  # (all three change a letter)
        )
        self._client = client
        self._notes = notes.text if notes else ""  # only for the wording check: never sent now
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
            stale = have is not None and redraft and have[1] != self.version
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
        first: Collection[uuid.UUID] = (),
        only: Collection[uuid.UUID] | None = None,
    ) -> CoverReport:
        """`first`: jobs whose letter is all their form lacks (`FillService.letter_only`) go to
        the front, in their own order, so the budget turns forms into fillable ones first. `only`
        limits the run to these jobs (with `redraft`: redo the stale letters of just them)."""
        if self._client is None:
            raise RuntimeError("CoverLetterService.run needs an LLMClient")
        report = CoverReport()
        works = self.pending(redraft=redraft, retry_review=retry_review)
        works.sort(key=lambda w: w.job_id not in first)  # (a stable sort: the rank is kept)
        if job_id is not None:
            works = [w for w in works if w.job_id == job_id]
        if only is not None:
            works = [w for w in works if w.job_id in only]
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
        assert self._client is not None
        key = work.resume_key
        resume = self._resumes.get(key)
        if resume is None or not resume.safe:
            report.not_sent += 1
            return None
        excerpt = relevant_excerpt(work.description).text
        brief = self._brief(work, excerpt, report)
        letter, status, problems, slots, rounds, cost = self._fill(
            work, excerpt, brief, key, common_skills(resume.text, excerpt)
        )
        report.cost_usd += cost
        quote = slots.get("respect_quote", "")
        used = [i for i, f in enumerate(brief.facts) if quote and quote in f.evidence]
        with self._session_factory() as session:
            CoverRepository(session).store_letter(
                work.job_id,
                status=status,
                salutation=letter.salutation if letter else "",
                paragraphs=list(letter.paragraphs) if letter else [],
                problems=problems,
                claims=[dict(slots)] if slots else [],
                facts_used=used,
                rounds=rounds,
                cost=cost,
                resume_key=key,
                version=self.version,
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

    def _fill(
        self,
        work: DraftWork,
        excerpt: str,
        brief: CompanyBrief,
        resume_key: str,
        skills: tuple[str, ...],
    ) -> tuple[Letter | None, str, list[str], dict[str, str], int, Decimal]:
        """(the letter, its status, what still fails, the blanks as the model gave them, the
        rounds, the cost): the blanks asked for, checked, composed and checked again."""
        assert self._client is not None
        aliases = _aliases(work.title)
        employer = aliases[0] if aliases else employer_name(work.company)
        track, seed = track_for(resume_key), work.job_id.int % 997
        cost = Decimal(0)
        feedback: list[str] = []
        raw: dict[str, str] = {}
        letter: Letter | None = None
        for round_ in range(1, MAX_ROUNDS + 1):
            request = fill_request(
                employer, work.title, excerpt, brief,
                feedback=feedback, previous=raw or None,
            )  # fmt: skip
            response = self._client.complete(request, job_id=work.job_id)
            cost += response.cost_usd
            if not response.ok:
                return None, "failed", [response.error or "no answer"], raw, round_, cost
            try:
                raw = parse_slots(response.text)
            except DraftAnswerError as exc:
                return None, "failed", [str(exc)], raw, round_, cost
            slots, feedback = check_slots(
                raw, brief, excerpt, employer, lenient=round_ == MAX_ROUNDS
            )
            if slots is not None:
                letter = compose(
                    replace(slots, skills=skills),
                    self._templates,
                    employer=employer,
                    track=track,
                    seed=seed,
                )
                feedback = lint(
                    letter,
                    company=employer,
                    posting=excerpt,
                    voice=f"{self._notes}\n{self._templates.voice}",
                    aliases=aliases,
                    templated=True,
                )
                if not feedback:
                    return letter, "ok", [], raw, round_, cost
        return letter, "review", feedback, raw, MAX_ROUNDS, cost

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
