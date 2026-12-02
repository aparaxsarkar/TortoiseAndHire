"""Run one application attempt in the browser and log it (roadmap 3.1).

`run` takes a job, the form's URL and a fill plan (what to put in which field, from where),
and:

1. records the attempt first (`queued`, committed), so a crash still leaves a row;
2. opens a fresh tab, loads the form, takes a screenshot;
3. fills every field and reads it back (`app.applying.fill_form`), takes another screenshot;
4. saves the outcome: `filled` when every field was written and read back right,
   `needs_review` when any wasn't (or the plan was empty - nothing mapped), `failed` when
   the browser itself failed. **It never submits** - fill-and-stop (ADR-0014 §5): I press
   Submit, or a later step captures the confirmation page and calls `record_submission`.

`record_submission` is the one place an attempt becomes `submitted` and its job becomes
applied - through `write_application(via="autoapply")`, the existing single write path
(ADR-0011 addendum, 2026-12-02).

The audit stores field names, sources and verified-flags, never values; screenshots (they
show my details) go under the private folder, never the repo. Logs carry ids and counts.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from app.applying import (
    AttemptStatus,
    Browser,
    FieldAudit,
    FormPage,
    PlanField,
    can_move,
    fill_form,
)
from app.core.errors import TortoiseError
from app.core.logging import get_logger
from app.db.repositories.apply_attempts import ApplyAttemptRepository
from app.db.repositories.review import ReviewRepository
from app.db.session import session_scope
from app.models.enums import AttemptStatus as DbStatus
from app.models.enums import UpdatedVia
from app.schemas.applications import ApplicationPatch
from app.services.applications import write_application

SessionFactory = Callable[[], AbstractContextManager[Session]]

log = get_logger(__name__)

SCREENSHOT_DIR = "apply"  # under the private folder: apply/<attempt id>/01-loaded.png ...


class ApplyError(TortoiseError):
    """An attempt can't do what was asked."""


@dataclass(frozen=True)
class AttemptResult:
    id: uuid.UUID
    status: AttemptStatus
    fields: tuple[FieldAudit, ...]
    screenshots: tuple[str, ...]  # relative to the private folder
    error: str | None = None


class ApplyService:
    def __init__(
        self,
        browser: Callable[[], Browser],
        *,
        private_dir: Path,
        session_factory: SessionFactory = session_scope,
        clock: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC),
    ) -> None:
        self._browser = browser
        self._private_dir = private_dir
        self._session_factory = session_factory
        self._clock = clock

    def run(
        self,
        job_id: uuid.UUID,
        *,
        ats: str,
        url: str,
        plan: Sequence[PlanField],
        resume_key: str | None = None,
    ) -> AttemptResult:
        with self._session_factory() as session:
            if not ReviewRepository(session).job_exists(job_id):
                raise ApplyError("no such job")
            attempt = ApplyAttemptRepository(session).create(
                job_id, ats=ats, url=url, resume_key=resume_key
            )
            attempt_id = attempt.id
        folder = self._private_dir / SCREENSHOT_DIR / str(attempt_id)
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        shots: list[str] = []
        audits: list[FieldAudit] = []
        error: str | None = None
        status = AttemptStatus.FAILED
        try:
            page = self._browser().new_page()
            try:
                page.goto(url)
                shots.append(self._shot(page, folder, "01-loaded.png"))
                audits = fill_form(page, plan)
                shots.append(self._shot(page, folder, "02-filled.png"))
            finally:
                page.close()
            ok = bool(audits) and all(a.verified for a in audits)
            status = AttemptStatus.FILLED if ok else AttemptStatus.NEEDS_REVIEW
        except Exception as exc:  # the browser, the page, a screenshot: the attempt failed
            error = f"{type(exc).__name__}: {str(exc).splitlines()[0][:200] if str(exc) else ''}"
        with self._session_factory() as session:
            ApplyAttemptRepository(session).save(
                attempt_id,
                status=DbStatus(status.value),
                fields=[a.as_dict() for a in audits],
                screenshots=shots,
                error=error,
                finished_at=self._clock(),
            )
        log.info(
            "apply.attempt",
            attempt_id=str(attempt_id),
            job_id=str(job_id),
            ats=ats,
            status=status.value,
            fields=len(audits),
            verified=sum(a.verified for a in audits),
        )
        return AttemptResult(attempt_id, status, tuple(audits), tuple(shots), error)

    def _shot(self, page: FormPage, folder: Path, name: str) -> str:
        path = folder / name
        page.screenshot(path)
        return str(path.relative_to(self._private_dir))

    def record_submission(self, attempt_id: uuid.UUID) -> None:
        """The confirmation page was captured: the attempt is `submitted`, the job is applied."""
        with self._session_factory() as session:
            repo = ApplyAttemptRepository(session)
            attempt = repo.get(attempt_id)
            if attempt is None:
                raise ApplyError("no such attempt")
            if not can_move(AttemptStatus(attempt.status), AttemptStatus.SUBMITTED):
                raise ApplyError(f"a {attempt.status} attempt can't become submitted")
            repo.save(
                attempt_id,
                status=DbStatus.SUBMITTED,
                fields=attempt.fields,
                screenshots=attempt.screenshots,
                error=None,
                finished_at=self._clock(),
            )
            write_application(
                session,
                attempt.job_id,
                ApplicationPatch(applied=True),
                via=UpdatedVia.AUTOAPPLY.value,
            )
        log.info("apply.submitted", attempt_id=str(attempt_id))

    def attempts(self, job_id: uuid.UUID) -> list[AttemptResult]:
        with self._session_factory() as session:
            return [
                AttemptResult(
                    a.id,
                    AttemptStatus(a.status),
                    tuple(FieldAudit(**f) for f in a.fields),
                    tuple(a.screenshots),
                    a.error,
                )
                for a in ApplyAttemptRepository(session).for_job(job_id)
            ]

    def counts(self) -> dict[str, int]:
        with self._session_factory() as session:
            return ApplyAttemptRepository(session).counts()
