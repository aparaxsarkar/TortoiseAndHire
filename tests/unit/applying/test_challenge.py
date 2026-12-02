"""Noticing a human check (roadmap 3.2): visible frames and phrases that ask something -
and not the invisible reCAPTCHA or its footer line, which most forms carry."""

from __future__ import annotations

import pytest

from app.applying import ChallengeKind, FrameInfo, PageSignals, detect

ANCHOR = "https://www.google.com/recaptcha/api2/anchor?ar=1&k=KEY&size={size}&hl=en"
BFRAME = "https://www.google.com/recaptcha/api2/bframe?hl=en&k=KEY"


def _page(*, title: str = "Apply", text: str = "Apply for this job", frames=()) -> PageSignals:
    return PageSignals("https://boards.example/job", title, text, tuple(frames))


def test_a_plain_form_has_no_check() -> None:
    assert detect(_page()) is None


def test_the_invisible_recaptcha_badge_and_hidden_challenge_frame_are_not_a_check() -> None:
    frames = [FrameInfo(ANCHOR.format(size="invisible"), True), FrameInfo(BFRAME, False)]
    assert detect(_page(frames=frames)) is None


def test_the_invisible_badge_alone_is_never_a_check_even_when_visible() -> None:
    assert detect(_page(frames=[FrameInfo(ANCHOR.format(size="invisible"), True)])) is None


def test_the_footer_line_about_recaptcha_is_not_a_check() -> None:
    text = (
        "Apply. This site is protected by reCAPTCHA and the Google Privacy Policy and Terms apply."
    )
    assert detect(_page(text=text)) is None


@pytest.mark.parametrize(
    ("url", "kind"),
    [
        (BFRAME, ChallengeKind.RECAPTCHA),
        (ANCHOR.format(size="normal"), ChallengeKind.RECAPTCHA),
        (
            "https://newassets.hcaptcha.com/captcha/v1/abc/static/hcaptcha.html",
            ChallengeKind.HCAPTCHA,
        ),
        ("https://challenges.cloudflare.com/cdn-cgi/challenge-platform/x", ChallengeKind.TURNSTILE),
        ("https://client-api.arkoselabs.com/fc/gc/", ChallengeKind.ARKOSE),
        ("https://geo.captcha-delivery.com/captcha/?initialCid=x", ChallengeKind.DATADOME),
    ],
)
def test_a_visible_challenge_frame_is_a_check(url: str, kind: ChallengeKind) -> None:
    found = detect(_page(frames=[FrameInfo(url, True)]))
    assert found is not None and found.kind is kind


def test_the_same_frame_hidden_is_not_a_check() -> None:
    assert detect(_page(frames=[FrameInfo(BFRAME, False)])) is None


@pytest.mark.parametrize(
    "text",
    [
        "Please verify you are human to continue",
        "Verifying you are human. This may take a few seconds.",
        "Are you a robot?",
        "We have detected unusual traffic from your network",
        "Press and hold the button",
    ],
)
def test_a_page_that_asks_in_words_is_a_check(text: str) -> None:
    found = detect(_page(text=text))
    assert found is not None and found.kind is ChallengeKind.TEXT


def test_an_interstitial_is_a_check() -> None:
    found = detect(_page(title="Just a moment...", text="Checking your browser. Verification..."))
    assert found is not None and found.kind is ChallengeKind.INTERSTITIAL


def test_a_title_alone_is_not_enough_for_an_interstitial() -> None:
    assert detect(_page(title="Just a moment of your time", text="Careers at Acme")) is None


def test_a_check_carries_a_kind_not_page_text() -> None:
    found = detect(_page(text="Verify you are human " + "x" * 50))
    assert found is not None
    assert "xxxx" not in repr(found)
    assert "xxxx" not in repr(_page(text="xxxx"))  # PageSignals keeps its text out of repr too
