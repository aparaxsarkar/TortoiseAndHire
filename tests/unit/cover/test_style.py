"""The cover letter check (roadmap 3.9): a plain, specific letter passes; the usual tells are
caught, each with an instruction the model can follow. Every company, person and fact is made up."""

from __future__ import annotations

import dataclasses

import pytest

from app.cover.letter import Header, Letter, render_html, render_text
from app.cover.style import lint

COMPANY = "Acme Robotics"
POSTING = "We run a fleet of warehouse robots and need engineers who write Python and C++ on Linux."

P1 = (
    "Acme Robotics runs its warehouse fleet from a single scheduling service, and your "
    "engineering post about moving that service off a nightly cron job is what made me apply. "
    "I have spent the last year building software that has to keep working when something "
    "upstream breaks. That is the work I want to do every day."
)
P2 = (
    "At Initech I wrote a Python service that three teams used to schedule their nightly data "
    "jobs. When a job failed halfway, the old setup started again from zero, so I added "
    "checkpoints and retries and brought the average rerun from forty minutes down to six. For "
    "a graduate course I wrote a route planner in C++ for a grid of simulated robots, which "
    "taught me to treat collisions as the normal case. Python, Linux and some C++ are what you "
    "ask for, and that is the stack I work in."
)
P3 = (
    "Thank you for your time. I hope to hear from you soon, and I would be glad to talk about "
    "the role whenever it suits your team."
)
GOOD = Letter("Dear Acme Robotics Hiring Team,", (P1, P2, P3))


def _lint(letter: Letter) -> list[str]:
    return lint(letter, company=COMPANY, posting=POSTING)


def _with(paragraph: int, text: str) -> Letter:
    parts = list(GOOD.paragraphs)
    parts[paragraph] = text
    return dataclasses.replace(GOOD, paragraphs=(parts[0], parts[1], parts[2]))


def test_a_plain_specific_letter_passes() -> None:
    assert _lint(GOOD) == []


def test_a_stock_filled_letter_is_caught_on_every_count() -> None:
    bad = Letter(
        "Hello there",
        (
            "I am writing to express my passion for Acme. I'm thrilled — truly — to leverage my "
            "skill set in a fast-paced environment!",
            "Not only do I have a proven track record, but I also delve into robust, seamless, "
            "cutting-edge solutions, innovative frameworks, and scalable systems and tools.",
            "I would be honored to discuss how I can contribute. Thanks!",
        ),
    )
    problems = " ".join(_lint(bad))
    for expected in (
        "dashes",  # the long dash
        "'not just X but Y'",
        "contractions",
        "exclamation",
        "passion",
        "leverage",
        "delve",
        "must name Acme Robotics",
        "greeting",
    ):
        assert expected in problems, expected


def test_a_stock_word_the_applicant_uses_in_their_own_notes_is_allowed_once() -> None:
    mine = "I genuinely like this work."  # the applicant's own notes
    once = _with(2, P3.replace("I would be glad", "I would genuinely be glad"))
    assert any("genuine" in p for p in _lint(once))  # a tell, as a rule
    allowed = lint(once, company=COMPANY, posting=POSTING, voice=mine)
    assert not any("genuine" in p for p in allowed)  # but this applicant says it themselves
    twice = _with(2, once.paragraphs[2] + " I genuinely mean it.")
    repeated = lint(twice, company=COMPANY, posting=POSTING, voice=mine)
    assert any("genuine" in p for p in repeated)
    thrilled = _with(2, P3 + " I am thrilled.")  # not in their notes: still a tell
    assert any("thrill" in p for p in lint(thrilled, company=COMPANY, posting=POSTING, voice=mine))


def test_the_stock_words_are_named_so_the_model_can_remove_them() -> None:
    letter = _with(0, P1.replace("is what made me apply", "is what made me excited to apply"))
    [problem] = [p for p in _lint(letter) if "stock words" in p]
    assert "excit" in problem


@pytest.mark.parametrize(
    ("change", "fragment"),
    [
        (lambda t: t.replace(", and", " - and", 1), "dashes"),
        (lambda t: t.replace("I have spent", "I've spent"), "contractions"),
        (lambda t: t + " It is not just a job but a calling.", "not just"),
        (lambda t: t.replace("That is the work", "That is the work!"), "exclamation"),
    ],
)
def test_single_tells_are_each_caught(change, fragment: str) -> None:  # type: ignore[no-untyped-def]
    assert any(fragment in p for p in _lint(_with(0, change(P1))))


def test_the_length_of_the_letter_and_of_each_paragraph_is_held() -> None:
    short = _with(1, "I wrote a Python service at Initech. It worked well.")
    problems = " ".join(_lint(short))
    assert "Paragraph 2 is 10 words" in problems and "Paragraph 2 has 2 sentences" in problems
    assert "The letter is" in problems
    long_close = _with(2, P3 + " " + P3)
    assert "Paragraph 3 is" in " ".join(_lint(long_close))


def test_sentences_must_vary_in_length() -> None:
    same = "The service ran every night for the whole team at work. "  # 11 words, always
    uniform = dataclasses.replace(
        GOOD, paragraphs=("Acme Robotics " + same * 4, same * 6, same * 2)
    )
    problems = _lint(uniform)
    assert any("Every sentence is long" in p for p in problems)  # none of 9 words or fewer
    assert any("Every sentence is short" in p for p in problems)  # none of 18 or more
    very_long = " ".join(["word"] * 40)
    assert any("Split the sentence" in p for p in _lint(_with(1, P2 + f" Acme {very_long}.")))


