import unittest
from types import SimpleNamespace

from game.frontier import (
    FACILITIES,
    FRONTIER_SIZE,
    BattleFrontierDashboard,
)
from game.frontier_edge import FrontierEdge

BRAIN_STREAKS = {
    "tower": [35, 70, 35, 1],
    "dome": [4, 9, 5, 0],
    "palace": [21, 42, 21, 1],
    "arena": [28, 56, 28, 1],
    "factory": [21, 42, 21, 1],
    "pike": [28, 140, 56, 1],
    "pyramid": [21, 70, 35, 0],
}


def make_edge() -> FrontierEdge:
    brains = {
        "streaks": BRAIN_STREAKS,
        "teams": {
            "tower": {
                "silver": [
                    {
                        "species": "SPECIES_ABRA",
                        "item": 0,
                        "nature": 0,
                        "iv": 0,
                        "evs": [0] * 6,
                        "moves": [1, 0, 0, 0],
                    }
                ],
                "gold": [],
                "random": False,
            },
            "factory": {"silver": [], "gold": [], "random": True},
        },
    }
    return FrontierEdge(
        brains,
        {
            1: {"name": "Bite", "type": 17, "power": 60},
            2: {"name": "Astonish", "type": 17, "power": 30},
        },
        {0: "None"},
        {"SPECIES_ABRA": {"types": [14, 14], "abilities": [28, 39]}},
        {28: "Synchronize", 39: "Inner Focus"},
        ((17, 14, 20),),
        lambda constant: constant,
    )


def frontier_data(status: int = 0, tower_streak: int = 0) -> bytes:
    data = bytearray(FRONTIER_SIZE)
    data[0x65C] = status
    data[0x694:0x696] = tower_streak.to_bytes(2, "little")
    return bytes(data)


class FrontierMemory:
    def __init__(self, data: bytes = b"", facility: int = 0) -> None:
        self.data = data
        self.facility = facility

    def read_memory(self, address: int, size: int) -> bytes:
        if size == FRONTIER_SIZE and self.data:
            return self.data
        return self.facility.to_bytes(size, "little")


class BattleFrontierDashboardTests(unittest.TestCase):
    def test_decodes_streaks_bp_and_pyramid_state(self) -> None:
        dashboard = BattleFrontierDashboard(
            {"FLAG_SYS_GAME_CLEAR": 1},
            {"VAR_FRONTIER_FACILITY": 0x40CF},
        )
        data = bytearray(FRONTIER_SIZE)
        data[0x694:0x696] = (14).to_bytes(2, "little")
        data[0x696:0x698] = (7).to_bytes(2, "little")
        data[0x7DE] = 0b00000111
        data[0x81C] = 4
        data[0x86C:0x86E] = (123).to_bytes(2, "little")

        streaks = dashboard._streaks(bytes(data))

        self.assertEqual((streaks[0].level_50, streaks[0].open_level), (14, 7))
        self.assertEqual(BattleFrontierDashboard._u16(data, 0x86C), 123)
        self.assertEqual(data[0x7DE].bit_count(), 3)

    def test_every_active_facility_is_named_from_its_runtime_id(self) -> None:
        dashboard = BattleFrontierDashboard(
            {"FLAG_SYS_GAME_CLEAR": 1},
            {"VAR_FRONTIER_FACILITY": 0x4000},
        )
        data = bytearray(FRONTIER_SIZE)
        data[0x65C] = 1

        for facility_id, name in enumerate(FACILITIES):
            with self.subTest(facility=name):
                section = dashboard.section(
                    FrontierMemory(bytes(data), facility_id),
                    0x02010000,
                    0x02020000,
                    bytes(0x200),
                )
                self.assertIn(f"Active · {name}", section.rows[1].text)


class FrontierEdgeTests(unittest.TestCase):
    @staticmethod
    def has(*flags: str):
        return lambda name: name in flags

    @staticmethod
    def attacker(*moves: int):
        return SimpleNamespace(species="SPECIES_ONE", is_egg=False, moves=moves)

    def test_brain_targets_follow_the_streak_table_and_the_symbols_held(self) -> None:
        edge = make_edge()

        _, silver = edge.rows(frontier_data(), self.has(), (), 0, 0)
        _, gold = edge.rows(
            frontier_data(), self.has("FLAG_SYS_TOWER_SILVER"), (), 0, 0
        )

        self.assertIn("Tower · Anabel (Silver) after 34 straight wins", [r.text for r in silver])
        self.assertIn("Tower · Anabel (Gold) after 69 straight wins", [r.text for r in gold])

    def test_reset_safety_rows_follow_the_challenge_status(self) -> None:
        edge = make_edge()
        expected = {
            1: "Reset-unsafe",
            2: "Paused",
            3: "Challenge won",
            4: "Challenge lost",
        }

        for status, prefix in expected.items():
            with self.subTest(status=status):
                alerts, _ = edge.rows(frontier_data(status), self.has(), (), 0, 0)
                self.assertTrue(alerts[0].text.startswith(prefix))
        self.assertEqual(edge.rows(frontier_data(0), self.has(), (), 0, 0)[0], [])

    def test_brain_next_alert_needs_an_active_singles_streak_at_the_target(self) -> None:
        edge = make_edge()

        at_target, _ = edge.rows(frontier_data(1, 34), self.has(), (), 0, 0)
        approaching, _ = edge.rows(frontier_data(1, 32), self.has(), (), 0, 0)
        doubles, _ = edge.rows(frontier_data(1, 34), self.has(), (), 0, 1)

        self.assertTrue(any(r.text == "BRAIN NEXT · Anabel (Silver)" for r in at_target))
        self.assertTrue(any("in 2 win(s)" in r.text for r in approaching))
        self.assertFalse(any("BRAIN NEXT" in r.text for r in doubles))

    def test_counters_ignore_weak_filler_moves(self) -> None:
        edge = make_edge()
        strong = self.attacker(1)
        weak = self.attacker(2)

        _, details = edge.rows(frontier_data(), self.has(), (strong,), 0, 0)
        _, weak_details = edge.rows(frontier_data(), self.has(), (weak,), 0, 0)

        team = next(r for r in details if r.text.startswith("SPECIES_ABRA"))
        weak_team = next(r for r in weak_details if r.text.startswith("SPECIES_ABRA"))
        self.assertIn("Counters: SPECIES_ONE (Bite, Dark ×2)", team.detail)
        self.assertIn("No super-effective move in your party", weak_team.detail)


if __name__ == "__main__":
    unittest.main()