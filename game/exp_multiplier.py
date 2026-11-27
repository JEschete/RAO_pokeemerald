from __future__ import annotations

import ctypes
import sys
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass
from typing import Protocol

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


def _retroarch_processes() -> tuple[tuple[int, str], ...]:
    if sys.platform != "win32":
        raise ExpMultiplierError("Windows process enumeration is unavailable")
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_snapshot = kernel32.CreateToolhelp32Snapshot
    create_snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    create_snapshot.restype = wintypes.HANDLE
    snapshot = create_snapshot(0x00000002, 0)
    if not snapshot or snapshot == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        entry = _ProcessEntry32()
        entry.dwSize = ctypes.sizeof(entry)
        processes = []
        process32_first = kernel32.Process32FirstW
        process32_next = kernel32.Process32NextW
        process32_first.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry32)]
        process32_first.restype = wintypes.BOOL
        process32_next.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry32)]
        process32_next.restype = wintypes.BOOL
        if not process32_first(snapshot, ctypes.byref(entry)):
            raise ctypes.WinError(ctypes.get_last_error())
        while True:
            name = entry.szExeFile.casefold()
            if name == "retroarch.exe":
                processes.append((int(entry.th32ProcessID), entry.szExeFile))
            if not process32_next(snapshot, ctypes.byref(entry)):
                break
        return tuple(processes)
    finally:
        _close_handle(snapshot)


class _ProcessEntry32(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


class _MemoryBasicInformation(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_void_p),
        ("AllocationBase", ctypes.c_void_p),
        ("AllocationProtect", wintypes.DWORD),
        ("PartitionId", wintypes.WORD),
        ("RegionSize", ctypes.c_size_t),
        ("State", wintypes.DWORD),
        ("Protect", wintypes.DWORD),
        ("Type", wintypes.DWORD),
    ]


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


def _ram_block_bases(handle: int) -> tuple[int, ...]:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    virtual_query = kernel32.VirtualQueryEx
    virtual_query.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        ctypes.POINTER(_MemoryBasicInformation),
        ctypes.c_size_t,
    ]
    virtual_query.restype = ctypes.c_size_t

    bases: list[int] = []
    address = 0x10000
    while address < 0x00007FFFFFFFFFFF:
        information = _MemoryBasicInformation()
        size = virtual_query(
            handle,
            ctypes.c_void_p(address),
            ctypes.byref(information),
            ctypes.sizeof(information),
        )
        if not size:
            break
        region_base = int(information.BaseAddress or 0)
        region_size = int(information.RegionSize)
        if (
            information.State == 0x1000
            and information.Type == 0x20000
            and not information.Protect & (0x01 | 0x100)
            and PROCESS_RAM_SIZE <= region_size <= PROCESS_RAM_MAX_REGION
        ):
            bases.append(region_base)
        next_address = region_base + region_size
        if next_address <= address:
            break
        address = next_address
    return tuple(bases)


def _open_process(process_id: int) -> int:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    open_process = kernel32.OpenProcess
    open_process.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    open_process.restype = wintypes.HANDLE
    handle = open_process(0x0400 | 0x0010 | 0x0020 | 0x0008, False, process_id)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    return int(handle)


def _read_process(handle: int, address: int, size: int) -> bytes:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    read_process_memory = kernel32.ReadProcessMemory
    read_process_memory.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    read_process_memory.restype = wintypes.BOOL
    buffer = ctypes.create_string_buffer(size)
    bytes_read = ctypes.c_size_t()
    if not read_process_memory(
        handle,
        ctypes.c_void_p(address),
        buffer,
        size,
        ctypes.byref(bytes_read),
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    if bytes_read.value != size:
        raise ExpMultiplierError(
            f"Short process-memory read at 0x{address:X}"
        )
    return buffer.raw


def _write_process(handle: int, address: int, data: bytes) -> None:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    write_process_memory = kernel32.WriteProcessMemory
    write_process_memory.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    write_process_memory.restype = wintypes.BOOL
    buffer = ctypes.create_string_buffer(data)
    bytes_written = ctypes.c_size_t()
    if not write_process_memory(
        handle,
        ctypes.c_void_p(address),
        buffer,
        len(data),
        ctypes.byref(bytes_written),
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    if bytes_written.value != len(data):
        raise ExpMultiplierError(
            f"Short process-memory write at 0x{address:X}"
        )


def _close_handle(handle: int) -> None:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = [wintypes.HANDLE]
    close_handle.restype = wintypes.BOOL
    if not close_handle(handle):
        raise ctypes.WinError(ctypes.get_last_error())
