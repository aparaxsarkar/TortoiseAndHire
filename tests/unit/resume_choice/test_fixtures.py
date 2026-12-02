"""Accuracy on the labelled fixtures (real public postings), and the report around it.

The floors are what rules 2026-11-27.a measured, rounded down: a change that
makes the chooser worse on the labelled set fails here.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from app.profile.model import RESUME_KEYS
from app.resume_choice import Basis
from scripts.resume_choice_report import (
    FIXTURES,
    Evaluation,
    evaluate,
    format_confusion,
    format_spread,
    load_fixtures,
    run,
    spread,
)

ROWS = load_fixtures(FIXTURES)


def _accuracy(name: str) -> float:
    return evaluate(r for r in ROWS if r.set == name).accuracy


def test_the_fixture_set_covers_every_resume_and_the_borderline_families() -> None:
    assert {r.set for r in ROWS} == {
        "tuning", "held_out", "labels_2026_12", "read_2026_12", "pending",
    }  # fmt: skip
    assert {r.label for r in ROWS} == set(RESUME_KEYS)
    tuning = Counter(r.label for r in ROWS if r.set == "tuning")  # pending rows aren't tuning
    assert all(tuning[key] >= 25 for key in RESUME_KEYS)
    # every borderline label says which decision it follows
    assert sum(1 for r in ROWS if r.note.startswith("decision:")) >= 60


def test_accuracy_floors() -> None:
    assert _accuracy("tuning") >= 0.98
    assert _accuracy("held_out") >= 0.95
    # My own picks (Label tab, 2026-12-01; three corrected 2026-12-02), read from the job
    # description. The 2026-12-02 rule changes were made against them, so this floor is
    # optimistic (56 of 56 at the time).
    assert _accuracy("labels_2026_12") >= 0.95
    # Old rows whose title-only label the new rules changed, re-read from the description by
    # Claude (not my labels). Five misses are accepted: four research engineers that read as
    # ML / software engineering without shipping or production language (Tessera, Jane Street, and
    # the two Anthropic infrastructure roles) and Aurora (a perception ML role titled "Software
    # Engineer"). A gate on how often "researchers" appears fitted two of them and was dropped.
    assert _accuracy("read_2026_12") >= 0.55
    assert evaluate(r for r in ROWS if r.set != "pending").accuracy >= 0.97


def test_rows_no_resume_fits_are_listed_but_not_counted() -> None:
    pending = [r for r in ROWS if r.set == "pending"]
    assert len(pending) == 1 and "none of the four resumes fits" in pending[0].note
    counted = evaluate(r for r in ROWS if r.set != "pending")
    assert counted.total == len(ROWS) - len(pending)


def test_rows_claude_read_are_marked_as_not_my_labels() -> None:
    read = [r for r in ROWS if r.set == "read_2026_12"]
    assert len(read) == 12
    assert all(r.note.startswith("read from the job description by Claude") for r in read)


def test_sde_and_ml_are_one_file_today_so_either_is_right_where_i_said_so() -> None:
    either = [r for r in ROWS if r.also_ok]
    assert either and all(
        set(r.also_ok) == {"sde", "ml"} and r.label in {"sde", "ml"} for r in either
    )


def _row(title: str, label: str, set_: str = "tuning", description: str | None = None) -> str:
    return json.dumps(
        {
            "company": "Example Co",
            "title": title,
            "description": description,
            "label": label,
            "set": set_,
            "note": "",
        }
    )


def test_evaluate_counts_hits_and_misses(tmp_path: Path) -> None:
    path = tmp_path / "labelled.jsonl"
    path.write_text(
        "\n".join(
            [_row("Data Scientist", "ml"), _row("Perception Analyst", "sde", "held_out"), ""]
        ),
        encoding="utf-8",
    )
    result = evaluate(load_fixtures(path))
    assert (result.correct, result.total) == (1, 2)
    assert result.accuracy == 0.5
    [(row, got, reason)] = result.misses
    assert (row.title, got) == ("Perception Analyst", "cv")
    assert reason.startswith('title "Perception"')

    report = run(misses=True, show_spread=False, path=path)
    assert "tuning: 1/1 correct (100.0%)" in report
    assert "held_out: 0/1 correct (0.0%)" in report
    assert "MISS [held_out] Example Co | Perception Analyst: want sde, got cv" in report


def test_an_empty_evaluation_has_no_accuracy() -> None:
    assert Evaluation().accuracy == 0.0


def test_the_confusion_table_has_labels_as_rows() -> None:
    table = format_confusion(Counter({("ml", "ml"): 3, ("sde", "cv"): 1}))
    lines = table.splitlines()
    assert lines[0].split()[-4:] == list(RESUME_KEYS)
    assert lines[1].split() == ["sde", "0", "0", "1", "0"]
    assert lines[2].split() == ["ml", "0", "3", "0", "0"]


def test_spread_tallies_resume_and_basis() -> None:
    tally = spread(
        [
            ("Software Engineer", None),
            ("Machine Learning Engineer", None),
            ("Data Scientist", "Statistics."),
        ]
    )
    assert tally == Counter({("sde", Basis.DEFAULT): 1, ("ml", Basis.TITLE): 2})
    text = format_spread(tally)
    assert text.splitlines()[0] == "3 stored jobs"
    assert text.splitlines()[3].split()[:3] == ["ml", "2", "(67%)"]
    assert "0" in format_spread(Counter())
