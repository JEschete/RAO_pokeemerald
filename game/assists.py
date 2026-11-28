"""Opt-in assists that write to the running game.

Everything here changes RAM through AssistWriter, never during a battle and
always with a read-back. The requests come from panel buttons, which only queue
work; the writes themselves happen from capture() on the polling thread.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from retroarch_overlay.core.contracts import MemoryReader
from retroarch_overlay.models import PanelAction, PanelRow, PanelSection
from retroarch_overlay.retroarch import RetroArchError

from .assist_writer import AssistRefused, AssistUnavailable, AssistWriter
from .checklists import TRAINER_ID_OFFSET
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
    TIME_SIZE,
)
from .streak_keeper import (
    ACTIVE_FLAGS_OFFSET,
    LIGHT_RADIUS_OFFSET,
    STATUS_OFFSET,
    WINDOW_SIZE,
    RestorePlan,
    StreakKeeper,
)

ASSIST_ERRORS = (AssistRefused, AssistUnavailable, RetroArchError, OSError, ValueError)
TICK_SECONDS = 0.25
DAY_WAIT_SECONDS = 30.0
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
FEATURES = ("keeper", "pyramid", "day", "berries", "rematch", "soot")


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


def age_clock(raw: bytes, minutes: int) -> bytes:
    """Wind a struct Time back so the next per-minute update sees extra time."""
    if len(raw) < 5:
        raise ValueError("Berry clock read was incomplete")
    days = int.from_bytes(raw[0:2], "little", signed=True)
    hours = int.from_bytes(raw[2:3], "little", signed=True)
    mins = int.from_bytes(raw[3:4], "little", signed=True)
    if not (0 <= hours < 24 and 0 <= mins < 60 and days >= 0):
        raise ValueError("Berry clock holds unexpected values")
    total = days * 1440 + hours * 60 + mins - minutes
    if total < 0:
        raise AssistRefused("The berry clock cannot be wound back that far")
    days, rest = divmod(total, 1440)
    hours, mins = divmod(rest, 60)
    return days.to_bytes(2, "little") + bytes((hours, mins))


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
        self._day_check: tuple[int, float] | None = None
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
            active.add("day")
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
        day_check: tuple[int, float] | None,
    ) -> None:
        if self._writer.in_battle(memory):
            for name in requests:
                self._note(name, "Not while a battle is running")
            return
        pointers = read_save_pointers(memory, allow_empty=True)
        if not pointers.block_1 or not pointers.block_2:
            raise AssistRefused("Load a save first")
        trainer_id = _read(memory, pointers.block_2 + TRAINER_ID_OFFSET, 4, "Trainer ID")
        self._keeper.select_playthrough(int.from_bytes(trainer_id, "little"))
        handlers = {
            "day": self._roll_day,
            "berries": self._age_berries,
            "rematch": self._charge_rematches,
            "soot": self._grant_soot,
        }
        for name in sorted(requests):
            try:
                if name == "forget":
                    self._keeper.forget()
                    self._note("keeper", "Banked streaks cleared")
                else:
                    self._note(name, handlers[name](memory, pointers, now))
            except ASSIST_ERRORS as error:
                self._note(name, str(error))
        if day_check and "day" not in requests:
            self._check_day(memory, pointers, now, day_check)
        if keep:
            try:
                self._keep(memory, pointers, now)
            except ASSIST_ERRORS as error:
                self._note("keeper", str(error))
        if light:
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
        if days == 0:
            raise AssistRefused("The daily reset is already due")
        rolled = days - 1
        self._write(memory, self._var_address(pointers, "VAR_DAYS"), rolled.to_bytes(2, "little"))
        with self._lock:
            self._day_check = (rolled, now + DAY_WAIT_SECONDS)
        return "Day rewound; the reset runs on the game's next clock tick"

    def _check_day(
        self,
        memory: MemoryReader,
        pointers: SavePointers,
        now: float,
        day_check: tuple[int, float],
    ) -> None:
        rolled, deadline = day_check
        days = self._read_var(memory, pointers, "VAR_DAYS")
        if days != rolled:
            with self._lock:
                self._day_check = None
            self._note("day", f"Daily reset ran · day counter {days}")
        elif now > deadline:
            with self._lock:
                self._day_check = None
            self._note("day", "No clock tick yet; leave Pokémon Centers and keep walking")

    def _age_berries(self, memory: MemoryReader, pointers: SavePointers, now: float) -> str:
        self._require_clock(memory, pointers)
        trees = _read(memory, pointers.block_1 + BERRY_TREES_OFFSET, BERRY_TREES_SIZE, "berry trees")
        plan = plan_berries(trees, self._tables.berry_stage_hours)
        if plan.minutes <= 0:
            raise AssistRefused(plan.reason)
        clock = _read(memory, pointers.block_2 + LAST_TIME_UPDATE_OFFSET, TIME_SIZE, "berry clock")
        self._write(memory, pointers.block_2 + LAST_TIME_UPDATE_OFFSET, age_clock(clock, plan.minutes))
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

    def _keep(self, memory: MemoryReader, pointers: SavePointers, now: float) -> None:
        window = _read(memory, pointers.block_2 + STATUS_OFFSET, WINDOW_SIZE, "streaks")
        if read_save_pointers(memory, allow_empty=True) != pointers:
            return
        flags: bytes | None = None

        def lobby_ready() -> bool:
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

    def _write(self, memory: MemoryReader, address: int, data: bytes) -> None:
        self._writer.write(memory, address, data)

    def sections(
        self,
        memory: MemoryReader,
        save_block_1: int,
        save_block_2: int,
        event_flags: bytes,
        rematches: bytes,
    ) -> tuple[PanelSection, ...]:
        pointers = SavePointers(save_block_1, save_block_2)
        with self._lock:
            keep, light = self._keep_streaks, self._pyramid_light
            status = dict(self._status)
        tables = self._tables
        frontier_rows = [
            PanelRow(
                f"Streak keeper · {'on' if keep else 'off'}",
                emphasis="success" if keep else "muted",
                detail=status["keeper"] or "Puts a lost or retired streak back once the lobby is idle",
            )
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
                detail=status["pyramid"] or "Holds the Battle Pyramid light radius at its maximum",
            )
        )
        frontier = PanelSection(
            "Frontier assists",
            tuple(frontier_rows),
            actions=(
                self.actions["keeper"](keep),
                self.actions["pyramid"](light),
                self._request_action("forget", "Forget banked streaks", "Clear every banked streak"),
            ),
            preview_limit=4,
            priority=80,
            role="goals",
            key="frontier-assists",
        )
        days = self._read_var(memory, pointers, "VAR_DAYS")
        trees = plan_berries(
            _read(memory, pointers.block_1 + BERRY_TREES_OFFSET, BERRY_TREES_SIZE, "berry trees"),
            tables.berry_stage_hours,
        )
        updates = self._rematch_updates(event_flags, rematches)
        soot = self._soot(memory, pointers)
        field_rows = (
            PanelRow(
                f"Daily reset · day {days}",
                detail=status["day"] or "Rewinds the day counter so the next clock tick resets daily flags",
            ),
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
                self._request_action("berries", "Ripen berries", "Age berry trees without losing ripe ones"),
                self._request_action("rematch", "Charge rematches", "Flag fought trainers for a rematch"),
                self._request_action("soot", "Grant soot", "Set the soot count to what the glass workshop needs"),
            ),
            priority=79,
            role="goals",
            key="field-assists",
        )
        return (frontier, field)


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
