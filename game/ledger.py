"""Per-playthrough record of one-off events the save does not keep.

Daily berry flags reset every day and a Battle Tent prize field is cleared once
it is collected, so the only way to know a gift or tent win happened is to see
it while the overlay is running. Anything done with the overlay closed is not
captured; the JSON file is plain text so such events can be added by hand.
"""

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

TENT_NAMES = ("slateport", "verdanturf", "fallarbor")


class ProgressLedger:
    def __init__(self, state_directory: Path | None) -> None:
        self._state_directory = state_directory
        self.identity = ""
        self.path: Path | None = None
        self._data = self._empty()

    @staticmethod
    def _empty() -> dict[str, Any]:
        return {"daily_gifts": [], "tents": {}, "master_categories": []}

    def select_playthrough(self, trainer_id: int) -> None:
        identity = f"{trainer_id:08x}"
        if identity == self.identity:
            return
        self.identity = identity
        self.path = (
            None
            if self._state_directory is None
            else self._state_directory / f"progress-ledger-{identity}.json"
        )
        self._data = self._load()

    def reset_session(self) -> None:
        self.identity = ""
        self.path = None
        self._data = self._empty()

    @property
    def daily_gifts(self) -> frozenset[str]:
        return frozenset(self._data["daily_gifts"])

    @property
    def master_categories(self) -> frozenset[int]:
        return frozenset(self._data["master_categories"])

    def tent_won(self, tent: str) -> bool:
        return bool(self._data["tents"].get(tent, {}).get("won"))

    def tent_collected(self, tent: str) -> bool:
        return bool(self._data["tents"].get(tent, {}).get("collected"))

    def observe_daily(self, set_flags: Iterable[str]) -> list[str]:
        known = set(self._data["daily_gifts"])
        new = sorted(set(set_flags) - known)
        if new:
            self._data["daily_gifts"] = sorted(known | set(new))
            self._save()
        return new

    def observe_master(self, categories: Iterable[int]) -> list[int]:
        known = set(self._data["master_categories"])
        new = sorted(set(categories) - known)
        if new:
            self._data["master_categories"] = sorted(known | set(new))
            self._save()
        return new

    def observe_tents(self, prizes: dict[str, int]) -> list[tuple[str, str]]:
        """A waiting prize means a win; the prize vanishing means it was collected."""
        events: list[tuple[str, str]] = []
        for tent in TENT_NAMES:
            prize = prizes.get(tent)
            if prize is None:
                continue
            state = self._data["tents"].setdefault(tent, {})
            if prize and not state.get("won"):
                state["won"] = True
                events.append((tent, "won"))
            if prize:
                state["waiting"] = True
            elif state.get("waiting") and not state.get("collected"):
                state["collected"] = True
                state["waiting"] = False
                events.append((tent, "collected"))
        if events or any(
            prizes.get(tent) and not self._data["tents"].get(tent, {}).get("waiting")
            for tent in TENT_NAMES
        ):
            self._save()
        return events

    def _load(self) -> dict[str, Any]:
        data = self._empty()
        if self.path is None or not self.path.is_file():
            return data
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return data
        if not isinstance(loaded, dict):
            return data
        gifts = loaded.get("daily_gifts")
        if isinstance(gifts, list):
            data["daily_gifts"] = sorted(str(item) for item in gifts)
        categories = loaded.get("master_categories")
        if isinstance(categories, list):
            data["master_categories"] = sorted(
                item for item in categories if isinstance(item, int) and 0 <= item < 5
            )
        tents = loaded.get("tents")
        if isinstance(tents, dict):
            data["tents"] = {
                str(name): {
                    key: bool(value)
                    for key, value in state.items()
                    if key in {"won", "collected", "waiting"}
                }
                for name, state in tents.items()
                if isinstance(state, dict)
            }
        return data

    def _save(self) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(
                json.dumps(self._data, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            temporary.replace(self.path)
        except OSError:
            return
