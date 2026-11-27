"""Phrase families, modelled on how real postings word them (company names made up)."""

from __future__ import annotations

import pytest

from app.eligibility import Family, find_mentions, sentences

F = Family


def _families(text: str) -> set[Family]:
    return {m.family for m in find_mentions(text)}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # --- US citizens only
        ("You must be a U.S. citizen to apply.", {F.CITIZENSHIP}),
        ("US Citizenship is required for employment.", {F.CITIZENSHIP}),
        ("Citizenship Requirements:\nMust be a U.S. citizen.", {F.CITIZENSHIP}),
        (
            "U.S. citizenship is required, as only U.S. citizens are eligible for a security "
            "clearance.",
            {F.CITIZENSHIP},
        ),
        (
            "Due to federal contract requirements, United States Citizenship and position "
            "appropriate "
            "security clearance is required.",
            {F.CITIZENSHIP, F.CLEARANCE_ACTIVE},
        ),
        (
            "US CITIZENSHIP REQUIRED and ability to obtain a U.S. Security Clearance",
            {F.CITIZENSHIP, F.CLEARANCE_OBTAINABLE},
        ),
        # --- US person (ITAR / EAR), no alternative
        (
            "To meet U.S. export control compliance requirements, a “U.S. Person” as defined by "
            "22 C.F.R. §120.62 is required.",
            {F.US_PERSON},
        ),
        (
            "Must be a U.S. citizen or national, U.S. permanent resident (current Green Card "
            "holder), "
            "or lawfully admitted into the U.S. as a refugee or granted asylum.",
            {F.US_PERSON},
        ),
        (
            "Our policy is to only hire “U.S. persons” who are permitted to have access to our "
            "technology without an export license.",
            {F.US_PERSON},
        ),
        (
            "Applicants for this role must be a U.S. citizen, national, or resident pursuant to "
            "8 U.S.C. 1101.",
            {F.US_PERSON},
        ),
        (
            "U.S. Citizen, U.S. Person, or Immigration Status Requirements: The ability to obtain "
            "and maintain a U.S. government issued security clearance is required.",
            {F.CLEARANCE_OBTAINABLE},
        ),
        # --- US person *or* a license the company can apply for
        (
            "To conform to U.S. Government export regulations, applicant must be a (i) U.S. "
            "citizen or "
            "national, (ii) U.S. lawful, permanent resident (aka green card holder), (iii) "
            "Refugee under "
            "8 U.S.C. 1157, or (iv) Asylee under 8 U.S.C. 1158, or be eligible to obtain the "
            "required "
            "authorizations from the U.S. Department of State.",
            {F.EXPORT_LICENSE},
        ),
        # --- clearance already held
        ("Secret clearance is required.", {F.CLEARANCE_ACTIVE}),
        ("Minimum Clearance Required to Start: TS/SCI", {F.CLEARANCE_ACTIVE}),
        (
            "Clearance Level Must Currently Possess:\nTop Secret SCI + Polygraph",
            {F.CLEARANCE_ACTIVE},
        ),
        (
            "You Have:\nPython experience\nSecret clearance\nA bachelor's degree",
            {F.CLEARANCE_ACTIVE},
        ),
        (
            "This position requires an active U.S. Government security clearance, applicants who "
            "do not "
            "currently hold the required clearance will not be eligible for consideration.",
            {F.CLEARANCE_ACTIVE},
        ),
        ("Active U.S. Secret Clearance with the ability to obtain TS/SCI", {F.CLEARANCE_ACTIVE}),
        # --- clearance obtainable
        ("Ability to obtain a Secret clearance", {F.CLEARANCE_OBTAINABLE}),
        ("Clearance Level Must Be Able to Obtain:\nTop Secret", {F.CLEARANCE_OBTAINABLE}),
        (
            "Ability to acquire a U.S. Secret Security Clearance (Post-Start)",
            {F.CLEARANCE_OBTAINABLE},
        ),
        (
            "Must have an active security clearance or the ability to obtain and maintain a "
            "security clearance.",
            {F.CLEARANCE_OBTAINABLE},
        ),
        # --- no sponsorship
        (
            "Please note that we will not sponsor applicants for work visas for this position.",
            {F.NO_SPONSORSHIP},
        ),
        (
            "Applicants must be authorized to work in the U.S. without the need for "
            "employment-based visa "
            "sponsorship now or in the future.",
            {F.NO_SPONSORSHIP},
        ),
        ("Is role eligible for Immigration Sponsorship?\nNo", {F.NO_SPONSORSHIP}),
        ("We cannot sponsor visas.", {F.NO_SPONSORSHIP}),
        ("This position is ineligible for visa sponsorship.", {F.NO_SPONSORSHIP}),
        ("No OPT, CPT, STEM/OPT or visa sponsorship now or in future.", {F.NO_SPONSORSHIP}),
        # --- sponsorship offered
        ("Visa sponsorship: We do sponsor visas!", {F.SPONSORSHIP_OFFERED}),
        ("Is role eligible for Immigration Sponsorship?\nYes", {F.SPONSORSHIP_OFFERED}),
        (
            "We're happy to sponsor international candidates (e.g., STEM OPT, OPT, H1B, O1, E3).",
            {F.SPONSORSHIP_OFFERED},
        ),
    ],
)
def test_requirement_is_found(text: str, expected: set[Family]) -> None:
    assert _families(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        # equal-opportunity boilerplate
        "All qualified applicants will receive consideration for employment without regard to "
        "race, color, "
        "religion, sex, national origin, citizenship status, or disability.",
        "We are committed to equal employment opportunity regardless of age, citizenship, or "
        "veteran status.",
        # conditional
        "U.S. Citizenship is required for all positions with a government clearance and certain "
        "other "
        "restricted positions.",
        "Some positions will require current U.S. Citizenship due to contract requirements.",
        "Certain roles may require U.S. Person status, security clearance eligibility, or other "
        "requirements.",
        "This position may require access to information protected under U.S. export control laws.",
        'Applicants for these positions may need to be "U.S. Persons," as defined in the rules.',
        "Stricter U.S. Citizen ONLY requirements (needed for some Engineering or R&D roles) will "
        "be listed.",
        # explicitly none
        "Ability to obtain and maintain a U.S. security clearance, if required for the role.",
        "Security Clearance Requirement:\nNone",
        "Minimum Clearance Required to Start: None",
        "A security clearance is not required to apply.",
        "Security Clearance: learn how the process works on our careers site.",
        "Our analysts help agencies speed up the security clearance process for their staff.",
        # explanations, perks, other countries
        "Non-U.S. citizens may not be eligible to obtain a security clearance.",
        "Security clearances may only be granted to U.S. citizens.",
        "Those with an active clearance will receive a 10% differential.",
        "For Canada Roles: Successful candidates must obtain and hold a security clearance at the "
        "reliability status level.",
        "Preferred: Active Secret clearance",
        # sponsorship that isn't about visas, or isn't a rule
        "We offer company-sponsored team events and a sponsored retirement plan.",
        "However, we aren't able to successfully sponsor visas for every role and every candidate.",
        "Equity and visa sponsorship details were not provided.",
        # "us" the pronoun
        "Come build with us. Citizens of every country are welcome to apply.",
    ],
)
def test_non_requirement_is_ignored(text: str) -> None:
    assert _families(text) == set()


