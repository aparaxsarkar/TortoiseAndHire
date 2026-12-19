"""The emailed security code (roadmap 3.6): which mail may be read, which code is the code,
and the driver typing it - with fake pages and a fake mailbox. The addresses, subjects and codes
are made up."""

from __future__ import annotations

from pathlib import Path

from app.applying import AttemptSpec, AttemptStatus, Driver, HumanCheckPolicy, MailRow
from app.applying.mail import about_company, extract_code, fresh, receipt_for, sender_allowed
from tests.unit.applying.fakes import FakeBrowser, FakeMailbox, FakeNotifier, FakePage
from tests.unit.applying.test_driver import PLAN, Clock

SENDER = "no-reply@us.greenhouse-mail.io"
CODE = "Qx7mP2aZ"
EMAIL = (
    "Hi there, thanks for applying. Copy and paste this code into the security code field "
    f"on your application:\n\n{CODE}\n\nAfter you enter the code, resubmit your application."
)


def _row(key: str, subject: str = "Security code for your application to Acme") -> MailRow:
    return MailRow(key, SENDER, subject)


def test_only_the_ats_own_sender_is_allowed() -> None:
    assert sender_allowed("no-reply@us.greenhouse-mail.io")
    assert sender_allowed("jobs@greenhouse.io")
    assert not sender_allowed("jobs@evilgreenhouse.io")
    assert not sender_allowed("jobs@greenhouse.io.example.com")
    assert not sender_allowed("greenhouse.io@gmail.com")
    assert not sender_allowed("")


def test_the_code_is_what_follows_the_colon_never_a_loose_word() -> None:
    assert extract_code(EMAIL, 8) == CODE
    assert extract_code("resubmit your application, then reply", 8) is None  # 8 letters, no colon
    assert extract_code(EMAIL, 6) is None  # the page asks for 6: this is not it
    assert extract_code("Code: 123", 8) is None
    assert extract_code("see https://example.com/code today", 8) is None


def test_fresh_mail_is_new_allowed_and_about_this_company() -> None:
    rows = [
        _row("new"),
        _row("old"),
        _row("other", "Security code for your application to Globex"),
        MailRow("spoof", "x@gmail.com", "Security code for your application to Acme"),
    ]
    assert [r.key for r in fresh(rows, {"old"}, "Acme")] == ["new"]
    assert about_company("Security code for your application to Acme Robotics", "Acme, Inc.")
    assert not about_company("Security code for your application to Globex", "Acme")
    assert about_company("anything", "")


def _spec(tmp_path: Path) -> AttemptSpec:
    return AttemptSpec("a", "Acme - Engineer", "file:///f.html", PLAN, tmp_path / "a", submit=True)


def _run(
    tmp_path: Path,
    page: FakePage,
    mailbox: FakeMailbox,
    clock: Clock | None = None,
    notifier: FakeNotifier | None = None,
) -> tuple[AttemptStatus, int, str | None]:
    clock = clock or Clock()
    driver = Driver(
        FakeBrowser(page),
        notifier=notifier,
        policy=HumanCheckPolicy(wait=60.0, poll=5.0),
        mailbox=mailbox,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )
    [result] = driver.run([_spec(tmp_path)])
    return result.status, result.human_checks, result.error


def _page(code: str = CODE) -> FakePage:
    page = FakePage(confirms=True)
    page.code_length, page.code_is = 8, code
    return page


def test_the_code_is_read_from_the_new_email_typed_and_submit_pressed_again(tmp_path: Path) -> None:
    page = _page()
    mail = FakeMailbox(page, old=[(_row("old"), "Code: 00000000")], new=[(_row("new"), EMAIL)])
    status, checks, _ = _run(tmp_path, page, mail)
    assert status is AttemptStatus.SUBMITTED and checks == 0
    assert page.typed == [CODE] and page.submitted == 2
    assert mail.opened == ["new"]  # the old mail was never opened


def test_other_companies_and_other_senders_are_never_opened(tmp_path: Path) -> None:
    page = _page()
    other = (_row("globex", "Security code for your application to Globex"), EMAIL)
    spoof = (MailRow("spoof", "x@gmail.com", "Security code for your application to Acme"), EMAIL)
    mail = FakeMailbox(page, new=[other, spoof])
    notifier = FakeNotifier()
    clock = Clock(humans=lambda n: setattr(page, "code_entered", True) if n == 28 else None)
    status, checks, _ = _run(tmp_path, page, mail, clock, notifier)
    assert mail.opened == [] and page.typed == []
    assert checks == 1 and notifier.sent and "security_code" in notifier.sent[0][1]
    assert status is AttemptStatus.SUBMITTED  # I typed it myself, in the tab


def test_a_mailbox_that_cannot_be_read_leaves_the_code_to_me(tmp_path: Path) -> None:
    page = _page()
    mail = FakeMailbox(page, new=[(_row("new"), EMAIL)], broken=True)
    clock = Clock(humans=lambda n: setattr(page, "code_entered", True) if n == 3 else None)
    status, checks, _ = _run(tmp_path, page, mail, clock, FakeNotifier())
    assert page.typed == [] and checks == 1 and status is AttemptStatus.SUBMITTED


def test_a_refused_code_is_tried_once_then_the_job_waits_for_me(tmp_path: Path) -> None:
    page = _page(code="Zzzzzzzz")  # the page wants another code than the email carried
    mail = FakeMailbox(page, new=[(_row("new"), EMAIL)])
    status, checks, error = _run(tmp_path, page, mail, notifier=FakeNotifier())
    assert page.typed == [CODE]  # once: the same email is not used twice
    assert status is AttemptStatus.NEEDS_REVIEW and error == "human_check: security_code"
    assert checks == 1


