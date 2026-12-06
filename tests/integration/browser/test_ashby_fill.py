"""An Ashby form filled in a real Chrome (roadmap 3.5), on a made-up Ashby-shaped page.

The page copies what matters about Ashby's hosted forms: every question in a block labelled
with its input's id, Yes / No answered with two buttons (`aria-pressed`), dropdowns whose
list opens from an arrow, a place search, a typed date box, ticks that are picked by their
labels, and an Education History of repeatable entries (a school search whose results show a
name, a country and a site; a degree, a field, four dropdowns, "still a student") with an
"add" button. Everything here is made up.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.applying import AttemptStatus
from app.browser import ChromeLauncher, PlaywrightBrowser
from app.browser.fixture_server import FixtureServer
from app.drafting.questions import classify
from app.models import AnswerDraft, ApplicationForm, ApplyAttempt, Source, SourcePosting
from app.profile import LoadedProfile
from app.profile.model import Profile
from app.services import autoapply, filling
from app.services.apply import ApplyService
from app.services.autoapply import AutoApplyService
from app.services.drafting import stored_question
from app.services.filling import FillService
from app.sources.ashby import parse_form
from tests.integration.browser.test_fixture_attempt import chrome as chrome  # noqa: F401
from tests.integration.conftest import SessionFactory
from tests.integration.services.test_drafting_service import _seed
from tests.unit.fillers.test_mapper import ME

pytestmark = pytest.mark.browser

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "forms"
ESSAY = "u-essay"


def _entry(path: str, kind: str, title: str, **field: Any) -> dict[str, Any]:
    return {
        "field": {"path": path, "title": title, "type": kind, **field},
        "isRequired": True,
        "descriptionHtml": None,
        "isHidden": None,
    }


def _options(*labels: str) -> list[dict[str, str]]:
    return [{"label": label, "value": label} for label in labels]


API_FORM = {
    "data": {
        "jobPosting": {
            "applicationForm": {
                "sections": [
                    {
                        "fieldEntries": [
                            _entry("_systemfield_name", "String", "Legal Name"),
                            _entry("_systemfield_email", "Email", "Email"),
                            _entry("u-phone", "Phone", "Phone Number"),
                            _entry("_systemfield_resume", "File", "Resume"),
                            _entry(
                                "_systemfield_location",
                                "Location",
                                "Where are you currently located?",
                            ),
                            _entry("u-date", "Date", "When can you start?"),
                            _entry("u-auth", "Boolean", "Are you authorized to work in the US?"),
                            _entry(
                                "u-field",
                                "ValueSelect",
                                "Field of study",
                                selectableValues=_options("STEM (Science, Technology)", "Other"),
                            ),
                            _entry(
                                "u-langs",
                                "MultiValueSelect",
                                "Which languages have you used?",
                                selectableValues=_options("Python", "Rust", "Go"),
                            ),
                            _entry("u-essay", "LongText", "Why us?"),
                            _entry(
                                "_systemfield_education_history", "EducationHistory", "Education"
                            ),
                        ]
                    }
                ]
            }
        }
    }
}


def _loaded(tmp_path: Path) -> LoadedProfile:
    (tmp_path / "r").mkdir(exist_ok=True)
    for name in ("sde", "ml", "cv", "re", "m"):
        (tmp_path / "r" / f"{name}.pdf").write_bytes(b"%PDF-1.4")
    me = {
        **ME,
        "work_authorization": {**ME["work_authorization"], "status_note": "On OPT from spring."},
        "eeo": {**ME["eeo"], "age": 24},
        "standing_answers": [
            {"matches": "field of study", "answer": "STEM"},
            {"matches": "languages have you used", "answer": "Python; Go"},
        ],
        "education": [
            *ME["education"],
            {
                "school": "Far Away Institute",
                "school_dropdown_labels": ["Far Away Institute", "Example State Tech"],
                "degree": "Bachelor of Technology",
                "major": "Mathematics",
                "start": "2018-08",
                "end": "2022-05",
            },
        ],
    }
    return LoadedProfile(Profile.model_validate(me), tmp_path, (), ())


def _stored_job(session: Session, url: str) -> uuid.UUID:
    job = _seed(session, ats="greenhouse", token="acme")
    source = Source(slug="ashby", display_name="Ashby")
    session.add(source)
    session.flush()
    session.add(
        ApplicationForm(
            job_id=job,
            ats="ashby",
            questions=[stored_question(classify(q)) for q in parse_form(API_FORM)],
            classifier_version="v",
        )
    )
    session.execute(
        update(SourcePosting)
        .where(SourcePosting.job_id == job)
        .values(source_id=source.id, raw_payload={"_board": "acme", "applyUrl": url})
    )
    session.add(
        AnswerDraft(
            job_id=job,
            question_key=ESSAY,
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


def test_an_ashby_form_is_filled_and_read_back(
    db_session: Session,
    session_factory: SessionFactory,
    chrome: ChromeLauncher,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(filling, "ASHBY_RESUME_SETTLE", 0.0)
    monkeypatch.setattr(autoapply, "ASHBY_HOSTS", ("127.0.0.1",))
    with FixtureServer(FIXTURES) as server:
        job = _stored_job(db_session, server.url("ashby_like.html"))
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
            run = service.run(ats="ashby", job_id=job)
            assert len(run.attempts) == 1, run
            _, result = run.attempts[0]
            bad = [(a.key, a.problem) for a in result.fields if not a.verified]
            assert result.error is None and not bad, bad
            assert result.status is AttemptStatus.FILLED
            kinds = {a.kind for a in result.fields}
            assert {"text", "phone", "file", "pick", "picks", "date", "autocomplete"} <= kinds
            [page] = [
                p for ctx in browser._browser.contexts for p in ctx.pages if "ashby_like" in p.url
            ]
            assert page.input_value("#_systemfield_name") == "Ada Lovelace-Fixture"
            assert page.input_value("#u-phone") == "555 010 7777"
            assert page.input_value("input[role=combobox] >> nth=0").startswith(
                "Testville, New Jersey"
            )
            assert page.input_value("input.ashby-application-form-input-date") == "05/17/2027"
            assert page.locator("button[aria-pressed=true]").inner_text() == "Yes"
            assert page.input_value("input[role=combobox] >> nth=1").startswith("STEM")
            ticked = page.locator("#langs input:checked")
            assert [ticked.nth(i).get_attribute("id") for i in range(ticked.count())] == [
                "lang-0",
                "lang-2",
            ]
            assert page.input_value("#u-essay").startswith("I debugged")
            # a question the stored form never had, shown by the page after "Yes": answered
            assert page.input_value("#u-followup") == "On OPT from spring."
            assert "u-followup" in {a.key for a in result.fields}
            # a survey question (a plain label in a fieldset, not a titled entry): answered too
            assert page.locator("#u-age-0").is_checked() and "u-age" in {
                a.key for a in result.fields
            }
            assert page.locator("#resume-name").inner_text() == "sde.pdf"
            # education: the first school is picked from the search by its first line; the
            # second is found by its second name, and added with the page's own button
            entries = page.locator(".ashby-application-form-input-education-entry")
            assert entries.count() == 2
            first, second = entries.nth(0), entries.nth(1)
            assert first.locator("input[role=combobox]").input_value() == (
                "Example State University"
            )
            assert first.locator('[id$="-degree"]').input_value() == "Bachelor of Science"
            assert first.locator('[id$="-isCurrent"]').is_checked()  # still studying
            assert first.locator("select").nth(0).input_value() == "September"
            assert first.locator("select").nth(1).input_value() == "2024"
            assert second.locator("input[role=combobox]").input_value() == "Example State Tech"
            assert second.locator('[id$="-major"]').input_value() == "Mathematics"
            assert not second.locator('[id$="-isCurrent"]').is_checked()
            assert second.locator("select").nth(3).input_value() == "2022"
            page.close()
    row = db_session.scalars(select(ApplyAttempt).where(ApplyAttempt.job_id == job)).one()
    assert row.status == "filled" and row.ats == "ashby"
    assert "Lovelace-Fixture" not in str(row.fields)
