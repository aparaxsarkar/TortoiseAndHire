"""Which skills a posting names, and which of them the profile has (roadmap 2.3).

The posting side is a fixed vocabulary of technical terms, defined here; the
profile side is `profile.yml`'s `skills`, each entry mapped onto the vocabulary
when it's a known term (so "PostgreSQL", "postgres" and "Postgres" are one
skill) and matched literally otherwise. Only the posting's words are ever
quoted - a `Mention` names a vocabulary term and the posting text it matched.

A term counts as *preferred* when every place it appears is under a "Preferred
/ Nice to have / Bonus" header or in a sentence that says so ("a plus",
"familiarity with"); preferred terms weigh half as much in the score.
"""

from __future__ import annotations

import bisect
import re
from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class Term:
    name: str
    pattern: re.Pattern[str]


def _term(name: str, pattern: str | None = None) -> Term:
    regex = pattern if pattern is not None else rf"(?<![\w.+#-]){re.escape(name)}(?![\w+#-])"
    return Term(name, re.compile(regex, re.IGNORECASE))


# Short or ambiguous names need context: "C" in "Series C", "Go" in "go-to-market",
# "R" in "R&D", "Swift" in "Taylor Swift" are not skills.
_CPP_PAIR = r"(?:\s*(?:/|,|&|and|or)\s*)"
_LIST_BEFORE = (
    r"(?:(?<=, )|(?<=,)|(?<=/)|(?<=/ )|(?<=\bor )|(?<=\band )|(?<=\bin )|(?<=\bwith )|(?<=\())"
)
_LIST_AFTER = r"(?=\s*(?:,|/|\)|\band\b|\bor\b|programming|language|studio|development))"


def _listed(word: str) -> str:
    """A case-sensitive word that only counts inside a list of technologies."""
    core = rf"(?<![\w-])(?-i:{word}\b)(?![&\w])"
    return rf"{_LIST_BEFORE}{core}|{core}{_LIST_AFTER}"


