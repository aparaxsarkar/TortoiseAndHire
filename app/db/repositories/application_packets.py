from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models import ApplicationPacket, Job
from app.models.enums import PacketStatus, values

# Statuses `prepare --refresh` may rebuild: nothing has been done with them yet.
# (Later phases add statuses past these - drafted, submitted - and those are never rebuilt.)
REBUILDABLE = values(PacketStatus)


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

    def counts(self) -> dict[str, int]:
        rows = self.session.execute(
            select(ApplicationPacket.status, func.count()).group_by(ApplicationPacket.status)
        ).all()
        return {row[0]: row[1] for row in rows}
