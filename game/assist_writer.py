"""Verified writes into Emerald RAM through the RetroArch process handle.

The overlay's UDP channel is read-only, so writes go through the same process
mapping the EXP multiplier uses. Every write is refused during battle, checked
against the live UDP view of the same bytes first and read back afterwards.
"""

from __future__ import annotations

import ctypes
import sys
import time
from collections.abc import Callable
from typing import cast

from retroarch_overlay.core.contracts import MemoryReader
from retroarch_overlay.retroarch import RetroArchError

from .battle_view import MAIN_IN_BATTLE_ADDRESS, MAIN_IN_BATTLE_MASK
from .exp_multiplier import (
    DISCOVERY_RETRY_SECONDS,
    MAPPING_MISMATCH_LIMIT,
    PENDING_RETRY_SECONDS,
    PROCESS_EWRAM_SIZE,
    PROCESS_IWRAM_END,
    PROCESS_IWRAM_START,
    RAM_PROBE_MIN_DISTINCT_BYTES,
    RAM_PROBE_MIN_WINDOWS,
    RAM_PROBE_WINDOW,
    ExpMultiplierError,
    ExpMultiplierPending,
    Win32ProcessMemory,
    _close_handle,
    _core_memory_offset,
    _MemoryBasicInformation,
    _open_process,
    _read_process,
    _retroarch_processes,
    _score_ram_block,
    _write_process,
)
from .memory import EWRAM_END, EWRAM_START

SPLIT_REGION_MIN = 0x8000
SPLIT_REGION_MAX = 0x1000000
SPLIT_SCAN_CHUNK = 0x400000
SPLIT_ANCHORS = 8
SPLIT_SCAN_ANCHORS = 3
SPLIT_CANDIDATES = 8
IWRAM_SIZE = PROCESS_IWRAM_END - PROCESS_IWRAM_START
SPLIT_EWRAM_OFFSETS = range(0x1000, PROCESS_EWRAM_SIZE, 0x2000)
SPLIT_IWRAM_OFFSETS = range(0x800, IWRAM_SIZE, 0x800)


class AssistRefused(RuntimeError):
    """The write was skipped because the game state is not safe right now."""


class AssistUnavailable(RuntimeError):
    """RetroArch's process memory cannot be written."""


class AssistProcessMemory(Win32ProcessMemory):
    """Process memory with the mGBA layout or a separate EWRAM and IWRAM.

    Cores such as VBA Next keep the two work RAMs in separate allocations, so
    the EXP multiplier's single-block discovery cannot find them.
    """

    def __init__(
        self,
        handle: int,
        base_address: int,
        iwram_address: int | None = None,
    ) -> None:
        super().__init__(handle, base_address)
        self._iwram_address = iwram_address

    @classmethod
    def discover(cls, memory: MemoryReader) -> AssistProcessMemory:
        try:
            return cast("AssistProcessMemory", super().discover(memory))
        except ExpMultiplierPending:
            raise
        except ExpMultiplierError as contiguous_error:
            try:
                return _discover_split(cls, memory)
            except ExpMultiplierPending:
                raise
            except ExpMultiplierError:
                raise contiguous_error from None

    def read_core(self, address: int, size: int) -> bytes:
        if self._iwram_address is None:
            return super().read_core(address, size)
        if size < 1:
            raise ValueError("Memory reads must request at least one byte")
        return _read_process(self._handle, self._process_address(address, size), size)

    def write_core(self, address: int, data: bytes) -> None:
        if not data:
            raise ValueError("Memory writes must contain at least one byte")
        _write_process(
            self._handle, self._process_address(address, len(data)), data
        )

    def _process_address(self, address: int, size: int) -> int:
        if self._iwram_address is None:
            return self._base_address + _core_memory_offset(address, size)
        if EWRAM_START <= address and address + size <= EWRAM_END:
            return self._base_address + address - EWRAM_START
        if PROCESS_IWRAM_START <= address and address + size <= PROCESS_IWRAM_END:
            return self._iwram_address + address - PROCESS_IWRAM_START
        raise ValueError(f"Address 0x{address:08X} is outside Emerald RAM")


