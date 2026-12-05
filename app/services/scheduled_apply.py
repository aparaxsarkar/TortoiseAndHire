"""One unattended run of the apply worker (roadmap 3.7): what a scheduled `launchd` start does.

In order: capture the confirmation pages of forms I submitted since the last run (that is what
counts clean runs, 3.6); stop if too many filled forms are already waiting for me (fill-and-stop
leaves a tab per form, and a week away must not leave a hundred of them); then, per ATS, fill the
next few forms - pressing Submit only for an ATS that has earned auto-submit (20 clean runs),
which the service decides from the numbers, never from a switch. One ATS failing doesn't stop
the others. The outcome becomes one summary notification, only when something happened.

Everything here is counts and job labels ("Company - Title"); no personal value is read.
"""

from __future__ import annotations

import contextlib
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol

from app.applying.ports import Notifier

ATSES: tuple[str, ...] = ("lever", "greenhouse", "ashby")


@dataclass(frozen=True)
class SchedulePolicy:
    per_ats: int = 2  # forms to fill per ATS per run
    max_open: int = 12  # filled forms waiting for my Submit, at most (then the run only collects)
    open_hours: float = 48.0  # ... counted over the last two days: an older tab is a forgotten one


@dataclass
class Outcome:
    captured: int = 0  # confirmation pages found: forms I submitted
    open_forms: int = 0  # filled forms waiting for me (before this run, then plus its own)
    filled: int = 0
    submitted: int = 0  # auto-submitted (only ever for an ATS that earned it)
    needs_review: int = 0
    skipped: str | None = None
    problems: list[str] = field(default_factory=list)

    @property
    def quiet(self) -> bool:
        return (
            not (
                self.captured or self.filled or self.submitted or self.needs_review or self.problems
            )
            and self.skipped is None
        )

    def summary(self) -> str:
        parts: list[str] = []
        if self.filled:
            parts.append(f"{self.filled} form(s) filled - press Submit")
        if self.submitted:
            parts.append(f"{self.submitted} submitted")
        if self.needs_review:
            parts.append(f"{self.needs_review} need you")
        if self.captured:
            parts.append(f"{self.captured} of your submissions captured")
        if self.skipped:
            parts.append(self.skipped)
        parts += self.problems
        return "; ".join(parts) or "nothing to do"


class _Auto(Protocol):
    def run(self, *, ats: str, limit: int, submit: bool) -> _RunLike: ...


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
    def collect_confirmations(self) -> Sequence[object]: ...

    def open_forms(self, within_hours: float) -> int: ...

    def earned(self, ats: str) -> str | None: ...


class ScheduledApplyService:
    def __init__(
        self,
        auto: _Auto,
        apply: _Apply,
        policy: SchedulePolicy | None = None,
        notifier: Notifier | None = None,
    ) -> None:
        self._auto = auto
        self._apply = apply
        self._policy = policy or SchedulePolicy()
        self._notifier = notifier

    def run(self, *, atses: Sequence[str] = ATSES, notify: bool = True) -> Outcome:
        out = Outcome()
        try:
            out.captured = len(self._apply.collect_confirmations())
        except Exception as exc:  # the browser isn't reachable: say so, still try nothing else
            out.problems.append(f"browser: {type(exc).__name__}")
            return self._finish(out, notify)
        out.open_forms = self._apply.open_forms(self._policy.open_hours)
        if out.open_forms >= self._policy.max_open:
            out.skipped = f"{out.open_forms} filled forms are waiting for you - not filling more"
            return self._finish(out, notify)
        for ats in atses if self._policy.per_ats > 0 else ():  # 0: collect only (`--check`)
            room = self._policy.max_open - out.open_forms
            limit = min(self._policy.per_ats, room)
            if limit <= 0:
                out.skipped = "the limit of forms waiting for you was reached"
                break
            try:
                run = self._auto.run(ats=ats, limit=limit, submit=self._apply.earned(ats) is None)
            except Exception as exc:  # this ATS failed; the others still run
                out.problems.append(f"{ats}: {type(exc).__name__}")
                continue
            for _, result in run.attempts:
                status = result.status.value
                out.filled += status == "filled"
                out.submitted += status == "submitted"
                out.needs_review += status == "needs_review"
            out.open_forms += sum(r.status.value == "filled" for _, r in run.attempts)
        return self._finish(out, notify)

    def _finish(self, out: Outcome, notify: bool) -> Outcome:
        if notify and self._notifier is not None and not out.quiet:
            with contextlib.suppress(Exception):  # a failed notification must not fail the run
                self._notifier.notify("TortoiseAndHire: applications", out.summary())
        return out
