"""One unattended run of the apply worker (roadmap 3.7): what a scheduled `launchd` start does.

In order: capture the confirmation pages of forms I submitted since the last run (that is what
counts clean runs, 3.6); run the preparation `steps` (score the new postings, read their forms,
draft the answers - the AI part bounded by its own daily and monthly caps); stop if too many
filled forms are already waiting for me (fill-and-stop leaves a tab per form, and a week away
must not leave a hundred of them); then fill the **best-ranked** forms across all ATSs, up to
the run's budget - so each run spends its share on the best forms there are *now*, and a better
posting found later in the day isn't shut out by an early run. Submit is pressed only for an ATS
that has earned auto-submit (20 clean runs), which is decided from the numbers, never from a
switch. A preparation step failing doesn't stop the run. The outcome becomes one summary
notification, only when something happened.

Everything here is counts and job labels ("Company - Title"); no personal value is read.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Protocol

from app.applying.ports import Notifier

ATSES: tuple[str, ...] = ("lever", "greenhouse", "ashby")


@dataclass(frozen=True)
class SchedulePolicy:
    per_run: int = 20  # forms a run handles, across all ATSs (6 runs a day: 120)
    max_open: int = 50  # filled forms waiting for my Submit, at most (then the run only collects)
    workday_per_run: int = 5  # Workday jobs a run takes, after the others (3.8d); 0: none
    open_hours: float = 48.0  # ... counted over the last two days: an older tab is a forgotten one
    stale_hours: float = 24.0  # a form open longer is closed at the start of a run (6 runs back)


# a preparation step: its name, and what it did (None: nothing worth saying)
Step = tuple[str, Callable[[], str | None]]


STUCK_PER_RUN = 2  # incomplete forms a run fills as far as they go when nothing is complete


class _Workday(Protocol):
    def run(self, limit: int) -> _WorkdayLike: ...


class _WorkdayLike(Protocol):
    @property
    def filled(self) -> int: ...

    @property
    def open_tabs(self) -> int: ...

    @property
    def submitted(self) -> int: ...

    def note(self) -> str | None: ...


@dataclass
class Outcome:
    captured: int = 0  # confirmation pages found: forms I submitted
    closed_stale: int = 0  # forms left open past the limit: closed, to be tried again
    open_forms: int = 0  # filled forms waiting for me (before this run, then plus its own)
    filled: int = 0
    submitted: int = 0  # auto-submitted (only ever for an ATS that earned it)
    needs_review: int = 0
    attempted: int = 0  # forms this run opened
    failed: int = 0  # ... of which could not be filled at all (a page that wouldn't load ...)
    failures: dict[str, int] = field(default_factory=dict)  # failed forms, by error kind
    skipped: str | None = None
    notes: list[str] = field(default_factory=list)  # what the preparation steps did
    problems: list[str] = field(default_factory=list)

    @property
    def quiet(self) -> bool:
        return (
            not (
                self.captured
                or self.closed_stale
                or self.filled
                or self.submitted
                or self.needs_review
                or self.failed
                or self.notes
                or self.problems
            )
            and self.skipped is None
        )

    def failure_line(self) -> str:
        kinds = ", ".join(f"{k} x{n}" for k, n in self.failures.items())
        return f"apply: {self.attempted} attempted, {self.failed} failed ({kinds})"

    def summary(self) -> str:
        parts: list[str] = []
        if self.closed_stale:
            parts.append(f"{self.closed_stale} form(s) open too long - closed, to be tried again")
        if self.filled:
            parts.append(f"{self.filled} form(s) filled - press Submit")
        if self.submitted:
            parts.append(f"{self.submitted} submitted")
        if self.needs_review:
            parts.append(f"{self.needs_review} need you")
        if self.failed and self.failed < self.attempted:  # (all failed: said under problems)
            parts.append(self.failure_line())
        if self.captured:
            parts.append(f"{self.captured} of your submissions captured")
        parts += self.notes
        if self.skipped:
            parts.append(self.skipped)
        parts += self.problems
        return "; ".join(parts) or "nothing to do"


class _Auto(Protocol):
    def run_ranked(
        self, *, atses: Sequence[str], limit: int, submit: bool, stuck: int = 0
    ) -> _RunLike: ...


class _RunLike(Protocol):
    @property
    def attempts(self) -> Sequence[tuple[object, _Result]]: ...


class _Result(Protocol):
    @property
    def status(self) -> _Status: ...


class _Status(Protocol):
    @property
    def value(self) -> str: ...


class _Apply(Protocol):
    def check_browser(self) -> None: ...

    def collect_confirmations(self) -> Sequence[object]: ...

    def open_forms(self, within_hours: float) -> int: ...

    def close_stale(self, older_than_hours: float) -> int: ...


class ScheduledApplyService:
    def __init__(
        self,
        auto: _Auto,
        apply: _Apply,
        policy: SchedulePolicy | None = None,
        notifier: Notifier | None = None,
        steps: Sequence[Step] = (),
        workday: _Workday | None = None,
    ) -> None:
        self._auto = auto
        self._apply = apply
        self._policy = policy or SchedulePolicy()
        self._notifier = notifier
        self._steps = tuple(steps)
        self._workday = workday

    def run(self, *, atses: Sequence[str] = ATSES, notify: bool = True) -> Outcome:
        out = Outcome()
        browser_ok = True
        try:
            self._apply.check_browser()
        except Exception as exc:  # the browser isn't reachable: nothing can be filled
            out.problems.append(f"browser: {type(exc).__name__}")
            browser_ok = False
        for name, step in self._steps:  # preparing is worth doing even without a browser
            try:
                if note := step():
                    out.notes.append(note)
            except Exception as exc:  # one step failing doesn't stop the run
                out.problems.append(f"{name}: {type(exc).__name__}")
        if browser_ok and self._policy.per_run > 0:  # (a `--check` run touches no tab)
            try:  # first, so the forms I never got to do not take the places of new ones
                out.closed_stale = self._apply.close_stale(self._policy.stale_hours)
            except Exception as exc:  # the places stay taken, the run still goes on
                out.problems.append(f"closing old forms: {type(exc).__name__}")
        out.open_forms = self._apply.open_forms(self._policy.open_hours)
        if not browser_ok or self._policy.per_run <= 0:  # (0: collect only, `--check`)
            return self._finish(out, notify)
        room = self._policy.max_open - out.open_forms
        if room <= 0:
            out.skipped = f"{out.open_forms} filled forms are waiting for you - not filling more"
            return self._finish(out, notify)
        try:
            run = self._auto.run_ranked(
                atses=atses,
                limit=min(self._policy.per_run, room),
                submit=True,
                stuck=STUCK_PER_RUN,
            )
        except Exception as exc:
            out.problems.append(f"filling: {type(exc).__name__}")
            return self._finish(out, notify)
        for _, result in run.attempts:
            status = result.status.value
            out.filled += status == "filled"
            out.submitted += status == "submitted"
            out.needs_review += status == "needs_review"
            if status == "failed":
                out.failed += 1
                kind = (getattr(result, "error", None) or "").split(":")[0] or "unknown"
                out.failures[kind] = out.failures.get(kind, 0) + 1
        out.attempted = len(run.attempts)
        if out.attempted and out.failed == out.attempted:
            # every form failed: the run did nothing, and that is a problem, not a finish
            out.problems.append(out.failure_line())
        out.open_forms += out.filled
        blockers = getattr(run, "blockers", None)
        complete = len(run.attempts) - getattr(run, "stuck", 0)
        if blockers and complete <= 0:
            # nothing complete to fill: say so, and what stops the forms - never a quiet run
            # that looks like everything went out (asked 2026-12-08)
            waiting = sum(blockers.values())
            top = "; ".join(f"'{label[:60]}' ({n})" for label, n in blockers.most_common(3))
            out.notes.append(
                f"nothing ready to submit: {waiting} form(s) wait on a question I can't answer"
                f" - most often {top} (`make fill-report`)"
            )
        if take_homes := getattr(run, "take_homes", 0):
            out.notes.append(
                f"{take_homes} form(s) are waiting on a take-home exercise only you can do - "
                "filled, tab open"
            )
        self._run_workday(out)
        return self._finish(out, notify)

    def _run_workday(self, out: Outcome) -> None:
        """Workday's turn (3.8d): the best few of its jobs, fill-and-stop, after the other ATSs
        and within the room left for filled forms."""
        limit = min(self._policy.workday_per_run, self._policy.max_open - out.open_forms)
        if self._workday is None or limit <= 0:
            return
        try:
            done = self._workday.run(limit)
        except Exception as exc:  # Workday failing never takes the rest of the run with it
            out.problems.append(f"workday: {type(exc).__name__}")
            return
        out.filled += done.filled
        out.submitted += done.submitted
        out.open_forms += done.open_tabs  # (a stopped form's tab stays open too)
        if note := done.note():
            out.notes.append(note)

    def _collect(self, out: Outcome) -> Outcome:
        """The submissions I made by hand (a confirmation page in a tab, Workday's emailed
        receipt) are recorded at the END of a run, not the start (said 2026-12-15): I run
        `make apply a=--confirm` myself when I have finished a batch, so nothing waits here for
        long, and the run does not spend its start on it."""
        try:
            out.captured = sum(  # (a duplicate - the job had gone out already - is not a capture)
                getattr(c, "kind", "submitted") == "submitted"
                for c in self._apply.collect_confirmations()
            )
        except Exception as exc:  # the browser isn't reachable
            problem = f"browser: {type(exc).__name__}"
            if problem not in out.problems:
                out.problems.append(problem)
        return out

    def _finish(self, out: Outcome, notify: bool) -> Outcome:
        self._collect(out)  # (the last thing a run does, whichever way it ended)
        if notify and self._notifier is not None and not out.quiet:
            with contextlib.suppress(Exception):  # a failed notification must not fail the run
                self._notifier.notify("TortoiseAndHire: applications", out.summary())
        return out


@dataclass(frozen=True)
class DraftSummary:
    """What a drafting pass did (counts and money; never an answer)."""

    postings: int = 0
    cost_usd: float = 0.0
    stopped: str | None = None  # why it stopped early: the AI spend cap, failures in a row


def prepare_step(prepare: Callable[[], int]) -> Step:
    """Score the postings discovery found since the last run (no AI, no network): without a
    packet a posting is not in the queue at all, so a better one found this afternoon would
    otherwise never be considered."""

    def run() -> str | None:
        scored = prepare()
        return f"{scored} new posting(s) scored" if scored else None

    return "prepare", run


def draft_step(draft: Callable[[], DraftSummary]) -> Step:
    """Read the forms of new postings and draft their open questions, best-ranked first, until
    the AI client's own daily ($5) or monthly cap says stop - that is what keeps the spend
    bounded, not this step."""

    def run() -> str | None:
        done = draft()
        parts = []
        if done.postings:
            parts.append(f"drafted {done.postings} posting(s) (${done.cost_usd:.2f})")
        if done.stopped:
            parts.append(f"drafting stopped: {done.stopped}")
        return "; ".join(parts) or None

    return "drafts", run


def cover_step(write: Callable[[], DraftSummary]) -> Step:
    """Write the cover letters of the best-ranked forms that have a cover letter box and no
    letter yet (3.9b), after the drafts and before filling: a form with such a box waits for its
    letter, so this is what lets it be filled. The AI client's own caps bound the spend."""

    def run() -> str | None:
        done = write()
        parts = []
        if done.postings:
            parts.append(f"wrote {done.postings} cover letter(s) (${done.cost_usd:.2f})")
        if done.stopped:
            parts.append(f"cover letters stopped: {done.stopped}")
        return "; ".join(parts) or None

    return "cover letters", run
