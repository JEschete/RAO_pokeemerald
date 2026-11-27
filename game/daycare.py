from dataclasses import dataclass

from retroarch_overlay.core.contracts import MemoryReader
from retroarch_overlay.models import PanelAction, PanelRow, PanelSection

from .state import BoxPokemonState, PokemonState, decode_box_pokemon
from .experience import experience_for_level
from .text import display_species


DAYCARE_OFFSET = 0x3030
DAYCARE_SIZE = 0x120
DAYCARE_MON_SIZE = 0x8C
DAYCARE_STEPS_OFFSET = 0x88
OFFSPRING_PERSONALITY_OFFSET = 0x118
EGG_STEP_COUNTER_OFFSET = 0x11C
ABILITY_MAGMA_ARMOR = 40
ABILITY_FLAME_BODY = 49
EGG_GROUP_DITTO = 13
EGG_GROUP_NO_EGGS_DISCOVERED = 15
EGG_GROUP_NAMES = (
    "EGG_GROUP_NONE",
    "EGG_GROUP_MONSTER",
    "EGG_GROUP_WATER_1",
    "EGG_GROUP_BUG",
    "EGG_GROUP_FLYING",
    "EGG_GROUP_FIELD",
    "EGG_GROUP_FAIRY",
    "EGG_GROUP_GRASS",
    "EGG_GROUP_HUMAN_LIKE",
    "EGG_GROUP_WATER_3",
    "EGG_GROUP_MINERAL",
    "EGG_GROUP_AMORPHOUS",
    "EGG_GROUP_WATER_2",
    "EGG_GROUP_DITTO",
    "EGG_GROUP_DRAGON",
    "EGG_GROUP_NO_EGGS_DISCOVERED",
)
EGG_GROUP_IDS = {name: index for index, name in enumerate(EGG_GROUP_NAMES)}


def egg_group_ids(values) -> tuple[int, ...]:
    """Egg groups as the game's numbers; the knowledge file stores names."""
    return tuple(
        EGG_GROUP_IDS[value] if isinstance(value, str) else int(value)
        for value in values
    )


def steps_until_egg_check(second_parent_steps: int) -> int:
    """The game rolls for an egg when the second parent's step count ends in 0xFF."""
    low = second_parent_steps & 0xFF
    return 256 if low == 0xFF else 0xFF - low


@dataclass(frozen=True, slots=True)
class DepositedPokemon:
    pokemon: BoxPokemonState
    steps: int


def egg_steps_remaining(
    cycles: int, step_counter: int, cycles_per_tick: int
) -> int:
    ticks_to_hatch = (cycles + cycles_per_tick - 1) // cycles_per_tick + 1
    steps_to_next_tick = 256 if step_counter == 255 else 255 - step_counter
    return steps_to_next_tick + (ticks_to_hatch - 1) * 256


