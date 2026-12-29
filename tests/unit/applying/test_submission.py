"""Submitting (roadmap 3.6): when a page is a confirmation, when auto-submit may go ahead, and
the driver's Submit step with fake pages."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from app.applying import (
    AttemptSpec,
    AttemptStatus,
    ChallengeKind,
    Driver,
    HumanCheckPolicy,
    PageSignals,
    detect,
)
from app.applying.submission import (
    SubmitPolicy,
    SubmitStats,
    detect_confirmation,
    refusal,
)
from tests.unit.applying.fakes import FakeBrowser, FakeNotifier, FakePage
from tests.unit.applying.test_driver import PLAN, Clock


def _page(text: str = "", url: str = "https://x.test/form", title: str = "") -> PageSignals:
    return PageSignals(url, title, text)


def test_confirmation_pages_by_their_words_or_their_address_never_a_plain_form() -> None:
    assert detect_confirmation(_page("Thank you for applying. We'll be in touch."))
    assert detect_confirmation(_page("Your application was successfully submitted."))
    # two Ashby wordings that went uncaptured (2026-12-14)
    assert detect_confirmation(_page("Your application has been successfully submitted."))
    assert detect_confirmation(_page("Thank you for submitting your application. We are thrilled."))
    assert detect_confirmation(_page("", "https://jobs.lever.co/acme/123/thanks"))
    assert detect_confirmation(_page("", "https://boards.example/acme/jobs/1/confirmation?x=1"))
    assert not detect_confirmation(_page("Apply for this job. Thank you for your interest."))
    assert not detect_confirmation(_page("", "https://boards.example/acme/jobs/1"))


def test_a_typeset_apostrophe_reads_as_a_straight_one() -> None:
    # Ashby's success box (2026-12-16): "We\u2019ve received your application"
    said = "Success\nThank you for your interest in Acme. We\u2019ve received your application."
    assert detect_confirmation(_page(said))
    check = detect(_page("Please verify you\u2019re human"))
    assert check is not None and check.kind is ChallengeKind.TEXT


def test_workdays_submitted_pop_up_and_task_page_are_a_confirmation() -> None:
    # the candidate home page, as Workday drew it after a submit (DTNA, 2026-12-15)
    popup = (
        "Application Submitted\n\nThank you for submitting your application! Our team looks "
        "forward to reviewing your information.\n\nYou have no more tasks.\nReturn to Home"
    )
    assert detect_confirmation(_page(popup, "https://acme.wd5.myworkdayjobs.com/en-US/Ext/home"))
    assert detect_confirmation(
        _page(
            "Candidate Home", "https://acme.wd5.myworkdayjobs.com/x/jobTasks/completed/application"
        )
    )


def test_workdays_congratulations_title_is_a_confirmation_though_the_address_stays() -> None:
    # Marmon (2026-12-15): the address stayed on the careers page; the title and a pop-up said it
    careers = "https://acme.wd501.myworkdayjobs.com/en-US/Careers?Job_Application_ID=4a32b006"
    assert detect_confirmation(_page("746 JOBS FOUND", careers, "Congratulations"))
    assert not detect_confirmation(_page("746 JOBS FOUND", careers, "Acme Careers"))


def test_a_workday_application_that_went_through_is_seen_even_on_the_sign_in_page() -> None:
    done = "https://acme.wd3.myworkdayjobs.com/en-US/Site/jobTasks/completed/application"
    assert detect_confirmation(_page("", done))
    # the session had timed out: the sign-in page carries the task page in `redirect=`
    login = "https://acme.wd3.myworkdayjobs.com/en-US/Site/login?redirect=%2Fen-US%2FSite%2F"
    assert detect_confirmation(_page("Sign In", login + "jobTasks%2Fcompleted%2Fapplication"))
    # a sign-in page, or the form itself, is not a confirmation
    assert not detect_confirmation(_page("Sign In", login))
    assert not detect_confirmation(
        _page("", "https://acme.wd3.myworkdayjobs.com/en-US/Site/job/X/apply/applyManually")
    )


def test_auto_submit_is_earned_per_ats_and_capped_a_day_with_no_company_limit() -> None:
    policy = SubmitPolicy(clean_needed=20, daily_cap=10)

    def why(clean: int = 20, today: int = 0) -> str | None:
        return refusal(policy, SubmitStats(clean, today), "lever")

    assert why() is None
    assert "19 of 20" in (why(clean=19) or "")
    assert "cap of 10" in (why(today=10) or "")
    assert why(today=9) is None
    assert SubmitPolicy().daily_cap == 120  # six scheduled runs of 20


def test_an_emailed_code_step_is_a_pause_for_me_not_a_robot_check() -> None:
    found = detect(_page("Enter the security code we emailed you to finish."))
    assert found is not None and found.kind is ChallengeKind.CODE


def _spec(tmp_path: Path, submit: bool = True) -> AttemptSpec:
    return AttemptSpec(
        "a", "Acme - Engineer", "file:///f.html", PLAN, tmp_path / "a", submit=submit
    )


def _driver(page: FakePage, clock: Clock, notifier: FakeNotifier | None = None) -> Driver:
    return Driver(
        FakeBrowser(page),
        notifier=notifier,
        policy=HumanCheckPolicy(wait=60.0, poll=5.0),
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )


def test_a_filled_form_is_submitted_once_its_confirmation_page_is_captured(tmp_path: Path) -> None:
    page = FakePage(confirms=True)
    [result] = _driver(page, Clock()).run([_spec(tmp_path)])
    assert result.status is AttemptStatus.SUBMITTED and page.submitted == 1
    assert result.confirmation is not None and result.confirmation.name == "03-confirmation.png"
    assert page.tag == "tah:a"  # the tab carries its attempt, so a later run can find it
    assert page.closed  # a captured confirmation leaves nothing to look at


def test_fill_and_stop_never_presses_submit(tmp_path: Path) -> None:
    page = FakePage(confirms=True)
    [result] = _driver(page, Clock()).run([_spec(tmp_path, submit=False)])
    assert result.status is AttemptStatus.FILLED and page.submitted == 0


def test_a_form_with_a_field_that_did_not_verify_is_not_submitted(tmp_path: Path) -> None:
    page = FakePage(confirms=True, mangled={"#email": "other"})
    [result] = _driver(page, Clock()).run([_spec(tmp_path)])
    assert result.status is AttemptStatus.NEEDS_REVIEW and page.submitted == 0


def test_pressing_submit_that_confirms_nothing_is_not_a_submission(tmp_path: Path) -> None:
    page = FakePage(confirms=False)
    [result] = _driver(page, Clock()).run([_spec(tmp_path)])
    assert result.status is AttemptStatus.NEEDS_REVIEW
    assert result.error == "no confirmation page after Submit" and not page.closed


def test_an_emailed_code_pauses_the_job_for_me_then_the_confirmation_counts(
    tmp_path: Path,
) -> None:
    page = FakePage(confirms=True, code_step=True)
    clock = Clock(humans=lambda n: page.solve() if n == 2 else None)  # I type the code
    notifier = FakeNotifier()
    [result] = _driver(page, clock, notifier).run([_spec(tmp_path)])
    assert result.status is AttemptStatus.SUBMITTED and result.human_checks == 1
    assert notifier.sent and "security_code" in notifier.sent[0][1]


def test_a_button_that_is_not_there_is_a_failed_job_not_a_guess(tmp_path: Path) -> None:
    page = FakePage(confirms=True)
    page.broken_submit = True
    [result] = _driver(page, Clock()).run([_spec(tmp_path)])
    assert result.status is AttemptStatus.FAILED and "LookupError" in (result.error or "")


def test_ashbys_own_success_block_is_a_confirmation_whatever_words_the_employer_put_in_it() -> None:
    words = "Your time is valuable. Thank you for choosing to spend some time embarking on this."
    page = PageSignals("https://jobs.ashbyhq.com/acme/1/application", "Engineer @ acme", words)
    assert not detect_confirmation(page)  # the employer's words alone say nothing we can match
    assert detect_confirmation(replace(page, success=True))  # ... Ashby's success block does
