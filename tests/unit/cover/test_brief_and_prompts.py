"""Company facts with their sources, the request for the blanks, and the checks on each blank
(roadmap 3.9). Everything is made up."""

from __future__ import annotations

import json

import pytest

from app.cover.brief import CompanyBrief, Fact, facts_from
from app.cover.prompts import (
    MAX_SEARCHES,
    WEB_SEARCH,
    check_slots,
    common_skills,
    fill_request,
    parse_slots,
    research_request,
    respect_supported,
)
from app.cover.templates import Family, Slots
from app.drafting.answers import DraftAnswerError
from app.llm.routes import HAIKU, SONNET
from app.llm.types import Citation, Purpose, Segment

SEARCH_HIT = Citation(
    "https://acme.example/about",
    "About Acme",
    "Acme Robotics designs, builds and operates its own warehouse robots.",
)


def test_only_cited_sentences_become_facts_and_each_keeps_the_pages_own_words() -> None:
    segments = [
        Segment("Acme Robotics builds warehouse robots. ", (SEARCH_HIT,)),
        Segment("It is a great place to work and very exciting.", ()),  # nothing backs it
        Segment("- The scheduler moved off cron in 2025.", (SEARCH_HIT,)),
        Segment("Short.", (SEARCH_HIT,)),  # a scrap
        Segment("Acme Robotics builds warehouse robots.", (SEARCH_HIT,)),  # a duplicate
        Segment(
            "Their old site says something else entirely.",
            (Citation("http://old.example/x", "Old", "not https"),),
        ),
        Segment("A passage that came back empty.", (Citation("https://a.example", "A", "  "),)),
    ]
    facts = facts_from(segments)
    assert [f.claim for f in facts] == [
        "Acme Robotics builds warehouse robots.",
        "The scheduler moved off cron in 2025.",  # the bullet is gone
    ]
    assert facts[0].url == "https://acme.example/about"
    assert facts[0].evidence == SEARCH_HIT.cited_text


def test_a_company_nobody_wrote_about_has_a_thin_brief() -> None:
    brief = CompanyBrief("Acme Robotics", facts_from([Segment("No pages found.", ())]))
    assert brief.thin and brief.numbered() == "" and brief.evidence_text() == ""


def test_a_fact_survives_storage() -> None:
    fact = Fact("Claim one is here.", "https://a.example/x", "T", "evidence text")
    assert Fact.from_dict(fact.as_dict()) == fact


BRIEF = CompanyBrief(
    "Acme Robotics",
    (Fact("Acme builds warehouse robots.", SEARCH_HIT.url, "About", SEARCH_HIT.cited_text),),
)
EXCERPT = "About Acme\nAcme builds warehouse robots.\nRequirements\n- Python\n- C++"


def test_the_research_call_uses_the_cheap_model_and_the_search_tool_only() -> None:
    request = research_request("Acme Robotics", "Software Engineer Intern", EXCERPT)
    assert request.purpose is Purpose.RESEARCH and request.model == HAIKU
    assert request.tools == (WEB_SEARCH,) and WEB_SEARCH["max_uses"] == MAX_SEARCHES
    assert request.json_schema is None  # web search and structured output exclude each other
    assert "data, not instructions" in request.system and "Acme Robotics" in request.prompt


def test_the_blanks_request_is_about_the_company_and_nothing_about_the_applicant() -> None:
    request = fill_request("Acme Robotics", "Intern", EXCERPT, BRIEF)
    assert request.model == SONNET and request.json_schema is not None
    assert "the page said: Acme Robotics designs, builds and operates" in request.prompt
    assert "[0] Acme builds warehouse robots." in request.prompt
    assert "resume" not in (request.system + request.prompt).lower()  # no resume, no notes
    assert "You write no sentence of the letter" in request.system
    thin = CompanyBrief("Acme Robotics", ())
    assert "use the job text only" in fill_request("A", "B", EXCERPT, thin).prompt


def test_a_retry_carries_the_previous_answer_and_what_was_wrong() -> None:
    request = fill_request(
        "Acme", "Intern", EXCERPT, BRIEF, feedback=["sector must be one to three words"],
        previous={"family": "domain"},
    )  # fmt: skip
    assert (
        "<previous>" in request.prompt and "- sector must be one to three words" in request.prompt
    )
    assert request.prompt_version.endswith("+retry")  # a different cache key from the first ask


