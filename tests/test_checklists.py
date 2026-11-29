import json
import tempfile
import unittest
from pathlib import Path

from game.checklists import (
    APPRENTICE_COUNT,
    APPRENTICE_SIZE,
    APPRENTICES_OFFSET,
    CONTEST_WINNER_COUNT,
    CONTEST_WINNER_SIZE,
    CONTEST_WINNERS_OFFSET,
    DAILY_BERRY_GIFTS,
    FRONTIER_TENT_PRIZES_OFFSET,
    GIFTS,
    ROOM_DECORATIONS_OFFSET,
    TRAINER_HILL_TIMES_OFFSET,
    ChecklistBuilder,
    decode_apprentices,
    format_hill_time,
    master_categories,
)
from game.frontier import FRONTIER_OFFSET
from game.ledger import ProgressLedger
from game.overworld import DECORATION_INVENTORY_SIZE
from game.state import PokemonState

SAVE_BLOCK_1 = 0x02010000
SAVE_BLOCK_2 = 0x02020000
TRAINER_ID = 0x12345678
FLAG_IDS = json.loads(
    (Path(__file__).resolve().parents[1] / "game" / "data" / "emerald_knowledge.json").read_text(
        encoding="utf-8"
    )
)["flag_ids"]


def mon(**overrides) -> PokemonState:
    values = dict(
        slot=0,
        species_id=1,
        species="SPECIES_ONE",
        personality=0,
        ot_id=TRAINER_ID,
        level=50,
        experience=0,
        held_item_id=0,
        moves=(0, 0, 0, 0),
        pp=(0, 0, 0, 0),
        pp_bonuses=0,
        friendship=0,
        evs=(0,) * 6,
        contest=(0,) * 5,
        sheen=0,
        pokerus=0,
        ivs=(0,) * 6,
        is_egg=False,
        ability_slot=0,
        ribbons=0,
        status=0,
        hp=1,
        max_hp=1,
        stats=(0,) * 5,
        is_traded=False,
    )
    values.update(overrides)
    return PokemonState(**values)


def winner(species: int, rank: int, trainer_id: int, category: int) -> bytes:
    entry = bytearray(CONTEST_WINNER_SIZE)
    entry[4:8] = trainer_id.to_bytes(4, "little")
    entry[8:10] = species.to_bytes(2, "little")
    entry[0x0A] = category
    entry[0x1E] = rank
    return bytes(entry)


def winners_with(**entries: bytes) -> bytes:
    table = bytearray(CONTEST_WINNER_COUNT * CONTEST_WINNER_SIZE)
    for index, entry in entries.items():
        start = int(index.removeprefix("slot")) * CONTEST_WINNER_SIZE
        table[start : start + CONTEST_WINNER_SIZE] = entry
    return bytes(table)


class Memory:
    def __init__(self, blocks: dict[int, bytes]) -> None:
        self.blocks = blocks

    def read_memory(self, address: int, size: int) -> bytes:
        data = self.blocks.get(address, bytes(size))
        assert len(data) == size, (hex(address), size, len(data))
        return data


