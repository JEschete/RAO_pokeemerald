"""Opt-in assists that write to the running game.

Everything here changes RAM through AssistWriter, never during a battle and
always with a read-back. The requests come from panel buttons, which only queue
work; the writes themselves happen from capture() on the polling thread.
"""

from __future__ import annotations

import contextlib
import functools
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from retroarch_overlay.core.contracts import MemoryReader
from retroarch_overlay.models import PanelAction, PanelRow, PanelSection
from retroarch_overlay.retroarch import RetroArchError

from .assist_writer import AssistRefused, AssistUnavailable, AssistWriter
from .checklists import TRAINER_ID_OFFSET
from .frontier_edge import BRAINS
from .memory import (
    FLAGS_OFFSET,
    FLAGS_SIZE,
    REMATCHES_OFFSET,
    REMATCHES_SIZE,
    TRAINER_FLAG_START,
    VARS_OFFSET,
    VARS_START,
    SavePointers,
    read_save_pointers,
)
from .overworld import (
    DECORATION_INVENTORY_OFFSET,
    DECORATION_INVENTORY_SIZE,
    ITEM_POCKET_OFFSET,
    ITEM_POCKET_SIZE,
    KEY_ITEM_POCKET_OFFSET,
    KEY_ITEM_POCKET_SIZE,
)
from .rtc_events import (
    BERRY_TREE_COUNT,
    BERRY_TREE_SIZE,
    BERRY_TREES_OFFSET,
    BERRY_TREES_SIZE,
    LAST_TIME_UPDATE_OFFSET,
    LOCAL_TIME_ADDRESS,
    LOCAL_TIME_OFFSET_OFFSET,
    OUTBREAK_OFFSET,
    OUTBREAK_SIZE,
    POKENEWS_COUNT,
    POKENEWS_OFFSET,
    POKENEWS_SIZE,
    TIME_SIZE,
)
from .streak_keeper import (
    ACTIVE_FLAGS_OFFSET,
    LEVELS,
    LIGHT_RADIUS_OFFSET,
    SLOTS,
    STATUS_OFFSET,
    WINDOW_SIZE,
    RestorePlan,
    StreakKeeper,
    StreakSlot,
)
from .text import display_constant_with_numbers, display_species

ASSIST_ERRORS = (AssistRefused, AssistUnavailable, RetroArchError, OSError, ValueError)
TICK_SECONDS = 0.25
# The field task runs DoTimeBasedEvents once per 8192 frames (about 137 s); map loads also run it.
DAY_WAIT_SECONDS = 150.0
SECONDS_PER_DAY = 86400
MAX_DAYS = 0x7FFF
PACIFIDLOG_TM_DAYS = 7
DAY_FEATURES = frozenset({"day", "advance"})
DAY_PENDING = (
    "the daily reset runs at the next door or route change, or within 2½ min "
    "of walking around outside a Pokémon Center"
)
DAY_MISSED = (
    "No daily reset yet · go through a door or onto another route "
    "(not into a Pokémon Center)"
)
LIGHT_RADIUS_MAX = 120
SOOT_CAP = 9999
REMATCH_STAGES = 5
LOBBY_BUSY_STATUSES = frozenset({1, 2, 3, 4})
BERRY_STAGE_BERRIES = 5
BERRY_LAPSE_FACTOR = 4
BERRY_MARGIN_MINUTES = 1
SOOT_FLUTE_PRICES = {
    "Blue Flute": 250,
    "Yellow Flute": 500,
    "Red Flute": 500,
    "White Flute": 1000,
    "Black Flute": 1000,
}
SOOT_DECORATION_PRICES = {"DECOR_PRETTY_CHAIR": 6000, "DECOR_PRETTY_DESK": 8000}
POKENEWS_STATE_ACTIVE = 2
NEWS_ENDS = "Started · ends at the next daily reset (Roll day and Advance day count)"
OUTBREAK_HINT = (
    "Half the grass and Sweet Scent encounters on that route · "
    "the button cycles through the five TV outbreaks"
)
# (feature, POKENEWS_* kind from include/constants/tv.h, label, button title, how to use it)
POKENEWS_EVENTS = (
    (
        "news_slateport",
        1,
        "Slateport sale",
        "Start the Slateport Market half-price day",
        "Talk to the Energy Guru in Slateport Market: his vitamins are half price",
    ),
    (
        "news_corner",
        2,
        "Game Corner day",
        "Start a Mauville Game Corner service day",
        "Every slot machine runs Lucky or better and the 3-coin roulette table bets 6. "
        "Go Big or Go Home: three red or three blue 7s pay 300",
    ),
    (
        "news_lilycove",
        3,
        "Lilycove sale",
        "Start the Lilycove Dept. Store rooftop clearance sale",
        "The rooftop stall appears on entry, so walk up from 5F; that 5F to rooftop "
        "step is what Sale Season checks",
    ),
    (
        "news_blend",
        4,
        "Blend Master",
        "Bring the Blend Master to the Lilycove Contest Lobby",
        "He appears on entry, so walk into the Contest Lobby and use the upper blender "
        "(Pokéblock Case, a berry and a free case slot). Smoothest Blocks: finish that blend",
    ),
)
# src/tv.c sPokeOutbreakSpeciesList; StartMassOutbreak copies one into SaveBlock1.
OUTBREAKS = (
    ("SPECIES_SEEDOT", ("MOVE_BIDE", "MOVE_HARDEN", "MOVE_LEECH_SEED"), 3, "Route102"),
    (
        "SPECIES_NUZLEAF",
        ("MOVE_HARDEN", "MOVE_GROWTH", "MOVE_NATURE_POWER", "MOVE_LEECH_SEED"),
        15,
        "Route114",
    ),
    (
        "SPECIES_SEEDOT",
        ("MOVE_HARDEN", "MOVE_GROWTH", "MOVE_NATURE_POWER", "MOVE_LEECH_SEED"),
        13,
        "Route117",
    ),
    (
        "SPECIES_SEEDOT",
        ("MOVE_GIGA_DRAIN", "MOVE_FRUSTRATION", "MOVE_SOLAR_BEAM", "MOVE_LEECH_SEED"),
        25,
        "Route120",
    ),
    ("SPECIES_SKITTY", ("MOVE_GROWL", "MOVE_TACKLE", "MOVE_TAIL_WHIP", "MOVE_ATTRACT"), 8, "Route116"),
)
OUTBREAK_PROBABILITY = 50
OUTBREAK_DAYS = 2
# GetFrontierBrainStatus sends a Brain out only when streak + streaks[3] equals
# streaks[symbols] at the moment it checks. Per singles slot: how far the streak
# moves before that check, and where the Brain then waits. Tower, Palace, Arena
# and Factory check after each win, the Dome when a tournament starts, the Pike
# for the next room (GetPikeQueenFightType(1)) and the Pyramid on its top, after
# one increment per floor.
BRAIN_RUNS = (
    ("tower-singles", 1, "battle 2"),
    ("dome-singles", 0, "the final of the next tournament"),
    ("palace-singles", 1, "battle 2"),
    ("arena", 1, "battle 2"),
    ("factory-singles", 1, "battle 2"),
    ("pike", 1, "behind every door of the first room"),
    ("pyramid", 7, "on top, after 7 floors"),
)
BRAIN_NAMES = {facility: brain for facility, _, brain, _, _ in BRAINS}
# pyramidBag: u16 itemId[level][10], then u8 quantity[level][10]. A Pyramid run
# whose streak bit is clear starts with InitPyramidBagItems' bag.
PYRAMID_BAG_OFFSET = 0xE2C
PYRAMID_BAG_SLOTS = 10
PYRAMID_START_BAG = (("Hyper Potion", 21), ("Ether", 34))
BRAINS_HINT = (
    "Sets each singles streak (Lv50 and Open) so your next run there meets the "
    "Brain for the missing symbol · lost to the Brain? press again"
)
FEATURES = (
    "keeper",
    "brains",
    "pyramid",
    "day",
    "advance",
    "berries",
    "rematch",
    "soot",
    *(event[0] for event in POKENEWS_EVENTS),
    "outbreak",
)


