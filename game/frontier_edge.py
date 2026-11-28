"""Read-only Battle Frontier planning.

This module never writes memory, edits saves or touches the RNG: it shows when
each Frontier Brain arrives, what team it brings, and when a reset would cost
you a streak. The optional writes live in assists.py.
"""

from collections.abc import Callable
from typing import Any

from retroarch_overlay.models import PanelRow

from .battle_view import TYPE_NAMES
from .damage import effectiveness_value, type_multipliers
from .state import NATURE_NAMES, PokemonState

BRAINS = (
    ("Tower", "tower", "Anabel", 0x694, "wins"),
    ("Dome", "dome", "Tucker", 0x6C0, "tournaments"),
    ("Palace", "palace", "Spenser", 0x77C, "wins"),
    ("Arena", "arena", "Greta", 0x78E, "wins"),
    ("Factory", "factory", "Noland", 0x796, "wins"),
    ("Pike", "pike", "Lucy", 0x7B8, "rooms"),
    ("Pyramid", "pyramid", "Brandon", 0x7CE, "floors"),
)
CHALLENGE_STATUS_OFFSET = 0x65C
LEVEL_MODE_OFFSET = 0x65D
STATUS_SAVING = 1
STATUS_PAUSED = 2
STATUS_WON = 3
STATUS_LOST = 4
SINGLES_MODE = 0
IMMINENT_WINS = 3
SUPER_EFFECTIVE = 2.0
COUNTER_LIMIT = 2
MIN_COUNTER_POWER = 50
SHIELDS = (
    (50, "Silver Shield", "FLAG_RECEIVED_SILVER_SHIELD"),
    (100, "Gold Shield", "FLAG_RECEIVED_GOLD_SHIELD"),
)


def _u16(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset : offset + 2], "little")


