"""Hold battle stat stages in the player's favour.

gBattleMons[battler].statStages is s8[8] at 0x18 of the 0x58-byte
BattlePokemon: 6 is neutral, 0 is -6 and 12 is +6, and index 0 is the unused HP
stage. The game puts the stages back to 6 on every switch-in, faint, Haze and
White Herb, so every capture tick applies the level again. Your side (battlers
0 and 2) is raised to at least +level and the foe's side (1 and 3) lowered to at
most -level, so boosts you earned and drops the foe took are kept.

Writes go through RetroArch's process memory like the EXP multiplier. Each
battler's record is compared with the UDP view of the same bytes first, and the
stages are read back through UDP afterwards.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Protocol

from retroarch_overlay.core.contracts import MemoryReader
from retroarch_overlay.models import PanelAction, PanelRow, PanelSection
from retroarch_overlay.retroarch import RetroArchError

from .assist_writer import AssistProcessMemory
from .battle_view import (
    BATTLE_MON_SIZE,
    BATTLE_MONS_ADDRESS,
    BATTLE_TYPE_FLAGS_ADDRESS,
    BATTLE_TYPE_LINK,
    BATTLE_TYPE_RECORDED,
    BATTLE_TYPE_RECORDED_LINK,
    BATTLE_TYPE_SAFARI,
    BATTLE_TYPE_WALLY_TUTORIAL,
    BATTLERS_COUNT_ADDRESS,
    MAIN_IN_BATTLE_ADDRESS,
    MAIN_IN_BATTLE_MASK,
)
from .exp_multiplier import (
    DISCOVERY_RETRY_SECONDS,
    MAPPING_CHECK_SECONDS,
    MAPPING_MISMATCH_LIMIT,
    PENDING_RETRY_SECONDS,
    ExpMappingError,
    ExpMultiplierError,
    ExpMultiplierPending,
)
from .state import BattlePokemonState, decode_battle_pokemon
from .text import display_species


STAGE_LEVELS = (0, 2, 4, 6)
DEFAULT_STAGE = 6
STAT_STAGES_OFFSET = 0x18
# statStages[1..7]; statStages[0] is the unused HP stage and is never written.
HELD_STAGES = slice(STAT_STAGES_OFFSET + 1, STAT_STAGES_OFFSET + 8)
HELD_STAGE_NAMES = ("Atk", "Def", "Spe", "SpA", "SpD", "Acc", "Eva")
# Link and recorded battles must replay identically on the other side, Safari
# battles have no fighting, and a boosted Zigzagoon could faint Wally's Ralts.
REFUSED_BATTLE_TYPES = (
    (BATTLE_TYPE_LINK, "Not in link battles"),
    (BATTLE_TYPE_RECORDED | BATTLE_TYPE_RECORDED_LINK, "Not in recorded battles"),
    (BATTLE_TYPE_SAFARI, "Not in Safari battles"),
    (BATTLE_TYPE_WALLY_TUTORIAL, "Not in Wally's catching tutorial"),
)


class StageProcess(Protocol):
    def read_core(self, address: int, size: int) -> bytes: ...

    def write_core(self, address: int, data: bytes) -> None: ...

    def close(self) -> None: ...


StageProcessFactory = Callable[[MemoryReader], StageProcess]


def level_text(level: int) -> str:
    return f"±{level}" if level else "Off"


def target_stages(stages: bytes, battler: int, level: int) -> bytes:
    """The stages to hold: at least +level for your side, at most -level for the foe."""
    if battler % 2 == 0:
        return bytes(max(stage, DEFAULT_STAGE + level) for stage in stages)
    return bytes(min(stage, DEFAULT_STAGE - level) for stage in stages)


def live_battler(
    mons: bytes, battler: int, species_by_id: dict[int, str]
) -> BattlePokemonState | None:
    offset = battler * BATTLE_MON_SIZE
    state = decode_battle_pokemon(
        mons[offset : offset + BATTLE_MON_SIZE], species_by_id
    )
    if state is None or state.hp == 0:
        return None
    return state


def _held_stages(mons: bytes, battler: int) -> bytes:
    offset = battler * BATTLE_MON_SIZE
    return mons[offset + HELD_STAGES.start : offset + HELD_STAGES.stop]


class StatStageController:
    def __init__(
        self,
        species_by_id: dict[int, str],
        process_factory: StageProcessFactory | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._species_by_id = species_by_id
        self._process_factory = process_factory or AssistProcessMemory.discover
        self._clock = clock
        self._lock = threading.Lock()
        self._level = 0
        self._process: StageProcess | None = None
        self._retry_after = 0.0
        self._error = ""
        self._notice = ""
        self._in_battle = False
        self._refusal = ""
        self._writes = 0
        self._mapping_check_after = 0.0
        self._mismatches = 0
        self._actions = tuple(
            PanelAction(
                f"Set {level_text(level)}" if level else "Set off",
                f"Raise your stat stages to +{level} and lower the foe's to -{level}"
                if level
                else "Stop changing battle stat stages",
                (),
                key=f"stat-stages-{level}",
                command=lambda selected=level: self.set_level(selected),
            )
            for level in STAGE_LEVELS
        )

    @property
    def level(self) -> int:
        with self._lock:
            return self._level

    @property
    def status(self) -> str:
        with self._lock:
            return self._status()

    def set_level(self, level: int) -> None:
        if level not in STAGE_LEVELS:
            raise ValueError(f"Stat stage level must be one of {STAGE_LEVELS}")
        with self._lock:
            if not self._level:
                # Nothing was followed while off, so the battle state is unknown.
                self._in_battle = False
                self._refusal = ""
                self._writes = 0
            self._level = level
            self._error = ""
            self._notice = ""

    def capture(self, memory: MemoryReader) -> None:
        with self._lock:
            level = self._level
            process = self._process
            retry_after = self._retry_after
        if not level:
            return
        now = self._clock()
        if process is None:
            if now < retry_after:
                return
            process = self._connect(memory, now)
            if process is None:
                return
        try:
            if self._mapping_is_current(process, memory, now):
                self._hold(process, memory, level)
        except (OSError, ExpMappingError) as error:
            self._drop_process(str(error), now)
        except (RetroArchError, ValueError, ExpMultiplierError) as error:
            with self._lock:
                self._error = str(error)

    def section(self, memory: MemoryReader | None = None) -> PanelSection:
        """The level, its status and, in battle, each battler's stages as read over UDP."""
        with self._lock:
            level = self._level
            status = self._status()
            refusal = self._refusal
        rows = [
            PanelRow(
                f"Current · {level_text(level)}",
                emphasis="success" if level else "muted",
                detail=status,
            )
        ]
        if level and memory is not None and not refusal:
            rows.extend(self._battler_rows(memory, level))
        return PanelSection(
            "Battle stat stages",
            tuple(rows),
            actions=self._actions,
            priority=100,
            role="urgent",
            compact_rows=(PanelRow(f"Stat stages · {level_text(level)}"),),
            key="battle-stat-stages",
        )

    def reset_runtime(self, *, reset_level: bool = False) -> None:
        with self._lock:
            process = self._process
            self._process = None
            self._retry_after = 0.0
            self._error = ""
            self._notice = ""
            self._in_battle = False
            self._refusal = ""
            self._writes = 0
            self._mapping_check_after = 0.0
            self._mismatches = 0
            if reset_level:
                self._level = 0
        _close(process)

    def _status(self) -> str:
        level = self._level
        if not level:
            return "Off"
        if self._error:
            return f"Unavailable · {self._error}"
        if self._process is None:
            return "Locating Emerald RAM…"
        if not self._in_battle:
            return "Ready · applies in your next battle"
        if self._refusal:
            return self._refusal
        writes = "1 write" if self._writes == 1 else f"{self._writes} writes"
        status = f"Holding you at +{level} and the foe at -{level} · {writes} this battle"
        return f"{status} · {self._notice}" if self._notice else status

    def _connect(self, memory: MemoryReader, now: float) -> StageProcess | None:
        try:
            process = self._process_factory(memory)
        except ExpMultiplierPending:
            with self._lock:
                self._retry_after = now + PENDING_RETRY_SECONDS
            return None
        except (ExpMultiplierError, OSError, RetroArchError, ValueError) as error:
            with self._lock:
                self._error = str(error)
                self._retry_after = now + DISCOVERY_RETRY_SECONDS
            return None
        with self._lock:
            keep = bool(self._level)
            if keep:
                self._process = process
                self._error = ""
                self._mapping_check_after = 0.0
                self._mismatches = 0
        if not keep:
            _close(process)
            return None
        return process

    def _mapping_is_current(
        self, process: StageProcess, memory: MemoryReader, now: float
    ) -> bool:
        with self._lock:
            if now < self._mapping_check_after:
                return True
        live = memory.read_memory(MAIN_IN_BATTLE_ADDRESS, 1)
        if len(live) == 1 and process.read_core(MAIN_IN_BATTLE_ADDRESS, 1) == live:
            with self._lock:
                self._mismatches = 0
                self._mapping_check_after = now + MAPPING_CHECK_SECONDS
            return True
        self._note_mismatch()
        return False

    def _hold(self, process: StageProcess, memory: MemoryReader, level: int) -> None:
        if not process.read_core(MAIN_IN_BATTLE_ADDRESS, 1)[0] & MAIN_IN_BATTLE_MASK:
            self._set_battle(False)
            return
        flags = int.from_bytes(process.read_core(BATTLE_TYPE_FLAGS_ADDRESS, 4), "little")
        refusal = next(
            (reason for mask, reason in REFUSED_BATTLE_TYPES if flags & mask), ""
        )
        self._set_battle(True, refusal)
        if refusal:
            return
        count = process.read_core(BATTLERS_COUNT_ADDRESS, 1)[0]
        if count not in (2, 4):
            return
        size = BATTLE_MON_SIZE * count
        mons = process.read_core(BATTLE_MONS_ADDRESS, size)
        pending = []
        for battler in range(count):
            if live_battler(mons, battler, self._species_by_id) is None:
                continue
            stages = _held_stages(mons, battler)
            target = target_stages(stages, battler, level)
            if target != stages:
                pending.append((battler, target))
        if not pending:
            with self._lock:
                self._notice = ""
            return

        live = memory.read_memory(BATTLE_MONS_ADDRESS, size)
        for battler, _target in pending:
            record = slice(battler * BATTLE_MON_SIZE, (battler + 1) * BATTLE_MON_SIZE)
            if live[record] != mons[record]:
                self._note_mismatch("Game memory changed under the write · retrying")
                return
        with self._lock:
            if self._level != level:
                return
            for battler, target in pending:
                process.write_core(
                    BATTLE_MONS_ADDRESS
                    + battler * BATTLE_MON_SIZE
                    + HELD_STAGES.start,
                    target,
                )
                self._writes += 1
        after = memory.read_memory(BATTLE_MONS_ADDRESS, size)
        if all(_held_stages(after, battler) == target for battler, target in pending):
            with self._lock:
                self._mismatches = 0
                self._notice = ""
        else:
            self._note_mismatch("The game did not keep the last write · retrying")

    def _battler_rows(self, memory: MemoryReader, level: int) -> tuple[PanelRow, ...]:
        count = memory.read_memory(BATTLERS_COUNT_ADDRESS, 1)
        if len(count) != 1 or count[0] not in (2, 4):
            return ()
        size = BATTLE_MON_SIZE * count[0]
        mons = memory.read_memory(BATTLE_MONS_ADDRESS, size)
        if len(mons) != size:
            return ()
        rows = []
        for battler in range(count[0]):
            state = live_battler(mons, battler, self._species_by_id)
            if state is None:
                continue
            stages = _held_stages(mons, battler)
            held = target_stages(stages, battler, level) == stages
            rows.append(
                PanelRow(
                    f"{'Foe' if battler % 2 else 'You'} · {display_species(state.species)}",
                    emphasis="success" if held else "warning",
                    detail=" · ".join(
                        f"{name} {stage - DEFAULT_STAGE:+d}"
                        for name, stage in zip(HELD_STAGE_NAMES, stages)
                    ),
                )
            )
        return tuple(rows)

    def _set_battle(self, in_battle: bool, refusal: str = "") -> None:
        with self._lock:
            if not in_battle:
                self._writes = 0
                self._notice = ""
            self._in_battle = in_battle
            self._refusal = refusal
            self._error = ""

    def _note_mismatch(self, notice: str = "") -> None:
        with self._lock:
            self._mismatches += 1
            mismatches = self._mismatches
            if notice:
                self._notice = notice
        if mismatches >= MAPPING_MISMATCH_LIMIT:
            raise ExpMappingError("RetroArch's Emerald RAM mapping went stale")

    def _drop_process(self, message: str, now: float) -> None:
        with self._lock:
            process = self._process
            self._process = None
            self._error = message
            self._notice = ""
            self._in_battle = False
            self._refusal = ""
            self._mismatches = 0
            self._retry_after = now + DISCOVERY_RETRY_SECONDS
        _close(process)


def _close(process: StageProcess | None) -> None:
    if process is None:
        return
    try:
        process.close()
    except OSError:
        pass
