"""Drive attempts through a browser, pausing a job at a human check (roadmap 3.2).

`Driver.run(specs)` opens one tab per job, loads its form, fills it and reads every field
back (`fill_form`). When a human check shows up - on load, or after filling - that job
**pauses**: its tab is brought to the front, I get a desktop notification, and the driver
carries on with the *other* jobs. Paused jobs are then polled; when a check goes away (I
solved it, in the tab) the job re-fills its form and continues - a check can reload the
page and empty it, so the plan is always written again. A check nobody clears within
`HumanCheckPolicy.wait` seconds gives up: that job ends `needs_review` ("human_check: <kind>"),
its tab left open on the filled form so I can finish it by hand.

The driver never clicks, solves or dodges anything. It only looks (`detect`), notifies and
waits. It writes nothing to a database: the caller gets one `DriveResult` per job (and an
`on_done` call as each finishes), and records them.

Each job is a generator that `yield`s a `Pause` whenever it needs me and is sent `True` (the
check is gone) or `False` (gave up); the scheduler in `run` interleaves them. The generator
also never reads page text beyond `detect`; results carry kinds and field audits, no values.
"""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable, Generator, Sequence
from dataclasses import dataclass
from pathlib import Path

from app.applying.challenge import Challenge, ChallengeKind, detect
from app.applying.fill import fill_form
from app.applying.mail import CODE_POLL, CODE_WAIT, MAX_ENTRIES, extract_code, fresh
from app.applying.ports import Browser, FormPage, Mailbox, Notifier
from app.applying.posting import posting_gone
from app.applying.submission import detect_confirmation
from app.applying.types import AttemptStatus, FieldAudit, LiveQuestion, PlanField

FOLLOW_UP_WAIT = 1.5  # seconds before looking for questions the answers revealed
MAX_FOLLOW_UPS = 3  # rounds of "questions the last answers revealed" per job
MAX_REFILLS = 2  # after a check clears, fill again - but at most this many times per job
SUBMIT_WAIT = 30.0  # seconds after Submit for the confirmation page (reset by each check cleared)
SUBMIT_POLL = 1.0
TAG_PREFIX = "tah:"  # a tab's name: "tah:<attempt key>", so a later run can find its attempt


@dataclass(frozen=True)
class HumanCheckPolicy:
    wait: float = 20 * 60.0  # seconds a check may wait for me before the job goes to review
    poll: float = 2.0  # seconds between looks at the paused tabs


@dataclass(frozen=True)
class AttemptSpec:
    key: str  # whatever the caller tracks the job by (the attempt id)
    label: str  # what to call it in a notification: "Acme - Software Engineer"
    url: str
    plan: Sequence[PlanField]
    folder: Path  # where this job's screenshots go
    # questions the plan couldn't answer (audited as not written, with the reason): the job
    # is filled as far as it can be and ends `needs_review`
    unanswered: tuple[FieldAudit, ...] = ()
    # auto-submit (3.6): press Submit once the form is filled and every field verified - only
    # ever set for an ATS whose auto-submit is earned and within the day's caps
    submit: bool = False
    # questions the page shows only after earlier answers (Ashby): `known` are the keys the
    # stored form had; `follow_up` turns one shown question into fields to write, or an audit
    # saying it needs an answer, or neither (optional and nothing to say)
    known: frozenset[str] = frozenset()
    follow_up: Callable[[LiveQuestion], tuple[list[PlanField], FieldAudit | None]] | None = None
    # why a form that fills cleanly is nevertheless left to me, when Submit was wanted
    left: str | None = None


@dataclass(frozen=True)
class DriveResult:
    key: str
    status: AttemptStatus
    fields: tuple[FieldAudit, ...]
    screenshots: tuple[Path, ...]
    error: str | None = None
    human_checks: int = 0  # how many times it paused for a check
    confirmation: Path | None = None  # the confirmation page's screenshot: the job is submitted


@dataclass(frozen=True)
class Pause:
    page: FormPage
    challenge: Challenge