def test_only_a_run_of_single_stock_words_is_the_tell() -> None:
    # GOOD has "Python, Linux and some C++": a list, but of tools - not a tell
    assert not any("lists of three" in p for p in _lint(GOOD))
    stack = "Java, Spring and Cassandra, Apache Jena and JanusGraph, CQL, SPARQL and Gremlin."
    tools = _with(2, f"Thank you for your time. I hope to hear from you, and I know {stack}")
    assert not any("lists of three" in p for p in _lint(tools))
    ran = "It ran PyTorch code in a sandbox, parsed reports and validated outputs. "
    assert not any("lists of three" in p for p in _lint(_with(1, ran + P2)))
    adjectives = _with(
        2,
        "Thank you for your time, your care, and the chance. I am reliable, curious, and clear. "
        "I find the work scalable, robust, and fast.",
    )
    assert any("lists of three" in p for p in _lint(adjectives))  # three of them: the tell


def test_the_employer_may_be_named_by_a_program_or_by_the_title() -> None:
    letter = _with(0, P1.replace("Acme Robotics", "ProFound Therapeutics"))
    assert any("must name" in p for p in lint(letter, company="Flagship Pioneering Co-Op Program"))
    named = lint(
        letter, company="Flagship Pioneering Co-Op Program", aliases=("ProFound Therapeutics",)
    )
    assert not any("must name" in p for p in named)
    # a distinctive word of the company's name is enough ("Flagship"), a generic one is not
    assert not any("must name" in p for p in lint(_with(0, P1.replace("Acme Robotics", "Flagship")),
        company="Flagship Pioneering Co-Op Program"))  # fmt: skip
    assert any("must name" in p for p in lint(_with(0, P1.replace("Acme Robotics", "The program")),
        company="Flagship Pioneering Co-Op Program"))  # fmt: skip


def test_too_many_sentences_starting_with_i_are_caught() -> None:
    letter = _with(
        1,
        "I wrote a Python service at Initech that three teams used to schedule their jobs. "
        "I added checkpoints and retries so a failed job no longer started again from zero. "
        "I built a route planner in C++ for a grid of simulated robots in a graduate course. "
        "Python, Linux and some C++ is the stack I work in.",
    )
    assert any("start with 'I'" in p or "two sentences in a row" in p for p in _lint(letter))


def test_the_usual_openers_are_caught() -> None:
    letter = _with(1, "With my background in Python I built things at Initech. " + P2)
    assert any("With my" in p for p in _lint(letter))


def test_a_letter_that_echoes_the_posting_is_caught() -> None:
    echo = (
        "At Initech I wrote a Python service. We run a fleet of warehouse robots and need "
        "engineers who write Python and C++ on Linux, and so do I."
    )
    assert any("copies the job posting" in p for p in _lint(_with(1, echo + " " + P2)))


def test_a_repeated_phrase_is_caught() -> None:
    letter = _with(2, P3 + " I would be glad to talk about the role.")
    assert any("Phrase repeated" in p for p in _lint(letter))


def test_the_greeting_must_look_like_a_greeting() -> None:
    assert any("greeting" in p for p in _lint(dataclasses.replace(GOOD, salutation="Hello")))


# --- how the letter is written out ---------------------------------------------------------

HEADER = Header(
    name="Ada Lovelace-Fixture",
    contact=("ada.example@mail.test", "555 010 7777", "Testville, NJ"),
    date="December 5, 2026",
    company=COMPANY,
    role="Software Engineer Intern",
)


def test_the_letter_has_a_letterhead_three_paragraphs_and_a_sign_off() -> None:
    text = render_text(HEADER, GOOD)
    lines = text.splitlines()
    assert lines[0] == "Ada Lovelace-Fixture"  # the signature at the top
    assert lines[1] == "ada.example@mail.test | 555 010 7777 | Testville, NJ"
    assert "December 5, 2026" in text and "Re: Software Engineer Intern" in text
    assert text.index(P1) < text.index(P2) < text.index(P3)
    assert text.rstrip().endswith("Sincerely,\nAda Lovelace-Fixture")  # and at the bottom


def test_the_html_version_is_one_page_and_escapes_what_it_is_given() -> None:
    html = render_html(HEADER, dataclasses.replace(GOOD, paragraphs=("A & B <x>", P2, P3)))
    assert "A &amp; B &lt;x&gt;" in html and "<x>" not in html
    assert html.count("Ada Lovelace-Fixture") == 3  # title, letterhead, sign-off
    assert "@page" in html and "Sincerely,<br>" in html


def test_a_letter_does_not_talk_about_documents() -> None:
    for sentence in (
        "Your posting asks for Python.",
        "As the job description says, I know Python.",
        "My resume lists three projects.",
    ):
        assert any("Never mention" in p for p in _lint(_with(1, sentence + " " + P2)))
    assert not any("Never mention" in p for p in _lint(GOOD))


def test_the_employers_name_said_twice_is_not_a_repeated_phrase() -> None:
    """A long name makes "at <name>" a four-word phrase in two paragraphs: it is a name."""
    letter = Letter(
        "Dear Samsung Semiconductor Research Hiring Team,",
        (
            "I like the work. That is what interests me about working at "
            "Samsung Semiconductor Research.",
            "I built a service.",
            "I would be glad to discuss this role at Samsung Semiconductor Research further.",
        ),
    )
    found = lint(letter, company="Samsung Semiconductor Research", templated=True)
    assert not any("Phrase repeated" in p for p in found), found