@dataclass(frozen=True, slots=True)
class BerryPlan:
    minutes: int
    ripening: int
    growing: int
    ripe: int
    reason: str = ""


@dataclass(frozen=True, slots=True)
class SootStatus:
    count: int
    needed: int
    missing: tuple[str, ...]
    has_sack: bool


@dataclass(frozen=True, slots=True)
class Outbreak:
    species: int
    moves: tuple[int, ...]
    level: int
    location: tuple[int, int]
    label: str

    def block(self) -> bytes:
        """The SaveBlock1 outbreak fields as StartMassOutbreak leaves them."""
        data = bytearray(OUTBREAK_SIZE)
        data[0:2] = self.species.to_bytes(2, "little")
        data[2] = self.location[1]
        data[3] = self.location[0]
        data[4] = self.level
        for index, move in enumerate(self.moves):
            data[8 + index * 2 : 10 + index * 2] = move.to_bytes(2, "little")
        data[0x11] = OUTBREAK_PROBABILITY
        data[0x12:0x14] = OUTBREAK_DAYS.to_bytes(2, "little")
        return bytes(data)

    def matches(self, block: bytes) -> bool:
        return (
            int.from_bytes(block[0:2], "little") == self.species
            and (block[3], block[2]) == self.location
            and block[4] == self.level
        )


def pokenews_slot(data: bytes, kind: int) -> int | None:
    """Slot to write a PokéNews kind into.

    IsPokeNewsActive only reads the first slot holding a kind, so an existing
    entry is reused; otherwise the first empty slot is taken.
    """
    kinds = [data[slot * POKENEWS_SIZE] for slot in range(POKENEWS_COUNT)]
    if kind in kinds:
        return kinds.index(kind)
    return kinds.index(0) if 0 in kinds else None


def pokenews_states(data: bytes) -> dict[int, tuple[int, int]]:
    """First entry per kind, as the game reads it: kind -> (state, day countdown)."""
    states: dict[int, tuple[int, int]] = {}
    for slot in range(POKENEWS_COUNT):
        offset = slot * POKENEWS_SIZE
        kind = data[offset]
        if kind and kind not in states:
            states[kind] = (
                data[offset + 1],
                int.from_bytes(data[offset + 2 : offset + 4], "little"),
            )
    return states


def plan_berries(data: bytes, stage_hours: Sequence[int]) -> BerryPlan:
    """Largest age that ripens the most trees without lapsing a ripe one.

    A tree that outlives its berry stage regrows from the sprout stage and the
    berries are lost, so every tree bounds how far the clock may be wound.
    """
    if len(data) != BERRY_TREES_SIZE:
        raise ValueError(f"Expected {BERRY_TREES_SIZE} berry-tree bytes, received {len(data)}")
    needs: list[int] = []
    ripe = 0
    limit: int | None = None
    for tree_id in range(BERRY_TREE_COUNT):
        offset = tree_id * BERRY_TREE_SIZE
        berry = data[offset]
        stage = data[offset + 1] & 0x7F
        stopped = bool(data[offset + 1] & 0x80)
        if not berry or not stage or stopped or berry > len(stage_hours):
            continue
        duration = stage_hours[berry - 1] * 60
        remaining = int.from_bytes(data[offset + 2 : offset + 4], "little")
        if stage == BERRY_STAGE_BERRIES:
            ripe += 1
            bound = remaining - 1
        elif 1 <= stage < BERRY_STAGE_BERRIES:
            need = remaining + (BERRY_STAGE_BERRIES - 1 - stage) * duration
            needs.append(need)
            bound = need + BERRY_LAPSE_FACTOR * duration - 1
        else:
            continue
        limit = bound if limit is None else min(limit, bound)
    if not needs:
        return BerryPlan(0, 0, 0, ripe, "No berry trees are growing")
    safe = (limit if limit is not None else 0) - BERRY_MARGIN_MINUTES
    minutes = min(max(needs), safe)
    if minutes <= 0:
        return BerryPlan(0, 0, len(needs), ripe, "A ripe tree is about to lapse; harvest it first")
    ripening = sum(need <= minutes for need in needs)
    if not ripening:
        return BerryPlan(0, 0, len(needs), ripe, "Harvest the ripe trees first; they would lapse before the rest ripen")
    return BerryPlan(minutes, ripening, len(needs), ripe)


def time_seconds(raw: bytes, label: str) -> int:
    """A struct Time as seconds since day 0.

    CalcTimeDifference borrows field by field, so the game's minute difference
    between two times is the floor of their difference in seconds over 60.
    """
    if len(raw) < 5:
        raise ValueError(f"{label} read was incomplete")
    days = int.from_bytes(raw[0:2], "little", signed=True)
    hours, minutes, seconds = raw[2], raw[3], raw[4]
    if not (days >= 0 and hours < 24 and minutes < 60 and seconds < 60):
        raise ValueError(f"{label} holds unexpected values")
    return ((days * 24 + hours) * 60 + minutes) * 60 + seconds


def time_bytes(total: int) -> bytes:
    """The days, hours, minutes and seconds fields of a struct Time."""
    minutes, seconds = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    if not 0 <= days <= MAX_DAYS:
        raise AssistRefused("The game clock cannot go that far")
    return days.to_bytes(2, "little") + bytes((hours, minutes, seconds))


def offset_days(raw: bytes) -> int:
    """Days of SaveBlock2.localTimeOffset; RtcCalcTimeDifference normalizes the rest."""
    if len(raw) < 5:
        raise ValueError("Clock offset read was incomplete")
    if not (raw[2] < 24 and raw[3] < 60 and raw[4] < 60):
        raise ValueError("Clock offset holds unexpected values")
    return int.from_bytes(raw[0:2], "little", signed=True)


def age_clock(raw: bytes, minutes: int, local: int | None = None) -> bytes:
    """Wind a struct Time back so the next per-minute update sees extra time.

    The game skips that update while the berry clock is ahead of its local
    time, so a clock that is ahead is wound back from the local time instead.
    """
    last = time_seconds(raw, "Berry clock")
    total = (last if local is None else min(last, local)) - minutes * 60
    if total < 0:
        raise AssistRefused("The berry clock cannot be wound back that far")
    return time_bytes(total)


