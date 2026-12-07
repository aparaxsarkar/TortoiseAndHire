"""Getting from a job's Apply button to a signed-in Workday candidate (roadmap 3.8b).

Workday has one account per employer site. `ensure` takes a tab already open on a job's apply
flow and settles the account:

* a session still good -> done;
* a password in the Keychain -> sign in with it (an unverified account is verified from the
  emailed link, then signed in); a password Workday refuses is **never overwritten** - the
  account is someone's, and it is mine to sort out;
* no password -> make one, **save it in the Keychain before the sign-up is sent** (so a sign-up
  that half-worked can never lose it), create the account, and verify it from Workday's email
  (Workday's sender only, this employer's link only, arrived after the sign-up);
* a sign-up that fails (an account with my work email is already there) or a stored password
  Workday refuses -> "Forgot your password?" with my work email: Workday's emailed link sets a
  new password, **saved in the Keychain before it is sent**, then sign in (2026-12-06).

Anything it doesn't recognise - a human check, a page it hasn't seen, an email it can't read -
leaves the tab open and the account `pending` / `failed` with a kind in the note: the job is
mine, never a guess. The result carries statuses and reasons, never the password or the email.
"""

from __future__ import annotations

import contextlib
import time
import uuid
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import structlog
from sqlalchemy.orm import Session

from app.applying.mail import WORKDAY_SENDERS, fresh
from app.applying.ports import Mailbox, SecretStore, WorkdaySession
from app.applying.workday import (
    Result,
    Stage,
    account_key,
    generate_password,
    reset_link,
    verification_link,
)
from app.db.repositories.workday_accounts import WorkdayAccountRepository
from app.db.session import session_scope

log = structlog.get_logger(__name__)

SessionFactory = Callable[[], AbstractContextManager[Session]]

VERIFY_WAIT = 180.0  # seconds for Workday's email
VERIFY_POLL = 6.0
MAX_PASSWORD_TRIES = 2  # a password the site's rules refuse is replaced once


# reasons that end an account for good (mine to sort out), as opposed to one still on its way
_FAILED = {"password_rules"}


class Status(StrEnum):
    READY = "ready"  # signed in: the wizard is next
    BLOCKED = "blocked"  # not signed in; `reason` says why; the tab stays open for me


@dataclass(frozen=True)
class AccountResult:
    key: str
    status: Status
    reason: str | None = None  # a kind ("human_check", "exists", ...), never a value
    created: bool = False  # this call made the account


