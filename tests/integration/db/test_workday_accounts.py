"""The worker's Workday accounts (roadmap 3.8): status only, one row per employer site."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.repositories.workday_accounts import WorkdayAccountRepository


def test_an_account_moves_from_pending_to_verified_in_one_row(db_session: Session) -> None:
    repo = WorkdayAccountRepository(db_session)
    assert repo.status("acme/external") is None
    repo.set_status("acme/external", "pending")
    assert repo.status("acme/external") == "pending"
    repo.set_status("acme/external", "verified")
    repo.set_status("other/jobs", "failed", note="captcha")
    assert repo.status("acme/external") == "verified"
    assert repo.counts() == {"verified": 1, "failed": 1}
    rows = db_session.execute(text("select count(*) from workday_accounts")).scalar_one()
    assert rows == 2  # an update, not a second row


def test_only_the_known_statuses_are_allowed(db_session: Session) -> None:
    with pytest.raises(IntegrityError):
        WorkdayAccountRepository(db_session).set_status("acme/external", "created")
        db_session.flush()


def test_the_table_has_no_place_for_a_password_or_an_email(db_session: Session) -> None:
    columns = {
        row[0]
        for row in db_session.execute(
            text(
                "select column_name from information_schema.columns "
                "where table_name = 'workday_accounts'"
            )
        )
    }
    assert columns == {"id", "account_key", "status", "note", "created_at", "updated_at"}
