"""Badge-timed species windows from the RetroAchievements Professor Oak subset.

Every species achievement reads "Register a <species> <rule>", where the rule
fixes how many badges the player may hold at that moment. Windows are measured
in *stages*: the number of leading gates already beaten (0 before Roxanne, 8
once Winona is down), plus one more stage after becoming Champion.
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

BADGE_ORDER = (
    "Stone",
    "Dynamo",
    "Heat",
    "Knuckle",
    "Balance",
    "Mind",
    "Rain",
    "Feather",
)
CHAMPION_STAGE = len(BADGE_ORDER) + 1

OPEN = "open"
UPCOMING = "upcoming"
CLOSED = "closed"

Range = tuple[int, int]

_BEFORE_FIRST = "before obtaining the Stone Badge"
_AFTER_CHAMPION = "after becoming Champion"
_HOLDING = re.compile(
    r"while holding only the (?P<badges>.+?) Badges?"
    r"(?: or after (?P<extra>becoming Champion|also obtaining the (?P<next>\w+) Badge))?"
)
_RULE_SENTENCE = re.compile(
    r"Register an? (?P<species>.+?) "
    r"(?P<rule>(?:before|while|after)\b.*)$"
)


@dataclass(frozen=True, slots=True)
class PocWindow:
    ranges: tuple[Range, ...]

    def state(self, stage: int) -> str:
        if any(low <= stage <= high for low, high in self.ranges):
            return OPEN
        if any(low > stage for low, _high in self.ranges):
            return UPCOMING
        return CLOSED

    def open_until(self, stage: int) -> int | None:
        """Last stage of the open range containing `stage`, if one does."""
        ends = [high for low, high in self.ranges if low <= stage <= high]
        return max(ends) if ends else None

    def next_open(self, stage: int) -> int | None:
        starts = [low for low, _high in self.ranges if low > stage]
        return min(starts) if starts else None

    def describe(self, stage_label: Callable[[int], str]) -> str:
        parts = []
        for low, high in self.ranges:
            if low == high:
                parts.append(stage_label(low))
            elif high >= CHAMPION_STAGE:
                parts.append(f"{stage_label(low)} onward")
            else:
                parts.append(f"{stage_label(low)} to {stage_label(high)}")
        return " + ".join(parts)


def parse_window(rule: str) -> PocWindow:
    text = rule.strip().rstrip(".")
    if text == _BEFORE_FIRST:
        return PocWindow(((0, 0),))
    if text == _AFTER_CHAMPION:
        return PocWindow(((CHAMPION_STAGE, CHAMPION_STAGE),))
    match = _HOLDING.fullmatch(text)
    if match is None:
        raise ValueError(f"Unrecognised Professor Oak window rule: {rule!r}")
    held = tuple(re.split(r",\s*|\s+and\s+", match["badges"]))
    if held != BADGE_ORDER[: len(held)]:
        raise ValueError(f"Badges are not in gate order: {rule!r}")
    stage = len(held)
    extra = match["extra"]
    if extra is None:
        return PocWindow(((stage, stage),))
    if extra == "becoming Champion":
        return PocWindow(((stage, stage), (CHAMPION_STAGE, CHAMPION_STAGE)))
    if match["next"] != BADGE_ORDER[stage]:
        raise ValueError(f"Badge after the window is out of order: {rule!r}")
    return PocWindow(((stage, CHAMPION_STAGE),))


def species_constant(name: str) -> str:
    return "SPECIES_" + re.sub(r"[^A-Z0-9]+", "_", name.upper()).strip("_")


def species_rule(description: str) -> tuple[tuple[str, ...], str] | None:
    """Species constants and rule text of a "Register ..." achievement."""
    match = _RULE_SENTENCE.match(description.strip())
    if match is None:
        return None
    names = re.split(r",\s*|\s+or\s+", match["species"])
    return tuple(species_constant(name) for name in names), match["rule"]


def load_windows(path: Path) -> dict[str, PocWindow]:
    document = json.loads(path.read_text(encoding="utf-8"))
    return windows_from_document(document)


def windows_from_document(document: dict[str, Any]) -> dict[str, PocWindow]:
    windows: dict[str, PocWindow] = {}
    for entry in document["achievements"]:
        window = parse_window(str(entry["rule"]))
        for species in entry["species"]:
            if species in windows:
                raise ValueError(f"Duplicate Professor Oak window for {species}")
            windows[str(species)] = window
    return windows