class DaycareDashboard:
    def __init__(
        self,
        species_by_id: dict[int, str],
        species_info: dict[str, dict[str, object]],
        flag_ids: dict[str, int],
    ) -> None:
        self._species_by_id = species_by_id
        self._species_info = species_info
        self._flag_ids = flag_ids

    def section(
        self,
        memory: MemoryReader,
        save_block_1: int,
        flags: bytes,
        party: tuple[PokemonState, ...],
    ) -> PanelSection:
        data = memory.read_memory(save_block_1 + DAYCARE_OFFSET, DAYCARE_SIZE)
        if len(data) != DAYCARE_SIZE:
            raise ValueError(
                f"Expected {DAYCARE_SIZE} daycare bytes, received {len(data)}"
            )
        deposited = []
        for index in range(2):
            offset = index * DAYCARE_MON_SIZE
            pokemon = decode_box_pokemon(
                data[offset : offset + 0x50], self._species_by_id
            )
            if pokemon is not None:
                deposited.append(
                    DepositedPokemon(
                        pokemon,
                        int.from_bytes(
                            data[
                                offset + DAYCARE_STEPS_OFFSET :
                                offset + DAYCARE_STEPS_OFFSET + 4
                            ],
                            "little",
                        ),
                    )
                )
        pending = bool(
            int.from_bytes(
                data[OFFSPRING_PERSONALITY_OFFSET : OFFSPRING_PERSONALITY_OFFSET + 4],
                "little",
            )
        ) or self._flag(flags, "FLAG_PENDING_DAYCARE_EGG")
        compatibility = (
            self._compatibility(deposited[0].pokemon, deposited[1].pokemon)
            if len(deposited) == 2
            else 0
        )
        eggs = [member for member in party if member.is_egg]
        if pending:
            status = "Egg ready"
        elif not deposited:
            status = "Empty"
        elif len(deposited) == 1:
            status = "Needs a partner"
        else:
            status = self._compatibility_label(compatibility)
        rows = (
            PanelRow(f"Deposited {len(deposited)}/2 · {status}"),
            PanelRow(f"Party eggs {len(eggs)}"),
        )
        details = [PanelRow("DAYCARE")]
        if not deposited:
            details.append(PanelRow("No Pokémon deposited"))
        for entry in deposited:
            current_level = self._level_for_experience(
                entry.pokemon.species,
                entry.pokemon.experience + entry.steps,
            )
            details.append(
                PanelRow(
                    f"{display_species(entry.pokemon.species)} · Lv {current_level} · "
                    f"{entry.steps} EXP gained"
                )
            )
        if len(deposited) == 2:
            details.append(
                PanelRow(
                    f"Compatibility · {compatibility}% · "
                    f"{self._compatibility_label(compatibility)}"
                )
            )
            if compatibility and not pending:
                details.append(
                    PanelRow(
                        "Next egg check in "
                        f"{steps_until_egg_check(deposited[1].steps)} steps · "
                        f"{compatibility}% chance"
                    )
                )
        details.append(PanelRow(f"Pending egg · {'YES' if pending else 'no'}"))
        if eggs:
            details.append(PanelRow("PARTY EGGS"))
            step_counter = data[EGG_STEP_COUNTER_OFFSET]
            subtract = 2 if self._has_hatch_ability(party) else 1
            for egg in eggs:
                steps = egg_steps_remaining(
                    egg.friendship, step_counter, subtract
                )
                details.append(
                    PanelRow(
                        f"Slot {egg.slot + 1} · {egg.friendship} cycle(s) · "
                        f"≤{steps} steps"
                        f" · {'Flame Body/Magma Armor' if subtract == 2 else 'normal rate'}"
                    )
                )
        return PanelSection(
            "Daycare & eggs",
            rows,
            actions=(
                PanelAction(
                    "OPEN DAYCARE",
                    "Daycare and Breeding",
                    tuple(details),
                    key="daycare-details",
                ),
            ),
            priority=35,
            role="goals",
            compact_rows=(rows[0],),
            key="daycare",
        )

    def _compatibility(self, first: BoxPokemonState, second: BoxPokemonState) -> int:
        first_info = self._species_info[first.species]
        second_info = self._species_info[second.species]
        first_groups = egg_group_ids(first_info.get("egg_groups", ()))
        second_groups = egg_group_ids(second_info.get("egg_groups", ()))
        if not first_groups or not second_groups:
            return 0
        # Like GetDaycareCompatibilityScore, only the first group decides
        # No Eggs and Ditto.
        firsts = (first_groups[0], second_groups[0])
        if EGG_GROUP_NO_EGGS_DISCOVERED in firsts:
            return 0
        if firsts == (EGG_GROUP_DITTO, EGG_GROUP_DITTO):
            return 0
        if EGG_GROUP_DITTO in firsts:
            return 20 if first.ot_id == second.ot_id else 50
        first_gender = self._gender(first, int(first_info.get("gender_ratio", 255)))
        second_gender = self._gender(second, int(second_info.get("gender_ratio", 255)))
        if first_gender == second_gender or "genderless" in {first_gender, second_gender}:
            return 0
        if not set(first_groups) & set(second_groups):
            return 0
        if first.species_id == second.species_id:
            return 50 if first.ot_id == second.ot_id else 70
        return 50 if first.ot_id != second.ot_id else 20

    @staticmethod
    def _gender(pokemon: BoxPokemonState, ratio: int) -> str:
        if ratio == 255:
            return "genderless"
        if ratio == 254:
            return "female"
        if ratio == 0:
            return "male"
        return "female" if pokemon.personality & 0xFF < ratio else "male"

    def _level_for_experience(self, species: str, experience: int) -> int:
        growth = str(self._species_info[species]["growth_rate"])
        level = 1
        while level < 100 and experience_for_level(growth, level + 1) <= experience:
            level += 1
        return level

    def _has_hatch_ability(self, party: tuple[PokemonState, ...]) -> bool:
        for member in party:
            if member.is_egg:
                continue
            abilities = self._species_info.get(member.species, {}).get("abilities", (0, 0))
            ability = int(abilities[min(member.ability_slot, len(abilities) - 1)])
            if ability in {ABILITY_MAGMA_ARMOR, ABILITY_FLAME_BODY}:
                return True
        return False

    def _flag(self, flags: bytes, name: str) -> bool:
        flag_id = self._flag_ids.get(name)
        return flag_id is not None and flag_id // 8 < len(flags) and bool(flags[flag_id // 8] & (1 << (flag_id % 8)))

    @staticmethod
    def _compatibility_label(value: int) -> str:
        return {0: "Incompatible", 20: "Low", 50: "Medium", 70: "High"}.get(value, "Unknown")
