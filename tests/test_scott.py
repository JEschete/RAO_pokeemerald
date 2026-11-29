import json
import unittest
from pathlib import Path

from game.achievements import (
    REWARD_BY_REPUTATION_ACHIEVEMENT_ID,
    TEACHERS_PET_ACHIEVEMENT_ID,
)
from game.memory import VARS_OFFSET, VARS_START
from game.scott import ScottDashboard


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SAVE_BLOCK_1 = 0x02025A00
FLAGS_SIZE = 0x160
KNOWLEDGE = json.loads(
    (PLUGIN_ROOT / "game" / "data" / "emerald_knowledge.json").read_text(
        encoding="utf-8"
    )
)
FLAG_IDS = {name: int(value) for name, value in KNOWLEDGE["flag_ids"].items()}
VARIABLE_IDS = {
    name: int(value) for name, value in KNOWLEDGE["variable_ids"].items()
}

# Post-Space Center save: three timed meetings skipped, two met-or-missed.
LATE_GAME_FLAGS = (
    "FLAG_VISITED_PETALBURG_CITY",
    "FLAG_VISITED_RUSTBORO_CITY",
    "FLAG_BADGE01_GET",
    "FLAG_MET_SCOTT_AFTER_OBTAINING_STONE_BADGE",
    "FLAG_HIDE_RUSTBORO_CITY_POKEMON_SCHOOL_SCOTT",
    "FLAG_ENABLE_SCOTT_MATCH_CALL",
    "FLAG_DEFEATED_WALLY_MAUVILLE",
    "FLAG_BADGE03_GET",
    "FLAG_HIDE_VERDANTURF_TOWN_SCOTT",
    "FLAG_LANDMARK_FIERY_PATH",
    "FLAG_HIDE_FALLARBOR_TOWN_BATTLE_TENT_SCOTT",
    "FLAG_BADGE06_GET",
    "FLAG_VISITED_LILYCOVE_CITY",
    "FLAG_MET_SCOTT_IN_LILYCOVE",
    "FLAG_HIDE_LILYCOVE_MOTEL_SCOTT",
    "FLAG_VISITED_MOSSDEEP_CITY",
    "FLAG_HIDE_MOSSDEEP_CITY_SCOTT",
)
# The Rayquaza call has already cleared FLAG_DEFEATED_MAGMA_SPACE_CENTER.
LATE_GAME_VARS = {
    "VAR_STEVENS_HOUSE_STATE": 2,
    "VAR_SCOTT_PETALBURG_ENCOUNTER": 1,
    "VAR_SLATEPORT_OUTSIDE_MUSEUM_STATE": 3,
    "VAR_ROUTE119_STATE": 1,
}


class VarMemory:
    def __init__(self, values: dict[str, int]) -> None:
        self._bytes = {
            SAVE_BLOCK_1 + VARS_OFFSET + (VARIABLE_IDS[name] - VARS_START) * 2: value
            for name, value in values.items()
        }

    def read_memory(self, address: int, size: int) -> bytes:
        return self._bytes.get(address, 0).to_bytes(size, "little")