def _discover_split(
    factory: Callable[[int, int, int], AssistProcessMemory],
    memory: MemoryReader,
) -> AssistProcessMemory:
    if sys.platform != "win32":
        raise ExpMultiplierError(
            "External process memory editing is available on Windows only"
        )
    ewram_anchors = _read_anchors(memory, SPLIT_EWRAM_OFFSETS, EWRAM_START)
    iwram_anchors = _read_anchors(
        memory, SPLIT_IWRAM_OFFSETS, PROCESS_IWRAM_START
    )
    if (
        len(ewram_anchors) < RAM_PROBE_MIN_WINDOWS
        or len(iwram_anchors) < RAM_PROBE_MIN_WINDOWS
    ):
        raise ExpMultiplierPending("Emerald RAM is not ready yet")

    handles: list[int] = []
    chosen: int | None = None
    try:
        for process_id, _name in _retroarch_processes():
            try:
                handle = _open_process(process_id)
            except OSError:
                continue
            handles.append(handle)
            try:
                mapping = _match_split(
                    handle, memory, ewram_anchors, iwram_anchors
                )
            except OSError:
                continue
            if mapping is not None:
                chosen = handle
                return factory(handle, *mapping)
        raise ExpMultiplierError(
            "RetroArch memory does not match the running Emerald game"
        )
    finally:
        for handle in handles:
            if handle != chosen:
                _close_handle(handle)


def _match_split(
    handle: int,
    memory: MemoryReader,
    ewram_anchors: dict[int, bytes],
    iwram_anchors: dict[int, bytes],
) -> tuple[int, int] | None:
    areas = (
        (ewram_anchors, PROCESS_EWRAM_SIZE, EWRAM_START),
        (iwram_anchors, IWRAM_SIZE, PROCESS_IWRAM_START),
    )
    candidates = _anchor_candidates(
        handle,
        _private_regions(handle),
        [(anchors, size) for anchors, size, _start in areas],
    )
    if not all(candidates):
        return None
    before = [
        {base: _read_area(handle, base, size) for base in bases}
        for bases, (_anchors, size, _start) in zip(candidates, areas)
    ]
    # Read between the two snapshots so a window that held still across both
    # must equal the live value in the true mapping.
    fresh = [
        _read_anchors_at(memory, anchors, start)
        for anchors, _size, start in areas
    ]
    mapping: list[int] = []
    for (_anchors, size, _start), snapshots, current in zip(
        areas, before, fresh
    ):
        verified = []
        for base, first in snapshots.items():
            second = _read_area(handle, base, size)
            if first is None or second is None:
                continue
            considered, matched = _score_ram_block(first, second, current)
            if considered >= RAM_PROBE_MIN_WINDOWS and matched * 10 >= considered * 9:
                verified.append(base)
        if len(verified) > 1:
            raise ExpMultiplierError("Ambiguous Emerald RAM mapping")
        if not verified:
            return None
        mapping.append(verified[0])
    return mapping[0], mapping[1]


def _read_anchors(
    memory: MemoryReader, offsets: range, start: int
) -> dict[int, bytes]:
    anchors: dict[int, bytes] = {}
    for offset in offsets:
        data = memory.read_memory(start + offset, RAM_PROBE_WINDOW)
        if (
            len(data) == RAM_PROBE_WINDOW
            and len(set(data)) >= RAM_PROBE_MIN_DISTINCT_BYTES
        ):
            anchors[offset] = data
            if len(anchors) == SPLIT_ANCHORS:
                break
    return anchors


def _read_anchors_at(
    memory: MemoryReader, anchors: dict[int, bytes], start: int
) -> dict[int, bytes]:
    return {
        offset: memory.read_memory(start + offset, RAM_PROBE_WINDOW)
        for offset in anchors
    }


def _read_area(handle: int, base: int, size: int) -> bytes | None:
    try:
        return _read_process(handle, base, size)
    except (OSError, ExpMultiplierError):
        return None


def _anchor_candidates(
    handle: int,
    regions: list[tuple[int, int]],
    areas: list[tuple[dict[int, bytes], int]],
) -> list[list[int]]:
    votes: list[dict[int, int]] = [{} for _ in areas]
    smallest = min(size for _anchors, size in areas)
    for region_base, region_size in regions:
        if region_size < smallest:
            continue
        region_end = region_base + region_size
        position = 0
        while position < region_size:
            length = min(
                SPLIT_SCAN_CHUNK + RAM_PROBE_WINDOW, region_size - position
            )
            chunk_base = region_base + position
            position += SPLIT_SCAN_CHUNK
            try:
                blob = _read_process(handle, chunk_base, length)
            except (OSError, ExpMultiplierError):
                continue
            for tally, (anchors, size) in zip(votes, areas):
                for offset, data in list(anchors.items())[:SPLIT_SCAN_ANCHORS]:
                    found = blob.find(data)
                    while found >= 0:
                        base = chunk_base + found - offset
                        if region_base <= base and base + size <= region_end:
                            tally[base] = tally.get(base, 0) + 1
                        found = blob.find(data, found + 1)
    ranked: list[list[int]] = []
    for tally, (anchors, _size) in zip(votes, areas):
        needed = min(2, len(anchors), SPLIT_SCAN_ANCHORS)
        bases = sorted(
            (base for base, count in tally.items() if count >= needed),
            key=lambda base: -tally[base],
        )
        ranked.append(bases[:SPLIT_CANDIDATES])
    return ranked