def pacifidlog_tm_days(local_day: int, received_day: int) -> int:
    """GetDaysUntilPacifidlogTMAvailable."""
    if local_day - received_day >= PACIFIDLOG_TM_DAYS:
        return 0
    if local_day < 0:
        return 8
    return (PACIFIDLOG_TM_DAYS - (local_day - received_day)) & 0xFFFF


def flag_is_set(flags: bytes, flag_id: int) -> bool:
    index = flag_id // 8
    return index < len(flags) and bool(flags[index] & (1 << (flag_id % 8)))


def rematch_updates(
    current: bytes,
    entries: Sequence[Sequence[int]],
    elite_four_index: int,
    wally_index: int,
    wally_open: bool,
    fought: Callable[[int], bool],
) -> dict[int, int]:
    """Mirror SetRematchIdForTrainer for every fought trainer without a rematch.

    A trainer whose every team has been beaten gets the last stage, and the
    game then rematches their final team again.
    """
    updates: dict[int, int] = {}
    for index in range(min(elite_four_index, len(entries), len(current))):
        ids = entries[index]
        if current[index] or not ids or not fought(ids[0]):
            continue
        if index == wally_index and not wally_open:
            continue
        step = 1
        while step < REMATCH_STAGES and step < len(ids) and ids[step] and fought(ids[step]):
            step += 1
        updates[index] = step
    return updates


def soot_status(
    count: int,
    items: set[int],
    key_items: set[int],
    decorations: set[int],
    flute_prices: Mapping[int, int],
    decoration_prices: Mapping[int, int],
    sack_id: int,
    names: Mapping[int, str],
    decoration_names: Mapping[int, str],
) -> SootStatus:
    missing: list[str] = []
    needed = 0
    for item_id, price in flute_prices.items():
        if item_id not in items:
            needed += price
            missing.append(f"{names.get(item_id, f'Item {item_id}')} {price}")
    for decor_id, price in decoration_prices.items():
        if decor_id not in decorations:
            needed += price
            missing.append(f"{decoration_names.get(decor_id, f'Decoration {decor_id}')} {price}")
    return SootStatus(count, needed, tuple(missing), sack_id in key_items)


@dataclass(frozen=True, slots=True)
class AssistTables:
    flag_ids: Mapping[str, int]
    variable_ids: Mapping[str, int]
    berry_stage_hours: tuple[int, ...]
    rematch_entries: tuple[tuple[int, ...], ...]
    wally_index: int
    elite_four_index: int
    soot_flutes: Mapping[int, int]
    soot_decorations: Mapping[int, int]
    soot_sack: int
    item_names: Mapping[int, str]
    decoration_names: Mapping[int, str]
    pyramid_maps: frozenset[tuple[int, int]]
    outbreaks: tuple[Outbreak, ...] = ()
    brain_streaks: Mapping[str, tuple[int, ...]] = field(default_factory=dict)
    # Battle Frontier facility maps by (group, number): the lobbies, and the
    # rooms a challenge runs in.
    lobby_maps: frozenset[tuple[int, int]] = frozenset()
    challenge_maps: frozenset[tuple[int, int]] = frozenset()
    pyramid_start_bag: tuple[int, ...] = tuple(item for _, item in PYRAMID_START_BAG)

    @classmethod
    def from_knowledge(
        cls, knowledge: Any, pyramid_maps: frozenset[tuple[int, int]]
    ) -> AssistTables:
        item_names = {int(key): str(name) for key, name in knowledge["items"].items()}
        item_ids = {name: item_id for item_id, name in item_names.items()}
        decorations = knowledge["decorations"]
        by_constant = {
            str(entry["constant"]): int(key) for key, entry in decorations.items()
        }
        rematch = knowledge["rematch_trainers"]
        locations = _map_locations(knowledge)
        facility_maps = {
            name: location
            for name, location in locations.items()
            if name.startswith("BattleFrontier_Battle")
        }
        lobby_maps = frozenset(
            location for name, location in facility_maps.items() if name.endswith("Lobby")
        )
        return cls(
            {name: int(value) for name, value in knowledge["flag_ids"].items()},
            {name: int(value) for name, value in knowledge["variable_ids"].items()},
            tuple(int(hours) for hours in knowledge["berry_stage_hours"]),
            tuple(tuple(int(value) for value in row) for row in rematch["entries"]),
            int(rematch["wally_index"]),
            int(rematch["elite_four_index"]),
            {
                item_ids[name]: price
                for name, price in SOOT_FLUTE_PRICES.items()
                if name in item_ids
            },
            {
                by_constant[name]: price
                for name, price in SOOT_DECORATION_PRICES.items()
                if name in by_constant
            },
            item_ids.get("Soot Sack", 270),
            item_names,
            {int(key): str(entry["name"]) for key, entry in decorations.items()},
            pyramid_maps,
            _outbreaks(knowledge, locations),
            {
                str(facility): tuple(int(value) for value in streaks)
                for facility, streaks in knowledge["frontier_brains"]["streaks"].items()
            },
            lobby_maps,
            frozenset(facility_maps.values()) - lobby_maps,
            tuple(item_ids.get(name, item) for name, item in PYRAMID_START_BAG),
        )


def _map_locations(knowledge: Any) -> dict[str, tuple[int, int]]:
    groups = knowledge["map_groups"]
    return {
        str(name): (group, number)
        for group, group_name in enumerate(groups["group_order"])
        for number, name in enumerate(groups[group_name])
    }


def _outbreaks(knowledge: Any, locations: Mapping[str, tuple[int, int]]) -> tuple[Outbreak, ...]:
    species_ids = knowledge["species_ids"]
    move_ids = {str(entry["key"]): int(key) for key, entry in knowledge["moves"].items()}
    return tuple(
        Outbreak(
            int(species_ids[species]),
            tuple(move_ids[move] for move in moves) + (0,) * (4 - len(moves)),
            level,
            locations[route],
            f"{display_species(species)} · {display_constant_with_numbers(route)}",
        )
        for species, moves, level, route in OUTBREAKS
        if species in species_ids
        and route in locations
        and all(move in move_ids for move in moves)
    )