@dataclass
class _Waiting:
    spec: AttemptSpec
    job: Generator[Pause, bool | None, DriveResult]
    pause: Pause
    deadline: float


class Driver:
    def __init__(
        self,
        browser: Browser,
        *,
        notifier: Notifier | None = None,
        policy: HumanCheckPolicy | None = None,
        leave_open: bool = False,
        mailbox: Mailbox | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._browser = browser
        self._notifier = notifier
        self._policy = policy or HumanCheckPolicy()
        # fill-and-stop (ADR-0014 §5): the tab of a filled form stays open for me to read
        # and press Submit; otherwise a finished job's tab is closed
        self._leave_open = leave_open
        # where an emailed security code is read from (3.6); None: that step is mine
        self._mailbox = mailbox
        self._monotonic = monotonic
        self._sleep = sleep

    def run(
        self,
        specs: Sequence[AttemptSpec],
        on_done: Callable[[DriveResult], None] | None = None,
    ) -> list[DriveResult]:
        done: dict[str, DriveResult] = {}
        waiting: list[_Waiting] = []

        def advance(
            spec: AttemptSpec, job: Generator[Pause, bool | None, DriveResult], sent: bool | None
        ) -> None:
            try:
                pause = job.send(sent)  # None starts the generator
            except StopIteration as stop:
                result: DriveResult = stop.value
                done[spec.key] = result
                if on_done is not None:
                    on_done(result)
                return
            self._alert(spec, pause)
            waiting.append(_Waiting(spec, job, pause, self._monotonic() + self._policy.wait))

        for spec in specs:
            advance(spec, self._job(spec), None)
        while waiting:
            self._sleep(self._policy.poll)
            now = self._monotonic()
            for w in list(waiting):
                cleared = self._look(w.pause.page) is None
                if cleared or now >= w.deadline:
                    waiting.remove(w)
                    advance(w.spec, w.job, cleared)
        return [done[spec.key] for spec in specs]

    # -- one job ----------------------------------------------------------------------

    def _job(self, spec: AttemptSpec) -> Generator[Pause, bool | None, DriveResult]:
        shots: list[Path] = []
        audits: list[FieldAudit] = []
        checks = 0
        keep_open = False
        try:
            page = self._browser.new_page()
        except Exception as exc:
            return _failed(spec, exc)
        try:
            page.goto(spec.url)
            _mark(page, spec)
            shots.append(_shot(page, spec.folder / "01-loaded.png"))
            gone = posting_gone(spec.url, page.signals())
            if gone is not None:  # taken down: nothing to fill, nothing for me to look at
                return DriveResult(spec.key, AttemptStatus.FAILED, (), tuple(shots), gone, 0)
            for _ in range(1 + MAX_REFILLS):
                stuck, paused = yield from self._clear(page)
                checks += paused
                if stuck is not None:
                    keep_open = True
                    return DriveResult(
                        spec.key,
                        AttemptStatus.NEEDS_REVIEW,
                        tuple(audits),
                        tuple(shots),
                        f"human_check: {stuck.kind.value}",
                        checks,
                    )
                audits = fill_form(page, spec.plan)
                audits += self._follow_ups(page, spec)
                _mark(page, spec)  # (a check may have reloaded the page and cleared its name)
                shots.append(_shot(page, spec.folder / "02-filled.png"))
                if self._look(page) is None:
                    break
            else:  # a check came back after every fill
                keep_open = True
                return DriveResult(
                    spec.key,
                    AttemptStatus.NEEDS_REVIEW,
                    tuple(audits),
                    tuple(shots),
                    "human_check: keeps coming back",
                    checks,
                )
            audits = [*audits, *spec.unanswered]
            empty = self._empty_required(page)
            ok = bool(audits) and all(a.verified for a in audits) and not empty
            status = AttemptStatus.FILLED if ok else AttemptStatus.NEEDS_REVIEW
            error = None
            if spec.unanswered:
                error = f"unanswered: {len(spec.unanswered)} question(s)"
            elif empty:
                error = (
                    "empty required: " + ", ".join(empty[:5]) + ("..." if len(empty) > 5 else "")
                )
            elif not ok:
                error = _not_verified(audits)
            elif not spec.submit:
                error = spec.left
            keep_open = self._leave_open
            if spec.submit and ok:
                confirmed, why, more = yield from self._submit(page, spec)
                checks += more
                if confirmed:
                    keep_open = False  # a captured confirmation leaves nothing to look at
                    shots.append(_shot(page, spec.folder / "03-confirmation.png"))
                    return DriveResult(
                        spec.key, AttemptStatus.SUBMITTED, tuple(audits), tuple(shots),
                        None, checks, shots[-1],
                    )  # fmt: skip
                keep_open = True  # pressed, but not confirmed: I look at the tab
                return DriveResult(
                    spec.key, AttemptStatus.NEEDS_REVIEW, tuple(audits), tuple(shots), why, checks
                )
            return DriveResult(spec.key, status, tuple(audits), tuple(shots), error, checks)
        except Exception as exc:  # the page, a screenshot, the browser: this job failed
            return _failed(spec, exc, tuple(audits), tuple(shots), checks)
        finally:
            if not keep_open:
                _close(page)

    def _submit(
        self, page: FormPage, spec: AttemptSpec
    ) -> Generator[Pause, bool | None, tuple[bool, str | None, int]]:
        """Press Submit and wait for the confirmation page: (True, None, n) when it came, else
        (False, why, n). Greenhouse may answer with boxes for an emailed code: that is read from
        the mailbox when there is one (`_code`), else - or if that fails - it pauses the job for
        me, as does any check on the way. A page that confirms nothing is not a submission."""
        seen = self._seen()  # the mail already there: only what comes after Submit counts
        page.submit()
        paused = 0
        waited = 0.0
        entries = 0
        while waited < SUBMIT_WAIT:
            page.wait(SUBMIT_POLL)
            waited += SUBMIT_POLL
            try:
                if detect_confirmation(page.signals()):
                    return True, None, paused
            except Exception:  # navigating: look again
                continue
            boxes = self._boxes(page)
            if boxes and seen is not None and entries < MAX_ENTRIES:
                entries += 1
                if self._code(page, spec, boxes, seen):
                    waited = 0.0
                    continue
            challenge = self._look(page)
            if challenge is not None:
                paused += 1
                if not (yield Pause(page, challenge)):
                    return False, f"human_check: {challenge.kind.value}", paused
                waited = 0.0
        seen_check = " (a human check showed on the way)" if paused else ""
        return False, f"no confirmation page after Submit{seen_check}", paused

    def _seen(self) -> set[str] | None:
        """Keys of the mail that is already in the mailbox, or None when it can't be read (then
        nothing is read later either: without it new mail can't be told from old)."""
        if self._mailbox is None:
            return None
        try:
            return {row.key for row in self._mailbox.recent()}
        except Exception:
            return None

    def _boxes(self, page: FormPage) -> int:
        try:
            return page.code_boxes()
        except Exception:  # navigating, or a page that can't say
            return 0

    def _code(self, page: FormPage, spec: AttemptSpec, boxes: int, seen: set[str]) -> bool:
        """Wait for the code's email, type it and press Submit again: True when that was done,
        False when it wasn't (no email in time, no code in it, the box refused it) - then the
        job pauses for me. Only fresh mail from the ATS's sender about this company is opened.
        It waits in place (up to CODE_WAIT): the other jobs hold still meanwhile."""
        assert self._mailbox is not None
        company = spec.label.partition(" - ")[0]
        waited = 0.0
        while waited <= CODE_WAIT:
            try:
                for row in fresh(self._mailbox.recent(), seen, company):
                    seen.add(row.key)  # opened once, whatever it holds
                    code = extract_code(self._mailbox.body(row), boxes)
                    if code is not None:
                        return self._type(page, code)
            except Exception:  # not signed in, Gmail changed: the code is mine to enter
                return False
            self._sleep(CODE_POLL)
            waited += CODE_POLL
            if self._boxes(page) == 0:  # I typed it myself, or the page moved on
                return False
        return False

    def _type(self, page: FormPage, code: str) -> bool:
        try:
            if not page.enter_code(code):
                return False
            page.submit()
        except Exception:
            return False
        return True

    def _follow_ups(self, page: FormPage, spec: AttemptSpec) -> list[FieldAudit]:
        """Answer the questions the page showed after the first answers (and any those reveal)."""
        if spec.follow_up is None:
            return []
        seen = set(spec.known) | {f.key for f in spec.plan}
        audits: list[FieldAudit] = []
        for _ in range(MAX_FOLLOW_UPS):
            try:
                page.wait(FOLLOW_UP_WAIT)  # (the page draws what an answer reveals a moment later)
                shown = page.new_questions(seen)
            except Exception:  # a page that can't say: nothing more to look for
                break
            if not shown:
                break
            seen |= {q.key for q in shown}
            for live in shown:
                fields, unanswered = spec.follow_up(live)
                audits += fill_form(page, fields)
                if unanswered is not None:
                    audits.append(unanswered)
        return audits

    def _empty_required(self, page: FormPage) -> list[str]:
        try:
            return page.empty_required()
        except Exception:  # a page that can't say: not a reason to fail the job
            return []

    def _clear(self, page: FormPage) -> Generator[Pause, bool | None, tuple[Challenge | None, int]]:
        """Wait out a check if one is showing: (None, n) when clear after n pauses, or
        (the check, n) when I didn't answer in time."""
        paused = 0
        for _ in range(1 + MAX_REFILLS):
            challenge = self._look(page)
            if challenge is None:
                return None, paused
            paused += 1
            cleared = yield Pause(page, challenge)
            if not cleared:
                return challenge, paused
        return self._look(page), paused

    # -- looking and telling ------------------------------------------------------------

    def _look(self, page: FormPage) -> Challenge | None:
        try:
            found = detect(page.signals())
        except Exception:  # a page that's navigating or gone: no check to report
            return None
        if found is None and self._boxes(page):
            return Challenge(ChallengeKind.CODE)  # code boxes with words the list doesn't know
        return found

    def _alert(self, spec: AttemptSpec, pause: Pause) -> None:
        with contextlib.suppress(Exception):  # best effort
            pause.page.bring_to_front()
        if self._notifier is None:
            return
        with contextlib.suppress(Exception):  # a failed notification must not fail the job
            self._notifier.notify(
                "TortoiseAndHire: a human check is waiting",
                f"{spec.label} ({pause.challenge.kind.value}) - finish it in the Chrome window.",
            )


def _not_verified(audits: Sequence[FieldAudit]) -> str:
    """Which fields didn't hold, and how - the questions' words, never the answers."""
    bad = [f"{a.label} ({a.problem})" for a in audits if not a.verified]
    if not bad:
        return "nothing was filled"
    return "not verified: " + "; ".join(bad[:5]) + ("..." if len(bad) > 5 else "")


def _mark(page: FormPage, spec: AttemptSpec) -> None:
    with contextlib.suppress(Exception):
        page.mark(f"{TAG_PREFIX}{spec.key}")


def _shot(page: FormPage, path: Path) -> Path:
    page.screenshot(path)
    return path


def _close(page: FormPage) -> None:
    with contextlib.suppress(Exception):
        page.close()


def _failed(
    spec: AttemptSpec,
    exc: Exception,
    audits: tuple[FieldAudit, ...] = (),
    shots: tuple[Path, ...] = (),
    checks: int = 0,
) -> DriveResult:
    first = str(exc).splitlines()[0][:200] if str(exc) else ""
    return DriveResult(
        spec.key, AttemptStatus.FAILED, audits, shots, f"{type(exc).__name__}: {first}", checks
    )
