"""What in a posting points at one resume or another (roadmap 2.2).

Two kinds of signal, both plain regular expressions defined here - never read
from the resumes themselves:

- **Title words**, each with a `Tier`. The title is the strongest evidence a
  posting gives, and when it names more than one area the higher tier wins.
  The order encodes decisions made on 2026-11-27: the *role* beats the *topic*
  ("Research Scientist, Computer Vision" -> research), data science and quant
  research are ml, any vision / robotics / autonomy / graphics word is cv, any
  ML / AI / LLM / inference / MLOps word is ml (ML infrastructure included), and
  a specific software word (backend, embedded, data engineer, ...) keeps sde.
  Two of them were changed on 2026-12-02, against 72 titles I labelled by hand,
  because a title can mislead: **"research engineer"** is no longer ml by title -
  it is research when the description reads like research (`research_mentions`),
  else the other title words and the description decide (`chooser.py`); and a
  vision word in a title that also says **software** ("Software Engineer,
  Perception", "C++ Engineer (Computer Vision ...)") is sde unless the
  description is strongly vision work (`has_software_role`).
- **Description keywords**, grouped. A group counts once however often it
  appears, so a company blurb that says "AI" twenty times is still one group.
  A *strong* group is the work itself - a tool or technique (PyTorch, model
  training, object detection, SLAM, sensor calibration, publications); a weak
  one is only the topic (machine learning, computer vision, robotics), which a
  company blurb names as readily as a job does ("Anduril is committed to
  bringing autonomy, AI, computer vision, sensor fusion ..."). Descriptions
  decide only when the title names no area at all ("Software Engineer",
  "Member of Technical Staff").

Every signal keeps the text it matched, verbatim, so each choice can be checked
by a person.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import IntEnum, StrEnum

from app.profile.model import ResumeKey


class Where(StrEnum):
    TITLE = "title"
    DESCRIPTION = "description"


class Tier(IntEnum):
    """How decisive a title word is - the highest tier in the title wins."""

    SOFTWARE = 1  # backend, embedded, data engineer, SRE ... -> sde
    ML_TOPIC = 2  # machine learning, AI, LLM, inference, MLOps -> ml
    CV_TOPIC = 3  # vision, perception, imaging, robotics, autonomy, graphics -> cv
    ML_ROLE = 4  # applied scientist, robot learning -> ml
    RESEARCH_ENGINEER = 5  # research engineer -> research, if the description agrees
    RESEARCH_ROLE = 6  # research scientist, researcher, research intern -> research
    DATA_SCIENCE = 7  # data scientist, quant research -> ml


@dataclass(frozen=True)
class Signal:
    track: ResumeKey
    name: str  # the rule, e.g. "perception"
    where: Where
    quote: str  # the posting's text that matched, verbatim
    tier: Tier | None = None  # title signals only
    strong: bool = False  # description signals: the work itself, not just its topic


@dataclass(frozen=True)
class _Rule:
    track: ResumeKey
    name: str
    pattern: re.Pattern[str]
    tier: Tier | None = None
    strong: bool = False


def _title(track: ResumeKey, tier: Tier, name: str, pattern: str) -> _Rule:
    return _Rule(track, name, re.compile(pattern, re.IGNORECASE), tier)


def _desc(track: ResumeKey, name: str, pattern: str, *, strong: bool = False) -> _Rule:
    return _Rule(track, name, re.compile(pattern, re.IGNORECASE), strong=strong)


# --- title words ----------------------------------------------------------------

TITLE_RULES: tuple[_Rule, ...] = (
    # data science / quant research -> ml, even "Research Data Scientist" (decided)
    _title("ml", Tier.DATA_SCIENCE, "data science", r"\bdata[\s-]scien(?:ce|tists?)\b"),
    _title("ml", Tier.DATA_SCIENCE, "quant research", r"\bquant(?:itative)?\s+research"),
    # the research role, whatever its topic
    _title("research", Tier.RESEARCH_ROLE, "researcher", r"\bresearchers?\b"),
    _title(
        "research",
        Tier.RESEARCH_ROLE,
        "scientist",
        # not "applied / data / ML / AI scientist" - those are ml - nor "engineering scientist"
        r"(?<!applied\s)(?<!data\s)(?<!learning\s)(?<!\bml\s)(?<!\bai\s)(?<!engineering\s)"
        r"\bscientists?\b",
    ),
    _title(
        "research",
        Tier.RESEARCH_ROLE,
        "research",
        r"\bresearch\b(?!\s+(?:engineer|software|(?:and|&)\s+development))",
    ),
    _title("research", Tier.RESEARCH_ROLE, "postdoc", r"\bpost-?doc"),
    # a research engineer is research when the description is research-like (2026-12-02)
    _title(
        "research",
        Tier.RESEARCH_ENGINEER,
        "research engineer",
        r"\bresearch\s+engineer(?:ing|s)?\b",
    ),
    # applied ML roles -> ml (decided: applied scientist is ml)
    _title("ml", Tier.ML_ROLE, "applied scientist", r"\bapplied\s+scientists?\b"),
    _title("ml", Tier.ML_ROLE, "ML scientist", r"\b(?:machine\s+learning|ml|ai)\s+scientists?\b"),
    _title(
        "ml",
        Tier.ML_ROLE,
        "robot learning",
        r"\brobot(?:ic)?\s+learning\b|\breinforcement\s+learning\b|\bimitation\s+learning\b",
    ),
    # vision, robotics, graphics -> cv (decided: any vision word, VLM included)
    _title("cv", Tier.CV_TOPIC, "vision", r"\bvision\b|\bvlms?\b"),
    _title("cv", Tier.CV_TOPIC, "perception", r"\bperception\b"),
    _title("cv", Tier.CV_TOPIC, "imaging", r"\bimag(?:e|es|ing)\b"),
    _title(
        "cv",
        Tier.CV_TOPIC,
        "3D / mapping",
        r"\b3d\b|\bslam\b|\bmaps?\s+(?:and|&)\s+locali[sz]ation\b"
        r"|\blocali[sz]ation,?\s+(?:and|&)\s+mapping\b",
    ),
    _title(
        "cv",
        Tier.CV_TOPIC,
        "sensors",
        r"\blidar\b|\bpoint[\s-]clouds?\b|\bsensor\s+fusion\b|\bcameras?\b",
    ),
    _title(
        "cv",
        Tier.CV_TOPIC,
        "video understanding",
        r"\bvideo\s+(?:understanding|intelligence|analytics|perception|generation)\b",
    ),
    _title("cv", Tier.CV_TOPIC, "robotics", r"\brobot(?:s|ics?)?\b|\broboticists?\b"),
    _title("cv", Tier.CV_TOPIC, "autonomy", r"\bautonom(?:y|ous)\b|\bself[\s-]driving\b|\badas\b"),
    _title("cv", Tier.CV_TOPIC, "graphics", r"\bgraphics\b|\brender(?:ing|er)\b"),
    # ML / AI -> ml (decided: any AI word in the title, ML infrastructure included)
    _title(
        "ml",
        Tier.ML_TOPIC,
        "machine learning",
        r"\bmachine[\s-]learning\b|\bml\b|\baiml\b|\bmlops\b|\bdeep\s+learning\b",
    ),
    _title(
        "ml",
        Tier.ML_TOPIC,
        "AI",
        r"\bai\b|\bgen\s?ai\b|\bgenerative\b|\bartificial\s+intelligence\b",
    ),
    _title(
        "ml",
        Tier.ML_TOPIC,
        "LLM / NLP",
        r"\bllms?\b|\bnlp\b|\bagentic\b|\blanguage\s+models?\b|\bfoundation\s+models?\b",
    ),
    _title("ml", Tier.ML_TOPIC, "inference", r"\binference\b"),
    # a specific kind of software work -> sde, and the description isn't consulted
    _title(
        "sde",
        Tier.SOFTWARE,
        "web / mobile",
        r"\b(?:back|front)[\s-]?end\b|\bfull[\s-]?stack\b|\bweb\b|\bui\b|\bux\b"
        r"|\bmobile\b|\bios\b|\bandroid\b",
    ),
    _title(
        "sde",
        Tier.SOFTWARE,
        "embedded",
        r"\bembedded\b|\bfirmware\b|\bflight\s+software\b|\bavionics\b",
    ),
    _title(
        "sde",
        Tier.SOFTWARE,
        "infrastructure",
        r"\binfra(?:structure)?\b|\bplatforms?\b|\bsite\s+reliability\b|\bsre\b|\bdevops\b"
        r"|\bcloud\b|\breliability\b",
    ),
    _title(
        "sde",
        Tier.SOFTWARE,
        "systems",
        r"\bsystems?\b|\bdistributed\b|\bnetwork(?:ing)?\b|\bsecurity\b|\bcompilers?\b"
        r"|\bkernel\b|\bdatabases?\b|\bstorage\b|\bperformance\b|\bhpc\b|\bsimulations?\b",
    ),
    _title(
        "sde", Tier.SOFTWARE, "data engineering", r"\bdata\s+engineer(?:ing|s)?\b|\banalytics\b"
    ),
    _title(
        "sde",
        Tier.SOFTWARE,
        "product / client",
        r"\bforward[\s-]deployed\b|\bproduct\s+engineer(?:ing)?\b"
        r"|\bapplications?\s+(?:developer|engineer)\b|\bsolutions?\s+engineer\b"
        r"|\bquant(?:itative)?\s+(?:software\s+)?developer\b",
    ),
)

# --- description keywords --------------------------------------------------------

DESCRIPTION_RULES: tuple[_Rule, ...] = (
    # ml - strong: the work itself (tools, training, serving, learned policies)
    _desc(
        "ml",
        "ML frameworks",
        r"\bpytorch\b|\btensorflow\b|\bjax\b|\bkeras\b|\bscikit-learn\b|\bsklearn\b"
        r"|\bhugging\s?face\b|\bxgboost\b",
        strong=True,
    ),
    _desc(
        "ml",
        "model training",
        r"\btrain(?:ing)?\s+(?:and\s+\w+\s+)?(?:\w+\s+)?models\b|\bmodel\s+training\b"
        r"|\bfine-?tun\w*|\bpost-?training\b|\bpre-?training\b",
        strong=True,
    ),
    _desc(
        "ml",
        "model inference",
        r"\bmodel\s+(?:inference|serving)\b|\binference\s+(?:optimization|engine|latency|serving)\b"
        r"|\bcuda\b|\bgpu\s+kernels?\b",
        strong=True,
    ),
    _desc(
        "ml",
        "robot learning",
        r"\breinforcement\s+learning\b|\bimitation\s+learning\b|\brobot\s+learning\b"
        r"|\blearn(?:ed|ing)[\s-]based\b"
        r"|\b(?:manipulation|control|robot|visuomotor|learned)\s+polic(?:y|ies)\b",
        strong=True,
    ),
    # ml - weak: the topic, which a company blurb mentions too
    _desc("ml", "machine learning", r"\bmachine\s+learning\b|\bdeep\s+learning\b|\bneural\s+net"),
    _desc(
        "ml",
        "LLMs",
        r"\bllms?\b|\blarge\s+language\s+models?\b|\btransformers?\b|\bprompt\s+engineering\b",
    ),
    _desc(
        "ml",
        "statistics",
        r"\bstatistic(?:s|al)\b|\bprobability\b|\blinear\s+algebra\b|\bfeature\s+engineering\b",
    ),
    # cv - strong: vision techniques
    _desc(
        "cv",
        "vision techniques",
        r"\bopencv\b|\bimage\s+(?:processing|quality)\b|\bobject\s+detection\b|\bsegmentation\b"
        r"|\b3d\s+reconstruction\b|\bpoint\s+clouds?\b|\bslam\b|\bphotogrammetry\b"
        r"|\bmulti-view\b|\bdepth\s+estimation\b|\bstructure\s+from\s+motion\b",
        strong=True,
    ),
    _desc(
        "cv",
        "sensor calibration",
        r"\b(?:sensor|camera|lidar)s?\s+calibration\b|\bcalibration\s+of\s+(?:the\s+)?sensors?\b"
        r"|\bextrinsics?\b",
        strong=True,
    ),
    # cv - weak: the topic
    _desc("cv", "computer vision", r"\bcomputer\s+vision\b|\bperception\b"),
    _desc("cv", "sensors", r"\blidar\b|\bcameras?\b|\bsensor\s+fusion\b|\bimaging\b"),
    _desc(
        "cv",
        "robotics",
        r"\bros2?\b|\brobotics\b|\bautonomous\s+(?:vehicles?|systems|driving)\b"
        r"|\bself-driving\b|\bmotion\s+planning\b",
    ),
    # research - strong: publishing
    _desc(
        "research",
        "publications",
        r"\bpublications?\b|\bpublished\s+(?:research|papers?|work)\b|\bpeer-reviewed\b"
        r"|\bfirst-author\b",
        strong=True,
    ),
    _desc(
        "research",
        "venues",
        r"\bneurips\b|\bicml\b|\biclr\b|\bcvpr\b|\biccv\b|\beccv\b|\bemnlp\b|\bsiggraph\b",
        strong=True,
    ),
    # research - weak
    _desc("research", "PhD", r"\bph\.?\s?d\b"),
    _desc(
        "research",
        "research agenda",
        r"\bresearch\s+(?:agenda|directions?|questions?)\b|\bnovel\s+(?:research|methods)\b",
    ),
    # sde - all count the same: they only have to be outnumbered
    _desc(
        "sde",
        "web stack",
        r"\breact\b|\btypescript\b|\bjavascript\b|\bnode\.?js\b|\bfront-?end\b|\bback-?end\b"
        r"|\bfull[\s-]?stack\b|\bdjango\b|\brails\b|\bgraphql\b|\brest(?:ful)?\s+apis?\b",
    ),
    _desc(
        "sde",
        "cloud / infra",
        r"\bkubernetes\b|\bdocker\b|\bterraform\b|\baws\b|\bgcp\b|\bazure\b|\bci/cd\b"
        r"|\bmicroservices?\b",
    ),
    _desc(
        "sde",
        "systems",
        r"\bdistributed\s+systems\b|\bdatabases?\b|\bpostgres\w*\b|\bsql\b|\bkafka\b"
        r"|\blow[\s-]latency\b|\bconcurren\w+",
    ),
    _desc("sde", "languages", r"\bjava\b|\bgolang\b|\bc\+\+|\brust\b|\bc#|\.net\b"),
    _desc(
        "sde",
        "shipping software",
        r"\bcode\s+reviews?\b|\bunit\s+tests?\b|\bproduction\s+(?:code|systems|services)\b",
    ),
)


def _find(rules: tuple[_Rule, ...], text: str, where: Where) -> list[Signal]:
    found = []
    for rule in rules:
        match = rule.pattern.search(text)
        if match:
            found.append(
                Signal(rule.track, rule.name, where, match.group(0), rule.tier, rule.strong)
            )
    return found


# Title words for the role itself being software, as opposed to a topic: "Software Engineer,
# Perception", "C++ Engineer (Computer Vision ...)", "Embedded Software Developer".
_SOFTWARE_ROLE = re.compile(r"\bsoftware\b|\bc\+\+|\bdevelopers?\b", re.IGNORECASE)
_RESEARCH_WORD = re.compile(r"\bresearch(?:ers?)?\b", re.IGNORECASE)


def has_software_role(title: str) -> bool:
    return bool(_SOFTWARE_ROLE.search(title))


_RESEARCHERS = re.compile(r"\bresearchers\b", re.IGNORECASE)
_SHIPS = re.compile(
    r"\bships?\b|\bshipping\b|\bshipped\b"
    r"|\bproduction[- ](?:grade|ready|services?|systems?|features?|code|environment)\b"
    r"|\bto production\b|\bin production\b|\bcustomer[- ]facing\b|\bproduct(?:ion)?[- ]minded\b",
    re.IGNORECASE,
)


def researcher_mentions(description: str | None) -> int:
    """How many times the description says "researchers" (plural). A role that *serves*
    researchers - RL infrastructure, security for the training stack - says it a lot (4 to 5
    on the Anthropic ones); a research role itself says it 0 to 2 times."""
    return len(_RESEARCHERS.findall(description)) if description else 0


def ship_mentions(description: str | None) -> int:
    """How many times it talks about shipping / production work ("ships to production",
    "production-grade features"). 4 to 7 on the engineering-flavoured research engineers,
    at most 3 on the ones I labelled research."""
    return len(_SHIPS.findall(description)) if description else 0


def research_mentions(description: str | None) -> int:
    """How many times the description says "research" / "researcher(s)" - a posting that
    reads like research says it often (3 to 24 on the postings I labelled research; 0 to 2
    on the software roles)."""
    return len(_RESEARCH_WORD.findall(description)) if description else 0


def title_signals(title: str) -> list[Signal]:
    """Every title rule that matches, in rule order (highest tier first)."""
    return _find(TITLE_RULES, title, Where.TITLE)


def description_signals(description: str | None) -> list[Signal]:
    """Every description group present - once each, however often it appears."""
    if not description:
        return []
    return _find(DESCRIPTION_RULES, description, Where.DESCRIPTION)