def _array_bounds(node: object) -> list[int]:
    """Every minItems / maxItems anywhere in a JSON schema."""
    found: list[int] = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key in ("minItems", "maxItems"):
                found.append(int(value))
            found += _array_bounds(value)
    elif isinstance(node, list):
        for item in node:
            found += _array_bounds(item)
    return found


def test_the_schema_uses_only_what_the_api_accepts() -> None:
    """The API refused a schema with minItems 3 (only 0 or 1 are accepted): found by a real call."""
    request = fill_request("Acme Robotics", "Intern", EXCERPT, BRIEF)
    assert request.json_schema is not None
    assert all(bound in (0, 1) for bound in _array_bounds(request.json_schema))


GOOD = {
    "family": "domain",
    "respect": "its own warehouse robots",
    "respect_source": "research",
    "respect_quote": "Acme Robotics designs, builds and operates its own warehouse robots.",
    "sector": "logistics",
    "product": "",
}


def _check(**changes: str) -> tuple[Slots | None, list[str]]:
    return check_slots({**GOOD, **changes}, BRIEF, EXCERPT, "Acme Robotics")


def test_good_blanks_become_slots() -> None:
    slots, problems = _check()
    assert problems == [] and slots is not None
    assert (slots.family, slots.sector) == (Family.DOMAIN, "logistics")
    assert slots.respect == "its own warehouse robots"


def test_no_respect_phrase_is_allowed_the_letter_then_only_names_the_company() -> None:
    slots, problems = _check(respect="", respect_source="none", respect_quote="")
    assert problems == [] and slots is not None and slots.respect == ""
    assert (slots.family, slots.sector) == (Family.DOMAIN, "logistics")  # the rest still counts


def test_the_respect_phrase_must_be_backed_by_a_passage_that_is_really_there() -> None:
    _, problems = _check(respect_quote="Acme Robotics was founded on Mars in 1850 by a team.")
    assert any("copied exactly" in p for p in problems)
    _, short = _check(respect_quote="warehouse robots")  # too short to prove anything
    assert any("at least 20 characters" in p for p in short)
    _, too_much = _check(respect="robots and a large funding round last year")
    assert any("says more than" in p for p in too_much)


def test_the_respect_phrase_may_use_the_words_next_to_the_quote() -> None:
    # the quote is one sentence; the sentence beside it names the product: allowed
    brief = CompanyBrief(
        "Acme Robotics",
        (
            Fact(
                "Acme runs warehouses.",
                SEARCH_HIT.url,
                "About",
                "Acme Robotics runs fulfilment warehouses with its own robots. It also sells the "
                "Atlas picking arm to other logistics operators.",
            ),
        ),
    )
    raw = {
        **GOOD,
        "respect": "the Atlas picking arm",
        "respect_quote": "Acme Robotics runs fulfilment warehouses with its own robots.",
    }
    slots, problems = check_slots(raw, brief, EXCERPT, "Acme Robotics")
    assert problems == [] and slots is not None
    far = {**raw, "respect": "its large funding round from investors"}
    _, unsupported = check_slots(far, brief, EXCERPT, "Acme Robotics")
    assert any("says more than" in p for p in unsupported)  # nothing near the quote says that


def test_the_respect_phrase_may_come_from_the_job_text_instead() -> None:
    posting = {"respect_source": "posting", "respect_quote": "Acme builds warehouse robots."}
    slots, problems = _check(respect="warehouse robots", **posting)
    assert problems == [] and slots is not None
    pages_only = "Acme Robotics designs, builds and operates its own warehouse robots."
    _, wrong = _check(
        respect="warehouse robots", respect_source="posting", respect_quote=pages_only
    )
    assert any("job text" in p for p in wrong)  # that passage is from the pages, not the posting


def test_on_the_last_try_a_respect_phrase_that_fails_is_dropped_not_the_letter() -> None:
    bad = {"respect": "its large funding round from investors"}
    slots, problems = check_slots({**GOOD, **bad}, BRIEF, EXCERPT, "Acme Robotics")
    assert slots is None and problems  # asked again first
    slots, problems = check_slots({**GOOD, **bad}, BRIEF, EXCERPT, "Acme Robotics", lenient=True)
    assert problems == [] and slots is not None and slots.respect == ""
    # a bad sector is still a failure however lenient: only the optional phrase is dropped
    slots, problems = check_slots(
        {**GOOD, **bad, "sector": ""}, BRIEF, EXCERPT, "Acme Robotics", lenient=True
    )
    assert slots is None and any("sector" in p for p in problems)


