from __future__ import annotations

from typing import Any

from sqlalchemy import func, null, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models import FilteredPosting


class FilteredPostingRepository:
    """Writes the reject ledger (ADR-0009). Same `(source_id, dedup_key)`
    idempotency as `source_postings`; a re-seen reject just bumps `last_seen_at`
    and refreshes the reasons/ruleset it was last judged against.

    `raw_payload` is written once, when the reject is first seen (or filled in if
    it was missing) - never rewritten. At ~240k rejects per run every 4 hours,
    rewriting every payload was most of the database's write volume; a later
    real fetch re-judges the current content anyway.
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    def known_verdicts(self, *, source_id: int) -> dict[str, tuple[str, list[str]]]:
        """`{dedup_key: (ruleset_version, reasons)}` for every reject of a source."""
        rows = self.session.execute(
            select(
                FilteredPosting.dedup_key, FilteredPosting.ruleset_version, FilteredPosting.reasons
            ).where(FilteredPosting.source_id == source_id)
        ).all()
        return {row[0]: (row[1], list(row[2])) for row in rows}

    def upsert(
        self,
        *,
        source_id: int,
        source_job_id: str | None,
        canonical_url: str,
        dedup_key: str,
        title: str | None,
        company_name: str | None,
        reasons: list[str],
        ruleset_version: str,
        raw_payload: dict[str, Any] | None = None,
    ) -> None:
        mutable = {
            "source_job_id": source_job_id,
            "canonical_url": canonical_url,
            "title": title,
            "company_name": company_name,
            "reasons": reasons,
            "ruleset_version": ruleset_version,
            # SQL NULL, not a JSON `null`, so the fill-in below can see it's missing.
            "raw_payload": raw_payload if raw_payload is not None else null(),
        }
        insert_stmt = pg_insert(FilteredPosting).values(
            {"source_id": source_id, "dedup_key": dedup_key, **mutable}
        )
        stmt = insert_stmt.on_conflict_do_update(
            index_elements=["source_id", "dedup_key"],
            set_={
                **mutable,
                "raw_payload": func.coalesce(
                    FilteredPosting.raw_payload, insert_stmt.excluded.raw_payload
                ),
                "last_seen_at": func.now(),
            },
        )
        self.session.execute(stmt)
