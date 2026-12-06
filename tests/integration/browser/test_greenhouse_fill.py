"""A Greenhouse form filled in a real Chrome (roadmap 3.4), on a made-up Greenhouse-shaped page.

The page copies what matters about Greenhouse's job-board forms: inputs addressed by id,
dropdowns that are custom widgets (a chosen value shown beside the input, options drawn when
the box is clicked, a city search that offers options only after key presses), a phone box
that reformats what is typed, a hidden file input, and standard fields (city, gender, veteran
status ...) the posting's own question list never mentions. Everything here is made up.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from playwright.sync_api import Page
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.applying import AttemptStatus
from app.applying.fill import fill_form
from app.applying.types import PlanField, verify
from app.browser import ChromeLauncher, PlaywrightBrowser
from app.browser.fixture_server import FixtureServer
from app.drafting.questions import classify
from app.models import AnswerDraft, ApplicationForm, ApplyAttempt, SourcePosting
from app.profile import LoadedProfile
from app.profile.model import Profile
from app.services import autoapply, filling
from app.services.apply import ApplyService
from app.services.autoapply import AutoApplyService
from app.services.drafting import stored_question
from app.services.filling import FillService
from app.sources.greenhouse import parse_form
from tests.integration.browser.test_fixture_attempt import chrome as chrome  # noqa: F401
from tests.integration.conftest import SessionFactory
from tests.integration.services.test_drafting_service import _seed
from tests.unit.fillers.test_mapper import ME

pytestmark = pytest.mark.browser

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "forms"
ESSAY_KEY = "question_2"
SHOWN = "el => el.closest('.select__control').querySelector('.select__single-value').innerText"


def _shown(page: Page, selector: str) -> str:
    """The value a custom dropdown displays beside its input."""
    return str(page.locator(selector).evaluate(SHOWN))


def _text(name: str, label: str, *, required: bool = False) -> dict[str, object]:
    return {"label": label, "required": required, "fields": [{"name": name, "type": "input_text"}]}


API_FORM = {
    "questions": [
        _text("first_name", "First Name", required=True),
        _text("last_name", "Last Name", required=True),
        _text("preferred_name", "Preferred First Name"),
        _text("email", "Email", required=True),
        _text("phone", "Phone", required=True),
        {
            "label": "Resume/CV",
            "required": True,
            "fields": [
                {"name": "resume", "type": "input_file"},
                {"name": "resume_text", "type": "textarea"},
            ],
        },
        {
            "label": "Are you legally authorized to work in the United States?",
            "required": True,
            "fields": [
                {
                    "name": "question_1",
                    "type": "multi_value_single_select",
                    "values": [{"label": "Yes", "value": 1}, {"label": "No", "value": 0}],
                }
            ],
        },
        {
            "label": "What is the hardest technical challenge you've faced?",
            "required": True,
            "fields": [{"name": ESSAY_KEY, "type": "textarea"}],
        },
        {
            "label": "Which languages have you used? (select all that apply)",
            "required": False,
            "fields": [
                {
                    "name": "question_3[]",
                    "type": "multi_value_multi_select",
                    "values": [
                        {"label": n, "value": i} for i, n in enumerate(["Python", "Rust", "Go"])
                    ],
                }
            ],
        },
        {
            "label": "How did you hear about this job?",
            "required": True,
            "fields": [
                {
                    "name": "question_4[]",
                    "type": "multi_value_multi_select",
                    "values": [
                        {"label": n, "value": i}
                        for i, n in enumerate(["Employee Referral", "LinkedIn", "Other"])
                    ],
                }
            ],
        },
    ]
}


def _loaded(tmp_path: Path) -> LoadedProfile:
    (tmp_path / "r").mkdir(exist_ok=True)
    for name in ("sde", "ml", "cv", "re", "m"):
        (tmp_path / "r" / f"{name}.pdf").write_bytes(b"%PDF-1.4")
    me = {
        **ME,
        "standing_answers": [{"matches": "languages have you used", "answer": "Python; Go"}],
        "experience": [
            *ME["experience"],
            {
                "company": "Hooli",
                "title": "Research Assistant",
                "start": "2023-01",
                "end": "2023-12",
            },
            {"company": "Pied Piper", "title": "Analyst", "start": "2021-06", "end": "2022-08-31"},
        ],
        "education": [
            *ME["education"],
            {
                "school": "Far Away Institute",
                "school_dropdown_labels": ["Far Away Institute"],
                "school_if_none": "Other",
                "degree": "Bachelor of Technology",
                "degree_dropdown_labels": ["Bachelor's Degree"],
                "major": "Mathematics",
                "start": "2018-08",
                "end": "2022-05",
            },
        ],
    }
    return LoadedProfile(Profile.model_validate(me), tmp_path, (), ())


def _stored_job(session: Session, url: str) -> uuid.UUID:
    job = _seed(session, ats="greenhouse", token="acme")
    session.add(
        ApplicationForm(
            job_id=job,
            ats="greenhouse",
            questions=[stored_question(classify(q)) for q in parse_form(API_FORM)],
            classifier_version="v",
        )
    )
    session.execute(
        update(SourcePosting)
        .where(SourcePosting.job_id == job)
        .values(raw_payload={"_board_token": "acme", "absolute_url": url})
    )
    session.add(
        AnswerDraft(
            job_id=job,
            question_key=ESSAY_KEY,
            label="x",
            kind="essay",
            required=True,
            answer="I debugged a flaky Python service.",
            status="ok",
            details={},
            resume_key="sde",
            draft_version="v",
        )
    )
    session.flush()
    return job


def test_a_greenhouse_form_is_filled_through_its_custom_widgets_and_read_back(
    db_session: Session,
    session_factory: SessionFactory,
    chrome: ChromeLauncher,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(filling, "GREENHOUSE_RESUME_SETTLE", 0.0)
    monkeypatch.setattr(autoapply, "GREENHOUSE_HOSTS", ("127.0.0.1",))
    with FixtureServer(FIXTURES) as server:
        job = _stored_job(db_session, server.url("greenhouse_board_like.html"))
        browser = PlaywrightBrowser.connect(chrome.endpoint)
        apply = ApplyService(
            lambda: browser,
            private_dir=tmp_path / "private",
            session_factory=session_factory,
            leave_open=True,
        )
        service = AutoApplyService(
            FillService(_loaded(tmp_path), session_factory=session_factory),
            apply,
            session_factory=session_factory,
        )
        with browser:
            run = service.run(ats="greenhouse", job_id=job)
            assert len(run.attempts) == 1, run
            _, result = run.attempts[0]
            bad = [(a.key, a.problem) for a in result.fields if not a.verified]
            assert result.error is None and not bad, bad
            assert result.status is AttemptStatus.FILLED
            kinds = {a.kind for a in result.fields}
            assert {"text", "phone", "file", "combobox", "comboboxes", "textarea"} <= kinds
            [page] = [
                p
                for ctx in browser._browser.contexts
                for p in ctx.pages
                if "greenhouse_board" in p.url
            ]
            assert page.input_value("#first_name") == "Ada"
            assert page.input_value("#phone") == "+1 555-010-7777"
            assert _shown(page, "#question_1") == "Yes"
            assert page.locator(".select__multi-value__label").all_inner_texts() == ["Python", "Go"]
            # "how did you hear" drawn as ticks: LinkedIn, and only LinkedIn
            ticked = page.locator('[id="question_4[]"] input:checked')
            assert ticked.count() == 1 and ticked.first.get_attribute("value") == "2"
            # the standard extras the page has were filled, from the profile
            city = _shown(page, "#candidate-location")
            assert city == "Testville, New Jersey, United States"
            assert _shown(page, "#gender") == "Female"
            assert _shown(page, "#veteran_status") == "I am not a protected veteran"
            assert page.input_value("#question_2").startswith("I debugged")
            # employment and education: the first entries, from the profile
            assert page.input_value("#company-name-0") == "Initech"
            assert page.input_value("#title-0") == "Software Intern"
            assert page.locator("#current-role-0_1").is_checked()
            assert _shown(page, "#school--0") == "Example State University - New Brunswick"
            assert _shown(page, "#degree--0") == "Bachelor's Degree"
            assert _shown(page, "#discipline--0") == "Computer Science"
            assert (_shown(page, "#start-month--0"), page.input_value("#start-year--0")) == (
                "September",
                "2024",
            )
            assert _shown(page, "#end-month--0") == "May"
            # the other jobs and the second school are added with "add another", in order
            assert page.input_value("#company-name-1") == "Hooli"
            assert (_shown(page, "#start-date-month-1"), _shown(page, "#end-date-month-1")) == (
                "January",
                "December",
            )
            assert page.input_value("#end-date-year-1") == "2023"
            assert not page.locator("#current-role-1_1").is_checked()
            assert page.input_value("#company-name-2") == "Pied Piper"
            assert page.input_value("#start-date-year-2") == "2021"
            assert page.locator("#company-name-3").count() == 0  # only the three I have
            # a school the list doesn't have is the list's "Other"
            assert _shown(page, "#school--1") == "Other"
            assert _shown(page, "#degree--1") == "Bachelor's Degree"
            assert _shown(page, "#discipline--1") == "Mathematics"
            assert (_shown(page, "#start-month--1"), page.input_value("#end-year--1")) == (
                "August",
                "2022",
            )
            assert page.locator("#school--2").count() == 0  # the two most recent only
            # the resume input was replaced by a chip with the file's name once attached
            assert page.locator(".file-upload__filename p").inner_text() == "sde.pdf"
            page.close()
    row = db_session.scalars(select(ApplyAttempt).where(ApplyAttempt.job_id == job)).one()
    assert row.status == "filled" and row.ats == "greenhouse"
    assert "Lovelace-Fixture" not in str(row.fields) and "5550107777" not in str(row.fields)


def test_a_school_is_searched_by_each_of_its_names_before_other(
    chrome: ChromeLauncher,  # noqa: F811
) -> None:
    """The first name finds nothing, the second neither, the third is on the list; with no
    name on the list the answer is the list's "Other"."""
    with FixtureServer(FIXTURES) as server:
        browser = PlaywrightBrowser.connect(chrome.endpoint)
        try:
            for names, shown in (
                (("Nowhere College", "Far Away Univ", "Example State University - New Brunswick"),
                 "Example State University - New Brunswick"),
                (("Nowhere College", "Far Away Univ"), "Other"),
            ):  # fmt: skip
                page = browser.new_page()
                page.goto(server.url("greenhouse_board_like.html"))
                field = PlanField(
                    "school--0", "School", '[id="school--0"]', "combobox", "profile:x", names[0],
                    alternatives=(*names[1:], "Other"), search=names[0],
                    searches=tuple(n.split(" - ")[0] for n in names[1:]), fallback="Other",
                )  # fmt: skip
                [audit] = fill_form(page, [field])
                assert audit.verified, audit.problem
                assert _shown(page._page, "#school--0") == shown
                page.close()
        finally:
            browser.close()


