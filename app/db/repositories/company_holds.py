"""Companies I'm not applying to until a date (`company_holds`)."""

from __future__ import annotations

import datetime as dt

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models import Company, CompanyHold


class CompanyHoldRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def _company(self, name: str) -> Company | None:
        wanted = "".join(ch for ch in name.lower() if ch.isalnum())
        for company in self.session.scalars(select(Company)):
            if "".join(ch for ch in company.name.lower() if ch.isalnum()) == wanted:
                return company
        return None

    def hold(self, name: str, until: dt.date, reason: str | None = None) -> bool:
        """Hold the company (matched by name, ignoring case and punctuation); False when
        there is no such company."""
        company = self._company(name)
        if company is None:
            return False
        stmt = pg_insert(CompanyHold).values(company_id=company.id, until=until, reason=reason)
        self.session.execute(
            stmt.on_conflict_do_update(
                index_elements=[CompanyHold.company_id],
                set_={"until": until, "reason": reason},
            )
        )
        return True

    def release(self, name: str) -> bool:
        company = self._company(name)
        if company is None:
            return False
        self.session.execute(delete(CompanyHold).where(CompanyHold.company_id == company.id))
        return True

    def active(self, today: dt.date) -> list[tuple[str, dt.date, str | None]]:
        rows = self.session.execute(
            select(Company.name, CompanyHold.until, CompanyHold.reason)
            .join(Company, Company.id == CompanyHold.company_id)
            .where(CompanyHold.until > today)
            .order_by(CompanyHold.until, Company.name)
        )
        return [(name, until, reason) for name, until, reason in rows]
