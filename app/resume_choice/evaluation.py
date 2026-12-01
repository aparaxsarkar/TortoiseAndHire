"""Scoring the resume judge against my own picks (roadmap 2.8). Pure: no I/O.

A *case* is one labelled posting: my choice (a resume, or "either" - no
preference, left out of agreement), the rules' pick, and each model's runs. A
run is the winner the judge's answer gives (`parse_verdict`) and its scores,
or a failure. Resumes with the same text are one resume here (`canonical`):
today `sde` and `ml` are the same file, so either name means that file.

Per model:

- **agreement** - of all runs on cases where my choice was among the resumes the
  judge saw, the share whose winner is my choice (failures count as wrong);
- **majority agreement** - the share of cases whose most common winner is mine;
- **consistency** - the share of cases where every run succeeded with the same
  winner;
- **with a margin of N** - agreement if the rules' pick stood unless the judge
  scored another resume at least N points above it (the follow-up "the judge
  flips close calls", 2026-11-28).

My choice may be a resume the shortlist left out (a research-engineer role
whose shortlist is `sde` + `ml`, where I'd send `research`): the judge can't pick
it, so those cases are no model's miss. They are counted on their own
(`shortlist_recall`, `misses`) - a finding about the rules' shortlist, not the
judge.

Haiku stays the judge if its agreement is within 5 points of Sonnet's and it is
consistent on at least 90 % of cases (roadmap 2.8, decided 2026-11-28).
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

EITHER = "either"
MARGINS = (0, 5, 10, 15, 20)
WITHIN = 0.05  # Haiku's agreement may trail Sonnet's by at most this
CONSISTENT = 0.90  # and it must pick the same on at least this share of cases


def canonical(texts: Mapping[str, str]) -> dict[str, str]:
    """Each resume key -> the first key (in `texts` order) with the same text."""
    first: dict[str, str] = {}
    out: dict[str, str] = {}
    for key, text in texts.items():
        out[key] = first.setdefault(text, key)
    return out


@dataclass(frozen=True)
class Run:
    winner: str | None  # None: the call or its answer failed
    scores: Mapping[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class Case:
    job_id: uuid.UUID
    company: str
    title: str
    choice: str  # a canonical key, or EITHER
    rules_pick: str  # canonical
    runs: Mapping[str, Sequence[Run]]  # model -> its runs ({} when no model was called)
    candidates: frozenset[str] | None = None  # canonical keys the judge saw; None: unknown

    @property
    def counted(self) -> bool:
        return self.choice != EITHER

    @property
    def answerable(self) -> bool:
        """I labelled it and the judge could have picked my choice."""
        return self.counted and (self.candidates is None or self.choice in self.candidates)


@dataclass(frozen=True)
class ModelScore:
    model: str
    cases: int  # labelled with a preference
    runs: int
    failures: int
    agreement: float
    majority_agreement: float
    consistency: float
    with_margin: dict[int, float]


def _decide(run: Run, rules_pick: str, margin: int) -> str | None:
    if run.winner is None or run.winner == rules_pick:
        return run.winner
    lead = run.scores.get(run.winner, 0) - run.scores.get(rules_pick, 0)
    return run.winner if lead >= margin else rules_pick


def _share(hits: int, total: int) -> float:
    return hits / total if total else 0.0


def score(cases: Sequence[Case], model: str, margins: Sequence[int] = MARGINS) -> ModelScore:
    counted = [c for c in cases if c.answerable and c.runs.get(model)]
    runs = [(c, r) for c in counted for r in c.runs[model]]
    agree = sum(1 for c, r in runs if r.winner == c.choice)
    majority = consistent = 0
    for c in counted:
        winners = [r.winner for r in c.runs[model]]
        top = Counter(w for w in winners if w is not None).most_common(1)
        majority += bool(top) and top[0][0] == c.choice
        consistent += bool(winners) and None not in winners and len(set(winners)) == 1
    with_margin = {
        m: _share(sum(1 for c, r in runs if _decide(r, c.rules_pick, m) == c.choice), len(runs))
        for m in margins
    }
    return ModelScore(
        model=model,
        cases=len(counted),
        runs=len(runs),
        failures=sum(1 for _, r in runs if r.winner is None),
        agreement=_share(agree, len(runs)),
        majority_agreement=_share(majority, len(counted)),
        consistency=_share(consistent, len(counted)),
        with_margin=with_margin,
    )


def rules_agreement(cases: Sequence[Case]) -> float:
    """The rules' pick against mine, on the cases the judge could have got right too."""
    counted = [c for c in cases if c.answerable]
    return _share(sum(1 for c in counted if c.rules_pick == c.choice), len(counted))


def shortlist_recall(cases: Sequence[Case]) -> tuple[int, int]:
    """(cases whose shortlist held my choice, cases where I had a choice)."""
    counted = [c for c in cases if c.counted]
    return sum(1 for c in counted if c.answerable), len(counted)


def misses(cases: Sequence[Case]) -> list[Case]:
    """Cases where I'd send a resume the shortlist didn't include."""
    return [c for c in cases if c.counted and not c.answerable]


def verdict(cheap: ModelScore, strong: ModelScore) -> tuple[bool, list[str]]:
    """Does the cheap model (Haiku) stay? With the reasons, pass or fail."""
    gap = strong.agreement - cheap.agreement
    close = gap <= WITHIN
    steady = cheap.consistency >= CONSISTENT
    reasons = [
        f"agreement {cheap.agreement:.0%} vs {strong.agreement:.0%} "
        f"({'within' if close else 'more than'} {WITHIN:.0%} of it)",
        f"consistency {cheap.consistency:.0%} "
        f"({'at least' if steady else 'below'} {CONSISTENT:.0%})",
    ]
    return close and steady, reasons


def disagreements(cases: Sequence[Case], model: str) -> list[Case]:
    """Cases the model could have got right where some run didn't pick my choice."""
    return [
        c
        for c in cases
        if c.answerable and any(r.winner != c.choice for r in c.runs.get(model, ()))
    ]