def scott_section(
    flags: tuple[str, ...],
    variables: dict[str, int],
    unlocked: frozenset[int] = frozenset(),
):
    data = bytearray(FLAGS_SIZE)
    for name in flags:
        flag_id = FLAG_IDS[name]
        data[flag_id // 8] |= 1 << (flag_id % 8)
    return ScottDashboard(FLAG_IDS, VARIABLE_IDS).section(
        VarMemory(variables), SAVE_BLOCK_1, bytes(data), unlocked
    )


class ScottDashboardTests(unittest.TestCase):
    def test_reports_missed_meetings_and_best_possible_count(self) -> None:
        section = scott_section(
            LATE_GAME_FLAGS, {**LATE_GAME_VARS, "VAR_SCOTT_STATE": 8}
        )

        texts = [row.text for row in section.rows]
        self.assertEqual(texts[0], "Scott 8/13 · best possible 9/13")
        self.assertIn("1 of 2 met-or-missed counted", section.rows[0].detail)
        self.assertIn("MISSED · Rustboro Pokémon School · before Stone Badge", texts)
        self.assertIn("MISSED · Verdanturf Battle Tent", texts)
        self.assertIn("MISSED · Fallarbor Battle Tent", texts)
        self.assertIn("MET OR MISSED · Slateport · Battle Tent door", texts)
        self.assertIn("MET OR MISSED · Mossdeep City", texts)
        self.assertIn("LATER · Ever Grande · Pokémon Center", texts)
        self.assertFalse(section.alert)

    def test_counter_resolves_met_or_missed_meetings(self) -> None:
        for count, status in ((7, "MISSED"), (9, "MET"), (6, "MET OR MISSED")):
            with self.subTest(count=count):
                section = scott_section(
                    LATE_GAME_FLAGS, {**LATE_GAME_VARS, "VAR_SCOTT_STATE": count}
                )
                details = [row.text for row in section.actions[0].rows]
                self.assertIn(f"5. {status} · Slateport · Battle Tent door", details)
                self.assertIn(f"12. {status} · Mossdeep City", details)

    def test_elite_four_entry_makes_ever_grande_met_flag_ambiguous(self) -> None:
        flags = (
            *LATE_GAME_FLAGS,
            "FLAG_VISITED_EVER_GRANDE_CITY",
            "FLAG_MET_SCOTT_IN_EVERGRANDE",
        )
        for elite_four, count, status in ((0, 8, "MET"), (1, 7, "MISSED")):
            with self.subTest(elite_four=elite_four):
                section = scott_section(
                    flags,
                    {
                        **LATE_GAME_VARS,
                        "VAR_SCOTT_STATE": count,
                        "VAR_ELITE_4_STATE": elite_four,
                    },
                )
                details = [row.text for row in section.actions[0].rows]
                self.assertIn(f"13. {status} · Ever Grande · Pokémon Center", details)

    def test_open_timed_meeting_raises_an_alert(self) -> None:
        section = scott_section(
            (
                "FLAG_VISITED_RUSTBORO_CITY",
                "FLAG_BADGE01_GET",
                "FLAG_MET_SCOTT_RUSTBORO",
                "FLAG_MET_SCOTT_AFTER_OBTAINING_STONE_BADGE",
                "FLAG_HIDE_RUSTBORO_CITY_POKEMON_SCHOOL_SCOTT",
                "FLAG_ENABLE_SCOTT_MATCH_CALL",
                "FLAG_DEFEATED_WALLY_MAUVILLE",
            ),
            {
                "VAR_SCOTT_STATE": 5,
                "VAR_SCOTT_PETALBURG_ENCOUNTER": 1,
                "VAR_SLATEPORT_OUTSIDE_MUSEUM_STATE": 2,
            },
        )

        self.assertTrue(section.alert)
        self.assertEqual(section.rows[0].text, "Scott 5/13 · best possible 13/13")
        self.assertEqual(section.rows[1].text, "GO NOW · Slateport · Battle Tent door")
        self.assertIn("LATER · Verdanturf Battle Tent", [row.text for row in section.rows])
        self.assertEqual(section.compact_rows[1].text, section.rows[1].text)

    def test_warns_before_claiming_frontier_reward_early(self) -> None:
        flags = (
            *LATE_GAME_FLAGS,
            "FLAG_MET_SCOTT_RUSTBORO",
            "FLAG_MET_SCOTT_IN_VERDANTURF",
            "FLAG_MET_SCOTT_IN_FALLARBOR",
            "FLAG_SYS_GAME_CLEAR",
        )
        variables = {**LATE_GAME_VARS, "VAR_SCOTT_STATE": 12}
        section = scott_section(flags, variables)
        self.assertEqual(section.rows[0].text, "Scott 12/13 · best possible 13/13")
        self.assertEqual(
            section.rows[1].text,
            "Don't claim Scott's BP yet · 3 BP now, 4 BP at 13/13",
        )

        self.assertIsNone(
            scott_section(
                flags,
                variables,
                frozenset(
                    {
                        TEACHERS_PET_ACHIEVEMENT_ID,
                        REWARD_BY_REPUTATION_ACHIEVEMENT_ID,
                    }
                ),
            )
        )


if __name__ == "__main__":
    unittest.main()