def _private_regions(handle: int) -> list[tuple[int, int]]:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    virtual_query = kernel32.VirtualQueryEx
    virtual_query.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.POINTER(_MemoryBasicInformation),
        ctypes.c_size_t,
    ]
    virtual_query.restype = ctypes.c_size_t
    regions: list[tuple[int, int]] = []
    address = 0x10000
    while address < 0x00007FFFFFFFFFFF:
        information = _MemoryBasicInformation()
        if not virtual_query(
            handle,
            ctypes.c_void_p(address),
            ctypes.byref(information),
            ctypes.sizeof(information),
        ):
            break
        base = int(information.BaseAddress or 0)
        size = int(information.RegionSize)
        if (
            information.State == 0x1000
            and information.Type == 0x20000
            and not information.Protect & (0x01 | 0x100)
            and SPLIT_REGION_MIN <= size <= SPLIT_REGION_MAX
        ):
            regions.append((base, size))
        if base + size <= address:
            break
        address = base + size
    return regions


ProcessFactory = Callable[[MemoryReader], AssistProcessMemory]


class AssistWriter:
    def __init__(
        self,
        process_factory: ProcessFactory | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._process_factory = process_factory or AssistProcessMemory.discover
        self._clock = clock
        self._process: AssistProcessMemory | None = None
        self._retry_after = 0.0
        self._blocked: AssistRefused | AssistUnavailable = AssistRefused(
            "Locating Emerald RAM…"
        )
        self._mismatches = 0

    @property
    def connected(self) -> bool:
        return self._process is not None

    def close(self) -> None:
        process, self._process = self._process, None
        self._mismatches = 0
        if process is not None:
            try:
                process.close()
            except OSError:
                pass

    def in_battle(self, memory: MemoryReader) -> bool:
        flag = memory.read_memory(MAIN_IN_BATTLE_ADDRESS, 1)
        return len(flag) == 1 and bool(flag[0] & MAIN_IN_BATTLE_MASK)

    def write(self, memory: MemoryReader, address: int, data: bytes) -> None:
        process = self._connect(memory)
        try:
            live_flag = memory.read_memory(MAIN_IN_BATTLE_ADDRESS, 1)
            if len(live_flag) != 1:
                raise AssistRefused("Battle state could not be read")
            if process.read_core(MAIN_IN_BATTLE_ADDRESS, 1) != live_flag:
                self._note_mismatch()
                raise AssistRefused("RetroArch RAM mapping did not match")
            if live_flag[0] & MAIN_IN_BATTLE_MASK:
                raise AssistRefused("Not while a battle is running")
            live = memory.read_memory(address, len(data))
            if process.read_core(address, len(data)) != live:
                self._note_mismatch()
                raise AssistRefused("Game memory changed under the write")
            self._mismatches = 0
            process.write_core(address, data)
        except (OSError, ExpMultiplierError) as error:
            self.close()
            raise AssistUnavailable(str(error)) from error
        if memory.read_memory(address, len(data)) != data:
            raise AssistRefused("The game overwrote the value straight away")

    def _connect(self, memory: MemoryReader) -> AssistProcessMemory:
        if self._process is not None:
            return self._process
        now = self._clock()
        if now < self._retry_after:
            raise self._blocked
        try:
            process = self._process_factory(memory)
        except ExpMultiplierPending as error:
            self._retry_after = now + PENDING_RETRY_SECONDS
            self._blocked = AssistRefused(str(error))
            raise self._blocked from error
        except (ExpMultiplierError, OSError, RetroArchError, ValueError) as error:
            self._retry_after = now + DISCOVERY_RETRY_SECONDS
            self._blocked = AssistUnavailable(str(error))
            raise self._blocked from error
        self._process = process
        self._mismatches = 0
        return process

    def _note_mismatch(self) -> None:
        self._mismatches += 1
        if self._mismatches >= MAPPING_MISMATCH_LIMIT:
            self.close()
            self._retry_after = self._clock() + DISCOVERY_RETRY_SECONDS
            self._blocked = AssistRefused("RetroArch's Emerald RAM mapping went stale")
