"""Getting signed in at an employer's Workday site (roadmap 3.8b) with a scripted tab, a fake
Keychain and a fake mailbox, against a real database. Everything here is made up."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from app.applying import MailRow
from app.applying.workday import Result, Stage
from app.db.repositories.workday_accounts import WorkdayAccountRepository
from app.services.workday_accounts import AccountResult, Status, WorkdayAccountService
from tests.integration.conftest import SessionFactory
from tests.unit.applying.fakes import FakeMailbox, FakePage

URL = "https://acme.wd5.myworkdayjobs.com/en-US/External/job/NY/Engineer_R1"
KEY = "acme/external"
EMAIL = "ada.example@mail.test"
SENDER = "acme@myworkday.com"
VERIFY = "https://acme.wd5.myworkdayjobs.com/External/activate/abc123"
RESET = "https://acme.wd5.myworkdayjobs.com/External/reset-password/xyz789"


class _Secrets:
    def __init__(self, stored: dict[str, str] | None = None) -> None:
        self.items = dict(stored or {})
        self.history: list[str] = []  # every password ever stored (to find leaks in a result)

    def set(self, account: str, secret: str) -> None:
        self.items[account] = secret
        self.history.append(secret)

    def get(self, account: str) -> str | None:
        return self.items.get(account)

    def has(self, account: str) -> bool:
        return account in self.items

    def delete(self, account: str) -> None:
        self.items.pop(account, None)


class _Tab:
    """A scripted tab: what each step returns, and what it was given."""

    def __init__(
        self,
        secrets: _Secrets,
        *,
        stage: Stage = Stage.SIGN_IN,
        sign_in: list[Result] | None = None,
        create: list[Result] | None = None,
        reset: list[Result] | None = None,
        new_password: list[Result] | None = None,
    ) -> None:
        self._secrets = secrets
        self.stage = stage
        self._sign_in = list(sign_in or [])
        self._create = list(create or [])
        self._reset = list(reset or [])
        self._new_password = list(new_password or [])
        self.reset_asked: list[str] = []
        self.set_with: list[str] = []
        self.stored_when_setting: list[bool] = []
        self.signed_in_with: list[str] = []
        self.created_with: list[str] = []
        self.stored_when_creating: list[bool] = []
        self.visited: list[str] = []
        self.on_create: Callable[[], None] = lambda: None
        self.on_reset: Callable[[], None] = lambda: None
        self.shots = 0

    def open(self, url: str) -> Stage:
        return self.stage

    def sign_in(self, email: str, password: str) -> Result:
        assert email == EMAIL
        self.signed_in_with.append(password)
        return self._sign_in.pop(0)

    def create_account(self, email: str, password: str) -> Result:
        assert email == EMAIL
        # the password must already be in the Keychain when the sign-up is sent
        self.stored_when_creating.append(self._secrets.get(KEY) == password)
        self.created_with.append(password)
        self.on_create()
        return self._create.pop(0)

    def request_reset(self, email: str) -> Result:
        assert email == EMAIL
        self.reset_asked.append(email)
        self.on_reset()  # (Workday's email goes out)
        return self._reset.pop(0)

    def set_password(self, password: str) -> Result:
        # the new password must already be in the Keychain when it is sent
        self.stored_when_setting.append(self._secrets.get(KEY) == password)
        self.set_with.append(password)
        return self._new_password.pop(0)

    def visit(self, url: str) -> None:
        self.visited.append(url)

    def screenshot(self, path: Path) -> None:
        self.shots += 1

    def close(self) -> None:
        pass


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def _service(
    secrets: _Secrets,
    session_factory: SessionFactory,
    mailbox: FakeMailbox | None = None,
    shots: Path | None = None,
) -> tuple[WorkdayAccountService, _Clock]:
    clock = _Clock()
    service = WorkdayAccountService(
        secrets,
        email=EMAIL,
        mailbox=mailbox,
        session_factory=session_factory,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
        shots=shots,
    )
    return service, clock


def _mail(page: FakePage, text: str = f"Please verify your account: {VERIFY}") -> FakeMailbox:
    row = MailRow("m1", SENDER, "Verify your account")
    return FakeMailbox(page, new=[(row, text)])  # arrives once the page's `submitted` is set


def _status(db: SessionFactory) -> tuple[str | None, str | None]:
    with db() as session:
        from sqlalchemy import select

        from app.models import WorkdayAccount

        row = session.scalars(
            select(WorkdayAccount).where(WorkdayAccount.account_key == KEY)
        ).first()
        return (row.status, row.note) if row else (None, None)


def _leaks(result: AccountResult, secrets: _Secrets) -> bool:
    shown = repr(result) + str(result.reason)
    return any(pw in shown for pw in secrets.history) or EMAIL in shown


def test_a_new_account_is_saved_first_created_verified_from_the_email_and_signed_in(
    session_factory: SessionFactory,
) -> None:
    secrets = _Secrets()
    page = FakePage()
    tab = _Tab(secrets, create=[Result.NEEDS_VERIFICATION], sign_in=[Result.OK])
    tab.on_create = lambda: setattr(page, "submitted", 1)  # Workday's email goes out
    service, _ = _service(secrets, session_factory, _mail(page))
    result = service.ensure(tab, URL)
    assert result == AccountResult(KEY, Status.READY, None, created=True)
    assert tab.stored_when_creating == [True]  # in the Keychain before the sign-up was sent
    assert tab.visited == [VERIFY] and tab.signed_in_with == [secrets.get(KEY)]
    assert _status(session_factory) == ("verified", None)
    assert not _leaks(result, secrets)


def test_an_account_that_signs_straight_in_after_sign_up_needs_no_email(
    session_factory: SessionFactory,
) -> None:
    secrets = _Secrets()
    tab = _Tab(secrets, create=[Result.OK])
    result = _service(secrets, session_factory)[0].ensure(tab, URL)
    assert result.status is Status.READY and result.created
    assert _status(session_factory) == ("verified", None) and tab.visited == []


def test_a_sign_up_that_looked_like_it_needed_an_email_but_signed_in_needs_none(
    session_factory: SessionFactory,
) -> None:
    secrets = _Secrets()
    tab = _Tab(secrets, create=[Result.NEEDS_VERIFICATION])
    tab.on_create = lambda: setattr(tab, "stage", Stage.SIGNED_IN)  # the page signed me in
    result = _service(secrets, session_factory, FakeMailbox(FakePage()))[0].ensure(tab, URL)
    assert result == AccountResult(KEY, Status.READY, None, created=True)
    assert _status(session_factory) == ("verified", None) and tab.visited == []


def test_a_password_in_the_keychain_signs_in_and_makes_no_new_account(
    session_factory: SessionFactory,
) -> None:
    secrets = _Secrets({KEY: "stored-password"})
    tab = _Tab(secrets, sign_in=[Result.OK])
    result = _service(secrets, session_factory)[0].ensure(tab, URL)
    assert result == AccountResult(KEY, Status.READY, None, created=False)
    assert tab.signed_in_with == ["stored-password"] and tab.created_with == []


def test_a_session_still_good_needs_nothing(session_factory: SessionFactory) -> None:
    secrets = _Secrets()
    tab = _Tab(secrets, stage=Stage.SIGNED_IN)
    result = _service(secrets, session_factory)[0].ensure(tab, URL)
    assert result.status is Status.READY and not secrets.items
    assert _status(session_factory) == ("verified", None)


def _reset_mail(page: FakePage) -> FakeMailbox:
    row = MailRow("r1", SENDER, "Reset your password")
    return FakeMailbox(page, new=[(row, f"Set a new password here: {RESET}")])


def test_a_password_the_site_refuses_is_reset_by_the_emailed_link_and_signed_in(
    session_factory: SessionFactory,
) -> None:
    secrets = _Secrets({KEY: "stored-password"})
    page = FakePage()
    tab = _Tab(secrets, sign_in=[Result.BAD_CREDENTIALS, Result.OK], reset=[Result.SENT],
               new_password=[Result.OK])  # fmt: skip
    tab.on_reset = lambda: setattr(page, "submitted", 1)
    result = _service(secrets, session_factory, _reset_mail(page))[0].ensure(tab, URL)
    assert result == AccountResult(KEY, Status.READY, None, created=False)
    assert tab.created_with == [] and tab.visited == [RESET]  # no new account; the reset link
    assert tab.stored_when_setting == [True]  # saved first
    assert secrets.items[KEY] != "stored-password" and tab.signed_in_with[-1] == secrets.items[KEY]
    assert not _leaks(result, secrets)


def test_an_email_that_already_has_an_account_is_got_back_with_forgot_password(
    session_factory: SessionFactory,
) -> None:
    secrets = _Secrets()
    page = FakePage()
    tab = _Tab(secrets, create=[Result.EXISTS], reset=[Result.SENT], new_password=[Result.OK],
               sign_in=[Result.OK])  # fmt: skip
    tab.on_reset = lambda: setattr(page, "submitted", 1)
    result = _service(secrets, session_factory, _reset_mail(page))[0].ensure(tab, URL)
    assert result == AccountResult(KEY, Status.READY, None, created=False)
    assert len(tab.created_with) == 1 and tab.reset_asked == [EMAIL]
    assert secrets.items[KEY] == tab.set_with[-1] != tab.created_with[0]  # the new one is kept
    assert _status(session_factory) == ("verified", None)


def test_a_reset_that_cannot_go_ahead_is_mine_and_loses_no_password(
    session_factory: SessionFactory,
) -> None:
    # no mailbox: the link is mine to follow
    secrets = _Secrets()
    tab = _Tab(secrets, create=[Result.EXISTS])
    result = _service(secrets, session_factory, None)[0].ensure(tab, URL)
    assert result.reason == "reset_by_hand" and secrets.items == {}
    # the page does not take the request
    page = FakePage()
    tab = _Tab(_Secrets(), create=[Result.EXISTS], reset=[Result.UNKNOWN])
    result = _service(_Secrets(), session_factory, FakeMailbox(page))[0].ensure(tab, URL)
    assert result.reason == "reset_unknown"
    # no email arrives
    tab = _Tab(_Secrets(), create=[Result.EXISTS], reset=[Result.SENT])
    service, clock = _service(_Secrets(), session_factory, FakeMailbox(page))
    result = service.ensure(tab, URL)
    assert result.reason == "no_reset_email" and clock.now >= 180
    # the new password is refused twice: kept in the Keychain, the page is mine
    page = FakePage()
    secrets = _Secrets()
    tab = _Tab(secrets, create=[Result.EXISTS], reset=[Result.SENT],
               new_password=[Result.RULES, Result.RULES])  # fmt: skip
    tab.on_reset = lambda: setattr(page, "submitted", 1)
    result = _service(secrets, session_factory, _reset_mail(page))[0].ensure(tab, URL)
    assert result.reason == "password_rules" and len(tab.set_with) == 2 and KEY in secrets.items


def test_a_password_the_rules_refuse_is_replaced_once_then_given_up(
    session_factory: SessionFactory,
) -> None:
    secrets = _Secrets()
    tab = _Tab(secrets, create=[Result.RULES, Result.OK])
    result = _service(secrets, session_factory)[0].ensure(tab, URL)
    assert result.status is Status.READY and len(set(tab.created_with)) == 2
    assert secrets.items[KEY] == tab.created_with[-1]  # the one that worked is the one kept

    secrets, tab = _Secrets(), None
    tab = _Tab(secrets, create=[Result.RULES, Result.RULES])
    result = _service(secrets, session_factory)[0].ensure(tab, URL)
    assert result.reason == "password_rules" and len(tab.created_with) == 2


def test_a_human_check_or_an_unknown_page_pauses_before_anything_is_made(
    session_factory: SessionFactory, tmp_path: Path
) -> None:
    for stage, reason in ((Stage.CHECK, "human_check"), (Stage.UNKNOWN, "unknown_page")):
        secrets = _Secrets()
        tab = _Tab(secrets, stage=stage)
        result = _service(secrets, session_factory, shots=tmp_path)[0].ensure(tab, URL)
        assert result.status is Status.BLOCKED and result.reason == reason
        assert secrets.items == {} and tab.created_with == [] and tab.shots == 1


def test_a_sign_up_that_ends_nowhere_known_tries_forgot_password_and_keeps_the_password(
    session_factory: SessionFactory,
) -> None:
    secrets = _Secrets()
    tab = _Tab(secrets, create=[Result.UNKNOWN])
    result = _service(secrets, session_factory, None)[0].ensure(tab, URL)
    assert result.reason == "reset_by_hand"
    assert KEY in secrets.items  # the account may exist: its password must not be lost
    assert _status(session_factory) == ("pending", "reset_by_hand")


def test_without_a_mailbox_the_link_is_mine_to_click(session_factory: SessionFactory) -> None:
    secrets = _Secrets()
    tab = _Tab(secrets, create=[Result.NEEDS_VERIFICATION])
    result = _service(secrets, session_factory, None)[0].ensure(tab, URL)
    assert result.reason == "verify_by_hand" and KEY in secrets.items
    assert _status(session_factory) == ("pending", "verify_by_hand")


def test_an_email_that_never_comes_ends_pending_after_the_wait(
    session_factory: SessionFactory,
) -> None:
    secrets = _Secrets()
    page = FakePage()  # nothing ever arrives in this mailbox
    tab = _Tab(secrets, create=[Result.NEEDS_VERIFICATION])
    service, clock = _service(secrets, session_factory, FakeMailbox(page))
    result = service.ensure(tab, URL)
    assert result.reason == "no_verification_email" and clock.now >= 180
    assert _status(session_factory) == ("pending", "no_verification_email")


def test_only_a_clear_verification_link_for_this_employer_is_followed(
    session_factory: SessionFactory,
) -> None:
    other = "https://other.wd5.myworkdayjobs.com/External/activate/zzz"  # another employer
    privacy = "https://acme.wd5.myworkdayjobs.com/External/privacy"  # not an activation
    secrets = _Secrets()
    page = FakePage()
    tab = _Tab(secrets, create=[Result.NEEDS_VERIFICATION])
    tab.on_create = lambda: setattr(page, "submitted", 1)
    text = f"Verify: {other} Privacy: {privacy}"
    result = _service(secrets, session_factory, _mail(page, text))[0].ensure(tab, URL)
    assert tab.visited == [] and result.reason == "no_verification_email"


def test_old_mail_from_before_the_sign_up_is_not_used(session_factory: SessionFactory) -> None:
    secrets = _Secrets()
    page = FakePage()
    row = MailRow("old", SENDER, "Verify your account")
    mailbox = FakeMailbox(page, old=[(row, f"verify {VERIFY}")])  # already there, then no new mail
    tab = _Tab(secrets, create=[Result.NEEDS_VERIFICATION])
    result = _service(secrets, session_factory, mailbox)[0].ensure(tab, URL)
    assert tab.visited == [] and result.reason == "no_verification_email"


def test_an_unverified_account_found_at_sign_in_is_verified_from_the_email(
    session_factory: SessionFactory,
) -> None:
    secrets = _Secrets({KEY: "stored-password"})
    page = FakePage()
    row = MailRow("earlier", SENDER, "Verify your account")
    mailbox = FakeMailbox(page, old=[(row, f"verify {VERIFY}")])  # sent when it was created
    tab = _Tab(secrets, sign_in=[Result.UNVERIFIED, Result.OK])
    result = _service(secrets, session_factory, mailbox)[0].ensure(tab, URL)
    assert result.status is Status.READY and tab.visited == [VERIFY]
    assert tab.signed_in_with == ["stored-password", "stored-password"]


def test_a_link_that_leaves_the_account_unverified_stops_there(
    session_factory: SessionFactory,
) -> None:
    secrets = _Secrets({KEY: "stored-password"})
    page = FakePage()
    row = MailRow("earlier", SENDER, "Verify your account")
    mailbox = FakeMailbox(page, old=[(row, f"verify {VERIFY}")])
    tab = _Tab(secrets, sign_in=[Result.UNVERIFIED, Result.UNVERIFIED])
    result = _service(secrets, session_factory, mailbox)[0].ensure(tab, URL)
    assert result.reason == "still_unverified"


def test_only_workday_links_have_an_account(session_factory: SessionFactory) -> None:
    with pytest.raises(ValueError):
        _service(_Secrets(), session_factory)[0].ensure(
            _Tab(_Secrets()), "https://boards.greenhouse.io/acme/jobs/1"
        )


def test_the_status_table_is_what_the_service_wrote(session_factory: SessionFactory) -> None:
    secrets = _Secrets()
    _service(secrets, session_factory)[0].ensure(_Tab(secrets, create=[Result.OK]), URL)
    with session_factory() as session:
        assert WorkdayAccountRepository(session).counts() == {"verified": 1}


def test_workday_being_down_is_nobodys_fault_nothing_is_made_and_the_tab_is_closed(
    session_factory: SessionFactory,
) -> None:
    secrets = _Secrets()
    tab = _Tab(secrets, stage=Stage.UNAVAILABLE)
    closed: list[bool] = []
    tab.close = lambda: closed.append(True)  # type: ignore[method-assign]
    result = _service(secrets, session_factory)[0].ensure(tab, URL)
    assert result == AccountResult(KEY, Status.BLOCKED, "workday_unavailable", created=False)
    assert closed == [True] and secrets.items == {} and tab.shots == 0
    assert _status(session_factory) == (None, None)  # not recorded as a failure
