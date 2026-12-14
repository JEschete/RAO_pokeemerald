from __future__ import annotations

import sys
import threading
import time
from dataclasses import dataclass
from typing import Protocol

from retroarch_overlay import process_memory as win32
from retroarch_overlay.core.contracts import MemoryReader
from retroarch_overlay.retroarch import RetroArchError

from .battle_view import (
    BATTLE_TYPE_FLAGS_ADDRESS,
    MAIN_IN_BATTLE_ADDRESS,
    MAIN_IN_BATTLE_MASK,
    NO_REWARD_BATTLE_TYPES,
)
from .memory import (
    EWRAM_END,
    EWRAM_START,
    PARTY_MON_HP_OFFSET,
    PARTY_MON_LEVEL_OFFSET,
    PARTY_SIZE,
    PLAYER_PARTY_ADDRESS,
    POKEMON_SIZE,
)


EXP_RATES = (1, 2, 5, 10)
PROCESS_RAM_SIZE = 0x48000
PROCESS_EWRAM_SIZE = 0x40000
PROCESS_IWRAM_START = 0x03000000
PROCESS_IWRAM_END = 0x03008000
G_BATTLE_MOVE_DAMAGE_ADDRESS = 0x020241F0
G_BATTLE_SCRIPTING_ADDRESS = 0x02024474
G_BATTLE_STRUCT_POINTER_ADDRESS = G_BATTLE_SCRIPTING_ADDRESS + 0x28
GIVE_EXP_STATE_OFFSET = 0x1C
BATTLE_STRUCT_EXP_GETTER_OFFSET = 0x10
BATTLE_STRUCT_EXP_VALUE_OFFSET = 0x50
PROCESS_RAM_MAX_REGION = 0x50000
RAM_PROBE_WINDOW = 64
RAM_PROBE_OFFSETS = (
    *range(0, PROCESS_EWRAM_SIZE, 0x1000),
    *range(PROCESS_EWRAM_SIZE, PROCESS_RAM_SIZE, 0x800),
)
RAM_PROBE_MIN_DISTINCT_BYTES = 8
RAM_PROBE_MIN_WINDOWS = 4
DISCOVERY_RETRY_SECONDS = 2.0
PENDING_RETRY_SECONDS = 1.0
MAPPING_CHECK_SECONDS = 1.0
MAPPING_MISMATCH_LIMIT = 3


class ExpMultiplierError(RuntimeError):
    pass


class ExpMultiplierPending(ExpMultiplierError):
    """Emerald's RAM is not populated enough to identify yet; retry quietly."""


class ExpMappingError(ExpMultiplierError):
    """The cached RetroArch process mapping no longer matches Emerald's RAM."""


class ProcessMemory(Protocol):
    def read_core(self, address: int, size: int) -> bytes: ...

    def write_exp(self, value: int) -> None: ...

    def close(self) -> None: ...


class ProcessMemoryFactory(Protocol):
    def __call__(self, memory: MemoryReader) -> ProcessMemory: ...