class AssistController:
    def __init__(
        self,
        tables: AssistTables,
        state_directory: Path | None,
        writer: AssistWriter | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._tables = tables
        self._writer = writer or AssistWriter()
        self._clock = clock
        self._keeper = StreakKeeper(state_directory)
        self._lock = threading.Lock()
        self._pending: set[str] = set()
        self._keep_streaks = False
        self._pyramid_light = False
        self._reset_keeper = False
        self._status = {name: "" for name in FEATURES}
        self._day_check: tuple[str, int, float] | None = None
        # gLocalTime bytes and the offset days they were computed with, kept
        # until the game recomputes them so stacked day advances add up.
        self._clock_basis: tuple[bytes, int] | None = None
        self._last_tick = float("-inf")
        self.actions = {
            "keeper": self._toggle_action(
                "keeper", "Streak keeper", "Keep Battle Frontier win streaks"
            ),
            "pyramid": self._toggle_action(
                "pyramid", "Pyramid light", "Keep the Battle Pyramid light at full"
            ),
        }

    @classmethod
    def from_knowledge(
        cls,
        knowledge: Any,
        pyramid_maps: frozenset[tuple[int, int]],
        state_directory: Path | None,
    ) -> AssistController:
        return cls(AssistTables.from_knowledge(knowledge, pyramid_maps), state_directory)

    def reset_runtime(self) -> None:
        with self._lock:
            self._pending.clear()
            self._keep_streaks = False
            self._pyramid_light = False
            self._reset_keeper = True
            self._day_check = None
            self._clock_basis = None
            self._status = {name: "" for name in FEATURES}
        self._keeper.stop_observing()
        self._writer.close()

    def reset_session(self) -> None:
        self.reset_runtime()
        self._keeper.reset_session()

    def request(self, name: str) -> None:
        with self._lock:
            self._pending.add(name)
            self._status[name] = "Queued"

    def toggle(self, name: str) -> None:
        with self._lock:
            if name == "keeper":
                self._keep_streaks = not self._keep_streaks
                self._reset_keeper = True
                self._status[name] = "Watching win streaks" if self._keep_streaks else ""
            elif name == "pyramid":
                self._pyramid_light = not self._pyramid_light
                self._status[name] = "Waiting for the Battle Pyramid" if self._pyramid_light else ""

    def _toggle_action(self, name: str, label: str, title: str) -> Callable[[bool], PanelAction]:
        return lambda enabled: PanelAction(
            f"{label} {'off' if enabled else 'on'}",
            title,
            (),
            key=f"assist-{name}",
            command=lambda: self.toggle(name),
        )

    def _request_action(self, name: str, label: str, title: str) -> PanelAction:
        return PanelAction(
            label, title, (), key=f"assist-{name}", command=lambda: self.request(name)
        )

    def _note(self, name: str, message: str) -> None:
        with self._lock:
            self._status[name] = message

    def capture(self, memory: MemoryReader) -> None:
        now = self._clock()
        with self._lock:
            requests, self._pending = self._pending, set()
            keep, light = self._keep_streaks, self._pyramid_light
            reset_keeper, self._reset_keeper = self._reset_keeper, False
            day_check = self._day_check
        if reset_keeper:
            self._keeper.stop_observing()
        if not (requests or keep or light or day_check):
            return
        if not requests and now - self._last_tick < TICK_SECONDS:
            return
        self._last_tick = now
        active = set(requests)
        active.update(name for name, on in (("keeper", keep), ("pyramid", light)) if on)
        if day_check:
            active.add(day_check[0])
        try:
            self._run(memory, now, requests, keep, light, day_check)
        except ASSIST_ERRORS as error:
            for name in active:
                self._note(name, str(error))

    def _run(
        self,
        memory: MemoryReader,
        now: float,
        requests: set[str],
        keep: bool,
        light: bool,
        day_check: tuple[str, int, float] | None,
    ) -> None:
        # The game moves its save blocks before it sets gMain.inBattle and not
        # again until the battle ends, so the reads below are safe in a battle.
        in_battle = self._writer.in_battle(memory)
        pointers = read_save_pointers(memory, allow_empty=True)
        if not pointers.block_1 or not pointers.block_2:
            raise AssistRefused("Load a save first")
        trainer_id = _read(memory, pointers.block_2 + TRAINER_ID_OFFSET, 4, "Trainer ID")
        self._keeper.select_playthrough(int.from_bytes(trainer_id, "little"))
        handlers = {
            "brains": self._set_brain_streaks,
            "day": self._roll_day,
            "advance": self._advance_day,
            "berries": self._age_berries,
            "rematch": self._charge_rematches,
            "soot": self._grant_soot,
            "outbreak": self._start_outbreak,
        }
        for name, kind, label, _, _ in POKENEWS_EVENTS:
            handlers[name] = functools.partial(self._start_news, kind, label)
        for name in sorted(requests):
            try:
                if name == "forget":
                    self._keeper.forget()
                    self._note("keeper", "Banked streaks cleared")
                elif in_battle:
                    self._note(name, "Not while a battle is running")
                else:
                    self._note(name, handlers[name](memory, pointers, now))
            except ASSIST_ERRORS as error:
                self._note(name, str(error))
        if day_check and not in_battle and not requests & DAY_FEATURES:
            self._check_day(memory, pointers, now, day_check)
        if keep:
            try:
                self._keep(memory, pointers, now, restore=not in_battle)
            except ASSIST_ERRORS as error:
                self._note("keeper", str(error))
        if light and not in_battle:
            try:
                self._pin_light(memory, pointers)
            except ASSIST_ERRORS as error:
                self._note("pyramid", str(error))

    def _var_address(self, pointers: SavePointers, name: str) -> int:
        variable = self._tables.variable_ids.get(name)
        if variable is None:
            raise ValueError(f"The game data has no {name} variable")
        return pointers.block_1 + VARS_OFFSET + (variable - VARS_START) * 2

    def _read_var(self, memory: MemoryReader, pointers: SavePointers, name: str) -> int:
        return int.from_bytes(_read(memory, self._var_address(pointers, name), 2, name), "little")

    def _require_clock(self, memory: MemoryReader, pointers: SavePointers) -> None:
        clock_flag = self._tables.flag_ids.get("FLAG_SYS_CLOCK_SET")
        if clock_flag is None:
            return
        flags = _read(memory, pointers.block_1 + FLAGS_OFFSET, FLAGS_SIZE, "event flags")
        if not flag_is_set(flags, clock_flag):
            raise AssistRefused("Set the in-game clock first")

    def _roll_day(self, memory: MemoryReader, pointers: SavePointers, now: float) -> str:
        self._require_clock(memory, pointers)
        days = self._read_var(memory, pointers, "VAR_DAYS")
        _, local = self._game_clock(memory, pointers)
        # UpdatePerDay only runs while the counter is below the game's day.
        current = days if local is None else min(days, local // SECONDS_PER_DAY)
        if current == 0:
            raise AssistRefused("The daily reset is already due")
        rolled = current - 1
        self._write(memory, self._var_address(pointers, "VAR_DAYS"), rolled.to_bytes(2, "little"))
        with self._lock:
            self._day_check = ("day", rolled, now + DAY_WAIT_SECONDS)
        return f"Day rewound · {DAY_PENDING}"

    def _advance_day(self, memory: MemoryReader, pointers: SavePointers, now: float) -> str:
        """Move the game clock a day ahead through SaveBlock2.localTimeOffset.

        gLocalTime is the RTC minus that offset, so one day less offset is one
        more local day. The day counter is kept under the new day so exactly
        one daily reset runs, and the berry clock moves along so the trees
        neither age a day nor stay paused behind a clock that ran ahead.
        """
        self._require_clock(memory, pointers)
        raw, local = self._game_clock(memory, pointers)
        if local is None:
            raise AssistRefused("The game has not read its clock yet · go through a door first")
        offset_address = pointers.block_2 + LOCAL_TIME_OFFSET_OFFSET
        offset_raw = _read(memory, offset_address, TIME_SIZE, "clock offset")
        offset = offset_days(offset_raw)
        advanced = local + SECONDS_PER_DAY
        day = advanced // SECONDS_PER_DAY
        if day > MAX_DAYS or offset <= -0x8000:
            raise AssistRefused("The game clock cannot go any further")
        berry_address = pointers.block_2 + LAST_TIME_UPDATE_OFFSET
        berry = _read(memory, berry_address, TIME_SIZE, "berry clock")[:5]
        last = time_seconds(berry, "Berry clock")
        days = self._read_var(memory, pointers, "VAR_DAYS")
        baseline = min(days, day - 1)
        writes = [(berry_address, time_bytes(advanced - max(0, local - last)), berry)]
        if baseline != days:
            writes.append(
                (
                    self._var_address(pointers, "VAR_DAYS"),
                    baseline.to_bytes(2, "little"),
                    days.to_bytes(2, "little"),
                )
            )
        writes.append((offset_address, (offset - 1).to_bytes(2, "little", signed=True), offset_raw[:2]))
        with self._lock:
            basis = self._clock_basis
        if basis is None or basis[0] != raw:
            basis = (raw, offset)
        self._write_all(memory, pointers, writes)
        with self._lock:
            self._clock_basis = basis
            self._day_check = ("advance", baseline, now + DAY_WAIT_SECONDS)
        return f"Game clock moved to day {day} · {DAY_PENDING}"

    def _game_clock(
        self, memory: MemoryReader, pointers: SavePointers
    ) -> tuple[bytes, int | None]:
        """gLocalTime bytes and seconds, counting advances the game has not read yet.

        The seconds are None until something has run RtcCalcLocalTime since
        boot, such as a save continued inside a Pokémon Center.
        """
        raw = _read(memory, LOCAL_TIME_ADDRESS, TIME_SIZE, "game clock")[:5]
        with self._lock:
            basis = self._clock_basis
        if not any(raw):
            return raw, None
        try:
            local = time_seconds(raw, "Game clock")
            if basis is not None and basis[0] == raw:
                offset = offset_days(
                    _read(
                        memory,
                        pointers.block_2 + LOCAL_TIME_OFFSET_OFFSET,
                        TIME_SIZE,
                        "clock offset",
                    )
                )
                local += (basis[1] - offset) * SECONDS_PER_DAY
        except ValueError:
            return raw, None
        return raw, local

    def _check_day(
        self,
        memory: MemoryReader,
        pointers: SavePointers,
        now: float,
        day_check: tuple[str, int, float],
    ) -> None:
        feature, baseline, deadline = day_check
        days = self._read_var(memory, pointers, "VAR_DAYS")
        if days != baseline:
            with self._lock:
                self._day_check = None
            self._note(feature, f"Daily reset ran · day counter {days}")
        elif now > deadline:
            with self._lock:
                self._day_check = None
            self._note(feature, DAY_MISSED)

    def _age_berries(self, memory: MemoryReader, pointers: SavePointers, now: float) -> str:
        self._require_clock(memory, pointers)
        trees = _read(memory, pointers.block_1 + BERRY_TREES_OFFSET, BERRY_TREES_SIZE, "berry trees")
        plan = plan_berries(trees, self._tables.berry_stage_hours)
        if plan.minutes <= 0:
            raise AssistRefused(plan.reason)
        clock = _read(memory, pointers.block_2 + LAST_TIME_UPDATE_OFFSET, TIME_SIZE, "berry clock")
        _, local = self._game_clock(memory, pointers)
        self._write(
            memory,
            pointers.block_2 + LAST_TIME_UPDATE_OFFSET,
            age_clock(clock, plan.minutes, local),
        )
        return f"Aged {plan.minutes} min · {plan.ripening} of {plan.growing} growing trees ripen"

    def _charge_rematches(self, memory: MemoryReader, pointers: SavePointers, now: float) -> str:
        flags = _read(memory, pointers.block_1 + FLAGS_OFFSET, FLAGS_SIZE, "event flags")
        current = _read(memory, pointers.block_1 + REMATCHES_OFFSET, REMATCHES_SIZE, "rematches")
        updates = self._rematch_updates(flags, current)
        if not updates:
            raise AssistRefused("No fought trainer is waiting for a rematch flag")
        first, last = min(updates), max(updates)
        span = bytearray(current[first : last + 1])
        for index, value in updates.items():
            span[index - first] = value
        self._write(memory, pointers.block_1 + REMATCHES_OFFSET + first, bytes(span))
        return f"Flagged {len(updates)} trainers for a rematch"

    def _rematch_updates(self, flags: bytes, current: bytes) -> dict[int, int]:
        tables = self._tables
        wally = tables.flag_ids.get("FLAG_DEFEATED_WALLY_VICTORY_ROAD")
        return rematch_updates(
            current,
            tables.rematch_entries,
            tables.elite_four_index,
            tables.wally_index,
            wally is not None and flag_is_set(flags, wally),
            lambda trainer_id: flag_is_set(flags, TRAINER_FLAG_START + trainer_id),
        )

    def _soot(self, memory: MemoryReader, pointers: SavePointers) -> SootStatus:
        tables = self._tables
        items = _read(memory, pointers.block_1 + ITEM_POCKET_OFFSET, ITEM_POCKET_SIZE, "bag")
        key_items = _read(
            memory, pointers.block_1 + KEY_ITEM_POCKET_OFFSET, KEY_ITEM_POCKET_SIZE, "key items"
        )
        decorations = _read(
            memory,
            pointers.block_1 + DECORATION_INVENTORY_OFFSET,
            DECORATION_INVENTORY_SIZE,
            "decorations",
        )
        return soot_status(
            self._read_var(memory, pointers, "VAR_ASH_GATHER_COUNT"),
            _slot_ids(items),
            _slot_ids(key_items),
            {value for value in decorations if value},
            tables.soot_flutes,
            tables.soot_decorations,
            tables.soot_sack,
            tables.item_names,
            tables.decoration_names,
        )

    def _grant_soot(self, memory: MemoryReader, pointers: SavePointers, now: float) -> str:
        status = self._soot(memory, pointers)
        if not status.has_sack:
            raise AssistRefused("The Soot Sack is not in the bag")
        if not status.needed:
            raise AssistRefused("Every flute and glass decoration is already owned")
        target = min(SOOT_CAP, status.needed)
        if status.count >= target:
            raise AssistRefused(f"Already holding {status.count} soot")
        self._write(
            memory,
            self._var_address(pointers, "VAR_ASH_GATHER_COUNT"),
            target.to_bytes(2, "little"),
        )
        more = " · top up again after buying" if status.needed > SOOT_CAP else ""
        return f"Soot set to {target} for {status.needed} needed{more}"

    def _start_news(
        self,
        kind: int,
        label: str,
        memory: MemoryReader,
        pointers: SavePointers,
        now: float,
    ) -> str:
        address = pointers.block_1 + POKENEWS_OFFSET
        news = _read(memory, address, POKENEWS_COUNT * POKENEWS_SIZE, "PokéNews")
        slot = pokenews_slot(news, kind)
        if slot is None:
            raise AssistRefused("Every PokéNews slot is taken")
        offset = slot * POKENEWS_SIZE
        if news[offset] == kind and news[offset + 1] == POKENEWS_STATE_ACTIVE:
            raise AssistRefused(f"{label} is already on")
        # A zero countdown is cleared by UpdatePokeNewsCountdown at the next daily reset.
        self._write(memory, address + offset, bytes((kind, POKENEWS_STATE_ACTIVE, 0, 0)))
        return NEWS_ENDS

    def _next_outbreak(self, current: bytes) -> Outbreak:
        outbreaks = self._tables.outbreaks
        if not outbreaks:
            raise AssistRefused("The game data has no outbreak table")
        index = next(
            (index for index, outbreak in enumerate(outbreaks) if outbreak.matches(current)),
            -1,
        )
        return outbreaks[(index + 1) % len(outbreaks)]

    def _start_outbreak(self, memory: MemoryReader, pointers: SavePointers, now: float) -> str:
        address = pointers.block_1 + OUTBREAK_OFFSET
        outbreak = self._next_outbreak(_read(memory, address, OUTBREAK_SIZE, "outbreak"))
        self._write(memory, address, outbreak.block())
        return (
            f"{outbreak.label} started · ends at the 2nd daily reset "
            "(Roll day and Advance day count)"
        )

    def _pin_light(self, memory: MemoryReader, pointers: SavePointers) -> None:
        location = _read(memory, pointers.block_1 + 4, 2, "map")
        if (location[0], location[1]) not in self._tables.pyramid_maps:
            return
        address = pointers.block_2 + LIGHT_RADIUS_OFFSET
        radius = _read(memory, address, 1, "light radius")[0]
        if radius >= LIGHT_RADIUS_MAX:
            return
        self._write(memory, address, bytes((LIGHT_RADIUS_MAX,)))
        self._note("pyramid", "Light radius held at full; it redraws on the next room")

    def _keep(
        self, memory: MemoryReader, pointers: SavePointers, now: float, restore: bool = True
    ) -> None:
        """Bank the active streaks and, if restore is set, put back the dropped ones.

        Only the facility scripts change a streak, after the battle, so a
        battle still banks the streaks as they are and leaves the restore for later.
        """
        window = _read(memory, pointers.block_2 + STATUS_OFFSET, WINDOW_SIZE, "streaks")
        if read_save_pointers(memory, allow_empty=True) != pointers:
            return
        flags: bytes | None = None

        def lobby_ready() -> bool:
            if not restore:
                return False
            return self._read_var(memory, pointers, "VAR_TEMP_CHALLENGE_STATUS") not in LOBBY_BUSY_STATUSES

        def facility_done(facility: str) -> bool:
            nonlocal flags
            if flags is None:
                flags = _read(memory, pointers.block_1 + FLAGS_OFFSET, FLAGS_SIZE, "event flags")
            names = (f"FLAG_SYS_{facility.upper()}_SILVER", f"FLAG_SYS_{facility.upper()}_GOLD")
            ids = [self._tables.flag_ids.get(name) for name in names]
            return all(item is not None and flag_is_set(flags, item) for item in ids)

        plans = self._keeper.observe(now, window, lobby_ready, facility_done)
        for plan in plans:
            self._restore(memory, pointers, plan)
            self._note("keeper", f"Restored {plan.label}")

    def _restore(self, memory: MemoryReader, pointers: SavePointers, plan: RestorePlan) -> None:
        block = pointers.block_2
        if plan.streak is not None:
            self._write(memory, block + plan.streak_offset, plan.streak.to_bytes(2, "little"))
        if plan.rents is not None and plan.rents_offset is not None:
            self._write(memory, block + plan.rents_offset, plan.rents.to_bytes(2, "little"))
        address = block + ACTIVE_FLAGS_OFFSET
        value = int.from_bytes(_read(memory, address, 4, "streak flags"), "little")
        self._write(memory, address, (value | 1 << plan.flag_bit).to_bytes(4, "little"))

    def _set_brain_streaks(self, memory: MemoryReader, pointers: SavePointers, now: float) -> str:
        """Set every singles streak short of a symbol to one run before its Brain.

        Both levels get streaks[symbols] - streaks[3] - the moves before the
        check, with symbols counted like GetPlayerSymbolCountForFacility, and
        their active bits, without which the lobby's *_init zeroes the streak.
        A streak past that value is lowered: the Brain never comes for it. A
        bit armed here also gets the rest of that init's reset (_fresh_run).
        """
        window = _read(memory, pointers.block_2 + STATUS_OFFSET, WINDOW_SIZE, "streaks")
        location = _read(memory, pointers.block_1 + 4, 2, "map")
        place = (location[0], location[1])
        # A write mid-run can step over the check, and a lobby that loads to a
        # SAVING status zeroes the streak as a quit without saving.
        if window[0] or place in self._tables.challenge_maps:
            raise AssistRefused("Not during a Frontier challenge · finish it first")
        if (
            place in self._tables.lobby_maps
            and self._read_var(memory, pointers, "VAR_TEMP_CHALLENGE_STATUS")
            in LOBBY_BUSY_STATUSES
        ):
            raise AssistRefused("Wait for the lobby to finish")
        flags = _read(memory, pointers.block_1 + FLAGS_OFFSET, FLAGS_SIZE, "event flags")
        slots = {slot.key: slot for slot in SLOTS}
        start = ACTIVE_FLAGS_OFFSET - STATUS_OFFSET
        active = int.from_bytes(window[start : start + 4], "little")
        bits = active
        writes: list[tuple[int, bytes, bytes]] = []
        lines: list[str] = []
        for key, lead, where in BRAIN_RUNS:
            slot = slots[key]
            facility = slot.facility
            symbols = sum(
                flag_is_set(flags, self._flag_id(f"FLAG_SYS_{facility.upper()}_{symbol}"))
                for symbol in ("SILVER", "GOLD")
            )
            if symbols >= 2:
                continue
            streaks = self._tables.brain_streaks.get(facility.lower())
            if streaks is None:
                raise AssistRefused(f"The game data has no {facility} Brain streaks")
            target = streaks[symbols] - streaks[3] - lead
            for level in range(len(LEVELS)):
                offset = slot.streak_offset + level * 2 - STATUS_OFFSET
                current = window[offset : offset + 2]
                if int.from_bytes(current, "little") != target:
                    address = pointers.block_2 + STATUS_OFFSET + offset
                    writes.append((address, target.to_bytes(2, "little"), current))
                bit = 1 << (slot.active_bit + level)
                if not active & bit:
                    writes.extend(self._fresh_run(window, pointers, slot, level))
                bits |= bit
            symbol = "Gold" if symbols else "Silver"
            lines.append(f"{facility} {target} · {BRAIN_NAMES[facility]} ({symbol}) is {where}")
        if not lines:
            raise AssistRefused("Every Brain symbol is earned")
        if bits != active:
            writes.append(
                (
                    pointers.block_2 + ACTIVE_FLAGS_OFFSET,
                    bits.to_bytes(4, "little"),
                    active.to_bytes(4, "little"),
                )
            )
        if not writes:
            return _join_lines("Already set", *lines)
        self._write_all(memory, pointers, writes)
        return _join_lines(*lines)

    def _fresh_run(
        self, window: bytes, pointers: SavePointers, slot: StreakSlot, level: int
    ) -> list[tuple[int, bytes, bytes]]:
        """What the lobby's *_init resets besides the streak when the bit is clear.

        InitFactoryChallenge also zeroes the rental count (whose rank picks
        better rentals) and InitPyramidChallenge refills the bag; arming the bit
        skips both, so a run would carry over an earlier run's.
        """
        resets: list[tuple[int, bytes]] = []
        if slot.rents_offset is not None:
            resets.append((slot.rents_offset + level * 2, bytes(2)))
        if slot.facility == "Pyramid":
            items = self._tables.pyramid_start_bag
            item_bytes = b"".join(item.to_bytes(2, "little") for item in items)
            resets.append(
                (
                    PYRAMID_BAG_OFFSET + level * PYRAMID_BAG_SLOTS * 2,
                    item_bytes.ljust(PYRAMID_BAG_SLOTS * 2, b"\0"),
                )
            )
            resets.append(
                (
                    PYRAMID_BAG_OFFSET + len(LEVELS) * PYRAMID_BAG_SLOTS * 2 + level * PYRAMID_BAG_SLOTS,
                    bytes([1] * len(items)).ljust(PYRAMID_BAG_SLOTS, b"\0"),
                )
            )
        writes: list[tuple[int, bytes, bytes]] = []
        for offset, data in resets:
            start = offset - STATUS_OFFSET
            current = window[start : start + len(data)]
            if current != data:
                writes.append((pointers.block_2 + offset, data, current))
        return writes

    def _flag_id(self, name: str) -> int:
        flag = self._tables.flag_ids.get(name)
        if flag is None:
            raise AssistRefused(f"The game data has no {name} flag")
        return flag

    def _write(self, memory: MemoryReader, address: int, data: bytes) -> None:
        self._writer.write(memory, address, data)

    def _write_all(
        self,
        memory: MemoryReader,
        pointers: SavePointers,
        writes: Sequence[tuple[int, bytes, bytes]],
    ) -> None:
        """Write (address, data, original) in order, putting back the done ones on a failure.

        The game moves its save blocks at every warp and battle start, so the
        pointers are checked before each write, which also shows the reads the
        writes were built from came from the same blocks.
        """
        done: list[tuple[int, bytes, bytes]] = []
        try:
            for write in writes:
                _check_pointers(memory, pointers)
                # Counted first: a write can land and still fail its read-back.
                done.append(write)
                self._write(memory, write[0], write[1])
        except ASSIST_ERRORS:
            for address, data, original in reversed(done):
                with contextlib.suppress(*ASSIST_ERRORS):
                    self._undo(memory, pointers, address, data, original)
            # A move right after a write also fails its read-back at the old place.
            with contextlib.suppress(RetroArchError, OSError, ValueError):
                _check_pointers(memory, pointers)
            raise

    def _undo(
        self,
        memory: MemoryReader,
        pointers: SavePointers,
        address: int,
        data: bytes,
        original: bytes,
    ) -> None:
        """Put back a write if it landed, following the save blocks if they moved since.

        MoveSaveBlocks_ResetHeap copies both blocks by one shift, so a landed
        write moves with them. Only bytes still holding the write are put back,
        so a write that never landed or that the game changed since stays as is.
        """
        moved = read_save_pointers(memory, allow_empty=True)
        shift = moved.block_1 - pointers.block_1
        if moved.block_2 - pointers.block_2 != shift:
            return
        address += shift
        if _read(memory, address, len(data), "restore") == data:
            self._write(memory, address, original)

    def frontier_section(self) -> PanelSection:
        """The Frontier assists from the controller's own state, so a battle can show them too."""
        with self._lock:
            keep, light = self._keep_streaks, self._pyramid_light
            keeper_status, light_status = self._status["keeper"], self._status["pyramid"]
            brains_status = self._status["brains"]
        frontier_rows = [
            PanelRow(
                f"Streak keeper · {'on' if keep else 'off'}",
                emphasis="success" if keep else "muted",
                detail=keeper_status or "Puts a lost or retired streak back once the lobby is idle",
            ),
            PanelRow("Brain streaks", detail=brains_status or BRAINS_HINT),
        ]
        for view in self._keeper.views():
            frontier_rows.append(
                PanelRow(
                    f"{view.label} · {view.banked} banked",
                    emphasis="success" if view.active else "warning",
                    detail=f"Now {view.current} · {'active' if view.active else 'not active'}",
                )
            )
        frontier_rows.append(
            PanelRow(
                f"Pyramid light · {'full' if light else 'off'}",
                emphasis="success" if light else "muted",
                detail=light_status or "Holds the Battle Pyramid light radius at its maximum",
            )
        )
        return PanelSection(
            "Frontier assists",
            tuple(frontier_rows),
            actions=(
                self.actions["keeper"](keep),
                self.actions["pyramid"](light),
                self._request_action("forget", "Forget banked streaks", "Clear every banked streak"),
                self._request_action(
                    "brains",
                    "Set Brain streaks",
                    "Set each missing symbol's singles streak one run before its Frontier Brain",
                ),
            ),
            preview_limit=4,
            priority=80,
            role="goals",
            key="frontier-assists",
        )

    def sections(
        self,
        memory: MemoryReader,
        save_block_1: int,
        save_block_2: int,
        event_flags: bytes,
        rematches: bytes,
    ) -> tuple[PanelSection, ...]:
        frontier = self.frontier_section()
        pointers = SavePointers(save_block_1, save_block_2)
        with self._lock:
            status = dict(self._status)
        tables = self._tables
        days = self._read_var(memory, pointers, "VAR_DAYS")
        _, local = self._game_clock(memory, pointers)
        trees = plan_berries(
            _read(memory, pointers.block_1 + BERRY_TREES_OFFSET, BERRY_TREES_SIZE, "berry trees"),
            tables.berry_stage_hours,
        )
        updates = self._rematch_updates(event_flags, rematches)
        soot = self._soot(memory, pointers)
        field_rows = (
            _daily_reset_row(days, local, status["day"]),
            self._clock_row(memory, pointers, local, event_flags, status["advance"]),
            PanelRow(
                f"Berry trees · {trees.ripe} ripe · {trees.growing} growing",
                detail=status["berries"]
                or (
                    f"Ripen all ages {trees.minutes} min and ripens {trees.ripening}"
                    if trees.minutes
                    else trees.reason
                ),
            ),
            PanelRow(
                f"Rematches · {len(updates)} ready to flag",
                detail=status["rematch"] or "Flags fought trainers and gym leaders for their next team",
            ),
            PanelRow(
                f"Soot · {soot.count} held · {soot.needed} needed",
                detail=status["soot"] or _soot_hint(soot),
            ),
        )
        field = PanelSection(
            "Field assists",
            field_rows,
            actions=(
                self._request_action("day", "Roll day", "Make the game run its daily reset"),
                self._request_action(
                    "advance", "Advance day", "Move the game clock one day ahead and run that day's reset"
                ),
                self._request_action("berries", "Ripen berries", "Age berry trees without losing ripe ones"),
                self._request_action("rematch", "Charge rematches", "Flag fought trainers for a rematch"),
                self._request_action("soot", "Grant soot", "Set the soot count to what the glass workshop needs"),
            ),
            priority=79,
            role="goals",
            key="field-assists",
        )
        return (frontier, field, self._tv_section(memory, pointers, status))

    def _clock_row(
        self,
        memory: MemoryReader,
        pointers: SavePointers,
        local: int | None,
        event_flags: bytes,
        status: str,
    ) -> PanelRow:
        if local is None:
            return PanelRow(
                "Game clock · not read yet",
                emphasis="muted",
                detail=status or "The game reads its clock at the next door or route change",
            )
        lines = [status or "Advance day moves the game clock a day ahead and runs that day's reset"]
        tables = self._tables
        tm_flag = tables.flag_ids.get("FLAG_RECEIVED_FANCLUB_TM_THIS_WEEK")
        if (
            tm_flag is not None
            and "VAR_PACIFIDLOG_TM_RECEIVED_DAY" in tables.variable_ids
            and flag_is_set(event_flags, tm_flag)
        ):
            wait = pacifidlog_tm_days(
                local // SECONDS_PER_DAY,
                self._read_var(memory, pointers, "VAR_PACIFIDLOG_TM_RECEIVED_DAY"),
            )
            lines.append(
                f"Pacifidlog TM in {wait} day{'' if wait == 1 else 's'}"
                if wait
                else "Pacifidlog TM ready · talk to the Fan Club chairman's brother"
            )
        berry_clock = _read(
            memory, pointers.block_2 + LAST_TIME_UPDATE_OFFSET, TIME_SIZE, "berry clock"
        )
        with contextlib.suppress(ValueError):
            last = time_seconds(berry_clock, "Berry clock")
            if last > local:
                lines.append(
                    f"Berry trees paused until {_clock_text(last)} · Advance day restarts them"
                )
        return PanelRow(f"Game clock · {_clock_text(local)}", detail=_join_lines(*lines))

    def _tv_section(
        self, memory: MemoryReader, pointers: SavePointers, status: Mapping[str, str]
    ) -> PanelSection:
        # The PokéNews slots and the outbreak fields sit back to back in SaveBlock1.
        data = _read(
            memory,
            pointers.block_1 + POKENEWS_OFFSET,
            OUTBREAK_OFFSET + OUTBREAK_SIZE - POKENEWS_OFFSET,
            "TV events",
        )
        news = pokenews_states(data[: POKENEWS_COUNT * POKENEWS_SIZE])
        outbreak = data[OUTBREAK_OFFSET - POKENEWS_OFFSET :]
        rows = [
            _news_row(label, news.get(kind), status[name], hint)
            for name, kind, label, _, hint in POKENEWS_EVENTS
        ]
        rows.append(self._outbreak_row(outbreak, status["outbreak"]))
        actions = [
            self._request_action(name, label, title)
            for name, _, label, title, _ in POKENEWS_EVENTS
        ]
        if self._tables.outbreaks:
            upcoming = self._next_outbreak(outbreak)
            actions.append(
                self._request_action(
                    "outbreak",
                    f"Outbreak: {upcoming.label}",
                    "Start the next TV mass outbreak",
                )
            )
        return PanelSection(
            "TV events",
            tuple(rows),
            actions=tuple(actions),
            priority=78,
            role="goals",
            key="tv-assists",
        )

    def _outbreak_row(self, block: bytes, status: str) -> PanelRow:
        species = int.from_bytes(block[0:2], "little")
        detail = _join_lines(status, OUTBREAK_HINT)
        if not species:
            return PanelRow("Mass outbreak · none", emphasis="muted", detail=detail)
        running = next(
            (outbreak for outbreak in self._tables.outbreaks if outbreak.matches(block)),
            None,
        )
        days = int.from_bytes(block[0x12:0x14], "little")
        return PanelRow(
            f"Mass outbreak · {running.label if running else f'species {species}'} · "
            f"{days} day{'' if days == 1 else 's'} left",
            emphasis="success",
            detail=detail,
        )


def _news_row(label: str, entry: tuple[int, int] | None, status: str, hint: str) -> PanelRow:
    if entry is None:
        state, emphasis = "off", "muted"
    elif entry[0] == POKENEWS_STATE_ACTIVE:
        state, emphasis = "on", "success"
    elif entry[1] == 0:
        # DoPokeNews only switches a news day on when the player watches it on TV.
        state, emphasis = "on TV today · watch it to start", "warning"
    else:
        state, emphasis = f"in {entry[1]} day{'' if entry[1] == 1 else 's'}", "muted"
    return PanelRow(f"{label} · {state}", emphasis=emphasis, detail=_join_lines(status, hint))


def _join_lines(*lines: str) -> str:
    return "\n".join(line for line in lines if line)


def _check_pointers(memory: MemoryReader, pointers: SavePointers) -> None:
    if read_save_pointers(memory, allow_empty=True) != pointers:
        raise AssistRefused("The save moved in memory for a door or battle · press again")


def _clock_text(seconds: int) -> str:
    day, rest = divmod(seconds, SECONDS_PER_DAY)
    return f"day {day} · {rest // 3600:02}:{rest // 60 % 60:02}"


def _daily_reset_row(days: int, local: int | None, status: str) -> PanelRow:
    text = f"Daily reset · day {days}"
    if local is not None and days > local // SECONDS_PER_DAY:
        # UpdatePerDay waits for the game's day to pass the counter.
        return PanelRow(
            text,
            emphasis="warning",
            detail=status
            or f"Ahead of the game clock · no reset until game day {days + 1}; "
            "Roll day or Advance day runs one",
        )
    return PanelRow(
        text,
        detail=status or "Rewinds the day counter so the next clock tick resets daily flags",
    )


def _soot_hint(soot: SootStatus) -> str:
    if not soot.has_sack:
        return "Needs the Soot Sack from the Route 113 glass worker"
    if not soot.missing:
        return "Every flute and glass decoration is owned"
    return "Missing: " + ", ".join(soot.missing)


def _slot_ids(data: bytes) -> set[int]:
    return {
        int.from_bytes(data[offset : offset + 2], "little")
        for offset in range(0, len(data) - 1, 4)
    } - {0}


def _read(memory: MemoryReader, address: int, size: int, label: str) -> bytes:
    data = memory.read_memory(address, size)
    if len(data) != size:
        raise RetroArchError(f"Emerald {label} read was incomplete")
    return data
