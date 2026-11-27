import json
import re
import unittest
from fractions import Fraction
from pathlib import Path

from game.roamer import (
    ROAMER_LOCATION_SETS,
    ROAMER_MAPS,
    WALK_BORDERS,
    border_odds,
    warp_odds,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
POKEEMERALD_ROOT = PROJECT_ROOT / "decomp_reference" / "pokeemerald"


def _camel(constant: str) -> str:
    # MAP_ROUTE110 -> Route110
    return "".join(part.capitalize() for part in constant.removeprefix("MAP_").split("_"))


def _simulate_roamer_move(current: str, excluded: str | None) -> dict[str, Fraction]:
    """Exact distribution of RoamerMove's two Random() branches and its retry loop."""
    sets = {row[0]: list(row[1:]) + [None] * (6 - len(row)) for row in ROAMER_LOCATION_SETS}
    starts = [row[0] for row in ROAMER_LOCATION_SETS]
    result: dict[str, Fraction] = {}

    def add(name: str, weight: Fraction) -> None:
        result[name] = result.get(name, Fraction(0)) + weight

    # Random() % 16 == 0 -> retry Random() % NUM_LOCATION_SETS until it differs.
    accepted = [name for name in starts if name != current]
    for name in accepted:
        add(name, Fraction(1, 16) / len(accepted))
    # Otherwise retry Random() % 5 + 1 until it is defined and not excluded.
    slots = [name for name in sets[current] if name is not None and name != excluded]
    for name in slots:
        add(name, Fraction(15, 16) / len(slots))
    return result


class RoamerTablesTest(unittest.TestCase):
    def test_location_sets_match_roamer_c(self) -> None:
        source = (POKEEMERALD_ROOT / "src" / "roamer.c").read_text(encoding="utf-8")
        table = source.split("sRoamerLocations[][6] =", 1)[1].split("};", 1)[0]
        rows = [
            tuple(_camel(name) for name in re.findall(r"MAP_NUM\((MAP_\w+)\)", line))
            for line in table.splitlines()
            if "MAP_NUM" in line
        ]
        self.assertEqual(tuple(rows), ROAMER_LOCATION_SETS)

    def test_walk_borders_match_map_connections(self) -> None:
        maps_root = POKEEMERALD_ROOT / "data" / "maps"
        ids = {}
        documents = {}
        for path in maps_root.glob("*/map.json"):
            document = json.loads(path.read_text(encoding="utf-8"))
            ids[document["id"]] = path.parent.name
            documents[path.parent.name] = document
        for name, borders in WALK_BORDERS.items():
            actual = sorted(
                {
                    ids[connection["map"]]
                    for connection in documents[name].get("connections") or ()
                    if connection["direction"] not in ("dive", "emerge")
                }
            )
            self.assertEqual(list(borders), actual, name)
        roamer_maps = set(ROAMER_MAPS)
        for name, document in documents.items():
            touches = {
                ids[connection["map"]]
                for connection in document.get("connections") or ()
                if connection["direction"] not in ("dive", "emerge")
            }
            if name in roamer_maps or touches & roamer_maps:
                self.assertIn(name, WALK_BORDERS)


class RoamerOddsTest(unittest.TestCase):
    def test_border_odds_match_the_c_algorithm_for_every_case(self) -> None:
        for current in ROAMER_MAPS:
            for excluded in (None, *ROAMER_MAPS):
                with self.subTest(current=current, excluded=excluded):
                    odds = border_odds(current, excluded)
                    self.assertEqual(odds, _simulate_roamer_move(current, excluded))
                    self.assertEqual(sum(odds.values()), 1)
                    self.assertNotIn(current, odds)

    def test_history_exclusion_redistributes_the_hop(self) -> None:
        odds = border_odds("Route119", "Route118")
        self.assertEqual(odds["Route120"], Fraction(15, 16) + Fraction(1, 16 * 19))
        self.assertEqual(odds["Route118"], Fraction(1, 16 * 19))

    def test_warp_is_uniform_over_the_other_routes(self) -> None:
        odds = warp_odds("Route125")
        self.assertEqual(len(odds), 19)
        self.assertEqual(set(odds.values()), {Fraction(1, 19)})


if __name__ == "__main__":
    unittest.main()
