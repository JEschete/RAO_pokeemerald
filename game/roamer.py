"""Latias/Latios roamer tracker mirroring src/roamer.c.

The roamer's map lives in EWRAM (sRoamerLocation), not the save, and it is
re-rolled on every map load:

* Crossing a seamless map border (LoadMapFromCameraTransition) calls
  RoamerMove: 1/16 of the time it jumps to a random location set, otherwise
  it hops to a neighbour listed in the set that starts with its current map.
  That neighbour may not be the map *the player* was on two map loads ago.
* Any warp (door, cave, Fly, Teleport, Dig, Escape Rope, whiteout) and
  loading a save call RoamerMoveToOtherLocationSet: a uniform jump to any
  other set-starting route.
* Fleeing from the roamer, or it fleeing, also jumps it to another set.
"""

from dataclasses import dataclass
from fractions import Fraction

from retroarch_overlay.core.contracts import MemoryReader
from retroarch_overlay.models import PanelRow, PanelSection

from .text import display_constant_with_numbers as _display_constant

ROAMER_OFFSET = 0x31DC
ROAMER_SIZE = 0x1C
# sLocationHistory[3][2] immediately precedes sRoamerLocation[2] in EWRAM.
ROAMER_HISTORY_ADDRESS = 0x0203BC80
ROAMER_LOCATION_ADDRESS = 0x0203BC86
ROAMER_MAP_GROUP = 0
ROAMER_ENCOUNTER_CHANCE = Fraction(1, 4)
RANDOM_JUMP_CHANCE = Fraction(1, 16)

# sRoamerLocations: the first map of each set is where the roamer is, the rest
# are where a border crossing can move it to.
ROAMER_LOCATION_SETS: tuple[tuple[str, ...], ...] = (
    ("Route110", "Route111", "Route117", "Route118", "Route134"),
    ("Route111", "Route110", "Route117", "Route118"),
    ("Route117", "Route111", "Route110", "Route118"),
    ("Route118", "Route117", "Route110", "Route111", "Route119", "Route123"),
    ("Route119", "Route118", "Route120"),
    ("Route120", "Route119", "Route121"),
    ("Route121", "Route120", "Route122", "Route123"),
    ("Route122", "Route121", "Route123"),
    ("Route123", "Route122", "Route118"),
    ("Route124", "Route121", "Route125", "Route126"),
    ("Route125", "Route124", "Route127"),
    ("Route126", "Route124", "Route127"),
    ("Route127", "Route125", "Route126", "Route128"),
    ("Route128", "Route127", "Route129"),
    ("Route129", "Route128", "Route130"),
    ("Route130", "Route129", "Route131"),
    ("Route131", "Route130", "Route132"),
    ("Route132", "Route131", "Route133"),
    ("Route133", "Route132", "Route134"),
    ("Route134", "Route133", "Route110"),
)
ROAMER_MAPS = tuple(location_set[0] for location_set in ROAMER_LOCATION_SETS)
_NEIGHBOURS = {location_set[0]: location_set[1:] for location_set in ROAMER_LOCATION_SETS}

# Seamless (walk/surf) borders from data/maps/*/map.json for every town and
# route that touches a roamer route.
WALK_BORDERS: dict[str, tuple[str, ...]] = {
    "SlateportCity": ("Route109", "Route110", "Route134"),
    "MauvilleCity": ("Route110", "Route111", "Route117", "Route118"),
    "FortreeCity": ("Route119", "Route120"),
    "LilycoveCity": ("Route121", "Route124"),
    "MossdeepCity": ("Route124", "Route125", "Route127"),
    "EverGrandeCity": ("Route128",),
    "VerdanturfTown": ("Route116", "Route117"),
    "PacifidlogTown": ("Route131", "Route132"),
    "Route103": ("OldaleTown", "Route110"),
    "Route110": ("MauvilleCity", "Route103", "SlateportCity"),
    "Route111": ("MauvilleCity", "Route112", "Route113"),
    "Route112": ("LavaridgeTown", "Route111", "Route113"),
    "Route113": ("FallarborTown", "Route111", "Route112"),
    "Route117": ("MauvilleCity", "VerdanturfTown"),
    "Route118": ("MauvilleCity", "Route119", "Route123"),
    "Route119": ("FortreeCity", "Route118"),
    "Route120": ("FortreeCity", "Route121"),
    "Route121": ("LilycoveCity", "Route120", "Route122"),
    "Route122": ("Route121", "Route123"),
    "Route123": ("Route118", "Route122"),
    "Route124": ("LilycoveCity", "MossdeepCity", "Route125", "Route126"),
    "Route125": ("MossdeepCity", "Route124"),
    "Route126": ("Route124", "Route127"),
    "Route127": ("MossdeepCity", "Route126", "Route128"),
    "Route128": ("EverGrandeCity", "Route127", "Route129"),
    "Route129": ("Route128", "Route130"),
    "Route130": ("Route129", "Route131"),
    "Route131": ("PacifidlogTown", "Route130"),
    "Route132": ("PacifidlogTown", "Route133"),
    "Route133": ("Route132", "Route134"),
    "Route134": ("Route133", "SlateportCity"),
}


def warp_odds(current: str) -> dict[str, Fraction]:
    """RoamerMoveToOtherLocationSet: uniform over every other set start."""
    others = [name for name in ROAMER_MAPS if name != current]
    return {name: Fraction(1, len(others)) for name in others}


def border_odds(current: str, excluded: str | None) -> dict[str, Fraction]:
    """RoamerMove after a seamless crossing.

    ``excluded`` is the player's map two loads back *after* the crossing,
    i.e. sLocationHistory[1] before it.
    """
    odds = {name: RANDOM_JUMP_CHANCE * share for name, share in warp_odds(current).items()}
    neighbours = [name for name in _NEIGHBOURS.get(current, ()) if name != excluded]
    if not neighbours:
        return warp_odds(current)
    hop = (1 - RANDOM_JUMP_CHANCE) / len(neighbours)
    for name in neighbours:
        odds[name] = odds.get(name, Fraction(0)) + hop
    return odds