VOCABULARY: tuple[Term, ...] = (
    # languages
    _term("python"),
    _term("java", r"\bjava\b(?!\s*script)"),
    _term("c++", r"\bc\+\+|\bcpp\b"),
    _term("c", rf"(?-i:\bC\b)(?=\s*{_CPP_PAIR}C\+\+)|(?<=C\+\+)\s*{_CPP_PAIR}(?-i:C\b)(?![+#])"),
    _term("c#", r"(?<!\w)c#|\bc\s?sharp\b"),
    _term("go", r"\bgolang\b|(?-i:\bGo\b)(?!\s*-?\s*to\b)(?!-)"),
    _term("rust"),
    _term("javascript", r"\bjavascript\b|\bjs\b|\becmascript\b"),
    _term("typescript"),
    _term("kotlin"),
    _term("swift", _listed("Swift") + r"|\bswiftui\b"),
    _term("scala"),
    _term("ruby", r"\bruby\b(?!\s+on)|\bruby on rails\b"),
    _term("php"),
    _term("r", _listed("R")),
    _term("matlab"),
    _term("sql", r"\bsql\b"),
    _term("bash", r"\bbash\b|\bshell\s+script"),
    _term("haskell"),
    _term("julia", _listed("Julia")),
    _term("cuda"),
    _term("verilog", r"\b(?:system)?verilog\b|\bvhdl\b"),
    # web
    _term("react", r"\breact(?:\.?js)?\b(?!\s+native)"),
    _term("react native"),
    _term("angular"),
    _term("vue", r"\bvue(?:\.?js)?\b"),
    _term("next.js", r"\bnext\.?js\b"),
    _term("node.js", r"\bnode(?:\.?js)?\b"),
    _term("django"),
    _term("flask"),
    _term("fastapi"),
    _term("spring", r"\bspring\s?boot\b|\bspring\s+framework\b"),
    _term("rails", r"\brails\b"),
    _term(".net", r"(?<!\w)\.net\b|\basp\.net\b"),
    _term("graphql"),
    _term("rest apis", r"\brest(?:ful)?\s*(?:apis?|services|web services)\b"),
    _term("grpc"),
    _term("html", r"\bhtml5?\b"),
    _term("css", r"\bcss3?\b|\btailwind\b|\bsass\b"),
    # cloud, infrastructure, data
    _term("aws", r"\baws\b|\bamazon web services\b"),
    _term("gcp", r"\bgcp\b|\bgoogle cloud\b"),
    _term("azure"),
    _term("docker"),
    _term("kubernetes", r"\bkubernetes\b|\bk8s\b"),
    _term("terraform"),
    _term("linux"),
    _term("git", r"\bgit\b(?!hub|lab)|\bgithub\b|\bgitlab\b"),
    _term("ci/cd", r"\bci\s*/\s*cd\b|\bcontinuous integration\b"),
    _term("microservices", r"\bmicro-?services?\b"),
    _term("distributed systems", r"\bdistributed (?:systems|computing)\b"),
    _term("kafka"),
    _term("spark", r"\b(?:py)?spark\b"),
    _term("hadoop"),
    _term("airflow"),
    _term("redis"),
    _term("postgres", r"\bpostgres(?:ql)?\b"),
    _term("mysql"),
    _term("mongodb", r"\bmongo(?:db)?\b"),
    _term("elasticsearch", r"\belastic\s?search\b|\bopensearch\b"),
    _term("snowflake"),
    _term("databricks"),
    _term("dbt", r"(?-i:\bdbt\b)"),
    _term("tableau"),
    _term("power bi", r"\bpower\s?bi\b"),
    # machine learning
    _term("machine learning", r"\bmachine learning\b"),
    _term("deep learning", r"\bdeep learning\b|\bneural networks?\b"),
    _term("pytorch"),
    _term("tensorflow"),
    _term("jax", r"\bjax\b"),
    _term("keras"),
    _term("scikit-learn", r"\bscikit[\s-]?learn\b|\bsklearn\b"),
    _term("pandas"),
    _term("numpy"),
    _term("scipy"),
    _term("xgboost", r"\bxgboost\b|\blightgbm\b"),
    _term("hugging face", r"\bhugging\s?face\b"),
    _term("llms", r"\bllms?\b|\blarge language models?\b"),
    _term("transformers", r"\btransformers?\b(?!\s+(?:the|our|how))"),
    _term("langchain", r"\blang(?:chain|graph)\b"),
    _term("rag", r"(?-i:\bRAG\b)|\bretrieval[\s-]augmented\b"),
    _term("nlp", r"\bnlp\b|\bnatural language processing\b"),
    _term("reinforcement learning", r"\breinforcement learning\b|(?-i:\bRL\b)"),
    _term("mlops", r"\bmlops\b|\bmlflow\b|\bkubeflow\b"),
    _term("ray", r"(?-i:\bRay\b)(?=\s*(?:,|/|\)|and|or|for|to))"),
    _term("onnx"),
    _term("tensorrt"),
    _term("statistics", r"\bstatistic(?:s|al)\b"),
    # vision, robotics, embedded
    _term("computer vision", r"\bcomputer vision\b"),
    _term("opencv"),
    _term("image processing", r"\bimage processing\b"),
    _term("object detection", r"\bobject detection\b"),
    _term("segmentation", r"\b(?:image |semantic |instance )?segmentation\b"),
    _term("slam", r"(?-i:\bSLAM\b)"),
    _term("point clouds", r"\bpoint[\s-]clouds?\b"),
    _term("sensor fusion", r"\bsensor fusion\b"),
    _term("ros", r"(?-i:\bROS2?\b)"),
    _term("robotics"),
    _term("opengl", r"\bopengl\b|\bvulkan\b|\bwebgl\b"),
    _term("embedded systems", r"\bembedded (?:systems|software|c)\b"),
    _term("rtos", r"\brtos\b|\breal-time operating"),
    _term("fpga"),
    # mobile
    _term("ios", r"(?-i:\biOS\b)"),
    _term("android"),
    _term("flutter"),
)