def test_a_code_of_the_wrong_length_is_not_typed(tmp_path: Path) -> None:
    page = _page()
    mail = FakeMailbox(page, new=[(_row("new"), "Your code: 123456 - expires soon")])
    status, _, error = _run(tmp_path, page, mail, notifier=FakeNotifier())
    assert page.typed == [] and error == "human_check: security_code"
    assert status is AttemptStatus.NEEDS_REVIEW


def test_without_a_mailbox_the_code_step_is_mine_as_before(tmp_path: Path) -> None:
    page = _page()
    clock = Clock(humans=lambda n: setattr(page, "code_entered", True) if n == 2 else None)
    driver = Driver(
        FakeBrowser(page),
        policy=HumanCheckPolicy(wait=60.0, poll=5.0),
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )
    [result] = driver.run([_spec(tmp_path)])
    assert result.status is AttemptStatus.SUBMITTED and result.human_checks == 1


def test_a_receipt_names_the_company_and_most_of_the_jobs_title() -> None:
    from app.applying.mail import receipt_for

    subject = "Internship - DevOps AI Engineer at Acme: Thank you for applying"
    assert receipt_for(subject, "Internship - DevOps AI Engineer", "Acme Corp")
    assert not receipt_for(subject, "Data Analyst", "Acme Corp")  # another job
    assert not receipt_for(subject, "Internship - DevOps AI Engineer", "Globex")  # another firm
    assert not receipt_for("Thank you for applying to Acme", "Data Analyst", "Acme")  # no job
    assert not receipt_for("Verify your account at Acme", "Data Analyst", "Acme")  # not a receipt


def test_a_receipt_is_matched_by_the_requisition_number_in_its_subject() -> None:
    from app.applying.mail import receipt_for

    url = (
        "https://globex.wd5.myworkdayjobs.com/en-US/Ext/job/Austin-TX/Supply-Chain-Intern_GX-21054"
    )
    subject = "Globex Truck Application Received - GX-21054 Supply Chain Intern"
    # (the company is "Gxtr" in the database: the name is not in the subject, the number is)
    assert receipt_for(subject, "Supply Chain Intern", "Gxtr", "MyWorkday@globex.com", url)
    other = url.replace("GX-21054", "GX-99999")
    assert not receipt_for(subject, "Supply Chain Intern", "Gxtr", "MyWorkday@globex.com", other)
    # a "-1" a second posting adds to the number is not part of it
    assert receipt_for(subject, "X", "Gxtr", "", url + "-1")


def test_a_receipt_that_names_no_job_is_matched_by_its_senders_name_for_the_company() -> None:
    from app.applying.mail import receipt_for

    generic = "Thank you for your application!"
    assert receipt_for(generic, "AI Intern", "Acme", "HR@workday.acme.com")
    assert receipt_for("Acme Application Received", "AI Intern", "Acme", "acme@myworkday.com")
    assert not receipt_for(generic, "AI Intern", "Acme", "HR@workday.globex.com")  # another firm
    assert not receipt_for(generic, "AI Intern", "Acme")  # no sender: nothing to go by
    # a receipt that names a different job is not this job's
    named = "Data Analyst at Acme: Thank you for applying"
    assert not receipt_for(named, "AI Intern", "Acme", "acme@myworkday.com")


def test_the_receipt_mailbox_takes_workday_system_mail_from_any_domain_only() -> None:
    from app.applying.mail import receipt_sender

    assert receipt_sender("MyWorkday@globex.com")
    assert receipt_sender("KLAHR@workday.acme.com")
    assert receipt_sender("acme@myworkday.com")
    assert not receipt_sender("no-reply@us.greenhouse-mail.io")
    assert not receipt_sender("someone@example.com")


def test_a_receipt_for_a_sibling_job_with_most_of_the_same_words_is_not_this_jobs() -> None:
    from app.applying.mail import receipt_for

    subject = "Internship - DevOps AI Engineer at Acme: Thank you for applying"
    assert receipt_for(subject, "Internship - DevOps AI Engineer", "Acme")
    assert not receipt_for(subject, "Internship - Software Engineer", "Acme")  # 2 of 3 words


def test_a_thank_you_for_your_interest_receipt_names_the_job_and_the_company() -> None:
    from app.applying.mail import receipt_for

    subject = "Thank you for your interest in the Backend Engineer - AI position at Acme India"
    assert receipt_for(subject, "Backend Engineer - AI", "Acme", "acme@myworkday.com")
    assert not receipt_for(subject, "Data Analyst", "Acme", "acme@myworkday.com")


def test_the_employer_workday_is_not_named_by_every_workday_sender() -> None:
    # KLA's receipt, from workday.kla.com, marked a Workday application as sent (2026-12-16)
    said = "Thank you for your application!"
    assert receipt_for(said, "Data Scientist Intern", "Acme", "hr@workday.acme.com")
    assert not receipt_for(said, "Data Scientist Intern", "Workday", "hr@workday.acme.com")
    assert not receipt_for(said, "Data Scientist Intern", "Workday", "acme@myworkday.com")


def test_a_page_listing_applications_names_a_job_by_requisition_or_title() -> None:
    from app.applying.mail import page_names_job

    url = "https://acme.wd1.myworkdayjobs.com/ext/job/Remote/Research-Intern_R-0015098"
    assert page_names_job("Active (1) Intern R-0015098 In Process", "Research Intern", url)
    assert page_names_job("Active Research Intern In Process", "Research Intern", url.split("_")[0])
    assert not page_names_job("Active Designer R-0000001 In Process", "Research Intern", url)
