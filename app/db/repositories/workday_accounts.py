"""Persistence for the worker's Workday accounts (roadmap 3.8): status only, no secrets."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models import WorkdayAccount


class WorkdayAccountRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def status(self, account_key: str) -> str | None:
        return self.session.scalar(
            select(WorkdayAccount.status).where(WorkdayAccount.account_key == account_key)
        )

    def set_status(self, account_key: str, status: str, note: str | None = None) -> None:
        values = {"status": status, "note": note}
        stmt = pg_insert(WorkdayAccount).values(account_key=account_key, **values)
        self.session.execute(
            stmt.on_conflict_do_update(
                index_elements=["account_key"], set_={**values, "updated_at": func.now()}
            )
        )

    def counts(self) -> dict[str, int]:
        rows = self.session.execute(
            select(WorkdayAccount.status, func.count()).group_by(WorkdayAccount.status)
        ).all()
        return {status: int(n) for status, n in rows}
