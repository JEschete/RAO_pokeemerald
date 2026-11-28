from dataclasses import dataclass
from collections.abc import Iterable

from retroarch_overlay.core.contracts import MemoryReader
from retroarch_overlay.retroarch import RetroArchError


SAVE_BLOCK_1_POINTER = 0x03005D8C
SAVE_BLOCK_2_POINTER = 0x03005D90
EWRAM_START = 0x02000000
EWRAM_END = 0x02040000
PLAYER_PARTY_COUNT_ADDRESS = 0x020244E9
PLAYER_PARTY_ADDRESS = 0x020244EC
ROM_GAME_CODE_ADDRESS = 0x080000AC
VARS_OFFSET = 0x139C
VARS_START = 0x4000
VARS_SIZE = 0x200
BADGE_FLAG_START = 0x867
TRAINER_FLAG_START = 0x500
FLAGS_OFFSET = 0x1270
FLAGS_SIZE = 0x160
REMATCHES_OFFSET = 0x9CA
REMATCHES_SIZE = 100
POKEMON_SIZE = 0x64
PARTY_MON_LEVEL_OFFSET = 0x54
PARTY_MON_HP_OFFSET = 0x56
PARTY_SIZE = 6


@dataclass(frozen=True, slots=True)
class SavePointers:
    block_1: int
    block_2: int


class SnapshotMemoryReader:
    """Memoize snapshot reads and optionally prefetch compact hot ranges."""

    def __init__(
        self,
        memory: MemoryReader,
        prefetch_ranges: Iterable[tuple[int, int]] = (),
    ) -> None:
        self._memory = memory
        self._prefetch_ranges = tuple(prefetch_ranges)
        self._bytes: dict[int, int] = {}

    def read_memory(self, address: int, size: int) -> bytes:
        if size <= 0:
            return self._memory.read_memory(address, size)
        if all(offset in self._bytes for offset in range(address, address + size)):
            return bytes(self._bytes[offset] for offset in range(address, address + size))

        for start, length in self._prefetch_ranges:
            if start <= address and address + size <= start + length:
                try:
                    prefetched = self._memory.read_memory(start, length)
                except (OSError, RetroArchError, ValueError):
                    break
                if len(prefetched) == length:
                    self._cache(start, prefetched)
                    return prefetched[address - start : address - start + size]
                break

        data = self._memory.read_memory(address, size)
        if len(data) == size:
            self._cache(address, data)
        return data

    def _cache(self, address: int, data: bytes) -> None:
        self._bytes.update(
            (address + offset, value) for offset, value in enumerate(data)
        )


def read_save_pointers(memory: MemoryReader, *, allow_empty: bool = False) -> SavePointers:
    block_1 = int.from_bytes(memory.read_memory(SAVE_BLOCK_1_POINTER, 4), "little")
    block_2 = int.from_bytes(memory.read_memory(SAVE_BLOCK_2_POINTER, 4), "little")
    if allow_empty and block_1 == 0:
        return SavePointers(0, block_2)
    for label, pointer in (("1", block_1), ("2", block_2)):
        if not EWRAM_START <= pointer < EWRAM_END:
            raise RetroArchError(
                f"Invalid Emerald save block {label} pointer: 0x{pointer:08X}"
            )
    return SavePointers(block_1, block_2)


def verify_save_pointers(memory: MemoryReader, expected: SavePointers) -> None:
    current = read_save_pointers(memory, allow_empty=True)
    if current != expected:
        raise RetroArchError("Emerald save blocks changed while building the snapshot")