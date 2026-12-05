"""Persistence for company research and cover letters (roadmap 3.9); the service owns the rules."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models import CompanyResearch, CoverLetter


class CoverRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    # -- the company's facts ---------------------------------------------------------------

    def research(self, company_id: uuid.UUID) -> CompanyResearch | None:
        return self.session.scalars(
            select(CompanyResearch).where(CompanyResearch.company_id == company_id)
        ).first()

    def store_research(
        self,
        company_id: uuid.UUID,
        *,
        status: str,
        facts: list[dict[str, str]],
        searches: int,
        cost: Decimal,
        version: str,
    ) -> None:
        values: dict[str, Any] = {
            "status": status,
            "facts": facts,
            "searches": searches,
            "cost_usd": cost,
            "version": version,
        }
        stmt = pg_insert(CompanyResearch).values(company_id=company_id, **values)
        self.session.execute(
            stmt.on_conflict_do_update(
                index_elements=["company_id"], set_={**values, "fetched_at": func.now()}
            )
        )

    # -- the letters -----------------------------------------------------------------------

    def letter(self, job_id: uuid.UUID) -> CoverLetter | None:
        return self.session.scalars(
            select(CoverLetter)
            .where(CoverLetter.job_id == job_id)
            .execution_options(populate_existing=True)
        ).first()

    def store_letter(
        self,
        job_id: uuid.UUID,
        *,
        status: str,
        salutation: str,
        paragraphs: list[str],
        problems: list[str],
        claims: list[dict[str, Any]],
        facts_used: list[int],
        rounds: int,
        cost: Decimal,
        resume_key: str,
        version: str,
    ) -> bool:
        """Insert or replace the job's letter - never one I wrote or edited myself (False)."""
        existing = self.letter(job_id)
        if existing is not None and existing.final_paragraphs:
            return False
        values: dict[str, Any] = {
            "status": status,
            "salutation": salutation,
            "paragraphs": paragraphs,
            "problems": problems,
            "claims": claims,
            "facts_used": facts_used,
            "rounds": rounds,
            "cost_usd": cost,
            "resume_key": resume_key,
            "version": version,
        }
        stmt = pg_insert(CoverLetter).values(job_id=job_id, **values)
        self.session.execute(stmt.on_conflict_do_update(index_elements=["job_id"], set_=values))
        return True

    def by_job(self) -> dict[uuid.UUID, tuple[str, str]]:
        """job -> (status, version) of the letters stored."""
        rows = self.session.execute(
            select(CoverLetter.job_id, CoverLetter.status, CoverLetter.version)
        ).all()
        return {job_id: (status, version) for job_id, status, version in rows}

    def usable(self) -> dict[uuid.UUID, tuple[str, list[str]]]:
        """job -> (greeting, the three paragraphs) to send: mine when I wrote or edited it,
        else the drafted one when it passed every check (`ok`)."""
        out: dict[uuid.UUID, tuple[str, list[str]]] = {}
        for job_id, status, salutation, paragraphs, mine in self.session.execute(
            select(
                CoverLetter.job_id,
                CoverLetter.status,
                CoverLetter.salutation,
                CoverLetter.paragraphs,
                CoverLetter.final_paragraphs,
            )
        ).all():
            if mine:
                out[job_id] = (salutation, list(mine))
            elif status == "ok":
                out[job_id] = (salutation, list(paragraphs))
        return out
