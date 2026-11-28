"""Remembers Battle Frontier win streaks and puts back the ones the game drops.

A streak only counts while its "active" bit is set. Losing a round, or retiring
from the lobby, clears the bit (and retiring also zeroes the streak), so the
keeper banks the best active streak per facility and level and, once the lobby
is idle again, writes the streak and the bit back. All offsets are relative to
the start of save block 2.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

STATUS_OFFSET = 0xCA8
ACTIVE_FLAGS_OFFSET = 0xCDC
LIGHT_RADIUS_OFFSET = 0xE68
WINDOW_SIZE = LIGHT_RADIUS_OFFSET + 1 - STATUS_OFFSET
CLEAR_SECONDS = 1.5
SETTLE_SECONDS = 3.0
LEVELS = ("Lv50", "Open")


@dataclass(frozen=True, slots=True)
class StreakSlot:
    key: str
    label: str
    facility: str
    streak_offset: int
    active_bit: int
    rents_offset: int | None = None


SLOTS = (
    StreakSlot("tower-singles", "Battle Tower singles", "Tower", 0xCE0, 0),
    StreakSlot("tower-doubles", "Battle Tower doubles", "Tower", 0xCE4, 14),
    StreakSlot("tower-multis", "Battle Tower multis", "Tower", 0xCE8, 16),
    StreakSlot("dome-singles", "Battle Dome singles", "Dome", 0xD0C, 2),
    StreakSlot("dome-doubles", "Battle Dome doubles", "Dome", 0xD10, 20),
    StreakSlot("palace-singles", "Battle Palace singles", "Palace", 0xDC8, 4),
    StreakSlot("palace-doubles", "Battle Palace doubles", "Palace", 0xDCC, 22),
    StreakSlot("arena", "Battle Arena", "Arena", 0xDDA, 6),
    StreakSlot("factory-singles", "Battle Factory singles", "Factory", 0xDE2, 8, 0xDF6),
    StreakSlot("factory-doubles", "Battle Factory doubles", "Factory", 0xDE6, 24, 0xDFA),
    StreakSlot("pike", "Battle Pike", "Pike", 0xE04, 10),
    StreakSlot("pyramid", "Battle Pyramid", "Pyramid", 0xE1A, 12),
)


@dataclass(frozen=True, slots=True)
class RestorePlan:
    key: str
    label: str
    facility: str
    streak_offset: int
    streak: int | None
    rents_offset: int | None
    rents: int | None
    flag_bit: int


@dataclass(frozen=True, slots=True)
class SlotView:
    label: str
    banked: int
    current: int
    active: bool


def _u16(window: bytes, offset: int) -> int:
    start = offset - STATUS_OFFSET
    return int.from_bytes(window[start : start + 2], "little")


class StreakKeeper:
    def __init__(
        self,
        state_directory: Path | None,
        clear_seconds: float = CLEAR_SECONDS,
        settle_seconds: float = SETTLE_SECONDS,
    ) -> None:
        self._state_directory = state_directory
        self._clear_seconds = clear_seconds
        self._settle_seconds = settle_seconds
        self.identity = ""
        self.path: Path | None = None
        self._banks: dict[str, dict[str, int]] = {}
        self._armed: set[str] = set()
        self._clear_since: dict[str, float] = {}
        self._below_since: dict[str, float] = {}
        self._current: dict[str, tuple[int, bool]] = {}

    def select_playthrough(self, trainer_id: int) -> None:
        identity = f"{trainer_id:08x}"
        if identity == self.identity:
            return
        self.identity = identity
        self.path = (
            None
            if self._state_directory is None
            else self._state_directory / f"streak-bank-{identity}.json"
        )
        self._banks = self._load()
        self.stop_observing()

    def reset_session(self) -> None:
        self.identity = ""
        self.path = None
        self._banks = {}
        self.stop_observing()

    def stop_observing(self) -> None:
        self._armed.clear()
        self._clear_since.clear()
        self._below_since.clear()
        self._current.clear()

    def forget(self) -> None:
        self._banks = {}
        self.stop_observing()
        self._save()

    def views(self) -> list[SlotView]:
        rows = []
        for slot in SLOTS:
            for level, name in enumerate(LEVELS):
                key = f"{slot.key}/{level}"
                banked = self._banks.get(key, {}).get("streak", 0)
                current, active = self._current.get(key, (0, False))
                if banked or current:
                    rows.append(
                        SlotView(f"{slot.label} · {name}", banked, current, active)
                    )
        return rows

    def observe(
        self,
        now: float,
        window: bytes,
        restorable: Callable[[], bool] = lambda: True,
        facility_done: Callable[[str], bool] = lambda facility: False,
    ) -> list[RestorePlan]:
        if len(window) != WINDOW_SIZE:
            raise ValueError(f"Expected {WINDOW_SIZE} streak bytes, received {len(window)}")
        flags_start = ACTIVE_FLAGS_OFFSET - STATUS_OFFSET
        active_flags = int.from_bytes(window[flags_start : flags_start + 4], "little")
        idle = window[0] == 0
        lobby_ready: bool | None = None
        plans: list[RestorePlan] = []
        changed = False
        for slot in SLOTS:
            for level in range(2):
                key = f"{slot.key}/{level}"
                streak = _u16(window, slot.streak_offset + level * 2)
                rents = (
                    _u16(window, slot.rents_offset + level * 2)
                    if slot.rents_offset is not None
                    else 0
                )
                bit = slot.active_bit + level
                active = bool(active_flags >> bit & 1)
                self._current[key] = (streak, active)
                bank = self._banks.get(key, {})
                if active:
                    changed |= self._observe_active(now, key, streak, rents, bank)
                    continue
                self._below_since.pop(key, None)
                if not (idle and key in self._armed):
                    self._clear_since.pop(key, None)
                    continue
                if lobby_ready is None:
                    lobby_ready = restorable()
                if not lobby_ready:
                    self._clear_since.pop(key, None)
                    continue
                since = self._clear_since.setdefault(key, now)
                banked = bank.get("streak", 0)
                if now - since < self._clear_seconds or banked <= 0:
                    continue
                if facility_done(slot.facility):
                    self._armed.discard(key)
                    self._clear_since.pop(key, None)
                    continue
                banked_rents = bank.get("rents", 0)
                plans.append(
                    RestorePlan(
                        key,
                        f"{slot.label} · {LEVELS[level]}",
                        slot.facility,
                        slot.streak_offset + level * 2,
                        banked if streak < banked else None,
                        None
                        if slot.rents_offset is None
                        else slot.rents_offset + level * 2,
                        banked_rents if slot.rents_offset is not None and rents < banked_rents else None,
                        bit,
                    )
                )
        if changed:
            self._save()
        return plans

    def _observe_active(
        self, now: float, key: str, streak: int, rents: int, bank: dict[str, int]
    ) -> bool:
        self._clear_since.pop(key, None)
        if streak > 0:
            self._armed.add(key)
        banked = bank.get("streak", 0)
        if streak > banked or (streak == banked > 0 and rents > bank.get("rents", 0)):
            self._below_since.pop(key, None)
            self._banks[key] = {"streak": streak, "rents": rents}
            return True
        if streak < banked:
            since = self._below_since.setdefault(key, now)
            if now - since >= self._settle_seconds:
                self._below_since.pop(key, None)
                if streak > 0:
                    self._banks[key] = {"streak": streak, "rents": rents}
                else:
                    self._banks.pop(key, None)
                return True
        else:
            self._below_since.pop(key, None)
        return False

    def _load(self) -> dict[str, dict[str, int]]:
        if self.path is None or not self.path.is_file():
            return {}
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        slots = loaded.get("slots") if isinstance(loaded, dict) else None
        if not isinstance(slots, dict):
            return {}
        valid = {f"{slot.key}/{level}" for slot in SLOTS for level in range(2)}
        banks: dict[str, dict[str, int]] = {}
        for key, entry in slots.items():
            if key not in valid or not isinstance(entry, dict):
                continue
            streak, rents = entry.get("streak"), entry.get("rents", 0)
            if (
                isinstance(streak, int)
                and isinstance(rents, int)
                and 0 < streak <= 0xFFFF
                and 0 <= rents <= 0xFFFF
            ):
                banks[key] = {"streak": streak, "rents": rents}
        return banks

    def _save(self) -> None:
        if self.path is None:
            return
        payload: dict[str, Any] = {"slots": self._banks}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(
                json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
            temporary.replace(self.path)
        except OSError:
            return