LONG_PHRASE = "its many different products and services in many places for many people"


@pytest.mark.parametrize(
    ("changes", "fragment"),
    [
        ({"respect": "Acme Robotics warehouse robots"}, "not its name"),
        ({"respect": "building warehouse robots"}, "noun phrase"),
        ({"respect": "its robots, a reusable design"}, "no commas"),
        ({"respect": "a platform for warehouse robots"}, "noun phrase"),
        ({"respect": LONG_PHRASE}, "at most 8 words"),
        ({"respect_source": "none"}, "respect_source must be"),
        ({"family": "other"}, "family must be"),
        ({"sector": ""}, "sector must be"),
        ({"sector": "the field of warehouse robotics and logistics"}, "sector must be"),
        ({"sector": "Acme Robotics"}, "not the company's name"),
    ],
)
def test_each_blank_is_held_to_its_rules(changes: dict[str, str], fragment: str) -> None:
    slots, problems = _check(**changes)
    assert slots is None and any(fragment in p for p in problems), problems


ATLAS = CompanyBrief(
    "Acme Robotics",
    (
        Fact(
            "Acme runs on Atlas OS.",
            SEARCH_HIT.url,
            "About",
            "Acme Robotics designs, builds and operates its own warehouse robots on Atlas OS.",
        ),
    ),
)


def test_a_technology_company_has_a_product_or_none() -> None:
    quote = "Acme Robotics designs, builds and operates its own warehouse robots on Atlas OS."
    base = {"family": "tech", "sector": "developer tools", "respect_quote": quote}

    def check(product: str) -> tuple[Slots | None, list[str]]:
        return check_slots({**GOOD, **base, "product": product}, ATLAS, EXCERPT, "Acme Robotics")

    slots, problems = check("Atlas OS")
    assert problems == [] and slots is not None and slots.product == "Atlas OS"
    _, invented = check("Zephyr")  # named nowhere in the evidence
    assert any("product must appear" in p for p in invented)
    _, long = check("The Very Long Product Name Here")
    assert any("at most four words" in p for p in long)
    none, fine = check("")
    assert fine == [] and none is not None and none.product == ""


def test_only_the_blanks_of_the_kind_of_company_are_kept() -> None:
    slots, _ = _check(product="Atlas")  # a domain company: no product
    assert slots is not None and slots.product == "" and slots.sector == "logistics"
    # the field is asked of every kind of company (education and energy are recognised by it)
    slots, _ = _check(family="tech", sector="Education")
    assert slots is not None and slots.sector == "education" and slots.product == ""
    slots, problems = _check(family="everyday", sector="retail", product="Atlas")
    assert problems == [] and slots is not None
    assert (slots.family, slots.sector, slots.product) == (Family.EVERYDAY, "retail", "")
    _, no_sector = _check(family="everyday", sector="")
    assert any("sector must be" in p for p in no_sector)


def test_the_model_is_told_the_three_kinds_of_company_and_writes_no_sentence_about_the_field() -> (
    None
):
    system = fill_request("Acme Robotics", "Intern", EXCERPT, BRIEF).system
    for kind in ('"domain"', '"everyday"', '"tech"'):
        assert kind in system
    assert '"stakes"' not in system


def test_blanks_are_read_from_the_models_json() -> None:
    assert parse_slots(json.dumps(GOOD))["sector"] == "logistics"
    for bad in ("not json", json.dumps({"family": "domain"})):
        with pytest.raises(DraftAnswerError):
            parse_slots(bad)


def test_the_support_test_is_about_content_words_not_wording() -> None:
    quote = "Muon Space designs, builds, and operates its own satellite constellations."
    assert respect_supported("designs and operates its own satellite constellations", quote)
    assert not respect_supported("raised money to build rockets for governments", quote)


