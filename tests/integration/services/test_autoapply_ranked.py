"""A scheduled run's budget goes to the best-ranked forms across all ATSs (roadmap 3.7), with
fake plans and a fake worker: the order, one mixed batch, Submit only where an ATS earned it."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, cast

import pytest

from app.db.repositories.drafts import DraftRepository
from app.services.apply import ApplyJob
from app.services.autoapply import AutoApplyService
from tests.integration.conftest import SessionFactory

URLS = {
    "greenhouse": {"absolute_url": "https://job-boards.greenhouse.io/acme/jobs/1"},
    "lever": {"hostedUrl": "https://jobs.lever.co/acme/1"},
    "ashby": {"jobUrl": "https://jobs.ashbyhq.com/acme/1"},
}


@dataclass
class _Plan:
    ats: str
    name: str
    waiting: bool = False  # a question nothing can answer yet
    job_id: uuid.UUID = field(default_factory=uuid.uuid4)
    company: str = "Acme"
    title: str = "Engineer"
    resume_key: str = "sde"
    questions: tuple[()] = ()
    decisions: tuple[()] = ()

    take_home: bool = False  # its only open question is an exercise of mine

    @property
    def review(self) -> list[object]:
        return [object()] if self.waiting or self.take_home else []

    @property
    def only_take_homes(self) -> bool:
        return self.take_home


class _Fill:
    profile = None  # (no Greenhouse extras in this test)

    def __init__(self, plans: list[_Plan]) -> None:
        self._plans = plans

    def plans(self, **_: object) -> list[_Plan]:
        return self._plans


class _Worker:
    def __init__(self, earned: set[str], cap_after: int | None = None) -> None:
        self._earned = earned
        self._cap_after = cap_after  # submits allowed before today's cap is reached
        self.batches: list[list[ApplyJob]] = []

    def earned(self, ats: str) -> str | None:
        return None if ats in self._earned else f"{ats}: not earned"

    def submit_refusal(self, ats: str, *, chosen: int = 0) -> str | None:
        if self._cap_after is not None and chosen >= self._cap_after:
            return "today's cap is reached"
        return None

    def run_batch(self, jobs: list[ApplyJob]) -> list[object]:
        self.batches.append(jobs)
        return [object() for _ in jobs]


@pytest.fixture(autouse=True)
def _payloads(monkeypatch: pytest.MonkeyPatch) -> None:
    def payloads(self: DraftRepository, ids: list[uuid.UUID], slug: str) -> dict[Any, Any]:
        return dict.fromkeys(ids, URLS[slug])

    monkeypatch.setattr(DraftRepository, "payloads", payloads)


def _auto(plans: list[_Plan], worker: _Worker, session_factory: SessionFactory) -> AutoApplyService:
    return AutoApplyService(
        cast(Any, _Fill(plans)), cast(Any, worker), session_factory=session_factory
    )


def test_the_budget_goes_to_the_best_ranked_forms_whatever_their_ats(
    session_factory: SessionFactory,
) -> None:
    plans = [
        _Plan("greenhouse", "gh1"),
        _Plan("lever", "lever1"),
        _Plan("ashby", "ashby-waiting", waiting=True),  # skipped: an answer is missing
        _Plan("greenhouse", "gh2"),
        _Plan("lever", "lever2"),
    ]
    worker = _Worker(earned={"lever"})
    run = _auto(plans, worker, session_factory).run_ranked(
        atses=["lever", "greenhouse", "ashby"], limit=3, submit=True
    )
    [batch] = worker.batches  # one mixed batch, in rank order
    assert [j.job_id for j in batch] == [plans[0].job_id, plans[1].job_id, plans[3].job_id]
    assert [j.submit for j in batch] == [False, True, False]  # only Lever has earned Submit
    assert run.incomplete == 1 and len(run.attempts) == 3


def test_a_form_past_todays_cap_is_still_filled_and_left_for_me(
    session_factory: SessionFactory,
) -> None:
    plans = [_Plan("lever", f"l{i}") for i in range(4)]
    worker = _Worker(earned={"lever"}, cap_after=2)
    run = _auto(plans, worker, session_factory).run_ranked(atses=["lever"], limit=4, submit=True)
    [batch] = worker.batches
    assert [j.submit for j in batch] == [True, True, False, False] and run.capped == 2


def test_without_the_wish_to_submit_everything_is_fill_and_stop(
    session_factory: SessionFactory,
) -> None:
    worker = _Worker(earned={"lever"})
    _auto([_Plan("lever", "l")], worker, session_factory).run_ranked(atses=["lever"], limit=5)
    assert [j.submit for j in worker.batches[0]] == [False]


def test_only_the_named_atss_are_considered(session_factory: SessionFactory) -> None:
    plans = [_Plan("ashby", "a"), _Plan("lever", "l")]
    worker = _Worker(earned=set())
    _auto(plans, worker, session_factory).run_ranked(atses=["lever"], limit=5)
    assert [j.ats for j in worker.batches[0]] == ["lever"]


def test_a_form_whose_only_gap_is_a_take_home_is_filled_left_open_and_never_submitted(
    session_factory: SessionFactory,
) -> None:
    plans = [
        _Plan("greenhouse", "gh1"),
        _Plan("ashby", "exercise", take_home=True),  # (ranked second: inside the budget)
        _Plan("lever", "lever-waiting", waiting=True),  # a real gap: still waits
    ]
    worker = _Worker({"greenhouse", "ashby", "lever"})
    run = _auto(plans, worker, session_factory).run_ranked(
        atses=("greenhouse", "ashby", "lever"), limit=5, submit=True
    )
    [batch] = worker.batches
    assert [(j.ats, j.submit) for j in batch] == [("greenhouse", True), ("ashby", False)]
    assert run.take_homes == 1 and run.incomplete == 1