class WorkdayAccountService:
    def __init__(
        self,
        secrets: SecretStore,
        *,
        email: str,
        mailbox: Mailbox | None = None,
        session_factory: SessionFactory = session_scope,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        shots: Path | None = None,
    ) -> None:
        self._secrets = secrets
        self._email = email
        self._mailbox = mailbox
        self._session_factory = session_factory
        self._sleep = sleep
        self._monotonic = monotonic
        self._shots = shots  # where to photograph a page that stopped me (private folder)

    # -- the account ---------------------------------------------------------------------

    def ensure(self, session: WorkdaySession, url: str) -> AccountResult:
        key = account_key(url)
        if key is None:
            raise ValueError("not a Workday link")
        stage = session.open(url)
        if stage is Stage.UNAVAILABLE:  # Workday is down: no fault, nothing to do, try later
            session.close()
            return AccountResult(key, Status.BLOCKED, "workday_unavailable")
        if stage is Stage.CHECK:
            return self._blocked(session, key, "human_check")
        if stage is Stage.SIGNED_IN:
            self._set(key, "verified")
            return AccountResult(key, Status.READY)
        if stage is not Stage.SIGN_IN:
            return self._blocked(session, key, "unknown_page")
        password = self._secrets.get(key)
        if password is not None:
            return self._sign_in_known(session, key, password, url)
        return self._create(session, key, url)

    def _sign_in_known(
        self, session: WorkdaySession, key: str, password: str, url: str
    ) -> AccountResult:
        result = session.sign_in(self._email, password)
        if result is Result.UNVERIFIED:
            return self._verify(session, key, password, seen=set(), created=False)
        if result is Result.BAD_CREDENTIALS:  # not the account's password any more: reset it
            return self._recover(session, key, url)
        return self._finish(session, key, result, created=False)

    def _create(self, session: WorkdaySession, key: str, url: str) -> AccountResult:
        seen = self._seen_mail()
        result = Result.UNKNOWN
        for _ in range(MAX_PASSWORD_TRIES):
            password = generate_password()
            self._secrets.set(key, password)  # first: a sign-up that half-works can't lose it
            self._set(key, "pending")
            result = session.create_account(self._email, password)
            if result is not Result.RULES:
                break
        if result is Result.NEEDS_VERIFICATION:
            # (a tenant that sends no emailed link signs the new account straight in, whatever
            # "verify" words the page showed on the way: look before waiting for mail)
            if session.open(url) is Stage.SIGNED_IN:
                return self._finish(session, key, Result.OK, created=True)
            return self._verify(session, key, password, seen=seen, created=True)
        if result in (Result.EXISTS, Result.UNKNOWN):
            # the sign-up failed: the account may be there already, under my work email, with a
            # password nobody has - the way back in is "Forgot your password?"
            if result is Result.EXISTS:
                self._secrets.delete(key)  # (not this account's password: don't keep it)
            return self._recover(session, key, url)
        return self._finish(session, key, result, created=True)

    def _finish(
        self, session: WorkdaySession, key: str, result: Result, *, created: bool
    ) -> AccountResult:
        if result is Result.OK:
            self._set(key, "verified")
            return AccountResult(key, Status.READY, created=created)
        reason = {
            Result.BAD_CREDENTIALS: "password_rejected",  # never overwritten
            Result.CHECK: "human_check",
            Result.RULES: "password_rules",
        }.get(result, "unknown_result")
        return self._blocked(session, key, reason, created=created)

    # -- forgot password -----------------------------------------------------------------

    def _recover(self, session: WorkdaySession, key: str, url: str) -> AccountResult:
        """Get back into an account that is mine but whose password is lost: ask for the reset
        email, follow this employer's link, set a new password (kept in the Keychain first)."""
        if self._mailbox is None:
            return self._blocked(session, key, "reset_by_hand")
        seen = self._seen_mail()
        asked = session.request_reset(self._email)
        if asked is Result.CHECK:
            return self._blocked(session, key, "human_check")
        if asked is not Result.SENT:
            return self._blocked(session, key, "reset_unknown")
        link = self._wait_for(key, seen, reset_link)
        if link is None:
            return self._blocked(session, key, "no_reset_email")
        changed = Result.UNKNOWN
        for _ in range(MAX_PASSWORD_TRIES):
            password = generate_password()
            self._secrets.set(key, password)  # first: a reset that half-works can't lose it
            self._set(key, "pending")
            session.visit(link)
            changed = session.set_password(password)
            if changed is not Result.RULES:
                break
        if changed is Result.CHECK:
            return self._blocked(session, key, "human_check")
        if changed is Result.RULES:
            return self._blocked(session, key, "password_rules")
        if changed is not Result.OK:
            return self._blocked(session, key, "reset_unknown")
        # the reset page may leave me on a plain login page: go back to the job's own apply flow
        stage = session.open(url)
        if stage is Stage.SIGNED_IN:
            return self._finish(session, key, Result.OK, created=False)
        if stage is not Stage.SIGN_IN:
            return self._blocked(session, key, "unknown_page")
        result = session.sign_in(self._email, password)
        if result is Result.UNVERIFIED:
            return self._verify(session, key, password, seen=set(), created=False)
        return self._finish(session, key, result, created=False)

    def _wait_for(
        self, key: str, seen: set[str], pick: Callable[[Sequence[str], str], str | None]
    ) -> str | None:
        """Poll for Workday's email (fresh, from its sender) and the link `pick` finds in it."""
        deadline = self._monotonic() + VERIFY_WAIT
        while True:
            link = self._link(key, seen, pick)
            if link is not None:
                return link
            if self._monotonic() >= deadline:
                return None
            self._sleep(VERIFY_POLL)

    # -- the emailed link ----------------------------------------------------------------

    def _verify(
        self,
        session: WorkdaySession,
        key: str,
        password: str,
        *,
        seen: set[str],
        created: bool,
    ) -> AccountResult:
        if self._mailbox is None:
            return self._blocked(session, key, "verify_by_hand", created=created)
        link = self._wait_for(key, seen, verification_link)
        if link is not None:
            session.visit(link)
            result = session.sign_in(self._email, password)
            if result is Result.UNVERIFIED:  # the link wasn't it, or hasn't taken yet
                return self._blocked(session, key, "still_unverified", created=created)
            return self._finish(session, key, result, created=created)
        return self._blocked(session, key, "no_verification_email", created=created)

    def _link(
        self, key: str, seen: set[str], pick: Callable[[Sequence[str], str], str | None]
    ) -> str | None:
        assert self._mailbox is not None
        try:
            for row in fresh(self._mailbox.recent(), seen, "", WORKDAY_SENDERS):
                seen.add(row.key)  # opened once, whatever it holds
                link = pick(self._mailbox.links(row), key)
                if link is not None:
                    return link
        except Exception:  # not signed in to Gmail, markup changed: the link is mine to click
            return None
        return None

    def _seen_mail(self) -> set[str]:
        """The Workday mail already there before the sign-up: only newer mail counts."""
        if self._mailbox is None:
            return set()
        try:
            return {row.key for row in self._mailbox.recent()}
        except Exception:
            return set()

    # -- bookkeeping ---------------------------------------------------------------------

    def _set(self, key: str, status: str, note: str | None = None) -> None:
        with self._session_factory() as session:
            WorkdayAccountRepository(session).set_status(key, status, note)

    def _blocked(
        self,
        session: WorkdaySession,
        key: str,
        reason: str,
        *,
        created: bool = False,
        note: bool = True,
    ) -> AccountResult:
        if note:
            # an account on its way stays `pending`; a verified one stays so
            kind = "failed" if reason in _FAILED else "pending"
            with self._session_factory() as db:
                repo = WorkdayAccountRepository(db)
                if repo.status(key) in (None, "pending"):
                    repo.set_status(key, kind, reason)
        if self._shots is not None:
            with contextlib.suppress(Exception):  # a photograph is a courtesy
                name = key.replace("/", "_")
                session.screenshot(self._shots / f"{name}-{uuid.uuid4().hex[:6]}.png")
        log.info("workday.blocked", account=key, reason=reason, created=created)
        return AccountResult(key, Status.BLOCKED, reason, created)