_BY_NAME = {term.name: term for term in VOCABULARY}

# How people write a vocabulary term in a profile.
ALIASES: dict[str, str] = {
    "golang": "go",
    "cpp": "c++",
    "js": "javascript",
    "ts": "typescript",
    "k8s": "kubernetes",
    "postgresql": "postgres",
    "sklearn": "scikit-learn",
    "huggingface": "hugging face",
    "node": "node.js",
    "nodejs": "node.js",
    "reactjs": "react",
    "react.js": "react",
    "nextjs": "next.js",
    "vuejs": "vue",
    "google cloud": "gcp",
    "google cloud platform": "gcp",
    "amazon web services": "aws",
    "llm": "llms",
    "large language models": "llms",
    "ml": "machine learning",
    "dl": "deep learning",
    "cv": "computer vision",
    "rl": "reinforcement learning",
    "ros2": "ros",
    "spring boot": "spring",
    "ruby on rails": "rails",
    "restful apis": "rest apis",
    "rest api": "rest apis",
    "rest": "rest apis",
    "mongo": "mongodb",
    "pyspark": "spark",
    "tailwind": "css",
    "html5": "html",
    "css3": "css",
    "mlflow": "mlops",
    "github": "git",
    "gitlab": "git",
}

_SPLIT = re.compile(r"\s*[/,;()]\s*")


def _known(piece: str) -> Term | None:
    """The vocabulary term a profile entry names, by alias or by the term's own pattern."""
    name = ALIASES.get(piece.lower(), piece.lower())
    if name in _BY_NAME:
        return _BY_NAME[name]
    spellings = {piece, piece.replace(" ", "-"), piece.replace(" ", ""), piece.replace("-", " ")}
    return next((term for term in VOCABULARY for s in spellings if term.pattern.fullmatch(s)), None)


def profile_terms(entries: Iterable[str]) -> tuple[Term, ...]:
    """The profile's skills as terms: a vocabulary term when known, the entry itself otherwise.

    "C/C++" is two skills; "PostgreSQL" and "Scikit Learn" are the vocabulary's
    "postgres" and "scikit-learn"; an entry the vocabulary doesn't know
    ("Unreal Engine") is matched literally, word-bounded.
    """
    found: dict[str, Term] = {}
    for entry in entries:
        whole = re.sub(r"\s+", " ", entry).strip()
        pieces = [whole] if _known(whole) else _SPLIT.split(whole)
        for piece in (p.strip() for p in pieces):
            term = _known(piece)
            if term is not None:
                found.setdefault(term.name, term)
            elif len(piece) >= 2:
                found.setdefault(piece.lower(), _term(piece.lower()))
    return tuple(found.values())


# --- the posting side --------------------------------------------------------------


@dataclass(frozen=True)
class Mention:
    term: str  # the vocabulary (or profile) term
    quote: str  # the posting's text that matched, verbatim
    preferred: bool  # only ever named as nice-to-have
    group: int  # mentions sharing a group are alternatives - any one satisfies it


_HEADER_MAX = 70
_PREFERRED_HEADER = re.compile(
    r"\b(?:preferred|nice[\s-]to[\s-]haves?|bonus|good[\s-]to[\s-]have|pluses|desired|"
    r"ideal(?:ly)?|extra credit|stand out|would be great|not required)\b",
    re.IGNORECASE,
)
_PREFERRED_LINE = re.compile(
    r"\b(?:preferred|nice[\s-]to[\s-]have|a plus|is a bonus|bonus points|familiarity with|"
    r"exposure to|not required|desirable)\b",
    re.IGNORECASE,
)


_BULLET = re.compile(r"^\s*(?:[-–•*·▪●◦]|\d+[.)])\s")
_HEADER_START = re.compile(
    r"^(?:(?:basic|minimum|required|preferred|desired|additional|key)\s+)?"
    r"(?:qualifications|requirements|responsibilities|skills|nice[\s-]to[\s-]haves?|bonus|"
    r"about|what you|who you|you (?:have|bring|will|might)|benefits|perks|compensation|"
    r"the role|the team|why|we offer|salary|pay|education|experience)\b",
    re.IGNORECASE,
)


