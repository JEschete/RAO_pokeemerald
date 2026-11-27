"""Held items of the opposing Pokémon, with Thief and Covet guidance.

Item ids come from the live BattlePokemon structs, so an item that was stolen,
knocked off or consumed mid-battle disappears from the readout. The steal
rules mirror MOVE_EFFECT_STEAL_ITEM in the pinned decomp: the thief must hold
nothing, and the target must hold something that is not Mail or an Enigma
Berry and whose ability is not Sticky Hold. A stolen item stays on the party
member after the battle.
"""

from collections.abc import Callable
from typing import NamedTuple

from retroarch_overlay.models import PanelChip, PanelRow, PanelSection

from .damage import active_battle_state, type_multipliers
from .items import ITEM_ENIGMA_BERRY, MAIL_ITEM_IDS
from .state import BattlePokemonState, PokemonState
from .text import display_constant

MOVE_THIEF = 168
MOVE_COVET = 343
THIEF_MOVE_IDS = (MOVE_THIEF, MOVE_COVET)
ABILITY_STICKY_HOLD = 60

STEAL_CHIP = PanelChip("STEAL", "#27824a")
FULL_CHIP = PanelChip("FULL", "#a86e14")
BLOCKER_CHIPS = {
    "Sticky Hold": PanelChip("STICKY HOLD", "#b3261e"),
    "Mail": PanelChip("MAIL", "#687064"),
    "Enigma Berry": PanelChip("ENIGMA", "#687064"),
}
STEAL_RULES = (
    "Thief and Covet only steal when the user holds nothing. Mail, Enigma "
    "Berry and Sticky Hold targets cannot be robbed. Substitute and an earlier "
    "Knock Off on the thief are not tracked."
)


class ThiefMove(NamedTuple):
    name: str
    type_id: int


class Thief(NamedTuple):
    member: PokemonState
    held_item_id: int
    moves: tuple[ThiefMove, ...]


