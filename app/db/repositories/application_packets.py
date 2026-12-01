from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.db.repositories.queue_order import rank, still_wanted
from app.models import ApplicationPacket, Job
from app.models.enums import JudgeStatus, PacketStatus, values

# Statuses `prepare --refresh` may rebuild: nothing has been done with them yet.
# (Later phases add statuses past these - drafted, submitted - and those are never rebuilt.)
REBUILDABLE = values(PacketStatus)
# Packets the resume judge works on: ones that may still be applied to.
JUDGEABLE = (PacketStatus.READY.value, PacketStatus.REVIEW.value)
NOT_JUDGED = "not judged"


@dataclass(frozen=True, slots=True)
class PostingText:
    job_id: uuid.UUID
    title: str
    description: str | None


@dataclass(frozen=True, slots=True)
class RuleVersions:
    packet: str
    resume: str
    fit: str
    eligibility: str


@dataclass(frozen=True, slots=True)
class PacketRow:
    """A packet's column values (the service builds it from an `app.packets` draft)."""

    job_id: uuid.UUID
    status: str
    resume_key: str
    shortlist: list[str]
    fit_score: int
    fit_band: str
    eligibility: str
    reasons: dict[str, Any]
    versions: RuleVersions


@dataclass(frozen=True, slots=True)
class JudgeWork:
    """A packet waiting for the resume judge, with what the judge reads."""

    job_id: uuid.UUID
    title: str
    description: str | None
    resume_key: str
    shortlist: list[str]
    fit_score: int


def _values(row: PacketRow) -> dict[str, object]:
    return {
        "job_id": row.job_id,
        "status": row.status,
        "resume_key": row.resume_key,
        "shortlist": row.shortlist,
        "fit_score": row.fit_score,
        "fit_band": row.fit_band,
        "eligibility": row.eligibility,
        "reasons": row.reasons,
        "packet_rules": row.versions.packet,
        "resume_rules": row.versions.resume,
        "fit_rules": row.versions.fit,
        "eligibility_rules": row.versions.eligibility,
        # A new or rebuilt packet has no verdict: its shortlist may have changed.
        "judge_status": None,
        "judged_resume": None,
        "judge": None,
        "judge_version": None,
        "judged_at": None,
    }


class ApplicationPacketRepository:
    """`application_packets`: one row per job, written only by the prepare service."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def without_packet(self, *, limit: int) -> list[PostingText]:
        """Jobs that have no packet yet, oldest first (a stable order to work through)."""
        rows = self.session.execute(
            select(Job.id, Job.title, Job.description_text)
            .outerjoin(ApplicationPacket, ApplicationPacket.job_id == Job.id)
            .where(ApplicationPacket.id.is_(None))
            .order_by(Job.first_seen_at, Job.id)
            .limit(limit)
        ).all()
        return [PostingText(*row) for row in rows]

    def stale(
        self, current: RuleVersions, *, limit: int, after: uuid.UUID | None = None
    ) -> list[PostingText]:
        """Packets built under other rule versions that may still be rebuilt, by job id."""
        query = (
            select(Job.id, Job.title, Job.description_text)
            .join(ApplicationPacket, ApplicationPacket.job_id == Job.id)
            .where(
                ApplicationPacket.status.in_(REBUILDABLE),
                or_(
                    ApplicationPacket.packet_rules != current.packet,
                    ApplicationPacket.resume_rules != current.resume,
                    ApplicationPacket.fit_rules != current.fit,
                    ApplicationPacket.eligibility_rules != current.eligibility,
                ),
            )
            .order_by(Job.id)
            .limit(limit)
        )
        if after is not None:
            query = query.where(Job.id > after)
        return [PostingText(*row) for row in self.session.execute(query).all()]

    def insert(self, rows: Sequence[PacketRow]) -> set[uuid.UUID]:
        """Insert new packets; a job that already has one is left alone. Returns the jobs added."""
        if not rows:
            return set()
        stmt = (
            pg_insert(ApplicationPacket)
            .values([_values(row) for row in rows])
            .on_conflict_do_nothing(index_elements=["job_id"])
            .returning(ApplicationPacket.job_id)
        )
        return set(self.session.execute(stmt).scalars())

    def rebuild(self, row: PacketRow) -> bool:
        """Replace a packet's contents, only while its status is still rebuildable."""
        values = _values(row)
        del values["job_id"]
        result = self.session.execute(
            update(ApplicationPacket)
            .where(
                ApplicationPacket.job_id == row.job_id,
                ApplicationPacket.status.in_(REBUILDABLE),
            )
            .values(**values, prepared_at=func.now())
        )
        return bool(result.rowcount)  # type: ignore[attr-defined]

    def to_judge(self, version: str, *, limit: int, retry_failed: bool = False) -> list[JudgeWork]:
        """Packets not judged under `version` yet, in the queue's order (fit x freshness),
        leaving out jobs that closed or that I applied to or skipped.

        A packet whose judging failed under this version waits for `retry_failed`
        (a refusal or an unusable answer would most likely fail again).
        """
        packet = ApplicationPacket
        stale = or_(packet.judge_version.is_(None), packet.judge_version != version)
        waiting = (
            or_(stale, packet.judge_status == JudgeStatus.FAILED.value) if retry_failed else stale
        )
        rows = self.session.execute(
            select(
                Job.id,
                Job.title,
                Job.description_text,
                packet.resume_key,
                packet.shortlist,
                packet.fit_score,
            )
            .join(packet, packet.job_id == Job.id)
            .where(packet.status.in_(JUDGEABLE), waiting, still_wanted())
            .order_by(rank().desc(), Job.id)
            .limit(limit)
        ).all()
        return [JudgeWork(*row) for row in rows]

    def record_judgement(
        self,
        job_id: uuid.UUID,
        *,
        status: JudgeStatus,
        resume: str | None,
        details: dict[str, Any],
        version: str,
    ) -> bool:
        """Store the judge's verdict, while the packet may still be applied to."""
        result = self.session.execute(
            update(ApplicationPacket)
            .where(ApplicationPacket.job_id == job_id, ApplicationPacket.status.in_(JUDGEABLE))
            .values(
                judge_status=status.value,
                judged_resume=resume,
                judge=details,
                judge_version=version,
                judged_at=func.now(),
            )
        )
        return bool(result.rowcount)  # type: ignore[attr-defined]

    def judge_counts(self, version: str) -> dict[str, int]:
        """Judge outcomes among the packets it works on; older verdicts count as not judged."""
        packet = ApplicationPacket
        current = packet.judge_version == version
        rows = self.session.execute(
            select(packet.judge_status, func.count())
            .where(packet.status.in_(JUDGEABLE), current)
            .group_by(packet.judge_status)
        ).all()
        counts = {row[0] or NOT_JUDGED: row[1] for row in rows}
        waiting = self.session.scalar(
            select(func.count())
            .select_from(packet)
            .where(packet.status.in_(JUDGEABLE), or_(packet.judge_version.is_(None), ~current))
        )
        counts[NOT_JUDGED] = waiting or 0
        return counts

    def counts(self) -> dict[str, int]:
        rows = self.session.execute(
            select(ApplicationPacket.status, func.count()).group_by(ApplicationPacket.status)
        ).all()
        return {row[0]: row[1] for row in rows}