def _is_header(line: str) -> bool:
    """A short, un-bulleted line that ends in ':', shouts, or starts like a header."""
    if _BULLET.match(line):
        return False
    text = line.strip(" \t#*")
    if not 0 < len(text) <= _HEADER_MAX or text.endswith((".", ",", ";")):
        return False
    letters = [c for c in text if c.isalpha()]
    shouting = len(letters) >= 4 and sum(c.isupper() for c in letters) / len(letters) > 0.6
    return text.endswith(":") or shouting or bool(_HEADER_START.match(text))


_SENTENCE_END = re.compile(r"(?<=[.;!?])\s+")
# "PyTorch, TensorFlow, or JAX", "a language such as Go / Rust": any one will do.
_ALTERNATIVES = re.compile(
    r"\bor\b|\bsuch as\b|\be\.g\.|\bincluding\b|\bany of\b|\bone or more\b|\blike\b|"
    r"(?<=\w)\s*/\s*(?=\w)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Segment:
    start: int  # offset of the sentence in the text
    text: str
    preferred: bool  # under a nice-to-have header, or says so itself
    alternatives: bool  # lists options rather than requirements


def segments(text: str) -> list[Segment]:
    """Each sentence of each line, with its nice-to-have and any-of flags."""
    found: list[Segment] = []
    in_preferred_section = False
    offset = 0
    for line in text.split("\n"):
        if _is_header(line):
            # Any header ends the section before it; a preferred-looking one starts a new one.
            in_preferred_section = bool(_PREFERRED_HEADER.search(line))
        position = 0
        for sentence in _SENTENCE_END.split(line):
            at = line.index(sentence, position)
            position = at + len(sentence)
            found.append(
                Segment(
                    offset + at,
                    sentence,
                    in_preferred_section or bool(_PREFERRED_LINE.search(sentence)),
                    bool(_ALTERNATIVES.search(sentence)),
                )
            )
        offset += len(line) + 1
    return found


def posting_mentions(text: str | None, terms: Iterable[Term]) -> list[Mention]:
    """Every term the text names, once each, grouped into requirements.

    A term belongs to the sentence that first names it. Two or more terms
    first named in one sentence that offers alternatives ("PyTorch or JAX",
    "such as", "e.g.") form one any-of requirement and share a `group`;
    every other term is a requirement of its own.
    """
    if not text:
        return []
    parts = segments(text)
    starts = [seg.start for seg in parts]
    found: list[
        tuple[int, int, Term, str, bool]
    ] = []  # (segment, term order, term, quote, preferred)
    for order, term in enumerate(terms):
        matches = list(term.pattern.finditer(text))
        if not matches:
            continue
        where = [bisect.bisect_right(starts, m.start()) - 1 for m in matches]
        only_preferred = all(parts[i].preferred for i in where)
        found.append((where[0], order, term, matches[0].group(0).strip(), only_preferred))
    found.sort(key=lambda item: (item[0], item[1]))

    per_segment: dict[int, int] = {}
    for segment, *_ in found:
        per_segment[segment] = per_segment.get(segment, 0) + 1
    mentions: list[Mention] = []
    shared_group: dict[int, int] = {}  # segment -> its any-of group
    next_group = 0
    for segment, _, term, quote, only_preferred in found:
        shared = parts[segment].alternatives and per_segment[segment] > 1
        if shared and segment in shared_group:
            group = shared_group[segment]
        else:
            group, next_group = next_group, next_group + 1
            if shared:
                shared_group[segment] = group
        mentions.append(Mention(term.name, quote, only_preferred, group))
    return mentions


def vocabulary_with(profile: Iterable[Term]) -> tuple[Term, ...]:
    """The vocabulary plus any profile term it doesn't already cover."""
    extra = tuple(t for t in profile if t.name not in _BY_NAME)
    return (*VOCABULARY, *extra)
