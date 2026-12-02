"""How well the resume chooser does (roadmap 2.2), and how it spreads over stored jobs.

    python -m scripts.resume_choice_report            # accuracy on the labelled fixtures
    python -m scripts.resume_choice_report --misses   # ... and every miss, with its reason
    python -m scripts.resume_choice_report --spread   # ... and the spread over the jobs table

The fixtures (`tests/fixtures/resume_choice/labelled.jsonl`) are real public
postings from the jobs table, labelled by hand. `tuning` was picked per area
(borderline families included) and the signals were tuned on it; `held_out`
is a random sample that was labelled up front and never tuned on.
`labels_2026_12` holds my own picks from the review page's Label tab (2026-12-01),
made by reading the job description, not the title; the 2026-12-02 rule changes
(research engineer, vision in a software title) were made against them, so its
score is optimistic. `read_2026_12` are old rows whose title-only label the new
rules changed: Claude re-read each description and labelled it - not my labels,
and the rules were tuned against those too. `pending` rows (no resume fits) are
listed but not counted.

`--spread` only reads `jobs` - nothing is stored per job (that's roadmap 2.4).
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from app.profile.model import RESUME_KEYS, ResumeKey
from app.resume_choice import RULES_VERSION, Basis, choose

FIXTURES = Path(__file__).resolve().parents[1] / "tests/fixtures/resume_choice/labelled.jsonl"


@dataclass(frozen=True)
class Labelled:
    company: str
    title: str
    description: str | None
    label: ResumeKey
    # "tuning" | "held_out" | "labels_2026_12" (my hand labels, the description decides) |
    # "read_2026_12" (read from the description by Claude, not my own labels) |
    # "pending" (no label fits yet: not counted)
    set: str
    note: str = ""
    also_ok: tuple[ResumeKey, ...] = ()  # equally right today (`sde` and `ml` are one file)


@dataclass
class Evaluation:
    confusion: Counter[tuple[ResumeKey, ResumeKey]] = field(default_factory=Counter)
    misses: list[tuple[Labelled, ResumeKey, str]] = field(default_factory=list)

    @property
    def total(self) -> int:
        return sum(self.confusion.values())

    @property
    def correct(self) -> int:
        return sum(n for (want, got), n in self.confusion.items() if want == got)

    @property
    def accuracy(self) -> float:
        return self.correct / self.total if self.total else 0.0


def load_fixtures(path: Path = FIXTURES) -> list[Labelled]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            raw = json.loads(line)
            rows.append(
                Labelled(
                    company=raw["company"],
                    title=raw["title"],
                    description=raw["description"],
                    label=raw["label"],
                    set=raw["set"],
                    note=raw.get("note", ""),
                    also_ok=tuple(raw.get("also_ok", ())),
                )
            )
    return rows


def evaluate(rows: Iterable[Labelled]) -> Evaluation:
    result = Evaluation()
    for row in rows:
        choice = choose(row.title, row.description)
        right = choice.resume == row.label or choice.resume in row.also_ok
        result.confusion[(row.label, row.label if right else choice.resume)] += 1
        if not right:
            result.misses.append((row, choice.resume, choice.reason))
    return result


def format_confusion(confusion: Counter[tuple[ResumeKey, ResumeKey]]) -> str:
    """Rows: the label; columns: what the chooser picked."""
    width = 9
    lines = ["label \\ picked".ljust(15) + "".join(key.rjust(width) for key in RESUME_KEYS)]
    for want in RESUME_KEYS:
        cells = "".join(str(confusion[(want, got)]).rjust(width) for got in RESUME_KEYS)
        lines.append(want.ljust(15) + cells)
    return "\n".join(lines)


def format_evaluation(name: str, result: Evaluation) -> str:
    return (
        f"{name}: {result.correct}/{result.total} correct ({result.accuracy:.1%})\n"
        f"{format_confusion(result.confusion)}"
    )


def spread(postings: Iterable[tuple[str, str | None]]) -> Counter[tuple[ResumeKey, Basis]]:
    tally: Counter[tuple[ResumeKey, Basis]] = Counter()
    for title, description in postings:
        choice = choose(title, description)
        tally[(choice.resume, choice.basis)] += 1
    return tally


def format_spread(tally: Counter[tuple[ResumeKey, Basis]]) -> str:
    total = sum(tally.values())
    bases = list(Basis)
    width = 13
    lines = [
        f"{total} stored jobs",
        "resume".ljust(10) + "total".rjust(width) + "".join(b.value.rjust(width) for b in bases),
    ]
    for key in RESUME_KEYS:
        row = sum(tally[(key, b)] for b in bases)
        share = f"{row} ({row / total:.0%})" if total else "0"
        lines.append(
            key.ljust(10)
            + share.rjust(width)
            + "".join(str(tally[(key, b)]).rjust(width) for b in bases)
        )
    return "\n".join(lines)


def _stored_jobs() -> list[tuple[str, str | None]]:  # pragma: no cover - needs the personal DB
    from sqlalchemy import select

    from app.db.session import session_scope
    from app.models.job import Job

    with session_scope() as session:
        return [(t, d) for t, d in session.execute(select(Job.title, Job.description_text))]


def run(*, misses: bool, show_spread: bool, path: Path = FIXTURES) -> str:
    rows = load_fixtures(path)
    out = [f"resume chooser, rules {RULES_VERSION}"]
    counted = [r for r in rows if r.set != "pending"]
    for name in ("tuning", "held_out", "labels_2026_12", "read_2026_12"):
        if any(r.set == name for r in counted):
            out.append(format_evaluation(name, evaluate(r for r in counted if r.set == name)))
    everything = evaluate(counted)
    out.append(format_evaluation("all fixtures", everything))
    waiting = [r for r in rows if r.set == "pending"]
    if waiting:
        out.append(f"{len(waiting)} pending row(s) (no resume fits) are not counted")
    if misses:
        for row, got, reason in everything.misses:
            out.append(
                f"MISS [{row.set}] {row.company} | {row.title}: want {row.label}, got {got}\n"
                f"     {reason}"
            )
    if show_spread:  # pragma: no cover - needs the personal DB
        out.append(format_spread(spread(_stored_jobs())))
    return "\n\n".join(out)


def main() -> None:  # pragma: no cover - argument plumbing
    parser = argparse.ArgumentParser(description="Resume-chooser accuracy and spread.")
    parser.add_argument("--misses", action="store_true", help="list every miss with its reason")
    parser.add_argument("--spread", action="store_true", help="also tally the jobs table")
    args = parser.parse_args()
    print(run(misses=args.misses, show_spread=args.spread))


if __name__ == "__main__":
    main()