class HeldItemScout:
    def __init__(
        self,
        item_names: dict[int, str],
        species_info: dict[str, dict[str, object]],
        move_info: dict[int, dict[str, object]],
        type_chart: tuple[tuple[int, int, int], ...],
        icon_for: Callable[[str], str] | None = None,
    ) -> None:
        self._item_names = item_names
        self._species_info = species_info
        self._move_info = move_info
        self._type_chart = type_chart
        self._icon_for = icon_for or (lambda _species: "")

    def section(
        self,
        opponents: tuple[BattlePokemonState, ...],
        enemy_party: tuple[PokemonState, ...],
        party: tuple[PokemonState, ...],
        active_players: tuple[BattlePokemonState, ...],
        *,
        wild_roll: bool,
        steal_allowed: bool,
    ) -> PanelSection | None:
        living = tuple(opponent for opponent in opponents if opponent.hp > 0)
        if not living:
            return None
        thieves = (
            self._thieves(party, active_players) if steal_allowed else ()
        )
        bench = self._bench_row(opponents, enemy_party)
        if not (
            thieves or bench or any(opponent.held_item_id for opponent in living)
        ):
            return None
        rows = [
            self._opponent_row(opponent, bool(thieves), wild_roll)
            for opponent in living
        ]
        if bench is not None:
            rows.append(bench)
        rows.extend(self._thief_row(thief, living) for thief in thieves)
        return PanelSection(
            "Held items",
            tuple(rows),
            priority=3,
            role="urgent",
            compact_rows=tuple(rows[:2]),
            key="battle-held-items",
        )

    def item_name(self, item_id: int) -> str:
        return self._item_names.get(item_id, f"Item {item_id}")

    def _opponent_row(
        self,
        opponent: BattlePokemonState,
        thief_available: bool,
        wild_roll: bool,
    ) -> PanelRow:
        name = display_constant(opponent.species, "SPECIES_")
        icon = self._icon_for(opponent.species)
        if not opponent.held_item_id:
            return PanelRow(f"{name}: no item", icon=icon, emphasis="muted")
        chips: tuple[PanelChip, ...] = ()
        if thief_available:
            blocker = self._steal_blocker(opponent)
            chips = (BLOCKER_CHIPS[blocker] if blocker else STEAL_CHIP,)
        return PanelRow(
            f"{name}: {self.item_name(opponent.held_item_id)}",
            icon=icon,
            chips=chips,
            tooltip=self._wild_table(opponent.species) if wild_roll else "",
        )

    def _bench_row(
        self,
        opponents: tuple[BattlePokemonState, ...],
        enemy_party: tuple[PokemonState, ...],
    ) -> PanelRow | None:
        unmatched = [
            (opponent.personality, opponent.species_id) for opponent in opponents
        ]
        waiting = []
        for member in enemy_party:
            key = (member.personality, member.species_id)
            if key in unmatched:
                unmatched.remove(key)
            elif member.hp > 0 and not member.is_egg and member.held_item_id:
                waiting.append(member)
        if not waiting:
            return None
        return PanelRow(
            "On the bench: "
            + ", ".join(
                f"{display_constant(member.species, 'SPECIES_')} "
                f"({self.item_name(member.held_item_id)})"
                for member in waiting
            ),
            emphasis="muted",
        )

    def _thieves(
        self,
        party: tuple[PokemonState, ...],
        active_players: tuple[BattlePokemonState, ...],
    ) -> tuple[Thief, ...]:
        thieves = []
        for member in party:
            if member.hp <= 0 or member.is_egg:
                continue
            active = active_battle_state(member, active_players)
            moves, pp, item_id = (
                (active.moves, active.pp, active.held_item_id)
                if active is not None
                else (member.moves, member.pp, member.held_item_id)
            )
            usable = tuple(
                ThiefMove(
                    str(self._move_info.get(move_id, {}).get("name", f"Move {move_id}")),
                    int(self._move_info.get(move_id, {}).get("type", -1)),
                )
                for move_id, remaining in zip(moves, pp)
                if move_id in THIEF_MOVE_IDS and remaining > 0
            )
            if usable:
                thieves.append(Thief(member, item_id, usable))
        return tuple(thieves)

    def _thief_row(
        self,
        thief: Thief,
        living: tuple[BattlePokemonState, ...],
    ) -> PanelRow:
        name = display_constant(thief.member.species, "SPECIES_")
        move_names = "/".join(move.name for move in thief.moves)
        targets = []
        reasons = []
        for opponent in living:
            reason = self._steal_blocker(opponent)
            move = None
            if not reason:
                move = next(
                    (
                        candidate
                        for candidate in thief.moves
                        if 0
                        not in type_multipliers(
                            self._type_chart, candidate.type_id, opponent.types
                        )
                    ),
                    None,
                )
                if move is None:
                    reason = "immune"
            if move is None:
                reasons.append(reason)
            else:
                targets.append((opponent, move))
        if not targets:
            return PanelRow(
                f"{name} · {move_names}: nothing to steal "
                f"({', '.join(dict.fromkeys(reasons))})",
                emphasis="muted",
                tooltip=STEAL_RULES,
            )
        if thief.held_item_id:
            return PanelRow(
                f"{name} · {move_names} blocked: holds "
                f"{self.item_name(thief.held_item_id)}",
                emphasis="warning",
                chips=(FULL_CHIP,),
                tooltip=STEAL_RULES,
            )
        return PanelRow(
            f"{name} · "
            + "; ".join(
                f"{move.name} → {display_constant(opponent.species, 'SPECIES_')}'s "
                f"{self.item_name(opponent.held_item_id)}"
                for opponent, move in targets
            ),
            emphasis="success",
            chips=(STEAL_CHIP,),
            tooltip=STEAL_RULES,
        )

    @staticmethod
    def _steal_blocker(opponent: BattlePokemonState) -> str:
        item_id = opponent.held_item_id
        if not item_id:
            return "no item"
        if opponent.ability_id == ABILITY_STICKY_HOLD:
            return "Sticky Hold"
        if item_id in MAIL_ITEM_IDS:
            return "Mail"
        if item_id == ITEM_ENIGMA_BERRY:
            return "Enigma Berry"
        return ""

    def _wild_table(self, species: str) -> str:
        items = self._species_info.get(species, {}).get("items")
        if not isinstance(items, (list, tuple)) or len(items) != 2:
            return ""
        common, rare = int(items[0]), int(items[1])
        if common and common == rare:
            return f"Wild roll: always holds {self.item_name(common)}."
        entries = [
            (item_id, normal, boosted)
            for item_id, normal, boosted in ((common, 50, 60), (rare, 5, 20))
            if item_id
        ]
        if not entries:
            return ""
        normal = " · ".join(
            f"{self.item_name(item_id)} {chance}%"
            for item_id, chance, _ in entries
        )
        boosted = " · ".join(f"{chance}%" for _, _, chance in entries)
        return f"Wild roll: {normal}. A Compound Eyes lead makes it {boosted}."