def test_a_wish_list_does_not_block_but_the_next_section_does() -> None:
    wishes = "Nice If You Have:\nSecret clearance\nKafka experience"
    assert _families(wishes) == set()
    assert _families(f"{wishes}\nYou Have:\nTS/SCI clearance") == {F.CLEARANCE_ACTIVE}


def test_sponsorship_counts_even_in_a_wish_list() -> None:
    text = "Bonus points if you have:\nGo experience\nWe will not sponsor work visas for this role."
    assert _families(text) == {F.NO_SPONSORSHIP}


def test_mention_quotes_the_sentence_verbatim() -> None:
    text = "We build rockets.  You must be a   U.S. citizen (no exceptions).  We offer great pay."
    [mention] = find_mentions(text)
    assert mention.family is F.CITIZENSHIP
    assert mention.quote == "You must be a U.S. citizen (no exceptions)."


def test_only_the_first_sentence_of_a_family_is_kept() -> None:
    text = "Must be a US citizen. U.S. citizenship is required."
    [mention] = find_mentions(text)
    assert mention.quote == "Must be a US citizen."


class TestSentences:
    def test_abbreviations_do_not_end_a_sentence(self) -> None:
        assert sentences("Must be a U.S. citizen per 8 U.S.C. 1324b. We pay well.") == [
            "Must be a U.S. citizen per 8 U.S.C. 1324b.",
            "We pay well.",
        ]

    def test_invisible_characters_do_not_glue_sentences(self) -> None:
        assert sentences("Clearance is required.​ U.S. citizenship is required.") == [
            "Clearance is required.",
            "U.S. citizenship is required.",
        ]

    def test_a_short_label_is_joined_with_its_value(self) -> None:
        assert sentences("Security Clearance:\nTS/SCI\nAbout us") == [
            "Security Clearance: TS/SCI",
            "About us",
        ]

    def test_bullets_and_lines_split(self) -> None:
        assert sentences("Python • Secret clearance\nGo") == ["Python", "Secret clearance", "Go"]

    def test_long_sentences_are_capped(self) -> None:
        assert len(sentences("word " * 400)[0]) == 500