class FrontierEdge:
    def __init__(
        self,
        brains: dict[str, Any],
        move_info: dict[int, dict[str, Any]],
        item_names: dict[int, str],
        species_info: dict[str, dict[str, Any]],
        ability_names: dict[int, str],
        type_chart: tuple[tuple[int, int, int], ...],
        species_name: Callable[[str], str],
    ) -> None:
        self._streaks = brains["streaks"]
        self._teams = brains["teams"]
        self._move_info = move_info
        self._item_names = item_names
        self._species_info = species_info
        self._ability_names = ability_names
        self._type_chart = type_chart
        self._species_name = species_name

    def rows(
        self,
        data: bytes,
        has_flag: Callable[[str], bool],
        party: tuple[PokemonState, ...],
        facility_id: int,
        battle_mode: int,
    ) -> tuple[list[PanelRow], list[PanelRow]]:
        """Return (live alert rows, planner rows for the dashboard)."""
        status = data[CHALLENGE_STATUS_OFFSET]
        level_mode = data[LEVEL_MODE_OFFSET] & 3
        alerts = self._safety_rows(status, facility_id)
        details = [
            PanelRow("TOWER STREAK PLAN (Singles)", emphasis="heading"),
            *self._tower_plan(data, has_flag),
            PanelRow("BRAIN PLANNER (read-only)", emphasis="heading"),
        ]
        for index, (facility, key, brain, offset, unit) in enumerate(BRAINS):
            silver = has_flag(f"FLAG_SYS_{facility.upper()}_SILVER")
            gold = has_flag(f"FLAG_SYS_{facility.upper()}_GOLD")
            if silver and gold:
                details.append(
                    PanelRow(f"{facility} · {brain} · both symbols earned", True)
                )
                continue
            kind = "Gold" if silver else "Silver"
            table = self._streaks[key]
            target = table[1 if silver else 0] - table[3]
            streaks = (_u16(data, offset), _u16(data, offset + 2))
            team_rows = self._team_rows(key, kind.lower(), party)
            active = (
                status in (STATUS_SAVING, STATUS_PAUSED)
                and facility_id == index
                and battle_mode == SINGLES_MODE
            )
            details.append(
                PanelRow(
                    f"{facility} · {brain} ({kind}) after {target} straight {unit}",
                    emphasis="warning" if active else "",
                    detail=(
                        f"Lv 50 {streaks[0]} ({self._gap(streaks[0], target)}) · "
                        f"Open {streaks[1]} ({self._gap(streaks[1], target)})"
                    ),
                )
            )
            details.extend(team_rows)
            if active:
                alerts.extend(
                    self._approach_rows(
                        facility, brain, kind, target, streaks[level_mode % 2], team_rows
                    )
                )
        return alerts, details

    @staticmethod
    def _gap(streak: int, target: int) -> str:
        if streak < target:
            return f"{target - streak} to go"
        return "Brain is next" if streak == target else "window passed"

    def _approach_rows(
        self,
        facility: str,
        brain: str,
        kind: str,
        target: int,
        streak: int,
        team_rows: list[PanelRow],
    ) -> list[PanelRow]:
        to_go = target - streak
        if to_go == 0:
            return [
                PanelRow(
                    f"BRAIN NEXT · {brain} ({kind})",
                    emphasis="danger",
                    detail="Your next opponent is the Frontier Brain.",
                ),
                *team_rows,
            ]
        if 0 < to_go <= IMMINENT_WINS:
            return [
                PanelRow(
                    f"{brain} ({kind}) in {to_go} win(s)",
                    emphasis="warning",
                    detail=f"Streak {streak}; he appears at {target}.",
                )
            ]
        if to_go < 0:
            return [
                PanelRow(
                    f"{brain} window passed (streak {streak}, needed {target})",
                    emphasis="muted",
                    detail="The Brain only appears when the streak matches exactly.",
                )
            ]
        return []

    @staticmethod
    def _safety_rows(status: int, facility_id: int) -> list[PanelRow]:
        facility = BRAINS[facility_id][0] if facility_id < len(BRAINS) else "this"
        if status == STATUS_SAVING:
            return [
                PanelRow(
                    f"Reset-unsafe · a reset or power-off now wipes the {facility} streak",
                    emphasis="danger",
                    detail="Use Rest between rounds to bank it; wait for the "
                    "attendant's save after a win before resetting.",
                )
            ]
        if status == STATUS_PAUSED:
            return [
                PanelRow(
                    f"Paused · {facility} streak is banked",
                    emphasis="success",
                    detail="Resuming saves the run as active again, so a later "
                    "reset wipes it once more.",
                )
            ]
        if status == STATUS_WON:
            return [
                PanelRow(
                    "Challenge won · talk to the attendant to record it before resetting",
                    emphasis="warning",
                )
            ]
        if status == STATUS_LOST:
            return [
                PanelRow(
                    "Challenge lost · the stored streak survives until you start another",
                    emphasis="warning",
                    detail="Save with the attendant before resetting, and see Scott "
                    "before re-entering if you passed a milestone.",
                )
            ]
        return []

    def _tower_plan(self, data: bytes, has_flag: Callable[[str], bool]) -> list[PanelRow]:
        table = self._streaks["tower"]
        streak = max(_u16(data, 0x694), _u16(data, 0x696))
        milestones = []
        if not has_flag("FLAG_SYS_TOWER_SILVER"):
            milestones.append((table[0] - table[3], "Anabel (Silver Symbol)"))
        if not has_flag("FLAG_SYS_TOWER_GOLD"):
            milestones.append((table[1] - table[3], "Anabel (Gold Symbol)"))
        milestones.extend(
            (wins, name) for wins, name, flag in SHIELDS if not has_flag(flag)
        )
        if not milestones:
            return [PanelRow("Tower symbols and shields are all collected", True)]
        rows = [
            PanelRow(
                f"After {wins} straight wins · {name}",
                emphasis="success" if streak >= wins else "",
                detail=(
                    "reached" if streak >= wins else f"{wins - streak} to go"
                ),
            )
            for wins, name in sorted(milestones)
        ]
        rows.append(
            PanelRow(
                f"One uninterrupted Lv 50 or Open Singles streak covers all of these "
                f"(streak now {streak}). Wins count per battle and the streak is "
                "kept after a loss until the next challenge starts, so save with "
                "the attendant and see Scott before re-entering.",
                emphasis="muted",
            )
        )
        return rows

    def _team_rows(
        self, key: str, kind: str, party: tuple[PokemonState, ...]
    ) -> list[PanelRow]:
        team = self._teams.get(key, {})
        if team.get("random"):
            return [PanelRow("Random rental-style team; it cannot be previewed", emphasis="muted")]
        rows = []
        for mon in team.get(kind, ()):
            info = self._species_info.get(mon["species"], {})
            types = tuple(int(value) for value in info.get("types", ()))
            moves = [
                self._move_info.get(int(move), {}).get("name", f"Move {move}")
                for move in mon["moves"]
                if move
            ]
            abilities = self._abilities(info)
            item = self._item_names.get(int(mon["item"]), "no item")
            rows.append(
                PanelRow(
                    f"{self._species_name(mon['species'])} @ {item} · "
                    f"{NATURE_NAMES[int(mon['nature']) % len(NATURE_NAMES)]}"
                    f"{' · ' + abilities if abilities else ''}",
                    detail=" / ".join(moves)
                    + "\n"
                    + self._matchup(types, [int(move) for move in mon["moves"]], party),
                )
            )
        return rows

    def _abilities(self, info: dict[str, Any]) -> str:
        names = dict.fromkeys(
            self._ability_names.get(int(ability), "")
            for ability in info.get("abilities", ())
            if int(ability)
        )
        return "/".join(name for name in names if name)

    def _matchup(
        self, defender_types: tuple[int, ...], brain_moves: list[int], party: tuple[PokemonState, ...]
    ) -> str:
        counters = []
        for member in party:
            if member.is_egg:
                continue
            best = self._best_move(member.moves, defender_types)
            if best is not None and best[0] >= SUPER_EFFECTIVE:
                counters.append((best[0], self._species_name(member.species), best[1]))
        counters.sort(key=lambda entry: -entry[0])
        text = (
            "Counters: "
            + ", ".join(
                f"{name} ({move} ×{value:g})"
                for value, name, move in counters[:COUNTER_LIMIT]
            )
            if counters
            else "No super-effective move in your party"
        )
        threatened = []
        for member in party:
            if member.is_egg:
                continue
            types = tuple(
                int(value)
                for value in self._species_info.get(member.species, {}).get("types", ())
            )
            best = self._best_move(tuple(brain_moves), types)
            if best is not None and best[0] >= SUPER_EFFECTIVE:
                threatened.append(self._species_name(member.species))
        if threatened:
            text += " · Hits super-effectively: " + ", ".join(threatened)
        return text

    def _best_move(
        self, moves: tuple[int, ...], defender_types: tuple[int, ...]
    ) -> tuple[float, str] | None:
        """Strongest damaging super-effective move, ignoring weak filler moves."""
        best: tuple[float, str] | None = None
        best_score = 0.0
        for move in moves:
            info = self._move_info.get(int(move))
            if not info or int(info.get("power") or 0) < MIN_COUNTER_POWER:
                continue
            value = effectiveness_value(
                type_multipliers(self._type_chart, int(info["type"]), defender_types)
            )
            score = value * int(info["power"])
            if value >= SUPER_EFFECTIVE and score > best_score:
                best_score = score
                best = (value, f"{info['name']}, {TYPE_NAMES[int(info['type'])]}")
        return best
