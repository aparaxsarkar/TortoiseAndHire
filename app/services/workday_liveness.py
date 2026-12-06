"""Is a stored Workday posting still there? (roadmap 3.8c)

Our database keeps Workday postings `open` for good - incremental discovery only sees new ones -
so before the worker spends an account and a form on one, the posting's own address is asked
once. Only a clear "gone" (404 / 410, or a posting that says it can't be applied to) closes the
job: a redirect, a rate limit, an error or Workday's maintenance page says nothing about the
posting, and closing on a guess would hide a real chance.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Coroutine, Mapping
from contextlib import AbstractContextManager
from typing import Any

import structlog
from sqlalchemy.orm import Session

from app.applying.workday import Liveness, classify_posting
from app.core.aio import run_sync
from app.db.repositories.drafts import DraftRepository
from app.db.repositories.jobs import JobRepository
from app.db.session import session_scope
from app.sources.workday import Probe, WorkdaySource

log = structlog.get_logger(__name__)

SessionFactory = Callable[[], AbstractContextManager[Session]]
ProbeFn = Callable[[Mapping[str, Any]], Coroutine[Any, Any, Probe]]


class WorkdayLiveness:
    def __init__(
        self,
        probe: ProbeFn | None = None,
        *,
        session_factory: SessionFactory = session_scope,
    ) -> None:
        self._probe = probe or WorkdaySource().probe
        self._session_factory = session_factory

    def check(self, job_id: uuid.UUID) -> Liveness:
        """Ask once; close the job only when it is certainly gone."""
        with self._session_factory() as session:
            payload = DraftRepository(session).payloads([job_id], "workday").get(job_id)
        if payload is None:
            return Liveness.UNKNOWN
        answer = run_sync(self._probe(payload))
        verdict = classify_posting(answer.status, answer.location, answer.body)
        if verdict is Liveness.CLOSED:
            with self._session_factory() as session:
                JobRepository(session).close(job_id)
        log.info(
            "workday.liveness", job_id=str(job_id), status=answer.status, verdict=verdict.value
        )
        return verdict