class ExpMultiplierController:
    def __init__(
        self,
        process_factory: ProcessMemoryFactory | None = None,
    ) -> None:
        self._process_factory = process_factory or Win32ProcessMemory.discover
        self._lock = threading.Lock()
        self._rate = 1
        self._process: ProcessMemory | None = None
        self._last_error = ""
        self._last_write = ""
        self._retry_after = 0.0
        self._ready_for_award = False
        self._applied_award: tuple[int, int, int] | None = None
        self._in_battle = False
        self._battle_has_rewards = False
        self._mapping_check_after = 0.0
        self._mapping_mismatches = 0

    @property
    def rate(self) -> int:
        with self._lock:
            return self._rate

    @property
    def status(self) -> str:
        with self._lock:
            if self._rate == 1:
                return "Vanilla EXP"
            if self._last_error:
                return f"Unavailable · {self._last_error}"
            if self._last_write:
                return self._last_write
            if self._process is None:
                return "Locating Emerald RAM…"
            if not self._in_battle:
                return "Ready · applies in your next battle"
            if not self._battle_has_rewards:
                return "This battle does not award EXP"
            return "Ready · applies to upcoming EXP awards"

    def set_rate(self, rate: int) -> None:
        if rate not in EXP_RATES:
            raise ValueError(f"EXP rate must be one of {EXP_RATES}")
        with self._lock:
            self._rate = rate
            self._last_error = ""
            self._last_write = ""

    def capture(self, memory: MemoryReader) -> None:
        with self._lock:
            rate = self._rate
            process = self._process
            retry_after = self._retry_after
        if rate == 1 and process is None:
            return

        try:
            if process is None:
                if time.monotonic() < retry_after:
                    return
                process = self._process_factory(memory)
                with self._lock:
                    if self._rate == 1:
                        process.close()
                        return
                    self._process = process
                    self._last_error = ""
                    self._mapping_check_after = 0.0
                    self._mapping_mismatches = 0

            if not self._mapping_is_current(process, memory):
                return
            self._follow_battle(process)
        except ExpMultiplierPending:
            with self._lock:
                self._retry_after = time.monotonic() + PENDING_RETRY_SECONDS
        except (OSError, ExpMappingError) as error:
            self._drop_process(str(error))
        except (RetroArchError, ValueError, ExpMultiplierError) as error:
            self._note_error(str(error))

    def _mapping_is_current(
        self, process: ProcessMemory, memory: MemoryReader
    ) -> bool:
        now = time.monotonic()
        with self._lock:
            if now < self._mapping_check_after:
                return True
        live = memory.read_memory(MAIN_IN_BATTLE_ADDRESS, 1)
        mapped = process.read_core(MAIN_IN_BATTLE_ADDRESS, 1)
        with self._lock:
            if len(live) == 1 and live == mapped:
                self._mapping_mismatches = 0
                self._mapping_check_after = now + MAPPING_CHECK_SECONDS
                return True
            self._mapping_mismatches += 1
            mismatches = self._mapping_mismatches
        if mismatches >= MAPPING_MISMATCH_LIMIT:
            raise ExpMappingError("RetroArch's Emerald RAM mapping went stale")
        return False

    def _follow_battle(self, process: ProcessMemory) -> None:
        in_battle = process.read_core(MAIN_IN_BATTLE_ADDRESS, 1)[0]
        if not in_battle & MAIN_IN_BATTLE_MASK:
            self._set_battle_state(False, False)
            self._reset_award_state()
            return
        battle_flags = int.from_bytes(
            process.read_core(BATTLE_TYPE_FLAGS_ADDRESS, 4), "little"
        )
        if battle_flags & NO_REWARD_BATTLE_TYPES:
            self._set_battle_state(True, False)
            self._reset_award_state()
            return
        self._set_battle_state(True, True)

        state = process.read_core(
            G_BATTLE_SCRIPTING_ADDRESS + GIVE_EXP_STATE_OFFSET, 1
        )[0]
        if state in {0, 1}:
            self._reset_award_state()
            return
        if state == 2:
            with self._lock:
                self._ready_for_award = True
                self._last_write = ""
            return
        if state == 6:
            # Leaving state 6 requires the battle script to restart getexp, so
            # the next award is always a new one even with an identical key.
            with self._lock:
                self._ready_for_award = False
                self._applied_award = None
            return
        if state in {4, 5}:
            with self._lock:
                self._ready_for_award = False
            return
        if state != 3:
            return

        battle_struct = int.from_bytes(
            process.read_core(G_BATTLE_STRUCT_POINTER_ADDRESS, 4),
            "little",
        )
        if not EWRAM_START <= battle_struct <= EWRAM_END - (
            BATTLE_STRUCT_EXP_VALUE_OFFSET + 2
        ):
            raise ExpMultiplierError(
                f"Invalid battle-structure pointer 0x{battle_struct:08X}"
            )
        data = process.read_core(
            battle_struct + BATTLE_STRUCT_EXP_GETTER_OFFSET,
            BATTLE_STRUCT_EXP_VALUE_OFFSET
            - BATTLE_STRUCT_EXP_GETTER_OFFSET
            + 2,
        )
        getter = data[0]
        if getter >= PARTY_SIZE:
            raise ExpMultiplierError(f"Invalid EXP recipient index {getter}")
        party_mon = process.read_core(
            PLAYER_PARTY_ADDRESS + getter * POKEMON_SIZE,
            PARTY_MON_HP_OFFSET + 2,
        )
        if len(party_mon) != PARTY_MON_HP_OFFSET + 2:
            raise ExpMultiplierError("Could not read the EXP recipient")
        recipient_level = party_mon[PARTY_MON_LEVEL_OFFSET]
        recipient_hp = int.from_bytes(
            party_mon[PARTY_MON_HP_OFFSET : PARTY_MON_HP_OFFSET + 2],
            "little",
        )
        if recipient_hp == 0 or not 0 < recipient_level < 100:
            with self._lock:
                self._ready_for_award = False
            return
        value_start = (
            BATTLE_STRUCT_EXP_VALUE_OFFSET - BATTLE_STRUCT_EXP_GETTER_OFFSET
        )
        base_exp = int.from_bytes(data[value_start : value_start + 2], "little")
        key = (battle_struct, getter, base_exp)
        with self._lock:
            current_rate = self._rate
            ready = self._ready_for_award
            already_applied = self._applied_award == key
        if current_rate == 1 or (already_applied and not ready):
            return

        current_exp = int.from_bytes(
            process.read_core(G_BATTLE_MOVE_DAMAGE_ADDRESS, 4),
            "little",
            signed=True,
        )
        if current_exp <= 0:
            return
        if current_exp > 0xFFFF:
            raise ExpMultiplierError(
                f"Unexpected EXP reward amount {current_exp}"
            )
        multiplied_exp = min(current_exp * current_rate, 0xFFFF)
        if multiplied_exp == current_exp:
            return
        with self._lock:
            if self._rate != current_rate:
                return
            process.write_exp(multiplied_exp)
            self._ready_for_award = False
            self._applied_award = key
            self._last_write = (
                f"Award boosted · {current_exp} → {multiplied_exp} EXP"
            )
            self._last_error = ""
            verified_exp = int.from_bytes(
                process.read_core(G_BATTLE_MOVE_DAMAGE_ADDRESS, 4),
                "little",
                signed=True,
            )
        if verified_exp != multiplied_exp:
            raise ExpMappingError(
                "EXP write did not persist in the RetroArch process"
            )

    def reset_runtime(self, *, reset_rate: bool = False) -> None:
        with self._lock:
            process = self._process
            self._process = None
            self._ready_for_award = False
            self._applied_award = None
            self._last_error = ""
            self._last_write = ""
            self._retry_after = 0.0
            self._in_battle = False
            self._battle_has_rewards = False
            self._mapping_check_after = 0.0
            self._mapping_mismatches = 0
            if reset_rate:
                self._rate = 1
        if process is not None:
            process.close()

    def _drop_process(self, message: str) -> None:
        with self._lock:
            process = self._process
            self._process = None
            self._ready_for_award = False
            self._in_battle = False
            self._battle_has_rewards = False
            self._last_error = message
            self._last_write = ""
            self._retry_after = time.monotonic() + DISCOVERY_RETRY_SECONDS
        if process is not None:
            process.close()

    def _note_error(self, message: str) -> None:
        with self._lock:
            self._ready_for_award = False
            self._last_error = message
            self._last_write = ""

    def _reset_award_state(self) -> None:
        with self._lock:
            self._ready_for_award = False
            self._applied_award = None
            self._last_write = ""
            self._last_error = ""

    def _set_battle_state(self, in_battle: bool, has_rewards: bool) -> None:
        with self._lock:
            self._in_battle = in_battle
            self._battle_has_rewards = has_rewards


