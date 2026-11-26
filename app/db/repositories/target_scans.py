from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models import TargetScan


@dataclass(frozen=True, slots=True)
class TargetState:
    last_success_at: dt.datetime | None
    ruleset_version: str | None
    last_full_at: dt.datetime | None


class TargetScanRepository:
    """`target_scans`: one row per (source, target), upserted after each fetch."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def states(self, *, source_id: int) -> dict[str, TargetState]:
        rows = self.session.execute(
            select(
                TargetScan.target,
                TargetScan.last_success_at,
                TargetScan.ruleset_version,
                TargetScan.last_full_at,
            ).where(TargetScan.source_id == source_id)
        ).all()
        return {row[0]: TargetState(row[1], row[2], row[3]) for row in rows}

    def record_success(
        self,
        *,
        source_id: int,
        target: str,
        started_at: dt.datetime,
        ruleset_version: str,
        full: bool,
    ) -> None:
        values = {
            "last_attempt_at": started_at,
            "last_success_at": started_at,
            "ruleset_version": ruleset_version,
            "consecutive_failures": 0,
            "last_error": None,
        }
        if full:
            values["last_full_at"] = started_at
        stmt = pg_insert(TargetScan).values(source_id=source_id, target=target, **values)
        self.session.execute(
            stmt.on_conflict_do_update(index_elements=["source_id", "target"], set_=values)
        )

    def record_failure(
        self, *, source_id: int, target: str, started_at: dt.datetime, error: str
    ) -> None:
        stmt = pg_insert(TargetScan).values(
            source_id=source_id,
            target=target,
            last_attempt_at=started_at,
            consecutive_failures=1,
            last_error=error[:2000],
        )
        self.session.execute(
            stmt.on_conflict_do_update(
                index_elements=["source_id", "target"],
                set_={
                    "last_attempt_at": started_at,
                    "consecutive_failures": TargetScan.consecutive_failures + 1,
                    "last_error": error[:2000],
                },
            )
        )