@dataclass(frozen=True, slots=True)
class RoamerState:
    species_id: int
    level: int
    hp: int
    status: int
    location: tuple[int, int]
    history: tuple[tuple[int, int], tuple[int, int], tuple[int, int]]


def read_roamer(memory: MemoryReader, save_block_1: int) -> RoamerState | None:
    roamer = memory.read_memory(save_block_1 + ROAMER_OFFSET, ROAMER_SIZE)
    if len(roamer) < ROAMER_SIZE or not roamer[0x13]:
        return None
    ewram = memory.read_memory(ROAMER_HISTORY_ADDRESS, 8)
    return RoamerState(
        species_id=int.from_bytes(roamer[0x08:0x0A], "little"),
        level=roamer[0x0C],
        hp=int.from_bytes(roamer[0x0A:0x0C], "little"),
        status=roamer[0x0D],
        location=(ewram[6], ewram[7]),
        history=((ewram[0], ewram[1]), (ewram[2], ewram[3]), (ewram[4], ewram[5])),
    )


def _percent(value: Fraction) -> str:
    percent = float(value) * 100
    return f"{percent:.0f}%" if percent >= 10 else f"{percent:.1f}%"


class RoamerTracker:
    def __init__(
        self,
        species_by_id: dict[int, str],
        map_constants_by_id: dict[tuple[int, int], str],
        map_names_by_id: dict[tuple[int, int], str],
    ) -> None:
        self._species_by_id = species_by_id
        self._constants = map_constants_by_id
        self._names = map_names_by_id
        self._display = {
            constant: map_names_by_id.get(map_id, constant)
            for map_id, constant in map_constants_by_id.items()
        }

    def section(
        self,
        memory: MemoryReader,
        save_block_1: int,
        player_map: tuple[int, int],
    ) -> PanelSection | None:
        state = read_roamer(memory, save_block_1)
        if state is None:
            return None
        current = self._constants.get(state.location, "")
        species = _display_constant(
            self._species_by_id.get(state.species_id, f"Species {state.species_id}"),
            "SPECIES_",
        )
        vitals = f"Lv {state.level} · HP {state.hp}" + (" · statused" if state.status else "")
        if current not in _NEIGHBOURS:
            row = PanelRow(f"{species} · location not rolled yet (change maps once) · {vitals}")
            return PanelSection("Roamer", (row,), priority=40, key="roamer")

        here = state.location == player_map
        player = self._constants.get(player_map, "")
        # After the next crossing, history[2] becomes today's history[1].
        excluded_id = state.history[1]
        excluded = (
            self._constants.get(excluded_id) if excluded_id[0] == ROAMER_MAP_GROUP else None
        )
        on_border = border_odds(current, excluded)
        rows: list[PanelRow] = []
        if here:
            rows.append(
                PanelRow(
                    f"{species} IS ON THIS ROUTE · stay on this map · "
                    f"{_percent(ROAMER_ENCOUNTER_CHANCE)} of grass/surf encounters · {vitals}"
                )
            )
            rows.append(
                PanelRow(
                    "Any map change moves it away · Repel with a lead ≤ "
                    f"Lv {state.level} filters weaker wild Pokémon · don't KO it"
                )
            )
        else:
            rows.append(PanelRow(f"{species} is on {self._label(current)} · {vitals}"))
        walk = self._walk_rows(player, on_border)
        rows.extend(walk)
        neighbours = sorted(
            ((name, odds) for name, odds in on_border.items() if odds > RANDOM_JUMP_CHANCE),
            key=lambda item: (-item[1], item[0]),
        )
        rows.append(
            PanelRow(
                "Next border crossing: "
                + " · ".join(f"{self._label(name)} {_percent(odds)}" for name, odds in neighbours)
                + f" · any other route {_percent(RANDOM_JUMP_CHANCE / (len(ROAMER_MAPS) - 1))}"
            )
        )
        rows.append(
            PanelRow(
                "Next door/Fly/cave warp: random · "
                f"{_percent(Fraction(1, len(ROAMER_MAPS) - 1))} for each route except "
                f"{self._label(current)}"
            )
        )
        if excluded in _NEIGHBOURS.get(current, ()):
            rows.append(
                PanelRow(f"Blocked hop: {self._label(excluded)} (you were there two maps ago)")
            )
        return PanelSection(
            "RA · Flying Through the Eons" if here else "Roamer tracker",
            tuple(rows),
            alert=here,
            priority=1 if here else 40,
            role="urgent" if here else "context",
            compact_rows=tuple(rows[:1]),
            key="roamer",
        )

    def _walk_rows(self, player: str, odds: dict[str, Fraction]) -> list[PanelRow]:
        choices = sorted(
            ((name, odds[name]) for name in WALK_BORDERS.get(player, ()) if name in odds),
            key=lambda item: (-item[1], item[0]),
        )
        if not choices:
            return []
        warp = Fraction(1, len(ROAMER_MAPS) - 1)
        best, best_odds = choices[0]
        advice = (
            f"Best move: walk into {self._label(best)} ({_percent(best_odds)})"
            if best_odds > warp
            else f"Best move: warp/Fly ({_percent(warp)} per route) beats walking"
        )
        return [
            PanelRow(
                advice
                + " · walk odds: "
                + " · ".join(f"{self._label(name)} {_percent(value)}" for name, value in choices)
            )
        ]

    def _label(self, constant: str | None) -> str:
        return self._display.get(constant or "", constant or "?")
