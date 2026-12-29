"""What each application question is (roadmap 2.6). Labels are real employers' wording."""

from __future__ import annotations

import pytest

from app.drafting.questions import Kind, classify, in_its_box, to_draft
from app.schemas.forms import FormQuestion

TEXT = ("input_text",)
AREA = ("textarea",)
SELECT = ("multi_value_single_select",)
FILE = ("input_file",)


def _q(
    label: str, types: tuple[str, ...] = AREA, *, required: bool = True, **kw: str
) -> FormQuestion:
    return FormQuestion(
        key=f"k-{label[:20]}", label=label, required=required, field_types=types, **kw
    )


@pytest.mark.parametrize(
    ("label", "types", "kind"),
    [
        # Open questions: drafted.
        ("Why Anthropic?", AREA, Kind.ESSAY),
        ("What makes you uniquely qualified for this role at CMT?", AREA, Kind.ESSAY),
        (
            "Tell us about a project where you used NLP, large language models, or RAG.",
            AREA,
            Kind.ESSAY,
        ),
        (
            "Describe a time you worked with clinicians or other non-technical experts.",
            AREA,
            Kind.ESSAY,
        ),
        (
            "In your own words, what do you want to get out of the Internship Program?",
            AREA,
            Kind.ESSAY,
        ),
        ("How have you incorporated AI tools into your day-to-day work?", AREA, Kind.ESSAY),
        ("Second example:", AREA, Kind.ESSAY),
        (
            "We look for evidence of exceptional ability. Please provide us with 3-4 examples.",
            AREA,
            Kind.ESSAY,
        ),
        (
            "Please provide a brief summary of why you are interested in working for us",
            AREA,
            Kind.ESSAY,
        ),
        ("In 1–2 sentences, what makes you a fit for this role?", TEXT, Kind.ESSAY),
        ("A textarea nothing else recognises", AREA, Kind.ESSAY),
        # Facts the profile holds: filled in Phase 3, never drafted.
        ("First Name", TEXT, Kind.PROFILE),
        ("LinkedIn Profile", TEXT, Kind.PROFILE),
        ("How did you hear about this job?", TEXT, Kind.PROFILE),
        (
            "How did you hear about this position? If referred, who referred you?",
            AREA,
            Kind.PROFILE,
        ),
        ("Please share your full address including city, state and zip code:", TEXT, Kind.PROFILE),
        ("What is your expected graduation month and year?", TEXT, Kind.PROFILE),
        ("What are your salary expectations? Please state a range.", TEXT, Kind.PROFILE),
        ("GPA (Undergraduate)", TEXT, Kind.PROFILE),
        # Eligibility, legal and demographic: verbatim from the profile or review.
        ("Are you legally authorized to work in the United States?", SELECT, Kind.ELIGIBILITY),
        ("Will you now or in the future require visa sponsorship?", AREA, Kind.ELIGIBILITY),
        ("Which categories describe you? Select all that apply to you:", SELECT, Kind.ELIGIBILITY),
        ("Do you consider yourself a member of the LGBTQIA+ community?", SELECT, Kind.ELIGIBILITY),
        (
            "Do you consider yourself a member of the Lesbian, Gay or Bisexual (LGB) community?",
            SELECT,
            Kind.ELIGIBILITY,
        ),
        (
            "If working in the US, will you now, or in the future, require sponsorship?",
            TEXT,
            Kind.ELIGIBILITY,
        ),
        (
            "Have you executed any agreement with your current or prior employer?",
            AREA,
            Kind.ELIGIBILITY,
        ),
        ("Are you named in any pending investment-related civil action?", AREA, Kind.ELIGIBILITY),
        ("Active Security Clearance(s)", SELECT, Kind.ELIGIBILITY),
        # Human checks and attestations: always the user's own.
        (
            "To help us prevent automated job applications, solve for X: 1 + X = 3",
            TEXT,
            Kind.HUMAN_CHECK,
        ),
        # Everything else.
        ("Resume/CV", FILE + AREA, Kind.FILE),
        ("Transcript", FILE, Kind.FILE),
        ("Cover Letter", FILE + AREA, Kind.COVER_LETTER),
        ("Please specify", TEXT, Kind.FOLLOW_UP),
        ("If other, please specify how you heard about us", TEXT, Kind.FOLLOW_UP),
        ("If so, what are the dates?", TEXT, Kind.FOLLOW_UP),
        ("If yes, please explain", AREA, Kind.FOLLOW_UP),
        # more about an option picked above is a follow-up, not an essay
        ("Please share additional detail for each option you selected above", AREA, Kind.FOLLOW_UP),
        ("Please provide additional detail if appropriate.", AREA, Kind.FOLLOW_UP),
        # ... but an essay that merely starts with "If" or mentions the resume is still an essay
        ("If Acme didn't exist, what kind of work would you do?", AREA, Kind.ESSAY),
        ("Tell us one thing that's not on your resume that you're proud of", AREA, Kind.ESSAY),
        ("Which office would you prefer?", SELECT, Kind.CHOICE),
        ("Additional Information", AREA, Kind.NOTE),
        ("Any additional information you would like to share:", AREA, Kind.NOTE),
        ("Is there anything else you'd like us to know? (optional)", AREA, Kind.NOTE),
        ("Twitter", TEXT, Kind.OTHER),
    ],
)
def test_kinds(label: str, types: tuple[str, ...], kind: Kind) -> None:
    assert classify(_q(label, types)).kind is kind


def test_length_limits_come_from_the_label_or_the_help_text() -> None:
    assert classify(_q("In your own words, why us? (150 words max)")).max_words == 150
    assert classify(_q("Why us?", description="Answer in 100-200 words.")).max_words == 200
    assert classify(_q("Why us?", description="Max 500 characters")).max_chars == 500
    assert classify(_q("Why us?")).max_words is None


def test_what_is_drafted() -> None:
    form = [
        _q("First Name", TEXT),
        _q("Why Acme?"),
        _q("Cover Letter", FILE + AREA, required=False),
        _q("Are you legally authorized to work in the United States?", SELECT),
        _q("What will you bring to Acme?", required=False),
    ]
    assert [c.question.label for c in to_draft(form)] == [
        "Why Acme?",
        "What will you bring to Acme?",
    ]
    # a cover letter is never drafted here, required or not: the cover pipeline writes them
    required_letter = [_q("Cover Letter", FILE + AREA, required=True)]
    assert to_draft(required_letter) == []


def test_a_greenhouse_single_line_box_takes_255_characters() -> None:
    line = classify(_q("Tell us more", TEXT))
    assert in_its_box(line, "greenhouse").max_chars == 255
    assert in_its_box(line, "lever").max_chars is None  # no limit known there
    assert in_its_box(classify(_q("Tell us more", AREA)), "greenhouse").max_chars is None
    shorter = classify(_q("Tell us more (100 characters)", TEXT))
    assert in_its_box(shorter, "greenhouse").max_chars == 100
