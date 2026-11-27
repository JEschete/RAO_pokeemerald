import unittest

from game.daycare import (
    DAYCARE_MON_SIZE,
    DAYCARE_SIZE,
    DAYCARE_STEPS_OFFSET,
    DaycareDashboard,
    egg_steps_remaining,
    steps_until_egg_check,
)
from game.state import BoxPokemonState
from tests.test_state import box_record


class DaycareMemory:
    def __init__(self, *records: tuple[bytes, int]) -> None:
        self.data = bytearray(DAYCARE_SIZE)
        for index, (record, steps) in enumerate(records):
            offset = index * DAYCARE_MON_SIZE
            self.data[offset : offset + len(record)] = record
            self.data[
                offset + DAYCARE_STEPS_OFFSET : offset + DAYCARE_STEPS_OFFSET + 4
            ] = steps.to_bytes(4, "little")

    def read_memory(self, address: int, size: int) -> bytes:
        return bytes(self.data[:size])


def box(species_id: int, species: str, personality: int, trainer_id: int) -> BoxPokemonState:
    return BoxPokemonState(
        species_id,
        species,
        personality,
        trainer_id,
        1000,
        0,
        70,
        False,
        0,
    )


class DaycareDashboardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dashboard = DaycareDashboard(
            {25: "SPECIES_PIKACHU", 132: "SPECIES_DITTO"},
            {
                "SPECIES_PIKACHU": {
                    "egg_groups": [5, 6],
                    "gender_ratio": 127,
                    "growth_rate": "GROWTH_MEDIUM_FAST",
                    "abilities": [9, 0],
                },
                "SPECIES_DITTO": {
                    "egg_groups": [13, 13],
                    "gender_ratio": 255,
                    "growth_rate": "GROWTH_MEDIUM_FAST",
                    "abilities": [7, 0],
                },
            },
            {},
        )

    def test_same_species_opposite_gender_different_trainers_is_high(self) -> None:
        female = box(25, "SPECIES_PIKACHU", 1, 100)
        male = box(25, "SPECIES_PIKACHU", 200, 200)

        self.assertEqual(self.dashboard._compatibility(female, male), 70)

    def test_ditto_pair_is_incompatible(self) -> None:
        first = box(132, "SPECIES_DITTO", 1, 100)
        second = box(132, "SPECIES_DITTO", 2, 200)

        self.assertEqual(self.dashboard._compatibility(first, second), 0)

    def test_hatch_steps_account_for_the_next_hatch_tick(self) -> None:
        self.assertEqual(egg_steps_remaining(20, 0, 2), 2815)
        self.assertEqual(egg_steps_remaining(0, 255, 1), 256)

    def test_named_egg_groups_from_the_knowledge_file(self) -> None:
        dashboard = DaycareDashboard(
            {},
            {
                "SPECIES_DITTO": {
                    "egg_groups": ["EGG_GROUP_DITTO", "EGG_GROUP_DITTO"],
                    "gender_ratio": 255,
                },
                "SPECIES_VOLBEAT": {
                    "egg_groups": ["EGG_GROUP_BUG", "EGG_GROUP_HUMAN_LIKE"],
                    "gender_ratio": 0,
                },
                "SPECIES_ILLUMISE": {
                    "egg_groups": ["EGG_GROUP_BUG", "EGG_GROUP_HUMAN_LIKE"],
                    "gender_ratio": 254,
                },
                "SPECIES_LATIAS": {
                    "egg_groups": [
                        "EGG_GROUP_NO_EGGS_DISCOVERED",
                        "EGG_GROUP_NO_EGGS_DISCOVERED",
                    ],
                    "gender_ratio": 254,
                },
            },
            {},
        )
        ditto = box(132, "SPECIES_DITTO", 1, 100)
        volbeat = box(313, "SPECIES_VOLBEAT", 2, 100)
        traded_volbeat = box(313, "SPECIES_VOLBEAT", 2, 200)
        illumise = box(314, "SPECIES_ILLUMISE", 3, 100)
        latias = box(380, "SPECIES_LATIAS", 4, 200)

        self.assertEqual(dashboard._compatibility(ditto, volbeat), 20)
        self.assertEqual(dashboard._compatibility(traded_volbeat, ditto), 50)
        self.assertEqual(dashboard._compatibility(volbeat, illumise), 20)
        self.assertEqual(dashboard._compatibility(ditto, latias), 0)
        self.assertEqual(dashboard._compatibility(ditto, ditto), 0)

    def test_egg_check_runs_when_second_parent_steps_end_in_ff(self) -> None:
        self.assertEqual(steps_until_egg_check(3475), 108)
        self.assertEqual(steps_until_egg_check(0x1FE), 1)
        self.assertEqual(steps_until_egg_check(0x1FF), 256)

    def test_section_reports_a_lone_parent_and_the_next_egg_check(self) -> None:
        ditto = box_record(132, (0,) * 6, personality=1, ot_id=100)
        pikachu = box_record(25, (0,) * 6, personality=2, ot_id=100)

        lone = self.dashboard.section(DaycareMemory((ditto, 10)), 0, b"", ())
        pair = self.dashboard.section(
            DaycareMemory((ditto, 10), (pikachu, 3475)), 0, b"", ()
        )

        self.assertEqual(lone.rows[0].text, "Deposited 1/2 · Needs a partner")
        self.assertEqual(pair.rows[0].text, "Deposited 2/2 · Low")
        self.assertIn(
            "Next egg check in 108 steps · 20% chance",
            [row.text for row in pair.actions[0].rows],
        )


if __name__ == "__main__":
    unittest.main()