def test_each_file_box_reads_back_its_own_chip(
    chrome: ChromeLauncher,  # noqa: F811
    tmp_path: Path,
) -> None:
    """A form shows one chip per attached file. The cover letter's read-back must be the cover
    letter's chip, not the resume's (it read the first chip, and the letter looked unattached)."""
    resume, letter = tmp_path / "Ada Resume SDE.pdf", tmp_path / "Ada Cover Letter.pdf"
    for f in (resume, letter):
        f.write_bytes(b"%PDF-1.4")
    plans = [
        PlanField("resume", "Resume", '[id="resume"]', "file", "resume:chosen", str(resume)),
        PlanField("cover_letter", "Cover Letter", '[id="cover_letter"]', "file", "cover:letter",
                  str(letter)),
    ]  # fmt: skip
    with FixtureServer(FIXTURES) as server, PlaywrightBrowser.connect(chrome.endpoint) as browser:
        page = browser.new_page()
        try:
            page.goto(server.url("greenhouse_two_files.html"))
            page.fill(plans[0])  # only the resume is attached so far
            # the letter's name is not on the page yet: not found - never the resume's chip
            assert page.read_back(plans[1]) is None
            page.fill(plans[1])
            assert [page.read_back(p) for p in plans] == [
                "Ada Resume SDE.pdf",
                "Ada Cover Letter.pdf",
            ]
            assert all(verify(p, page.read_back(p)) for p in plans)
        finally:
            page.close()
