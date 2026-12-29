"""Is a human check on this page? (roadmap 3.2)

A human check - a CAPTCHA, a "verify you are human" box, an interstitial - is a limit the
pipeline never crosses (ADR-0014 §4): it does not solve one, click through one or dodge one.
All it does is *notice* one, so the job can wait for me and the worker can carry on with others.

`detect` is a pure function of what the browser reports about a page (`PageSignals`):
its title, the first part of its visible text, and its frames with whether each is on
screen. Two things look like a check but aren't, and must not stop a job:

- **The invisible reCAPTCHA** that most Greenhouse and Ashby forms load. Its badge frame
  (`size=invisible`) and its challenge frame (`bframe`) sit in the page, hidden, the whole
  time; only a frame that is *visible* means a person is being asked something.
- **The footer line** "This site is protected by reCAPTCHA and the Google Privacy Policy".
  Bare "captcha" in the text is therefore not a signal; only phrases that ask something are.

Nothing here reads or keeps the page text beyond matching it: a `Challenge` carries a kind,
never text, so it is safe to log.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class ChallengeKind(StrEnum):
    RECAPTCHA = "recaptcha"
    HCAPTCHA = "hcaptcha"
    TURNSTILE = "turnstile"  # Cloudflare's widget
    ARKOSE = "arkose"
    DATADOME = "datadome"
    INTERSTITIAL = "interstitial"  # a "checking your browser" / "just a moment" page
    TEXT = "text"  # the page asks "verify you are human" in words
    CODE = "security_code"  # the application asks for a code it emailed (Greenhouse, at Submit)


@dataclass(frozen=True)
class FrameInfo:
    url: str
    visible: bool  # on screen: non-empty box, not hidden, not transparent, not off-page


@dataclass(frozen=True)
class PageSignals:
    url: str
    title: str
    text: str = field(default="", repr=False)  # the start of the page's visible text
    frames: tuple[FrameInfo, ...] = ()
    # the page shows the ATS's own "application received" block (Ashby's success container),
    # whatever words the employer put in it
    success: bool = False


@dataclass(frozen=True)
class Challenge:
    kind: ChallengeKind


# (substring of the frame's URL, kind). A *visible* frame from one of these is a check.
_FRAME_HOSTS: tuple[tuple[str, ChallengeKind], ...] = (
    ("google.com/recaptcha/", ChallengeKind.RECAPTCHA),
    ("recaptcha.net/recaptcha/", ChallengeKind.RECAPTCHA),
    ("hcaptcha.com/captcha", ChallengeKind.HCAPTCHA),
    ("challenges.cloudflare.com/", ChallengeKind.TURNSTILE),
    ("arkoselabs.com/", ChallengeKind.ARKOSE),
    ("funcaptcha.com/", ChallengeKind.ARKOSE),
    ("captcha-delivery.com/", ChallengeKind.DATADOME),
)

# Phrases that ask a person something. Lower case; matched against the title and the text.
_ASKS = (
    "verify you are human",
    "verify you're human",
    "verify that you are human",
    "verifying you are human",
    "confirm you are human",
    "confirm you're human",
    "prove you are human",
    "prove you're human",
    "are you a robot",
    "i'm not a robot",
    "i am not a robot",
    "unusual traffic from your",
    "press and hold",
    "complete the security check",
    "checking if the site connection is secure",
    "checking your browser before",
    "please complete the captcha",
    "solve the captcha",
)
# the emailed code that some ATSs ask for once Submit is pressed: not a check on whether I am
# human; the driver reads the code from the mailbox when it has one (mail.py), else it is mine
_CODE_ASKS = (
    "enter the security code",
    "security code was sent",
    "security code has been sent",
    "paste in the code",
    "enter the verification code",
    "verification code we sent",
    "verification code was sent",
    "-character code",  # Greenhouse: "enter the 8-character code ..."
)

_INTERSTITIAL_TITLES = ("just a moment", "attention required", "one more step")


def _frame_kind(frame: FrameInfo) -> ChallengeKind | None:
    if not frame.visible:
        return None
    url = frame.url.lower()
    for needle, kind in _FRAME_HOSTS:
        if needle in url:
            if kind is ChallengeKind.RECAPTCHA and "size=invisible" in url:
                return None  # the badge: always there, asks nothing
            return kind
    return None


def plain(text: str) -> str:
    """Page words as the phrase lists write them: lower case, and a typeset apostrophe as the
    straight one (Ashby's "We\u2019ve received your application" was not seen, 2026-12-16)."""
    return text.lower().replace("\u2019", "'")


def detect(signals: PageSignals) -> Challenge | None:
    """The human check on this page, if there is one."""
    for frame in signals.frames:
        kind = _frame_kind(frame)
        if kind is not None:
            return Challenge(kind)
    title = plain(signals.title).strip()
    text = plain(signals.text)
    if any(title.startswith(t) for t in _INTERSTITIAL_TITLES) and (
        "verif" in text or "human" in text or "security" in text or "browser" in text
    ):
        return Challenge(ChallengeKind.INTERSTITIAL)
    if any(phrase in title or phrase in text for phrase in _ASKS):
        return Challenge(ChallengeKind.TEXT)
    if any(phrase in text for phrase in _CODE_ASKS):
        return Challenge(ChallengeKind.CODE)
    return None
