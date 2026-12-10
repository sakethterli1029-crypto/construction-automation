"""Fuzzy section_name matching against the locked Custom Section Directory.

CLAUDE.md workflow rule #1: score >= 85 and unambiguous -> auto-map; otherwise
never guess, offer an Interactive List. Aliases come from fixtures/glossary.json.
"""
import re
from dataclasses import dataclass
from typing import List, Mapping, Optional, Sequence

from rapidfuzz import fuzz

AUTO_THRESHOLD = 85
AMBIGUITY_MARGIN = 5
CONFLICT_CAP = 70.0

WORD_FIXES = {
    "blk": "block", "blok": "block", "bloc": "block", "flr": "floor", "flor": "floor", "grnd": "ground",
    "slb": "slab", "terace": "terrace", "foundtion": "foundation", "community": "comm", "ff": "fl1",
    "f1": "fl1", "f2": "fl2", "f3": "fl3",
}
PHRASES = [
    ("pehli manzil", "fl1"), ("pahli manzil", "fl1"), ("doosri manzil", "fl2"), ("dusri manzil", "fl2"),
    ("teesri manzil", "fl3"), ("tisri manzil", "fl3"), ("1st floor", "fl1"), ("first floor", "fl1"),
    ("2nd floor", "fl2"), ("second floor", "fl2"), ("3rd floor", "fl3"), ("third floor", "fl3"),
    ("ground floor", "gf"), ("foundation", "fdn"), ("neev", "fdn"), ("lenter", "slab"), ("chhat", "slab"),
]
_LEVEL_RE = re.compile(r"^(fl\d+|gf|fdn|terrace)$")


def normalize(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", " ", text.lower())
    s = " ".join(WORD_FIXES.get(w, w) for w in s.split())
    for phrase, canonical in PHRASES:
        s = re.sub(rf"\b{phrase}\b", canonical, s)
    return re.sub(r"\bfl (\d)\b", r"fl\1", s)


def _levels(norm: str) -> set:
    return {w for w in norm.split() if _LEVEL_RE.match(w)}


def _blocks(norm: str) -> set:
    return {a or b for a, b in re.findall(r"\bblock ([a-z])\b|\b([a-z]) block\b", norm)}


@dataclass(frozen=True)
class Section:
    section_id: str
    section_name: str


@dataclass(frozen=True)
class ScoredSection:
    section: Section
    score: float


@dataclass(frozen=True)
class MatchResult:
    matched: Optional[Section]            # set only when it is safe to auto-map
    ranked: Sequence[ScoredSection]       # best first; used to order the list


def match_section(typed: Optional[str], sections: Sequence[Section],
                  aliases: Mapping[str, List[str]]) -> MatchResult:
    query = normalize(typed or "")
    if not query:
        return MatchResult(None, [ScoredSection(s, 0.0) for s in sections])
    q_levels, q_blocks = _levels(query), _blocks(query)
    # A block letter the project does not have at all is never auto-mapped.
    known_blocks = set()
    for section in sections:
        for name in [section.section_name, *aliases.get(section.section_id, [])]:
            known_blocks |= _blocks(normalize(name))
    unknown_block = bool(q_blocks) and not q_blocks & known_blocks
    ranked = []
    for section in sections:
        official = normalize(section.section_name)
        names = [official] + [normalize(a) for a in aliases.get(section.section_id, [])]
        score = max(fuzz.WRatio(query, n) for n in names)
        # A different floor or block is a different place however similar the text is.
        levels, blocks = _levels(official), _blocks(official)
        if (q_levels and levels and not q_levels & levels) or (q_blocks and blocks and not q_blocks & blocks):
            score = min(score, CONFLICT_CAP)
        ranked.append(ScoredSection(section, score))
    ranked.sort(key=lambda r: (-r.score, r.section.section_id))
    matched = None
    if ranked and not unknown_block and ranked[0].score >= AUTO_THRESHOLD:
        runner_up = ranked[1].score if len(ranked) > 1 else 0.0
        top = ranked[0].score
        if top - runner_up >= AMBIGUITY_MARGIN or (top == 100 and runner_up < 100):
            matched = ranked[0].section
    return MatchResult(matched, ranked)