class Win32ProcessMemory:
    def __init__(self, handle: int, base_address: int) -> None:
        self._handle = handle
        self._base_address = base_address

    @classmethod
    def discover(cls, memory: MemoryReader) -> Win32ProcessMemory:
        if sys.platform != "win32":
            raise ExpMultiplierError(
                "External process memory editing is available on Windows only"
            )

        handles: list[int] = []
        blocks: list[_RamBlock] = []
        chosen: _RamBlock | None = None
        last_error = ""
        try:
            for process_id, process_name in _retroarch_processes():
                try:
                    handle = _open_process(process_id)
                except OSError as error:
                    last_error = str(error)
                    continue
                handles.append(handle)
                try:
                    for base in _ram_block_bases(handle):
                        blocks.append(
                            _RamBlock(
                                handle,
                                process_name,
                                base,
                                _read_process(handle, base, PROCESS_RAM_SIZE),
                            )
                        )
                except (OSError, ExpMultiplierError) as error:
                    last_error = str(error)
            if not blocks:
                if last_error:
                    raise ExpMultiplierError(
                        f"Could not inspect RetroArch process memory: {last_error}"
                    )
                raise ExpMultiplierError(
                    "Could not locate Emerald RAM in a running RetroArch process"
                )

            live = _read_live_windows(memory)
            verified: list[_RamBlock] = []
            too_quiet = False
            for block in blocks:
                try:
                    after = _read_process(
                        block.handle, block.base, PROCESS_RAM_SIZE
                    )
                except (OSError, ExpMultiplierError) as error:
                    last_error = str(error)
                    continue
                considered, matched = _score_ram_block(
                    block.before, after, live
                )
                if considered < RAM_PROBE_MIN_WINDOWS:
                    too_quiet = True
                elif matched * 10 >= considered * 9:
                    verified.append(block)
            if len(verified) > 1:
                raise ExpMultiplierError(
                    f"Ambiguous Emerald RAM mapping in {verified[0].process_name}"
                )
            if verified:
                chosen = verified[0]
                return cls(chosen.handle, chosen.base)
            if too_quiet:
                raise ExpMultiplierPending("Emerald RAM is not ready yet")
            if last_error:
                raise ExpMultiplierError(
                    f"Could not inspect RetroArch process memory: {last_error}"
                )
            raise ExpMultiplierError(
                "RetroArch memory does not match the running Emerald game"
            )
        finally:
            for handle in handles:
                if chosen is None or handle != chosen.handle:
                    _close_handle(handle)

    def read_core(self, address: int, size: int) -> bytes:
        if size < 1:
            raise ValueError("Memory reads must request at least one byte")
        offset = _core_memory_offset(address, size)
        return _read_process(self._handle, self._base_address + offset, size)

    def write_exp(self, value: int) -> None:
        if not 0 <= value <= 0xFFFF:
            raise ValueError("Battle EXP must fit in the game’s 16-bit reward")
        _write_process(
            self._handle,
            self._base_address
            + _core_memory_offset(G_BATTLE_MOVE_DAMAGE_ADDRESS, 4),
            value.to_bytes(4, "little"),
        )

    def close(self) -> None:
        if self._handle:
            _close_handle(self._handle)
            self._handle = 0


