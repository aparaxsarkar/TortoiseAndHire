"""Prepare application packets for jobs that don't have one (roadmap 2.4).

`PrepareService.prepare()` takes the jobs with no packet, builds each one's
packet (`app.packets.build_packet`: eligibility, resume choice, fit score,
status) and stores it. Idempotent: a job is prepared once - re-running
prepares nothing twice, and a concurrent run can't double-insert (the
`job_id` unique constraint, `ON CONFLICT DO NOTHING`).

`refresh=True` also rebuilds packets made under older rule versions, as long
as nothing has been done with them yet (their status is still one prepare
sets). Work is committed per batch, so an interrupted run keeps what it
finished and the next run carries on.

Logs counts only - packet reasons name the profile's skills, and those never
go to a log (ADR-0014).
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.db.repositories.application_packets import (
    ApplicationPacketRepository,
    PacketRow,
    RuleVersions,
)
from app.db.session import session_scope
from app.packets import CURRENT, PacketDraft, PacketProfile, build_packet

SessionFactory = Callable[[], AbstractContextManager[Session]]

log = get_logger(__name__)

_CURRENT = RuleVersions(CURRENT.packet, CURRENT.resume, CURRENT.fit, CURRENT.eligibility)


def _row(job_id: uuid.UUID, draft: PacketDraft) -> PacketRow:
    return PacketRow(
        job_id=job_id,
        status=draft.status.value,
        resume_key=draft.resume,
        shortlist=list(draft.shortlist),
        fit_score=draft.fit_score,
        fit_band=draft.fit_band,
        eligibility=draft.eligibility,
        reasons=draft.reasons,
        versions=RuleVersions(
            draft.versions.packet,
            draft.versions.resume,
            draft.versions.fit,
            draft.versions.eligibility,
        ),
    )


@dataclass
class PrepareReport:
    prepared: int = 0
    rebuilt: int = 0
    statuses: Counter[str] = field(default_factory=Counter)  # of what this run prepared / rebuilt
    resumes: Counter[str] = field(default_factory=Counter)

    def as_dict(self) -> dict[str, object]:
        return {
            "prepared": self.prepared,
            "rebuilt": self.rebuilt,
            "statuses": dict(self.statuses),
            "resumes": dict(self.resumes),
        }


class PrepareService:
    def __init__(
        self,
        profile: PacketProfile,
        *,
        session_factory: SessionFactory = session_scope,
        batch_size: int = 500,
    ) -> None:
        self._profile = profile
        self._session_factory = session_factory
        self._batch_size = batch_size

    def prepare(self, *, refresh: bool = False, limit: int | None = None) -> PrepareReport:
        report = PrepareReport()
        self._prepare_new(report, limit)
        if refresh:
            self._rebuild_stale(report, limit)
        log.info("prepare.done", **report.as_dict())
        return report

    def _remaining(self, report: PrepareReport, limit: int | None) -> int:
        if limit is None:
            return self._batch_size
        return max(0, min(self._batch_size, limit - report.prepared - report.rebuilt))

    def _prepare_new(self, report: PrepareReport, limit: int | None) -> None:
        while (size := self._remaining(report, limit)) > 0:
            with self._session_factory() as session:
                repo = ApplicationPacketRepository(session)
                postings = repo.without_packet(limit=size)
                if not postings:
                    return
                drafts = [
                    (p.job_id, build_packet(p.title, p.description, self._profile))
                    for p in postings
                ]
                added = repo.insert([_row(job_id, draft) for job_id, draft in drafts])
            report.prepared += len(added)
            for job_id, draft in drafts:
                if job_id in added:  # not one a concurrent run got to first
                    report.statuses[draft.status.value] += 1
                    report.resumes[draft.resume] += 1
            log.info("prepare.batch", prepared=report.prepared)
            if len(postings) < size:
                return

    def _rebuild_stale(self, report: PrepareReport, limit: int | None) -> None:
        after: uuid.UUID | None = None
        while (size := self._remaining(report, limit)) > 0:
            with self._session_factory() as session:
                repo = ApplicationPacketRepository(session)
                postings = repo.stale(_CURRENT, limit=size, after=after)
                if not postings:
                    return
                for posting in postings:
                    draft = build_packet(posting.title, posting.description, self._profile)
                    if repo.rebuild(_row(posting.job_id, draft)):
                        report.rebuilt += 1
                        report.statuses[draft.status.value] += 1
                        report.resumes[draft.resume] += 1
                after = postings[-1].job_id
            log.info("prepare.rebuild_batch", rebuilt=report.rebuilt)
            if len(postings) < size:
                return

    def counts(self) -> dict[str, int]:
        with self._session_factory() as session:
            return ApplicationPacketRepository(session).counts()
