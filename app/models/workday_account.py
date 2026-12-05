from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import CheckConstraint, Text, func
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TIMESTAMP, Uuid

from app.db.base import Base


class WorkdayAccount(Base):
    """Whether the worker has an account at one Workday employer site (roadmap 3.8).

    Status only: the password is in the macOS Keychain under the same `account_key`
    (`<tenant>/<site>`), and the email is the profile's - neither is stored here.
    `pending` = created, waiting for the emailed verification; `verified` = can sign in;
    `failed` = something stopped it (`note` says what kind, never a value).
    """

    __tablename__ = "workday_accounts"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'verified', 'failed')", name="status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    account_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), nullable=False
    )