def _core_memory_offset(address: int, size: int) -> int:
    if EWRAM_START <= address and address + size <= EWRAM_END:
        return address - EWRAM_START
    if PROCESS_IWRAM_START <= address and address + size <= PROCESS_IWRAM_END:
        return PROCESS_EWRAM_SIZE + address - PROCESS_IWRAM_START
    raise ValueError(f"Address 0x{address:08X} is outside Emerald RAM")


@dataclass(frozen=True)
class _RamBlock:
    handle: int
    process_name: str
    base: int
    before: bytes


def _core_address(offset: int) -> int:
    if offset < PROCESS_EWRAM_SIZE:
        return EWRAM_START + offset
    return PROCESS_IWRAM_START + offset - PROCESS_EWRAM_SIZE


def _read_live_windows(memory: MemoryReader) -> dict[int, bytes]:
    windows: dict[int, bytes] = {}
    for offset in RAM_PROBE_OFFSETS:
        data = memory.read_memory(_core_address(offset), RAM_PROBE_WINDOW)
        if (
            len(data) == RAM_PROBE_WINDOW
            and len(set(data)) >= RAM_PROBE_MIN_DISTINCT_BYTES
        ):
            windows[offset] = data
    return windows


def _score_ram_block(
    before: bytes, after: bytes, live: dict[int, bytes]
) -> tuple[int, int]:
    """Count live windows that stayed unchanged in a candidate block.

    ``live`` was read between ``before`` and ``after``, so a window that is
    identical in both snapshots must also match the live value in the right
    block, while churning windows are ignored instead of causing a mismatch.
    """
    considered = matched = 0
    for offset, expected in live.items():
        end = offset + RAM_PROBE_WINDOW
        window = before[offset:end]
        if window != after[offset:end]:
            continue
        considered += 1
        if window == expected:
            matched += 1
    return considered, matched


# ---- Win32 (the host's shared layer) -----------------------------------------
# Wrapped so that every failure here stays an ExpMultiplierError, as callers expect.


def _shared(call, *args):
    try:
        return call(*args)
    except win32.ProcessMemoryError as error:
        raise ExpMultiplierError(str(error)) from error


def _retroarch_processes() -> tuple[tuple[int, str], ...]:
    return _shared(win32.retroarch_processes)


def _ram_block_bases(handle: int) -> tuple[int, ...]:
    regions = _shared(lambda: win32.memory_regions(
        handle, writable=False, min_size=PROCESS_RAM_SIZE, max_size=PROCESS_RAM_MAX_REGION))
    return tuple(base for base, _size in regions)


def _open_process(process_id: int) -> int:
    return _shared(win32.open_process, process_id)


def _read_process(handle: int, address: int, size: int) -> bytes:
    return _shared(win32.read_process, handle, address, size)


def _write_process(handle: int, address: int, data: bytes) -> None:
    _shared(win32.write_process, handle, address, data)


def _close_handle(handle: int) -> None:
    _shared(win32.close_handle, handle)
