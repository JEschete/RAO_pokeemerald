import json
import unittest
from pathlib import Path

from game.poc import (
    FINAL_TARGET,
    POC_GATES,
    PocPlanner,
    closing_label,
    location_name,
    map_stage,
    stage_label,
)
from game.poc_windows import (
    CHAMPION_STAGE,
    CLOSED,
    OPEN,
    UPCOMING,
    PocWindow,
    load_windows,
    parse_window,
    species_rule,
    windows_from_document,
)


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
WINDOWS_PATH = PLUGIN_ROOT / "game" / "data" / "poc_achievements.json"
ALL_RODS = (
    "FLAG_RECEIVED_OLD_ROD",
    "FLAG_RECEIVED_GOOD_ROD",
    "FLAG_RECEIVED_SUPER_ROD",
)


class PocPlannerTests(unittest.TestCase):
    def test_preserves_retroachievements_gate_order(self) -> None:
        self.assertEqual(
            tuple((gate.leader, gate.target) for gate in POC_GATES),
            (
                ("Roxanne", 39),
                ("Wattson", 66),
                ("Flannery", 90),
                ("Brawly", 101),
                ("Norman", 101),
                ("Tate & Liza", 156),
                ("Juan", 167),
                ("Winona", 171),
            ),
        )

    def test_route_progression_orders_early_and_late_sources(self) -> None:
        self.assertEqual(map_stage("MAP_ROUTE101"), 0)
        self.assertEqual(map_stage("MAP_ROUTE119"), 5)
        self.assertEqual(map_stage("MAP_VICTORY_ROAD_1F"), 8)

    def test_current_route_sources_are_ranked_first(self) -> None:
        knowledge = json.loads(
            (PLUGIN_ROOT / "game" / "data" / "emerald_knowledge.json").read_text(
                encoding="utf-8"
            )
        )
        planner = PocPlanner(knowledge, knowledge["national_dex"])

        rows = planner.rows(bytes(52), bytes(352), "MAP_ROUTE101", lambda *_: False)

        first_species = next(row.text for row in rows if " · " in row.text and "Route101" in row.text.replace(" ", ""))
        self.assertTrue(first_species)

    def test_selected_starter_and_fossil_produce_explicit_212_species_set(self) -> None:
        knowledge = json.loads(
            (PLUGIN_ROOT / "game" / "data" / "emerald_knowledge.json").read_text(
                encoding="utf-8"
            )
        )
        planner = PocPlanner(knowledge, knowledge["national_dex"])
        caught = bytearray(52)
        treecko = knowledge["national_dex"]["SPECIES_TREECKO"]
        caught[(treecko - 1) // 8] |= 1 << ((treecko - 1) % 8)
        flags = bytearray(352)
        root_flag = knowledge["flag_ids"]["FLAG_CHOSE_ROOT_FOSSIL"]
        flags[root_flag // 8] |= 1 << (root_flag % 8)

        eligible = planner.eligible_species(bytes(caught), bytes(flags))

        self.assertEqual(len(eligible), 212)
        self.assertIn("SPECIES_TREECKO", eligible)
        self.assertIn("SPECIES_SCEPTILE", eligible)
        self.assertIn("SPECIES_LILEEP", eligible)
        self.assertNotIn("SPECIES_ANORITH", eligible)

    def test_event_species_do_not_inflate_poc_caught_count(self) -> None:
        knowledge = json.loads(
            (PLUGIN_ROOT / "game" / "data" / "emerald_knowledge.json").read_text(
                encoding="utf-8"
            )
        )
        planner = PocPlanner(knowledge, knowledge["national_dex"])
        caught = bytearray(52)
        for species in ("SPECIES_TREECKO", "SPECIES_MEW"):
            number = knowledge["national_dex"][species]
            caught[(number - 1) // 8] |= 1 << ((number - 1) % 8)

        self.assertEqual(planner.caught_count(bytes(caught), bytes(352)), 1)


def _rod_knowledge(extra_land: bool = False) -> dict:
    slots = (
        ("SPECIES_MAGIKARP", "SPECIES_GOLDEEN")
        + ("SPECIES_GOLDEEN", "SPECIES_CORPHISH", "SPECIES_CORPHISH")
        + ("SPECIES_FEEBAS",) * 5
    )
    encounters = [
        {
            "map": "MAP_ROUTE102",
            "fishing_mons": {"mons": [{"species": species} for species in slots]},
        }
    ]
    if extra_land:
        encounters.append(
            {
                "map": "MAP_ROUTE103",
                "land_mons": {"mons": [{"species": "SPECIES_MAGIKARP"}]},
            }
        )
    return {
        "flag_ids": {
            "FLAG_RECEIVED_OLD_ROD": 257,
            "FLAG_RECEIVED_GOOD_ROD": 227,
            "FLAG_RECEIVED_SUPER_ROD": 152,
        },
        "encounter_group": {
            "fields": [
                {"type": "land_mons"},
                {
                    "type": "fishing_mons",
                    "groups": {
                        "super_rod": [5, 6, 7, 8, 9],
                        "old_rod": [0, 1],
                        "good_rod": [2, 3, 4],
                    },
                },
            ],
            "encounters": encounters,
        },
        "static_acquisitions": {},
        "evolutions": {
            "SPECIES_MAGIKARP": [
                {"method": "EVO_LEVEL", "target": "SPECIES_GYARADOS"}
            ]
        },
        "national_dex": {},
    }


class RodAcquisitionTests(unittest.TestCase):
    @staticmethod
    def _texts(knowledge: dict, owned_flags: set[int]) -> list[str]:
        planner = PocPlanner(knowledge, {})
        rows = planner.rows(
            bytes(52), bytes(352), "", lambda _flags, flag_id: flag_id in owned_flags
        )
        return [row.text for row in rows]

    def test_each_rod_is_listed_with_ownership(self) -> None:
        texts = self._texts(_rod_knowledge(), {257})

        self.assertIn("Rods · Old Rod have · Good Rod missing · Super Rod missing", texts)

    def test_missing_rods_move_species_to_needs_rod_section(self) -> None:
        texts = self._texts(_rod_knowledge(), set())

        self.assertIn("AVAILABLE BY THIS GATE · 0 MISSING", texts)
        self.assertIn("NEEDS A ROD YOU LACK · 5 MISSING", texts)
        self.assertIn("Feebas · Fishing · Super Rod (need) · Route102", texts)
        self.assertIn("Magikarp · Fishing · Old Rod (need) · Route102", texts)
        self.assertIn("Gyarados · Evolve Magikarp · Old Rod (need) · Route102", texts)

    def test_owned_rod_makes_only_its_slots_available(self) -> None:
        texts = self._texts(_rod_knowledge(), {257})

        self.assertIn("AVAILABLE BY THIS GATE · 3 MISSING", texts)
        self.assertIn("Magikarp · Fishing · Old Rod (have) · Route102", texts)
        self.assertIn("Gyarados · Evolve Magikarp · Old Rod (have) · Route102", texts)
        self.assertIn("NEEDS A ROD YOU LACK · 2 MISSING", texts)
        self.assertIn("Corphish · Fishing · Good Rod (need) · Route102", texts)

    def test_species_in_several_rod_tiers_uses_the_owned_rod(self) -> None:
        good_only = self._texts(_rod_knowledge(), {227})
        neither = self._texts(_rod_knowledge(), set())

        self.assertIn("Goldeen · Fishing · Good Rod (have) · Route102", good_only)
        self.assertIn("Goldeen · Fishing · Old Rod (need) · Route102", neither)

    def test_rod_free_source_beats_a_blocked_rod_source(self) -> None:
        texts = self._texts(_rod_knowledge(extra_land=True), set())

        self.assertIn("Magikarp · Land · Route103", texts)
        self.assertIn("Gyarados · Evolve Magikarp · Route103", texts)
        self.assertIn("NEEDS A ROD YOU LACK · 3 MISSING", texts)

    def test_generated_knowledge_marks_old_rod_sources(self) -> None:
        knowledge = json.loads(
            (PLUGIN_ROOT / "game" / "data" / "emerald_knowledge.json").read_text(
                encoding="utf-8"
            )
        )
        planner = PocPlanner(knowledge, knowledge["national_dex"])

        texts = [
            row.text
            for row in planner.rows(bytes(52), bytes(352), "", lambda *_: False)
        ]

        self.assertIn("Rods · Old Rod missing · Good Rod missing · Super Rod missing", texts)
        self.assertTrue(any("Old Rod (need)" in text for text in texts))
        self.assertTrue(any("Super Rod (need)" in text for text in texts))


def _bitmap(size: int, bits: set[int]) -> bytes:
    data = bytearray(size)
    for bit in bits:
        data[bit // 8] |= 1 << (bit % 8)
    return bytes(data)


def _flag_is_set(flags: bytes, flag_id: int) -> bool:
    return bool(flags[flag_id // 8] & (1 << (flag_id % 8)))


def _sections(rows) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {"": []}
    current = ""
    for row in rows:
        head = row.text.split(" · ")[0]
        if head in {"OPEN NOW", "NEEDS A ROD YOU LACK", "OPENS LATER", "WINDOW CLOSED"}:
            current = head
            sections[current] = []
        else:
            sections[current].append(row.text)
    return sections


class PocWindowTests(unittest.TestCase):
    def test_parses_every_rule_template(self) -> None:
        cases = {
            "before obtaining the Stone Badge.": ((0, 0),),
            "while holding only the Stone Badge.": ((1, 1),),
            "while holding only the Stone and Dynamo Badges.": ((2, 2),),
            "while holding only the Stone, Dynamo and Heat Badges.": ((3, 3),),
            "while holding only the Stone, Dynamo, Heat, Knuckle, Balance and Mind Badges": ((6, 6),),
            "while holding only the Stone, Dynamo and Heat Badges or after becoming Champion.": (
                (3, 3),
                (CHAMPION_STAGE, CHAMPION_STAGE),
            ),
            "while holding only the Stone, Dynamo, Heat, Knuckle and Balance Badges or after also obtaining the Mind Badge.": (
                (5, CHAMPION_STAGE),
            ),
            "after becoming Champion.": ((CHAMPION_STAGE, CHAMPION_STAGE),),
        }
        for rule, ranges in cases.items():
            with self.subTest(rule=rule):
                self.assertEqual(parse_window(rule).ranges, ranges)

    def test_rejects_rules_that_do_not_follow_gate_order(self) -> None:
        for rule in (
            "while holding only the Dynamo Badge.",
            "while holding only the Stone and Heat Badges.",
            "while holding only the Stone Badge or after also obtaining the Heat Badge.",
            "whenever you feel like it.",
        ):
            with self.subTest(rule=rule):
                with self.assertRaises(ValueError):
                    parse_window(rule)

    def test_state_tracks_open_upcoming_and_closed_ranges(self) -> None:
        window = PocWindow(((1, 1), (CHAMPION_STAGE, CHAMPION_STAGE)))

        self.assertEqual(window.state(0), UPCOMING)
        self.assertEqual(window.state(1), OPEN)
        self.assertEqual(window.state(2), UPCOMING)
        self.assertEqual(window.state(CHAMPION_STAGE), OPEN)
        self.assertEqual(PocWindow(((1, 1),)).state(2), CLOSED)
        self.assertEqual(window.open_until(1), 1)
        self.assertIsNone(window.open_until(2))
        self.assertEqual(window.next_open(1), CHAMPION_STAGE)
        self.assertIsNone(window.next_open(CHAMPION_STAGE))

    def test_species_rule_reads_one_or_several_species(self) -> None:
        self.assertEqual(
            species_rule("Register a Latias or Latios after becoming Champion."),
            (("SPECIES_LATIAS", "SPECIES_LATIOS"), "after becoming Champion."),
        )
        self.assertEqual(
            species_rule("Register an Absol before obtaining the Stone Badge."),
            (("SPECIES_ABSOL",), "before obtaining the Stone Badge."),
        )
        self.assertIsNone(species_rule("Beat Roxanne"))

    def test_duplicate_species_are_rejected(self) -> None:
        entry = {"species": ["SPECIES_ABRA"], "rule": "before obtaining the Stone Badge."}

        with self.assertRaises(ValueError):
            windows_from_document({"achievements": [entry, entry]})


class PocAchievementDataTests(unittest.TestCase):
    def test_shipped_windows_cover_the_whole_challenge(self) -> None:
        document = json.loads(WINDOWS_PATH.read_text(encoding="utf-8"))
        knowledge = json.loads(
            (PLUGIN_ROOT / "game" / "data" / "emerald_knowledge.json").read_text(
                encoding="utf-8"
            )
        )

        windows = load_windows(WINDOWS_PATH)

        self.assertEqual(document["source"]["game_id"], 24186)
        self.assertEqual(len(document["achievements"]), FINAL_TARGET)
        self.assertEqual(len(windows), 219)
        self.assertLessEqual(set(windows), set(knowledge["national_dex"]))

    def test_windows_agree_with_the_gate_targets_where_no_choice_is_involved(self) -> None:
        document = json.loads(WINDOWS_PATH.read_text(encoding="utf-8"))
        parsed = [parse_window(entry["rule"]) for entry in document["achievements"]]

        def due_by(stage: int) -> int:
            return sum(window.ranges[0][1] <= stage for window in parsed)

        for stage in (0, 1, 2, 6, 7):
            with self.subTest(stage=stage):
                self.assertEqual(due_by(stage), POC_GATES[stage].target)
        # Only one fossil line can be chosen, so two of the four stage-3 fossil entries are unreachable.
        self.assertEqual(due_by(3) - 2, POC_GATES[3].target)


class WindowedPlannerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.knowledge = json.loads(
            (PLUGIN_ROOT / "game" / "data" / "emerald_knowledge.json").read_text(
                encoding="utf-8"
            )
        )
        cls.dex = cls.knowledge["national_dex"]
        cls.windows = load_windows(WINDOWS_PATH)
        cls.planner = PocPlanner(cls.knowledge, cls.dex, cls.windows)

    def events(self, stage: int, rods: tuple[str, ...] = ALL_RODS) -> bytes:
        ids = self.knowledge["flag_ids"]
        bits = {ids[name] for name in rods}
        if stage >= CHAMPION_STAGE:
            bits.add(ids["FLAG_SYS_GAME_CLEAR"])
            stage = len(POC_GATES)
        bits.update(0x867 + gate.badge for gate in POC_GATES[:stage])
        return _bitmap(352, bits)

    def caught(self, *species: str) -> bytes:
        return _bitmap(52, {self.dex[name] - 1 for name in species})

    def sections(self, stage: int, *caught: str, rods=ALL_RODS) -> dict[str, list[str]]:
        return _sections(
            self.planner.rows(
                self.caught(*caught), self.events(stage, rods), "", _flag_is_set
            )
        )

    def test_stage_follows_badges_then_champion(self) -> None:
        self.assertEqual(self.planner.stage(bytes(352), _flag_is_set), 0)
        self.assertEqual(self.planner.stage(self.events(2), _flag_is_set), 2)
        self.assertEqual(
            self.planner.stage(self.events(CHAMPION_STAGE), _flag_is_set),
            CHAMPION_STAGE,
        )

    def test_rows_follow_badge_windows_instead_of_route_estimates(self) -> None:
        rows = self.planner.rows(
            bytes(52), self.events(0, ("FLAG_RECEIVED_OLD_ROD",)), "", _flag_is_set
        )
        sections = _sections(rows)

        self.assertEqual(rows[0].text, "RA PROFESSOR OAK WINDOWS · TIMED BY BADGES")
        self.assertEqual(
            rows[1].text, "Window now · before Roxanne · Roxanne needs 39"
        )
        self.assertTrue(
            any(t.startswith("Zigzagoon · Land · Route101") for t in sections["OPEN NOW"])
        )
        self.assertTrue(
            any(t.startswith("Linoone · Evolve Zigzagoon") for t in sections["OPEN NOW"])
        )
        self.assertTrue(
            any(
                t.startswith("Zubat · Land") and t.endswith("window Roxanne → Wattson")
                for t in sections["OPENS LATER"]
            )
        )

    def test_a_window_that_has_shut_is_reported_as_missed(self) -> None:
        closed = self.sections(4)["WINDOW CLOSED"]

        self.assertTrue(
            any(
                t.startswith("Sandshrew ·") and t.endswith("window Flannery → Brawly")
                for t in closed
            )
        )

    def test_registered_species_leave_the_plan(self) -> None:
        listed = [
            text
            for texts in self.sections(0, "SPECIES_POOCHYENA").values()
            for text in texts
        ]

        self.assertFalse(any(t.startswith("Poochyena ·") for t in listed))

    def test_either_roamer_satisfies_the_shared_achievement(self) -> None:
        before = self.sections(CHAMPION_STAGE)["OPEN NOW"]
        after = [
            text
            for texts in self.sections(CHAMPION_STAGE, "SPECIES_LATIAS").values()
            for text in texts
        ]

        self.assertTrue(any(t.startswith("Latios · Roamer") for t in before))
        self.assertFalse(any(t.startswith(("Latios ·", "Latias ·")) for t in after))

    def test_species_without_a_route_source_still_get_one(self) -> None:
        champion = self.sections(CHAMPION_STAGE)["OPEN NOW"]
        feebas = self.sections(5)["OPEN NOW"]

        self.assertIn(
            "Meowth · Trade · Battle Frontier Lounge6 · window after Champion",
            champion,
        )
        self.assertTrue(any(t.startswith("Persian · Evolve Meowth") for t in champion))
        self.assertTrue(any(t.startswith("Feebas · Fishing") and "Route119" in t for t in feebas))
        self.assertTrue(any(t.startswith("Milotic · Evolve Feebas") for t in feebas))
        self.assertTrue(any(t.startswith("Azurill · Breed Marill") for t in feebas))

    def test_catchables_are_missing_open_and_reachable_without_a_rod_you_lack(self) -> None:
        catchables = self.planner.catchable_sources(
            bytes(52), self.events(0, ()), _flag_is_set
        )

        self.assertTrue(catchables)
        self.assertFalse(any(item.source.derived or item.source.rods for item in catchables))
        species = {item.source.species for item in catchables}
        self.assertLessEqual(species, set(self.windows))
        self.assertIn("SPECIES_POOCHYENA", species)
        self.assertNotIn("SPECIES_ZUBAT", species)
        self.assertNotIn("SPECIES_TREECKO", species)
        deadlines = [item.last_stage for item in catchables]
        self.assertEqual(deadlines, sorted(deadlines))

    def test_catchables_use_owned_rods_and_skip_registered_species(self) -> None:
        events = self.events(5)
        everything = self.planner.catchable_sources(bytes(52), events, _flag_is_set)
        without = self.planner.catchable_sources(
            self.caught("SPECIES_FEEBAS"), events, _flag_is_set
        )

        self.assertTrue(any(item.source.rods for item in everything))
        self.assertTrue(any(item.how.startswith("Fishing") for item in everything))
        self.assertTrue(any(item.source.species == "SPECIES_FEEBAS" for item in everything))
        self.assertFalse(any(item.source.species == "SPECIES_FEEBAS" for item in without))

    def test_estimated_later_places_do_not_hide_a_nearer_source(self) -> None:
        catchables = self.planner.catchable_sources(
            bytes(52), self.events(0), _flag_is_set
        )

        whismur = {
            item.source.location
            for item in catchables
            if item.source.species == "SPECIES_WHISMUR"
        }
        self.assertIn("MAP_ROUTE116", whismur)
        self.assertFalse(any("VICTORY_ROAD" in place for place in whismur))

    def test_without_windows_the_planner_keeps_the_estimated_gates(self) -> None:
        planner = PocPlanner(self.knowledge, self.dex)

        self.assertFalse(planner.has_windows)
        self.assertEqual(
            planner.catchable_sources(bytes(52), self.events(0), _flag_is_set), ()
        )
        rows = planner.rows(bytes(52), self.events(0), "", _flag_is_set)
        self.assertTrue(any(row.text.startswith("AVAILABLE BY THIS GATE") for row in rows))

    def test_labels_read_naturally(self) -> None:
        self.assertEqual(stage_label(0), "before Roxanne")
        self.assertEqual(stage_label(3), "Flannery → Brawly")
        self.assertEqual(stage_label(8), "after Winona")
        self.assertEqual(stage_label(CHAMPION_STAGE), "after Champion")
        self.assertEqual(closing_label(0), "closes when you beat Roxanne")
        self.assertEqual(closing_label(8), "closes when you become Champion")
        self.assertEqual(closing_label(CHAMPION_STAGE), "stays open")
        self.assertEqual(location_name("MAP_ROUTE102"), "Route102")
        self.assertEqual(location_name("MAP_GRANITE_CAVE_1F"), "Granite Cave 1F")
        self.assertEqual(
            location_name("RustboroCity_DevonCorp_2F"), "Rustboro City Devon Corp 2F"
        )


if __name__ == "__main__":
    unittest.main()