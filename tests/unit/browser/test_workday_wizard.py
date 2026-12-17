"""The wizard's list writing, without a page: its page-reading helpers are replaced."""

from typing import Any

import pytest

from app.browser import workday_wizard as module
from app.browser.workday_wizard import PlaywrightWorkdayWizard


def _wizard(monkeypatch: pytest.MonkeyPatch, chosen: list[str]) -> PlaywrightWorkdayWizard:
    wizard = object.__new__(PlaywrightWorkdayWizard)
    monkeypatch.setattr(module, "LIST_WAIT", 0)
    monkeypatch.setattr(PlaywrightWorkdayWizard, "_selected", lambda self, item: len(chosen))
    monkeypatch.setattr(PlaywrightWorkdayWizard, "_unselect", lambda self, item: chosen.clear())
    monkeypatch.setattr(
        PlaywrightWorkdayWizard,
        "_holds",
        lambda self, item, wanted: any(w in chosen for w in wanted),
    )
    return wizard


def test_a_search_that_finds_nothing_leaves_nothing_chosen(monkeypatch: pytest.MonkeyPatch) -> None:
    chosen: list[str] = []

    def drill_in(self: Any, item: Any, value: str) -> None:
        chosen.append("Archaeology")  # a row pressed while looking, registered late
        raise LookupError("no such option")

    wizard = _wizard(monkeypatch, chosen)
    monkeypatch.setattr(PlaywrightWorkdayWizard, "_drill_in", drill_in)
    with pytest.raises(LookupError):
        wizard._drill(object(), "Computer Science\nComputer and Information Science")  # type: ignore[arg-type]
    assert chosen == []


def test_a_search_that_chose_a_wanted_row_keeps_it(monkeypatch: pytest.MonkeyPatch) -> None:
    chosen: list[str] = []

    def drill_in(self: Any, item: Any, value: str) -> None:
        chosen.append("Computer Science")
        raise LookupError("late complaint")

    wizard = _wizard(monkeypatch, chosen)
    monkeypatch.setattr(PlaywrightWorkdayWizard, "_drill_in", drill_in)
    with pytest.raises(LookupError):
        wizard._drill(object(), "Computer Science")  # type: ignore[arg-type]
    assert chosen == ["Computer Science"]