class ProgressLedgerTests(unittest.TestCase):
    def test_daily_gifts_persist_per_playthrough(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            ledger = ProgressLedger(Path(directory))
            ledger.select_playthrough(1)
            self.assertEqual(ledger.observe_daily({"FLAG_A"}), ["FLAG_A"])
            self.assertEqual(ledger.observe_daily({"FLAG_A"}), [])

            reloaded = ProgressLedger(Path(directory))
            reloaded.select_playthrough(1)
            self.assertEqual(reloaded.daily_gifts, {"FLAG_A"})
            reloaded.select_playthrough(2)
            self.assertEqual(reloaded.daily_gifts, frozenset())

    def test_tent_prize_appearing_then_vanishing_is_a_win_then_collection(self) -> None:
        ledger = ProgressLedger(None)
        ledger.select_playthrough(1)

        self.assertEqual(ledger.observe_tents({"slateport": 0}), [])
        self.assertEqual(
            ledger.observe_tents({"slateport": 5}), [("slateport", "won")]
        )
        self.assertTrue(ledger.tent_won("slateport"))
        self.assertFalse(ledger.tent_collected("slateport"))
        self.assertEqual(
            ledger.observe_tents({"slateport": 0}), [("slateport", "collected")]
        )
        self.assertTrue(ledger.tent_collected("slateport"))
        self.assertEqual(ledger.observe_tents({"slateport": 0}), [])


class MasterRankTests(unittest.TestCase):
    def test_npc_hall_entries_do_not_count_but_the_players_do(self) -> None:
        npc = winners_with(slot0=winner(7, 3, 0xFFFF, 2))
        player = winners_with(slot0=winner(7, 3, TRAINER_ID, 2))

        self.assertEqual(master_categories(npc, (), TRAINER_ID), frozenset())
        self.assertEqual(master_categories(player, (), TRAINER_ID), {2})

    def test_museum_entries_and_master_ribbons_count(self) -> None:
        museum = winners_with(slot11=winner(7, 3, 0xFFFF, 0))
        ribbon_mon = mon(ribbons=4 << 3)

        self.assertEqual(master_categories(museum, (), TRAINER_ID), {3})
        self.assertEqual(
            master_categories(bytes(len(museum)), (ribbon_mon,), TRAINER_ID), {1}
        )


class ApprenticeTests(unittest.TestCase):
    def test_only_apprentices_trained_by_this_player_are_decoded(self) -> None:
        trainer = TRAINER_ID.to_bytes(4, "little")
        data = bytearray(APPRENTICE_COUNT * APPRENTICE_SIZE)
        for index, owner in enumerate((trainer, bytes(4))):
            record = index * APPRENTICE_SIZE
            data[record] = (1 << 5) | 3
            data[record + 1] = 5
            data[record + 4 : record + 6] = (300 + index).to_bytes(2, "little")
            data[record + 0x40 : record + 0x44] = owner
            data[record + 0x44] = 0xBB

        records = decode_apprentices(bytes(data), trainer)

        self.assertEqual(len(records), 1)
        self.assertEqual((records[0].threshold, records[0].level_label), (8, "Lv 50"))
        self.assertEqual(records[0].species[0], 300)


class ChecklistBuilderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ledger = ProgressLedger(None)
        self.ledger.select_playthrough(1)
        decorations = {
            "1": {"constant": "DECOR_SMALL_DESK", "name": "Small Desk", "category": "desk", "sources": ["Fortree"]},
            "31": {"constant": "DECOR_RED_TENT", "name": "Red Tent", "category": "ornament", "sources": []},
            "32": {"constant": "DECOR_BLUE_TENT", "name": "Blue Tent", "category": "ornament", "sources": []},
            "33": {"constant": "DECOR_TIRE", "name": "Tire", "category": "ornament", "sources": ["Lilycove"]},
            "100": {"constant": "DECOR_SEEDOT_DOLL", "name": "Seedot Doll", "category": "doll", "sources": []},
            "101": {"constant": "DECOR_TOGEPI_DOLL", "name": "Togepi Doll", "category": "doll", "sources": ["Frontier"]},
        }
        self.builder = ChecklistBuilder(
            decorations,
            {},
            {},
            lambda species_id: f"Mon{species_id}",
            self.ledger,
            lambda effect: effect(),
        )

    def test_fun_set_needs_one_tent_and_dolls_skip_unobtainable_ones(self) -> None:
        without_tent = self.builder._decoration_goal(537149, "Fun set", ("ornament", "poster"), {33})
        with_tent = self.builder._decoration_goal(537149, "Fun set", ("ornament", "poster"), {33, 32})
        dolls = self.builder._decoration_goal(537151, "Dolls", ("doll",), {101})

        self.assertEqual((without_tent.have, without_tent.total), (1, 2))
        self.assertIn("Red Tent or Blue Tent", without_tent.missing[0])
        self.assertTrue(with_tent.done)
        self.assertTrue(dolls.done)

    def sections(
        self,
        unlocked: frozenset[int] = frozenset(),
        party=(),
        tent_prize=0,
        flags: bytes = bytes(0x200),
    ):
        hill = (7200).to_bytes(4, "little") + (215999).to_bytes(4, "little")
        tents = bytearray(6)
        tents[4:6] = tent_prize.to_bytes(2, "little")
        memory = Memory(
            {
                SAVE_BLOCK_2 + 0x0A: TRAINER_ID.to_bytes(4, "little"),
                SAVE_BLOCK_1 + ROOM_DECORATIONS_OFFSET: bytes(24)
                + bytes((1, 33)) + bytes(DECORATION_INVENTORY_SIZE - 2),
                SAVE_BLOCK_1 + CONTEST_WINNERS_OFFSET: winners_with(
                    slot8=winner(7, 3, 0xFFFF, 0)
                ),
                SAVE_BLOCK_1 + TRAINER_HILL_TIMES_OFFSET: hill + bytes(8),
                SAVE_BLOCK_2 + APPRENTICES_OFFSET: bytes(
                    APPRENTICE_COUNT * APPRENTICE_SIZE
                ),
                SAVE_BLOCK_2 + FRONTIER_OFFSET + FRONTIER_TENT_PRIZES_OFFSET: bytes(tents),
            }
        )
        built = self.builder.sections(
            memory, SAVE_BLOCK_1, SAVE_BLOCK_2, flags, party, unlocked
        )
        return {section.key: section for section in built}

    def test_hill_clear_needs_a_recorded_time_below_the_unset_value(self) -> None:
        built = self.sections()
        details = [row.text for row in built["frontier-side-goals"].actions[0].rows]

        self.assertIn("Trainer Hill · Normal 1/1 · Normal Team Games (10 pts)", details)
        self.assertIn("Trainer Hill · Variety 0/1 · Wide Variety of Opponents (10 pts)", details)
        self.assertIn("Trainer Hill · Unique 0/1 · Unique Challenge (10 pts)", details)
        self.assertEqual(format_hill_time(7200), "2:00.00")

    def test_unlocked_achievements_hide_their_goals(self) -> None:
        built = self.sections(unlocked=frozenset({57276, 57280}))
        side = [row.text for row in built["frontier-side-goals"].rows]
        masters = [row.text for row in built["contest-master"].rows]

        self.assertNotIn("Trainer Hill · Normal 1/1", side)
        self.assertNotIn("Cool Master Rank 1/1", masters)
        self.assertIn("Beauty Master Rank 0/1", masters)

    def test_ready_scarves_are_flagged_from_the_lead_pokemon(self) -> None:
        lead = mon(contest=(255, 10, 10, 10, 10))
        built = self.sections(party=(mon(is_egg=True), lead))
        row = next(
            row for row in built["collection-goals"].rows if row.text.startswith("Rainbow")
        )

        self.assertEqual(row.emphasis, "warning")
        self.assertTrue(row.detail.startswith("1 ready now"))

    def test_a_waiting_tent_prize_is_recorded_as_a_win(self) -> None:
        built = self.sections(tent_prize=5)
        rows = [row.text for row in built["frontier-side-goals"].actions[0].rows]

        self.assertIn("Won — collect the prize from the attendant", rows)
        self.assertTrue(self.ledger.tent_won("slateport"))

    def test_daily_gifts_are_remembered_after_their_flag_resets(self) -> None:
        flag = DAILY_BERRY_GIFTS[0][0]
        self.builder._flag_ids = {flag: 8}
        taken = bytearray(0x200)
        taken[1] = 1

        first = self.sections(flags=bytes(taken))
        later = self.sections()
        count = lambda built: next(
            row.text for row in built["collection-goals"].rows if row.text.startswith("Daily")
        )

        self.assertEqual(count(first), f"Daily berry gifts seen 1/{len(DAILY_BERRY_GIFTS)}")
        self.assertEqual(count(later), f"Daily berry gifts seen 1/{len(DAILY_BERRY_GIFTS)}")

    def test_gift_goal_counts_the_achievement_flags_and_names_the_giver(self) -> None:
        self.builder._flag_ids = {flag: int(FLAG_IDS[flag]) for flag, _, _ in GIFTS}
        received = bytearray(0x200)
        for flag, _, _ in GIFTS[1:]:
            flag_id = self.builder._flag_ids[flag]
            received[flag_id // 8] |= 1 << (flag_id % 8)

        built = self.sections(flags=bytes(received))
        row = next(
            row for row in built["collection-goals"].rows if row.text.startswith("NPC gift")
        )
        details = [row.text for row in built["collection-goals"].actions[0].rows]

        self.assertEqual((row.text, row.detail), ("NPC gift items 26/27", "Miracle Seed"))
        self.assertIn("NPC gift items 26/27 · Gifted Kid (10 pts)", details)
        self.assertIn("Miracle Seed — Petalburg Woods · girl", details)
        self.assertFalse(any(line.startswith("Wailmer Doll") for line in details))


if __name__ == "__main__":
    unittest.main()
