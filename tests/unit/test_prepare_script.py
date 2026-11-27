"""scripts/prepare: the report is counts only."""

from __future__ import annotations

from collections import Counter

from app.services.prepare import PrepareReport
from scripts.prepare import format_report


def test_format_report() -> None:
    report = PrepareReport(
        prepared=5,
        rebuilt=1,
        statuses=Counter({"ready": 3, "skipped": 2, "blocked": 1}),
        resumes=Counter({"sde": 4, "ml": 2}),
    )
    text = format_report(report, {"ready": 10, "skipped": 4, "blocked": 1})
    lines = text.splitlines()
    assert lines[0].startswith("prepared 5 new packet(s), rebuilt 1 (packet rules ")
    assert lines[1] == "this run:  blocked 1  ready 3  skipped 2"
    assert lines[2] == "resumes:   ml 2  sde 4"
    assert lines[3] == "all packets (15): blocked 1  ready 10  skipped 4"


def test_format_report_with_nothing_new() -> None:
    lines = format_report(PrepareReport(), {}).splitlines()
    assert lines[1:] == ["all packets (0): "]