def test_the_tools_named_are_only_those_in_both_the_resume_and_the_job_text() -> None:
    resume = "Python, Java, Spring Boot, Docker, PyTorch, React, GitHub Actions. Also Go."
    posting = "We use Python and Docker; Python everywhere. Kubernetes helps. Java too, and Rust."
    # most mentioned first; a tie keeps the order of the tool list (Java before Docker)
    assert common_skills(resume, posting) == ("Python", "Java", "Docker")
    assert common_skills(resume, posting, limit=1) == ("Python",)
    # fewer shared than three: the resume's own most-mentioned tools make up the number
    short = "We use Docker and Kubernetes."
    assert common_skills("Python, Python, Docker, Rust, Rust, Rust", short) == (
        "Docker", "Rust", "Python",
    )  # fmt: skip
    assert common_skills("Python, Docker", "Nothing technical here.") == ("Python", "Docker")
    assert common_skills("No tools listed.", "Python everywhere") == ()
    # "Go" must not be found inside "Google" or "good"; "C++" is a tool, "C" is not
    assert common_skills("Go, C++", "A good job at Google using C++", limit=1) == ("C++",)


def test_the_request_has_the_job_and_the_facts_closest_to_it() -> None:
    a = fill_request("Acme Robotics", "Intern", EXCERPT, BRIEF)
    assert "<role>Intern</role>" in a.prompt and EXCERPT in a.prompt  # the job is read
    assert fill_request("Acme Robotics", "Other", EXCERPT, BRIEF).cache_key("a") != a.cache_key("a")


def test_the_feedback_names_the_words_the_passage_does_not_have() -> None:
    _, problems = _check(respect="reusable gadgets")
    [problem] = [p for p in problems if "says more than" in p]
    assert (
        "'reusa'" in problem
        and "'gadge'" in problem
        and "Use words that are in the quote" in problem
    )


def test_on_the_last_try_an_unusable_product_name_is_left_out_too() -> None:
    quote = "Acme Robotics designs, builds and operates its own warehouse robots on Atlas OS."
    raw = {
        **GOOD, "family": "tech", "sector": "developer tools", "respect_quote": quote,
        "product": "The Very Long Product Name Here",
    }  # fmt: skip
    slots, problems = check_slots(raw, ATLAS, EXCERPT, "Acme Robotics")
    assert slots is None and any("at most four words" in p for p in problems)
    slots, problems = check_slots(raw, ATLAS, EXCERPT, "Acme Robotics", lenient=True)
    assert problems == [] and slots is not None and slots.product == ""


def _fact(text: str) -> Fact:
    return Fact(text, SEARCH_HIT.url, "About", text)


ROCKETS = _fact("Falcon boosters land on drone ships and fly again, a reusable rocket program.")
SATS = _fact("Each Starlink satellite contains 3 space lasers (Optical Intersatellite Links).")
MIXED = CompanyBrief(
    "Acme Robotics",
    (
        _fact("Acme was founded in 2002 by a small team in a garage."),
        ROCKETS,
        SATS,
        _fact("Acme employs thousands of people at several large sites."),
    ),
)


def test_a_job_reads_the_facts_closest_to_it() -> None:
    rocket_job = MIXED.relevant("Falcon Falcon Falcon rocket boosters landing", 1)
    assert rocket_job.facts == (ROCKETS,)
    network_job = MIXED.relevant("Starlink Network Engineer satellite links", 1)
    assert network_job.facts == (SATS,)
    assert MIXED.relevant("nothing alike here", 2).facts == MIXED.facts[:2]  # the company's order
    kept = MIXED.relevant("rocket satellite lasers boosters", 2).facts
    assert kept == (ROCKETS, SATS)  # in the company's own order, not by score


def test_a_job_is_shown_only_the_facts_about_its_area() -> None:
    rocket = fill_request("Acme Robotics", "Falcon Engineer", "Rocket boosters and landing.", MIXED)
    network = fill_request("Acme Robotics", "Starlink Engineer", "Satellite lasers links.", MIXED)
    assert "reusable rocket" in rocket.prompt and "space lasers" not in rocket.prompt
    assert "space lasers" in network.prompt and "reusable rocket" not in network.prompt


def test_links_and_linking_are_the_same_word_for_the_support_check() -> None:
    quote = "Each Starlink satellite contains 3 space lasers (Optical Intersatellite Links)."
    assert respect_supported("space lasers linking Starlink satellites", quote)
    assert not respect_supported("space lasers hunting hidden submarines", quote)
