"""The check that catches a cover letter that reads as machine-written (roadmap 3.9).

A person reads these letters, and a reader notices the tells before the content: dashes used as
punctuation, stock words ("passionate", "leverage", "delve"), "not just X but Y", a list of three
in every sentence, sentences all the same length, a letter that echoes the posting. This is code,
not a model's opinion: `lint` returns what is wrong in words that can be handed back to the model
as instructions for a rewrite, and an empty list when the letter passes. The rules are tuned to
this letter's shape (`letter.py`) and to the applicant's voice rules (no contractions, no
deference, plain words).
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from app.cover.letter import PARAGRAPH_WORDS, TOTAL_WORDS, Letter

# words and phrases that mark stock or machine-made prose (case-insensitive, whole words)
_STOCK = (
    r"delv\w*", r"leverag\w*", r"passion\w*", r"thrill\w*", r"excit\w*", r"eager\w*",
    r"enthusias\w*", r"unique opportunity", r"cutting[- ]edge", r"state[- ]of[- ]the[- ]art",
    r"fast[- ]paced", r"dynamic", r"synerg\w*", r"game[- ]chang\w*", r"innovative",
    r"testament", r"tapestry", r"navigat\w*", r"landscape", r"realm", r"robust", r"seamless\w*",
    r"spearhead\w*", r"foster\w*", r"underscor\w*", r"moreover", r"furthermore", r"additionally",
    r"in conclusion", r"in today'?s", r"honou?red", r"humbled", r"humility", r"grateful",
    r"resonat\w*", r"keen", r"deeply", r"truly", r"genuine\w*", r"incredibl\w*", r"extremely",
    r"utili[sz]\w*", r"facilitat\w*", r"endeavou?r\w*", r"myriad", r"plethora", r"pivotal",
    r"crucial", r"track record", r"skill ?set", r"wealth of", r"journey", r"i am writing",
    r"i am confident", r"i would be (lucky|honou?red|thrilled)", r"look forward to the opportunity",
    r"discuss how", r"hit the ground running", r"team player", r"detail[- ]oriented",
    r"results[- ]driven", r"self[- ]starter", r"ever[- ]evolving", r"at the forefront",
    r"align(s|ed)? (closely |perfectly )?with my", r"commitment to", r"dedication to",
)  # fmt: skip
_STOCK_RE = re.compile(r"\b(?:" + "|".join(_STOCK) + r")\b", re.IGNORECASE)

# "not just X, but Y", "not only X but also Y", "more than just X"
_CONTRAST = re.compile(r"\bnot (?:just|only|merely|simply)\b|\bmore than just\b", re.IGNORECASE)

# a contraction the applicant's voice does not use (a possessive "company's" is fine)
_CONTRACTION = re.compile(
    r"\b(?:\w+n't|i'm|i've|i'll|i'd|you're|you've|we're|they're|it's|that's|there's|here's|"
    r"what's|let's)\b",
    re.IGNORECASE,
)

# the openers that start a thousand generated letters
_OPENER = re.compile(
    r"^(?:as an? |with (?:my|a|over|more) |having |throughout my |over the (?:past|course|last) |"
    r"since i |in my |my (?:passion|journey|background in))",
    re.IGNORECASE,
)

NO_DASH = "Do not use dashes as punctuation (not the long dash, not ' - '): use a comma or a stop."
NO_CONTRAST = "Do not build a sentence on 'not just X but Y' or 'more than just': say it plainly."
NO_CONTRACTION = "No contractions: write 'I am', 'I have', 'did not'."
NO_DOCUMENTS = (
    "Never mention 'the posting', 'the job description' or 'my resume': talk about the company "
    "and your work directly."
)
NO_OPENER = "Do not open a sentence with 'As a', 'With my', 'Having', 'Throughout my' or 'In my'."
_DOCUMENTS = re.compile(
    r"\b(?:the|this|your|that|a) (?:job |role )?(?:posting|listing|description|advert|ad)\b|"
    r"\b(?:my|the) (?:resume|cv)\b|\bjob (?:post|spec)\b",
    re.IGNORECASE,
)
_DASH = re.compile(r"[–—]| - |--")
_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_WORD = re.compile(r"[a-z0-9']+")
SHORT, LONG, TOO_LONG = 9, 18, 38  # words: a short sentence, a long one, too long to follow
RUN = 7  # that many words in a row copied from the posting is an echo
SENTENCES = ((2, 4), (3, 5), (2, 3))  # per paragraph
TEMPLATED_WORDS = (80, 260)  # a letter made of approved sentences is short on purpose


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE.split(text.strip()) if s.strip()]


def _words(text: str) -> list[str]:
    return _WORD.findall(text.lower().replace("’", "'"))


# three single words in a row ("scalable, reliable, and efficient"): the tell. A series of
# tools, systems or things done is how a technical letter is written and is not flagged.
_WORD3 = r"[A-Za-z]+"
_LIST_OF_THREE = re.compile(rf"\b{_WORD3}, {_WORD3},? (?:and|or) {_WORD3}\b")


def _is_list_of_three(sentence: str) -> bool:
    """ "A, B, and C": three single words in a row."""
    return bool(_LIST_OF_THREE.search(sentence))


def lint(
    letter: Letter,
    *,
    company: str,
    posting: str = "",
    voice: str = "",
    aliases: Sequence[str] = (),
    templated: bool = False,
) -> list[str]:
    """What is wrong with the letter, as instructions. Empty: it passes.

    `voice` is the applicant's own notes: a stock word they use themselves ("genuinely") is
    their word, not a tell - allowed once in a letter, never twice. `aliases` are other names the
    employer goes by (a posting under a program, whose title says "ProFound Therapeutics: ...").

    `templated`: the letter is the applicant's approved sentences with a few blanks filled
    (`templates.compose`). The rules about wording stay - they are what the blanks can break -
    but the ones about rhythm and length, which police free prose, are skipped."""
    found: list[str] = []
    text = letter.body

    for pattern, why in (
        (_DASH, NO_DASH),
        (_CONTRAST, NO_CONTRAST),
        (_CONTRACTION, NO_CONTRACTION),
        (_DOCUMENTS, NO_DOCUMENTS),
    ):
        if pattern.search(text):
            found.append(why)
    if "!" in text:
        found.append("No exclamation marks.")
    own = {m.group(0).lower() for m in _STOCK_RE.finditer(voice)}
    uses = [m.group(0).lower() for m in _STOCK_RE.finditer(text)]
    stock = sorted({w for w in uses if w not in own or uses.count(w) > 1})
    if stock:
        found.append(
            f"Remove these stock words and phrases and say it plainly: {', '.join(stock)}."
        )
    if text.count(";") > 1 or text.count(":") > 0:
        found.append("Avoid colons and more than one semicolon: write plain sentences.")
    if len(re.findall(r"\([^)]*\)", text)) > 1:
        found.append("At most one parenthetical aside.")

    sentences = [s for p in letter.paragraphs for s in _sentences(p)]
    if not templated:
        lengths = [len(s.split()) for s in sentences]
        if lengths:
            if min(lengths) > SHORT:
                found.append(
                    f"Every sentence is long: include at least one of {SHORT} words or fewer."
                )
            if max(lengths) < LONG:
                found.append(
                    f"Every sentence is short: include at least one of {LONG} words or more."
                )
            if max(lengths) > TOO_LONG:
                found.append(f"Split the sentence of {max(lengths)} words: none over {TOO_LONG}.")
        if sum(_is_list_of_three(s) for s in sentences) > 2:
            found.append("At most two lists of three things in the whole letter; vary the shape.")
        starts = [s.split()[0].lower() if s.split() else "" for s in sentences]
        if starts.count("i") > max(2, len(starts) * 0.4):
            found.append("Too many sentences start with 'I': start some with the thing itself.")
        if any(a == b == "i" for a, b in zip(starts, starts[1:], strict=False)):
            found.append("Do not start two sentences in a row with 'I'.")
    if any(_OPENER.match(s) for s in sentences):
        found.append(NO_OPENER)

    if templated:
        low, high = TEMPLATED_WORDS
        if not low <= letter.words <= high:
            found.append(f"The letter is {letter.words} words: make it {low} to {high}.")
    else:
        for number, (paragraph, (low, high), (few, many)) in enumerate(
            zip(letter.paragraphs, PARAGRAPH_WORDS, SENTENCES, strict=True), start=1
        ):
            n, count = len(paragraph.split()), len(_sentences(paragraph))
            if not low <= n <= high:
                found.append(f"Paragraph {number} is {n} words: make it {low} to {high}.")
            if not few <= count <= many:
                found.append(f"Paragraph {number} has {count} sentences: make it {few} to {many}.")
        low, high = TOTAL_WORDS
        if not low <= letter.words <= high:
            found.append(f"The letter is {letter.words} words: make it {low} to {high}.")
    if company and not _names(letter.paragraphs[0], [company, *aliases]):
        wanted = " or ".join(dict.fromkeys([company, *aliases]))
        found.append(f"Paragraph 1 must name {wanted}.")
    if not (letter.salutation.startswith("Dear ") and letter.salutation.endswith(",")):
        found.append("The greeting must look like 'Dear ..., '.")

    # the employer's name is not "a phrase said twice": it is said wherever the letter needs it
    names = sorted(filter(None, [company, *aliases]), key=len, reverse=True)
    masked = [
        re.sub("|".join(re.escape(n) for n in names), "EMPLOYER", s, flags=re.I) if names else s
        for s in sentences
    ]
    grams = [tuple(_words(s)[i : i + 4]) for s in masked for i in range(len(_words(s)) - 3)]
    repeated = {g for g in grams if grams.count(g) > 1}
    if repeated:
        found.append(f"Phrase repeated: '{' '.join(sorted(repeated)[0])}'. Say it once.")
    echo = _echo(text, posting)
    if echo:
        found.append(f"This copies the job posting ('{echo}'): put it in your own words.")
    return found


_GENERIC = {"program", "programs", "inc", "llc", "ltd", "corp", "company", "group", "the", "co"}


def _names(paragraph: str, names: Sequence[str]) -> bool:
    """Does the paragraph name the employer: a whole name, or its distinctive word?"""
    low = paragraph.lower()
    for name in names:
        name = name.strip().lower()
        if not name:
            continue
        if name in low:
            return True
        words = [w for w in _words(name) if len(w) >= 5 and w not in _GENERIC]
        if words and any(re.search(rf"\b{re.escape(w)}\b", low) for w in words):
            return True
    return False


def _echo(text: str, posting: str) -> str | None:
    """A run of `RUN` words that the letter and the posting share, if any."""
    if not posting:
        return None
    theirs = _words(posting)
    runs = {tuple(theirs[i : i + RUN]) for i in range(len(theirs) - RUN + 1)}
    mine = _words(text)
    for i in range(len(mine) - RUN + 1):
        if tuple(mine[i : i + RUN]) in runs:
            return " ".join(mine[i : i + RUN])
    return None


def passes(problems: Sequence[str]) -> bool:
    return not problems
