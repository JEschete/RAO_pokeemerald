import json
import random
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import game
import game.assist_writer as assist_writer
from game.assist_writer import (
    AssistProcessMemory,
    AssistRefused,
    AssistUnavailable,
    AssistWriter,
    _discover_split,
)
from game.assists import (
    DAY_WAIT_SECONDS,
    OUTBREAKS,
    AssistController,
    AssistTables,
    age_clock,
    plan_berries,
    pokenews_slot,
    rematch_updates,
)
from game.battle_view import MAIN_IN_BATTLE_ADDRESS, MAIN_IN_BATTLE_MASK
from game.exp_multiplier import (
    DISCOVERY_RETRY_SECONDS,
    ExpMultiplierError,
    ExpMultiplierPending,
)
from game.knowledge import EmeraldKnowledge
from game.memory import (
    FLAGS_OFFSET,
    FLAGS_SIZE,
    REMATCHES_OFFSET,
    REMATCHES_SIZE,
    SAVE_BLOCK_1_POINTER,
    SAVE_BLOCK_2_POINTER,
    TRAINER_FLAG_START,
    VARS_OFFSET,
    VARS_START,
)
from game.overworld import (
    DECORATION_INVENTORY_OFFSET,
    ITEM_POCKET_OFFSET,
    KEY_ITEM_POCKET_OFFSET,
)
from game.rtc_events import (
    BERRY_TREES_OFFSET,
    BERRY_TREES_SIZE,
    LAST_TIME_UPDATE_OFFSET,
    LOCAL_TIME_ADDRESS,
    LOCAL_TIME_OFFSET_OFFSET,
    OUTBREAK_OFFSET,
    OUTBREAK_SIZE,
    POKENEWS_OFFSET,
)
from game.streak_keeper import (
    ACTIVE_FLAGS_OFFSET,
    SETTLE_SECONDS,
    SLOTS,
    STATUS_OFFSET,
    WINDOW_SIZE,
    StreakKeeper,
)

EWRAM_START = 0x02000000
IWRAM_START = 0x03000000
BLOCK_1 = 0x02010000
BLOCK_2 = 0x02020000
PYRAMID_MAP = (25, 44)
POKEEMERALD_ROOT = Path(__file__).resolve().parents[1] / "decomp_reference" / "pokeemerald"
KNOWLEDGE = EmeraldKnowledge.load(
    Path(game.__file__).resolve().parent / "data" / "emerald_knowledge.json"
)
TABLES = AssistTables.from_knowledge(KNOWLEDGE, frozenset({PYRAMID_MAP}))
MAP_IDS = {
    name: (group, number)
    for group, group_name in enumerate(KNOWLEDGE["map_groups"]["group_order"])
    for number, name in enumerate(KNOWLEDGE["map_groups"][group_name])
}
SLOT = {slot.key: slot for slot in SLOTS}
# One run before each Brain, worked out from the decomp's battle and lobby scripts.
SILVER_STREAKS = {
    "tower-singles": 33,
    "dome-singles": 4,
    "palace-singles": 19,
    "arena": 26,
    "factory-singles": 19,
    "pike": 26,
    "pyramid": 14,
}
GOLD_STREAKS = {
    "tower-singles": 68,
    "dome-singles": 9,
    "palace-singles": 40,
    "arena": 54,
    "factory-singles": 40,
    "pike": 138,
    "pyramid": 63,
}
FACILITIES = ("TOWER", "DOME", "PALACE", "ARENA", "FACTORY", "PIKE", "PYRAMID")
FACTORY_RENTS = 0xDF6
PYRAMID_BAG = 0xE2C
# InitPyramidBagItems: one Hyper Potion (21) and one Ether (34).
START_BAG = ((21, 34) + (0,) * 8, (1, 1) + (0,) * 8)


class FlatRam:
    def __init__(self) -> None:
        self.ewram = bytearray(0x40000)
        self.iwram = bytearray(0x8000)
        self.poke(SAVE_BLOCK_1_POINTER, BLOCK_1.to_bytes(4, "little"))
        self.poke(SAVE_BLOCK_2_POINTER, BLOCK_2.to_bytes(4, "little"))
        self.poke(BLOCK_2 + 0x0A, (0xAABBCCDD).to_bytes(4, "little"))

    def _locate(self, address: int, size: int) -> tuple[bytearray, int]:
        for start, buffer in ((EWRAM_START, self.ewram), (IWRAM_START, self.iwram)):
            if start <= address and address + size <= start + len(buffer):
                return buffer, address - start
        raise AssertionError(f"Unmapped read: 0x{address:08X}, {size}")

    def read_memory(self, address: int, size: int) -> bytes:
        buffer, index = self._locate(address, size)
        return bytes(buffer[index : index + size])

    def poke(self, address: int, data: bytes) -> None:
        buffer, index = self._locate(address, len(data))
        buffer[index : index + len(data)] = data


class FakeProcess:
    def __init__(self, ram: FlatRam) -> None:
        self.ram = ram
        self.writes: list[tuple[int, bytes]] = []
        self.closed = False
        self.stale = False
        self.revert = False
        self.write_error: OSError | None = None

    def read_core(self, address: int, size: int) -> bytes:
        if self.stale:
            return b"\xff" * size
        return self.ram.read_memory(address, size)

    def write_core(self, address: int, data: bytes) -> None:
        if self.write_error is not None:
            raise self.write_error
        before = self.ram.read_memory(address, len(data))
        self.writes.append((address, data))
        self.ram.poke(address, data)
        if self.revert:
            self.ram.poke(address, before)

    def close(self) -> None:
        self.closed = True


class Rig:
    def __init__(self, directory: Path | None) -> None:
        self.ram = FlatRam()
        self.process = FakeProcess(self.ram)
        self.now = 100.0
        self.factory_calls = 0
        self.writer = AssistWriter(self._factory, clock=lambda: self.now)
        self.controller = AssistController(
            TABLES, directory, self.writer, clock=lambda: self.now
        )

    def _factory(self, memory):
        self.factory_calls += 1
        return self.process

    def tick(self, seconds: float = 1.0) -> None:
        self.now += seconds
        self.controller.capture(self.ram)

    def set_flag(self, name: str) -> None:
        self.set_flag_id(TABLES.flag_ids[name])

    def set_flag_id(self, flag_id: int) -> None:
        address = BLOCK_1 + FLAGS_OFFSET + flag_id // 8
        self.ram.poke(address, bytes((self.ram.read_memory(address, 1)[0] | 1 << flag_id % 8,)))

    def var_address(self, name: str) -> int:
        return BLOCK_1 + VARS_OFFSET + (TABLES.variable_ids[name] - VARS_START) * 2

    def set_var(self, name: str, value: int) -> None:
        self.ram.poke(self.var_address(name), value.to_bytes(2, "little"))

    def var(self, name: str) -> int:
        return int.from_bytes(self.ram.read_memory(self.var_address(name), 2), "little")

    def set_battle(self, active: bool) -> None:
        self.ram.poke(MAIN_IN_BATTLE_ADDRESS, bytes((MAIN_IN_BATTLE_MASK if active else 0,)))

    def put_item(self, pocket: int, slot: int, item_id: int) -> None:
        self.ram.poke(
            BLOCK_1 + pocket + slot * 4, item_id.to_bytes(2, "little") + b"\x01\x00"
        )

    def sections(self):
        flags = self.ram.read_memory(BLOCK_1 + FLAGS_OFFSET, FLAGS_SIZE)
        rematches = self.ram.read_memory(BLOCK_1 + REMATCHES_OFFSET, REMATCHES_SIZE)
        return self.controller.sections(self.ram, BLOCK_1, BLOCK_2, flags, rematches)

    def detail(self, section: int, row: int) -> str:
        return self.sections()[section].rows[row].detail

    def poke_streak(self, offset: int, value: int) -> None:
        self.ram.poke(BLOCK_2 + offset, value.to_bytes(2, "little"))

    def set_active_flags(self, flags: int) -> None:
        self.ram.poke(BLOCK_2 + ACTIVE_FLAGS_OFFSET, flags.to_bytes(4, "little"))

    def active_flags(self) -> int:
        return int.from_bytes(self.ram.read_memory(BLOCK_2 + ACTIVE_FLAGS_OFFSET, 4), "little")


FIELD, DAY, CLOCK, BERRIES, REMATCH, SOOT = 1, 0, 1, 2, 3, 4
TV, LILYCOVE, OUTBREAK = 2, 2, 4
OFFSET_CLOCK = BLOCK_2 + LOCAL_TIME_OFFSET_OFFSET
BERRY_CLOCK = BLOCK_2 + LAST_TIME_UPDATE_OFFSET


def clock(days: int, hours: int = 0, minutes: int = 0, seconds: int = 0) -> bytes:
    return days.to_bytes(2, "little", signed=True) + bytes((hours, minutes, seconds)) + bytes(3)


def trees(*entries: tuple[int, int, int]) -> bytes:
    data = bytearray(BERRY_TREES_SIZE)
    for index, (berry, stage, remaining) in enumerate(entries):
        data[index * 8 : index * 8 + 4] = bytes((berry, stage)) + remaining.to_bytes(2, "little")
    return bytes(data)


def window(status: int = 0, flags: int = 0, values: dict[int, int] | None = None) -> bytes:
    data = bytearray(WINDOW_SIZE)
    data[0] = status
    start = ACTIVE_FLAGS_OFFSET - STATUS_OFFSET
    data[start : start + 4] = flags.to_bytes(4, "little")
    for offset, value in (values or {}).items():
        data[offset - STATUS_OFFSET : offset - STATUS_OFFSET + 2] = value.to_bytes(2, "little")
    return bytes(data)


class BerryPlanTests(unittest.TestCase):
    hours = TABLES.berry_stage_hours

    def test_growing_tree_is_ripened_exactly(self) -> None:
        plan = plan_berries(trees((1, 2, 100)), self.hours)

        self.assertEqual((plan.minutes, plan.ripening, plan.growing), (100 + 2 * 3 * 60, 1, 1))

    def test_ripe_tree_caps_the_age_below_its_lapse(self) -> None:
        plan = plan_berries(trees((1, 5, 30), (1, 2, 100)), self.hours)

        self.assertEqual(plan.minutes, 0)
        self.assertIn("Harvest", plan.reason)

    def test_slow_tree_is_left_behind_instead_of_lapsing_a_fast_one(self) -> None:
        plan = plan_berries(trees((1, 4, 10), (36, 1, 1440)), self.hours)

        self.assertEqual((plan.ripening, plan.growing), (1, 2))
        self.assertLess(plan.minutes, 10 + 4 * 3 * 60)
        self.assertGreaterEqual(plan.minutes, 10)

    def test_a_ripe_tree_with_time_left_does_not_block_a_growing_one(self) -> None:
        plan = plan_berries(trees((1, 5, 2000), (1, 2, 100)), self.hours)

        self.assertEqual((plan.minutes, plan.ripe), (460, 1))

    def test_stopped_trees_are_ignored(self) -> None:
        plan = plan_berries(trees((1, 0x82, 100)), self.hours)

        self.assertEqual(plan.minutes, 0)
        self.assertIn("No berry trees", plan.reason)

    def test_wrong_length_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            plan_berries(b"\x00" * 8, self.hours)


class AgeClockTests(unittest.TestCase):
    def test_borrows_across_hours_and_days(self) -> None:
        raw = (10).to_bytes(2, "little") + bytes((2, 30, 33)) + bytes(3)

        aged = age_clock(raw, 200)

        self.assertEqual(aged, (9).to_bytes(2, "little") + bytes((23, 10, 33)))

    def test_a_clock_ahead_of_the_game_winds_back_from_the_game_time(self) -> None:
        local = ((89 * 24 + 17) * 60 + 50) * 60

        aged = age_clock(clock(100, 16, 27, 59), 460, local)

        self.assertEqual(aged, clock(89, 10, 10)[:5])

    def test_refuses_to_go_before_the_epoch(self) -> None:
        raw = (0).to_bytes(2, "little") + bytes((0, 30, 0)) + bytes(3)

        with self.assertRaises(AssistRefused):
            age_clock(raw, 31)

    def test_rejects_impossible_clock_values(self) -> None:
        with self.assertRaises(ValueError):
            age_clock((1).to_bytes(2, "little") + bytes((99, 0, 0)) + bytes(3), 1)


class PokeNewsTests(unittest.TestCase):
    def test_a_kind_reuses_its_slot_before_taking_an_empty_one(self) -> None:
        news = bytearray(64)
        news[0:4] = bytes((1, 1, 2, 0))
        news[8:12] = bytes((3, 1, 2, 0))

        self.assertEqual(pokenews_slot(bytes(news), 3), 2)
        self.assertEqual(pokenews_slot(bytes(news), 4), 1)
        self.assertIsNone(pokenews_slot(bytes((1, 0, 0, 0)) * 16, 4))

    def test_outbreak_table_matches_the_decomp(self) -> None:
        source = (POKEEMERALD_ROOT / "src" / "tv.c").read_text(encoding="utf-8")
        table = source.split("sPokeOutbreakSpeciesList[] = {", 1)[1].split("};", 1)[0]
        entries = re.findall(
            r"\.species = (\w+),\s*\.moves = \{([^}]*)\},\s*\.level = (\d+),"
            r"\s*\.location = MAP_NUM\(MAP_(\w+)\)",
            table,
        )

        decomp = [
            (species, tuple(move.strip() for move in moves.split(",")), int(level), route.capitalize())
            for species, moves, level, route in entries
        ]
        self.assertEqual(decomp, list(OUTBREAKS))
        self.assertEqual(len(TABLES.outbreaks), len(OUTBREAKS))


class RematchUpdateTests(unittest.TestCase):
    entries = [[10, 11, 12, 0, 0], [20, 21, 22, 23, 24], [30, 31, 32, 33, 34], [40, 41, 42, 43, 44]]

    def updates(self, fought: set[int], current: bytes = bytes(4), wally_open: bool = True):
        return rematch_updates(current, self.entries, 3, 1, wally_open, fought.__contains__)

    def test_unfought_first_trainer_is_skipped(self) -> None:
        self.assertNotIn(0, self.updates({20, 30}))

    def test_value_is_the_first_unfought_stage(self) -> None:
        self.assertEqual(self.updates({10, 11})[0], 2)

    def test_empty_stage_slot_ends_the_chain(self) -> None:
        self.assertEqual(self.updates({10, 11, 12})[0], 3)

    def test_fully_fought_chain_rematches_its_last_team(self) -> None:
        self.assertEqual(self.updates({30, 31, 32, 33, 34})[2], 5)

    def test_existing_rematch_and_closed_wally_slot_are_skipped(self) -> None:
        self.assertNotIn(0, self.updates({10}, current=bytes((1, 0, 0, 0))))
        self.assertNotIn(1, self.updates({20}, wally_open=False))
        self.assertIn(1, self.updates({20}, wally_open=True))

    def test_indexes_from_the_elite_four_onward_are_never_touched(self) -> None:
        self.assertNotIn(3, self.updates({40}))


class StreakKeeperTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.keeper = StreakKeeper(self.directory)
        self.keeper.select_playthrough(1)

    def active(self, now: float, streak: int = 7) -> None:
        self.assertEqual(self.keeper.observe(now, window(flags=1, values={0xCE0: streak})), [])

    def test_loss_restores_only_the_flag_after_the_delay(self) -> None:
        self.active(0.0)
        lost = window(values={0xCE0: 7})

        self.assertEqual(self.keeper.observe(1.0, lost), [])
        plans = self.keeper.observe(2.6, lost)

        self.assertEqual(len(plans), 1)
        plan = plans[0]
        self.assertEqual((plan.key, plan.streak, plan.rents, plan.flag_bit), ("tower-singles/0", None, None, 0))

    def test_retiring_restores_the_zeroed_streak(self) -> None:
        self.active(0.0)
        retired = window()

        self.keeper.observe(1.0, retired)
        plan = self.keeper.observe(2.6, retired)[0]

        self.assertEqual((plan.streak, plan.streak_offset), (7, 0xCE0))

    def test_best_streak_is_banked_and_persisted(self) -> None:
        self.active(0.0, 4)
        self.active(1.0, 9)
        self.active(2.0, 6)

        saved = json.loads((self.directory / "streak-bank-00000001.json").read_text())

        self.assertEqual(saved["slots"], {"tower-singles/0": {"rents": 0, "streak": 9}})

    def test_bank_survives_a_restart_and_stays_per_playthrough(self) -> None:
        self.active(0.0)

        again = StreakKeeper(self.directory)
        again.select_playthrough(1)
        other = StreakKeeper(self.directory)
        other.select_playthrough(2)

        self.assertEqual([view.banked for view in again.views()], [7])
        self.assertEqual(other.views(), [])

    def test_corrupt_bank_file_is_ignored(self) -> None:
        (self.directory / "streak-bank-00000003.json").write_text("{not json")
        keeper = StreakKeeper(self.directory)

        keeper.select_playthrough(3)

        self.assertEqual(keeper.views(), [])

    def test_a_streak_that_was_never_active_this_session_is_not_restored(self) -> None:
        self.active(0.0)
        fresh = StreakKeeper(self.directory)
        fresh.select_playthrough(1)
        retired = window()

        fresh.observe(0.0, retired)

        self.assertEqual(fresh.observe(5.0, retired), [])

    def test_busy_lobby_or_status_blocks_and_resets_the_delay(self) -> None:
        self.active(0.0)
        lost = window(values={0xCE0: 7})

        self.assertEqual(self.keeper.observe(1.0, window(status=1, values={0xCE0: 7})), [])
        self.assertEqual(self.keeper.observe(3.0, lost, restorable=lambda: False), [])
        self.assertEqual(self.keeper.observe(4.0, lost), [])
        self.assertEqual(len(self.keeper.observe(5.6, lost)), 1)

    def test_finished_facility_is_never_restored(self) -> None:
        self.active(0.0)
        lost = window(values={0xCE0: 7})

        self.keeper.observe(1.0, lost)
        self.assertEqual(self.keeper.observe(3.0, lost, facility_done=lambda f: f == "Tower"), [])
        self.assertEqual(self.keeper.observe(9.0, lost), [])

    def test_a_lower_streak_only_replaces_the_bank_once_it_settles(self) -> None:
        self.active(0.0, 7)
        self.active(1.0, 5)
        self.assertEqual(self.keeper.views()[0].banked, 7)

        self.active(1.0 + SETTLE_SECONDS + 0.1, 5)

        self.assertEqual(self.keeper.views()[0].banked, 5)

    def test_open_level_uses_the_next_flag_and_streak_slot(self) -> None:
        self.keeper.observe(0.0, window(flags=2, values={0xCE2: 3}))

        view = self.keeper.views()[0]

        self.assertEqual((view.label, view.banked, view.active), ("Battle Tower singles · Open", 3, True))

    def test_factory_rents_are_restored_with_the_streak(self) -> None:
        factory = next(slot for slot in SLOTS if slot.key == "factory-singles")
        bit = 1 << factory.active_bit
        self.keeper.observe(0.0, window(flags=bit, values={factory.streak_offset: 5, factory.rents_offset: 12}))
        lost = window(values={factory.streak_offset: 5})

        self.keeper.observe(1.0, lost)
        plan = self.keeper.observe(2.6, lost)[0]

        self.assertEqual((plan.streak, plan.rents, plan.rents_offset, plan.flag_bit), (None, 12, factory.rents_offset, factory.active_bit))

    def test_forget_clears_the_bank_and_the_file(self) -> None:
        self.active(0.0)

        self.keeper.forget()

        self.assertEqual(self.keeper.views(), [])
        saved = json.loads((self.directory / "streak-bank-00000001.json").read_text())
        self.assertEqual(saved["slots"], {})

    def test_wrong_window_size_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.keeper.observe(0.0, b"\x00")


class AssistWriterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.rig = Rig(None)
        self.address = BLOCK_1 + 0x100
        self.writer = self.rig.writer

    def write(self, data: bytes = b"\x01\x02") -> None:
        self.writer.write(self.rig.ram, self.address, data)

    def test_verified_write_lands_in_ram(self) -> None:
        self.write()

        self.assertEqual(self.rig.ram.read_memory(self.address, 2), b"\x01\x02")
        self.assertEqual(self.rig.process.writes, [(self.address, b"\x01\x02")])

    def test_battle_blocks_the_write(self) -> None:
        self.rig.set_battle(True)

        with self.assertRaises(AssistRefused):
            self.write()
        self.assertEqual(self.rig.process.writes, [])

    def test_stale_process_mapping_is_refused_and_eventually_dropped(self) -> None:
        self.rig.process.stale = True

        for _ in range(3):
            with self.assertRaises(AssistRefused):
                self.write()

        self.assertFalse(self.writer.connected)
        self.assertEqual(self.rig.process.writes, [])

    def test_target_that_differs_between_channels_is_refused(self) -> None:
        original = self.rig.process.read_core
        self.rig.process.read_core = lambda address, size: (
            b"\x99" * size if address == self.address else original(address, size)
        )

        with self.assertRaises(AssistRefused):
            self.write()
        self.assertEqual(self.rig.process.writes, [])

    def test_value_the_game_rewrites_immediately_is_reported(self) -> None:
        self.rig.process.revert = True

        with self.assertRaisesRegex(AssistRefused, "overwrote"):
            self.write()

    def test_failed_discovery_backs_off_then_retries(self) -> None:
        rig = Rig(None)

        def failing(memory):
            rig.factory_calls += 1
            raise ExpMultiplierError("no process")

        rig.writer._process_factory = failing
        for _ in range(2):
            with self.assertRaises(AssistUnavailable):
                rig.writer.write(rig.ram, self.address, b"\x01")
        self.assertEqual(rig.factory_calls, 1)

        rig.now += DISCOVERY_RETRY_SECONDS + 0.1
        with self.assertRaises(AssistUnavailable):
            rig.writer.write(rig.ram, self.address, b"\x01")
        self.assertEqual(rig.factory_calls, 2)

    def test_pending_discovery_is_a_refusal_not_an_outage(self) -> None:
        def pending(memory):
            raise ExpMultiplierPending("RetroArch is still loading")

        self.writer._process_factory = pending

        with self.assertRaises(AssistRefused):
            self.write()

    def test_os_error_while_writing_drops_the_connection(self) -> None:
        self.rig.process.write_error = OSError("denied")

        with self.assertRaises(AssistUnavailable):
            self.write()

        self.assertTrue(self.rig.process.closed)
        self.assertFalse(self.writer.connected)


class FakeAddressSpace:
    """Stands in for the RetroArch process: regions read from live RAM or a frozen copy."""

    def __init__(self) -> None:
        self.regions: list[tuple[int, int, bytes | None, bytearray | None, int]] = []
        self.writes: list[tuple[int, bytes]] = []

    def add_live(self, base: int, size: int, buffer: bytearray, start: int) -> None:
        self.regions.append((base, size, None, buffer, start))

    def add_copy(self, base: int, size: int, image: bytes, start: int) -> None:
        self.regions.append((base, size, image, None, start))

    def read(self, handle: int, address: int, size: int) -> bytes:
        for base, length, image, buffer, start in self.regions:
            if base <= address and address + size <= base + length:
                content = image if buffer is None else bytes(buffer)
                padded = bytes(start) + content + bytes(length - start - len(content))
                return padded[address - base : address - base + size]
        raise OSError("unmapped")

    def write(self, handle: int, address: int, data: bytes) -> None:
        self.writes.append((address, data))

    def private_regions(self, handle: int) -> list[tuple[int, int]]:
        return [(base, size) for base, size, *_rest in self.regions]


@unittest.skipUnless(sys.platform == "win32", "process memory is Windows-only")
class SplitLayoutTests(unittest.TestCase):
    EWRAM_BASE = 0x10000040
    IWRAM_BASE = 0x200000C0

    def setUp(self) -> None:
        rng = random.Random(1)
        self.ram = FlatRam()
        self.ram.ewram[:] = rng.randbytes(len(self.ram.ewram))
        self.ram.iwram[:] = rng.randbytes(len(self.ram.iwram))
        self.space = FakeAddressSpace()
        self.space.add_live(0x10000000, 0x50000 + 0x1000, self.ram.ewram, 0x40)
        self.space.add_live(0x20000000, 0x9000, self.ram.iwram, 0xC0)
        for name, replacement in (
            ("_read_process", self.space.read),
            ("_write_process", self.space.write),
            ("_private_regions", self.space.private_regions),
            ("_retroarch_processes", lambda: ((7, "retroarch.exe"),)),
            ("_open_process", lambda process_id: 99),
            ("_close_handle", lambda handle: None),
        ):
            patcher = mock.patch.object(assist_writer, name, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    def discover(self) -> AssistProcessMemory:
        return _discover_split(AssistProcessMemory, self.ram)

    def test_separate_work_ram_allocations_are_located(self) -> None:
        process = self.discover()

        self.assertEqual(process._base_address, self.EWRAM_BASE)
        self.assertEqual(process._iwram_address, self.IWRAM_BASE)
        self.assertEqual(process.read_core(BLOCK_1, 8), self.ram.read_memory(BLOCK_1, 8))
        self.assertEqual(
            process.read_core(IWRAM_START + 0x1230, 4),
            self.ram.read_memory(IWRAM_START + 0x1230, 4),
        )

    def test_writes_are_translated_per_work_ram(self) -> None:
        process = self.discover()

        process.write_core(BLOCK_1 + 0x10, b"\x01\x02")
        process.write_core(IWRAM_START + 0x20, b"\x03")

        self.assertEqual(
            self.space.writes,
            [
                (self.EWRAM_BASE + (BLOCK_1 - EWRAM_START) + 0x10, b"\x01\x02"),
                (self.IWRAM_BASE + 0x20, b"\x03"),
            ],
        )
        with self.assertRaises(ValueError):
            process.read_core(0x04000000, 4)

    def test_frozen_copy_of_the_ram_is_not_mistaken_for_it(self) -> None:
        stale = bytearray(self.ram.ewram)
        for offset in range(0x7000, 0x40000, 0x2000):
            stale[offset : offset + 64] = bytes(64)
        self.space.add_copy(0x30000000, 0x50000, bytes(stale), 0)

        self.assertEqual(self.discover()._base_address, self.EWRAM_BASE)

    def test_two_live_mappings_are_ambiguous(self) -> None:
        self.space.add_live(0x30000000, 0x50000, self.ram.ewram, 0)

        with self.assertRaisesRegex(ExpMultiplierError, "Ambiguous"):
            self.discover()

    def test_ram_that_is_not_in_the_process_is_a_mismatch(self) -> None:
        self.space.regions.clear()
        self.space.add_copy(0x30000000, 0x50000, bytes(0x40000), 0)

        with self.assertRaisesRegex(ExpMultiplierError, "does not match"):
            self.discover()

    def test_quiet_ram_is_pending(self) -> None:
        self.ram.ewram[:] = bytes(len(self.ram.ewram))

        with self.assertRaises(ExpMultiplierPending):
            self.discover()

    def test_split_search_only_runs_when_the_single_block_search_fails(self) -> None:
        sentinel = object()
        with mock.patch.object(
            assist_writer.Win32ProcessMemory,
            "discover",
            side_effect=ExpMultiplierError("does not match"),
        ), mock.patch.object(assist_writer, "_discover_split", return_value=sentinel):
            self.assertIs(AssistProcessMemory.discover(self.ram), sentinel)

        with mock.patch.object(
            assist_writer.Win32ProcessMemory,
            "discover",
            side_effect=ExpMultiplierError("does not match"),
        ), mock.patch.object(
            assist_writer,
            "_discover_split",
            side_effect=ExpMultiplierError("something else"),
        ):
            with self.assertRaisesRegex(ExpMultiplierError, "does not match"):
                AssistProcessMemory.discover(self.ram)

        with mock.patch.object(
            assist_writer.Win32ProcessMemory,
            "discover",
            side_effect=ExpMultiplierPending("not ready"),
        ), mock.patch.object(assist_writer, "_discover_split") as split:
            with self.assertRaises(ExpMultiplierPending):
                AssistProcessMemory.discover(self.ram)
            split.assert_not_called()


class AssistControllerTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.rig = Rig(Path(directory.name))

    def test_day_roll_rewinds_the_counter_and_confirms_the_reset(self) -> None:
        rig = self.rig
        rig.set_flag("FLAG_SYS_CLOCK_SET")
        rig.set_var("VAR_DAYS", 5)

        rig.controller.request("day")
        rig.tick()

        self.assertEqual(rig.var("VAR_DAYS"), 4)
        rig.set_var("VAR_DAYS", 5)
        rig.tick()
        self.assertIn("Daily reset ran", rig.detail(FIELD, DAY))

    def test_day_roll_reports_when_the_game_never_ticks(self) -> None:
        rig = self.rig
        rig.set_flag("FLAG_SYS_CLOCK_SET")
        rig.set_var("VAR_DAYS", 5)

        rig.controller.request("day")
        rig.tick()
        rig.tick(DAY_WAIT_SECONDS + 1)

        self.assertIn("No daily reset yet", rig.detail(FIELD, DAY))

    def set_game_clock(self, local: bytes, days: int, berry: bytes) -> None:
        rig = self.rig
        rig.set_flag("FLAG_SYS_CLOCK_SET")
        rig.set_var("VAR_DAYS", days)
        rig.ram.poke(LOCAL_TIME_ADDRESS, local)
        rig.ram.poke(OFFSET_CLOCK, clock(9740, seconds=40))
        rig.ram.poke(BERRY_CLOCK, berry)

    def clocks(self) -> tuple[bytes, bytes]:
        read = self.rig.ram.read_memory
        return read(OFFSET_CLOCK, 8), read(BERRY_CLOCK, 8)

    def test_day_roll_steps_below_the_game_day_when_the_counter_ran_ahead(self) -> None:
        rig = self.rig
        self.set_game_clock(clock(89, 17, 50), 90, clock(100, 16, 27, 59))
        self.assertEqual(rig.sections()[FIELD].rows[DAY].emphasis, "warning")

        rig.controller.request("day")
        rig.tick()

        self.assertEqual(rig.var("VAR_DAYS"), 88)

    def test_day_advance_moves_the_game_clock_and_keeps_berry_growth(self) -> None:
        rig = self.rig
        self.set_game_clock(clock(89, 17, 50), 89, clock(89, 17, 45, 30))

        rig.controller.request("advance")
        rig.tick()

        self.assertEqual(self.clocks(), (clock(9739, seconds=40), clock(90, 17, 45, 30)))
        self.assertEqual(rig.var("VAR_DAYS"), 89)
        row = rig.sections()[FIELD].rows[CLOCK]
        self.assertEqual(row.text, "Game clock · day 90 · 17:50")
        self.assertIn("Game clock moved to day 90", row.detail)

        rig.ram.poke(LOCAL_TIME_ADDRESS, clock(90, 17, 50, 5))
        rig.set_var("VAR_DAYS", 90)
        rig.tick()

        self.assertIn("Daily reset ran · day counter 90", rig.detail(FIELD, CLOCK))

    def test_day_advance_unsticks_clocks_that_ran_ahead_of_the_game(self) -> None:
        rig = self.rig
        self.set_game_clock(clock(89, 17, 50), 90, clock(100, 16, 27, 59))
        self.assertIn("Berry trees paused until day 100 · 16:27", rig.detail(FIELD, CLOCK))

        rig.controller.request("advance")
        rig.tick()

        self.assertEqual(rig.var("VAR_DAYS"), 89)
        self.assertEqual(self.clocks(), (clock(9739, seconds=40), clock(90, 17, 50)))
        field = rig.sections()[FIELD]
        self.assertEqual(field.rows[DAY].emphasis, "")
        self.assertNotIn("paused", field.rows[CLOCK].detail)

    def test_stacked_day_advances_count_down_the_pacifidlog_tm(self) -> None:
        rig = self.rig
        self.set_game_clock(clock(89, 17, 50), 89, clock(89, 17, 45))
        rig.set_flag("FLAG_RECEIVED_FANCLUB_TM_THIS_WEEK")
        rig.set_var("VAR_PACIFIDLOG_TM_RECEIVED_DAY", 100)
        self.assertIn("Pacifidlog TM in 18 days", rig.detail(FIELD, CLOCK))

        for _ in range(18):
            rig.controller.request("advance")
            rig.tick()

        self.assertEqual(self.clocks(), (clock(9722, seconds=40), clock(107, 17, 45)))
        self.assertEqual(rig.var("VAR_DAYS"), 89)
        self.assertIn("Pacifidlog TM ready", rig.detail(FIELD, CLOCK))

    def test_day_advance_puts_earlier_writes_back_when_a_later_one_fails(self) -> None:
        rig = self.rig
        self.set_game_clock(clock(89, 17, 50), 90, clock(100, 16, 27, 59))
        write_core = rig.process.write_core

        def overwritten(address: int, data: bytes) -> None:
            before = rig.ram.read_memory(address, len(data))
            write_core(address, data)
            if address == OFFSET_CLOCK:
                rig.ram.poke(address, before)

        with mock.patch.object(rig.process, "write_core", side_effect=overwritten):
            rig.controller.request("advance")
            rig.tick()

        self.assertEqual(self.clocks(), (clock(9740, seconds=40), clock(100, 16, 27, 59)))
        self.assertEqual(rig.var("VAR_DAYS"), 90)
        days = rig.var_address("VAR_DAYS")
        self.assertEqual(
            [address for address, _ in rig.process.writes],
            [BERRY_CLOCK, days, OFFSET_CLOCK, days, BERRY_CLOCK],
        )
        row = rig.sections()[FIELD].rows[CLOCK]
        self.assertEqual(row.text, "Game clock · day 89 · 17:50")
        self.assertIn("overwrote", row.detail)

    def test_day_advance_follows_save_blocks_that_move_mid_write(self) -> None:
        rig = self.rig
        self.set_game_clock(clock(89, 17, 50), 89, clock(89, 17, 45, 30))
        write_core = rig.process.write_core
        shift = 0x40

        def warp(address: int, data: bytes) -> None:
            write_core(address, data)
            if len(rig.process.writes) > 1:
                return
            # MoveSaveBlocks_ResetHeap copies both blocks by one shift.
            for pointer, block, size in (
                (SAVE_BLOCK_1_POINTER, BLOCK_1, 0x4000),
                (SAVE_BLOCK_2_POINTER, BLOCK_2, 0x1000),
            ):
                rig.ram.poke(block + shift, rig.ram.read_memory(block, size))
                rig.ram.poke(pointer, (block + shift).to_bytes(4, "little"))

        with mock.patch.object(rig.process, "write_core", side_effect=warp):
            rig.controller.request("advance")
            rig.tick()

        self.assertEqual(
            [address for address, _ in rig.process.writes], [BERRY_CLOCK, BERRY_CLOCK + shift]
        )
        read = rig.ram.read_memory
        self.assertEqual(read(OFFSET_CLOCK + shift, 8), clock(9740, seconds=40))
        self.assertEqual(read(BERRY_CLOCK + shift, 8), clock(89, 17, 45, 30))
        self.assertIn("press again", rig.detail(FIELD, CLOCK))

    def test_day_advance_guards(self) -> None:
        rig = self.rig
        rig.ram.poke(LOCAL_TIME_ADDRESS, clock(89, 17, 50))
        rig.controller.request("advance")
        rig.tick()
        self.assertIn("Set the in-game clock first", rig.detail(FIELD, CLOCK))

        rig.set_flag("FLAG_SYS_CLOCK_SET")
        rig.ram.poke(LOCAL_TIME_ADDRESS, bytes(8))
        rig.controller.request("advance")
        rig.tick()
        row = rig.sections()[FIELD].rows[CLOCK]
        self.assertEqual(row.text, "Game clock · not read yet")
        self.assertIn("not read its clock", row.detail)
        self.assertEqual(rig.process.writes, [])

    def test_day_roll_guards(self) -> None:
        rig = self.rig
        rig.set_var("VAR_DAYS", 5)
        rig.controller.request("day")
        rig.tick()
        self.assertIn("clock", rig.detail(FIELD, DAY))

        rig.set_flag("FLAG_SYS_CLOCK_SET")
        rig.set_var("VAR_DAYS", 0)
        rig.controller.request("day")
        rig.tick()
        self.assertIn("already due", rig.detail(FIELD, DAY))

        rig.set_var("VAR_DAYS", 5)
        rig.set_battle(True)
        rig.controller.request("day")
        rig.tick()
        self.assertIn("battle", rig.detail(FIELD, DAY))
        self.assertEqual(rig.process.writes, [])

    def test_berry_aging_winds_the_clock_back_and_keeps_seconds(self) -> None:
        rig = self.rig
        rig.set_flag("FLAG_SYS_CLOCK_SET")
        rig.ram.poke(BLOCK_1 + BERRY_TREES_OFFSET, trees((1, 2, 100)))
        clock = (10).to_bytes(2, "little") + bytes((2, 30, 33)) + bytes(3)
        rig.ram.poke(BLOCK_2 + LAST_TIME_UPDATE_OFFSET, clock)

        rig.controller.request("berries")
        rig.tick()

        stored = rig.ram.read_memory(BLOCK_2 + LAST_TIME_UPDATE_OFFSET, 8)
        self.assertEqual(stored, (9).to_bytes(2, "little") + bytes((18, 50, 33)) + bytes(3))
        self.assertIn("Aged 460 min", rig.detail(FIELD, BERRIES))

    def test_berry_aging_refuses_when_nothing_grows(self) -> None:
        rig = self.rig
        rig.set_flag("FLAG_SYS_CLOCK_SET")

        rig.controller.request("berries")
        rig.tick()

        self.assertIn("No berry trees", rig.detail(FIELD, BERRIES))
        self.assertEqual(rig.process.writes, [])

    def test_rematch_charger_flags_only_fought_trainers(self) -> None:
        rig = self.rig
        first = TABLES.rematch_entries[0][0]
        rig.set_flag_id(TRAINER_FLAG_START + first)

        rig.controller.request("rematch")
        rig.tick()

        stored = rig.ram.read_memory(BLOCK_1 + REMATCHES_OFFSET, REMATCHES_SIZE)
        self.assertEqual(stored[0], 1)
        self.assertEqual(sum(1 for value in stored if value), 1)
        rig.controller.request("rematch")
        rig.tick()
        self.assertIn("No fought trainer", rig.detail(FIELD, REMATCH))

    def test_soot_is_topped_up_to_the_shortfall_and_capped(self) -> None:
        rig = self.rig
        rig.put_item(KEY_ITEM_POCKET_OFFSET, 29, TABLES.soot_sack)

        rig.controller.request("soot")
        rig.tick()

        self.assertEqual(rig.var("VAR_ASH_GATHER_COUNT"), 9999)
        self.assertIn("top up again", rig.detail(FIELD, SOOT))

    def test_soot_counts_flutes_in_late_bag_slots_and_owned_decorations(self) -> None:
        rig = self.rig
        rig.put_item(KEY_ITEM_POCKET_OFFSET, 0, TABLES.soot_sack)
        for slot, flute in enumerate(TABLES.soot_flutes, start=25):
            rig.put_item(ITEM_POCKET_OFFSET, slot % 30, flute)
        chair = next(iter(TABLES.soot_decorations))
        rig.ram.poke(BLOCK_1 + DECORATION_INVENTORY_OFFSET + 40, bytes((chair,)))

        rig.controller.request("soot")
        rig.tick()

        desk_price = max(TABLES.soot_decorations.values())
        chair_price = min(TABLES.soot_decorations.values())
        self.assertEqual(rig.var("VAR_ASH_GATHER_COUNT"), desk_price)
        self.assertNotEqual(desk_price, chair_price)
        rig.controller.request("soot")
        rig.tick()
        self.assertIn("Already holding", rig.detail(FIELD, SOOT))

    def test_soot_requires_the_sack(self) -> None:
        rig = self.rig

        rig.controller.request("soot")
        rig.tick()

        self.assertIn("Soot Sack", rig.detail(FIELD, SOOT))
        self.assertEqual(rig.process.writes, [])

    def test_news_button_turns_the_event_on_in_its_game_slot(self) -> None:
        rig = self.rig
        rig.ram.poke(BLOCK_1 + POKENEWS_OFFSET, bytes((1, 1, 2, 0, 3, 1, 2, 0)))
        self.assertEqual(rig.sections()[TV].rows[LILYCOVE].text, "Lilycove sale · in 2 days")

        rig.controller.request("news_lilycove")
        rig.tick()

        self.assertEqual(rig.process.writes, [(BLOCK_1 + POKENEWS_OFFSET + 4, bytes((3, 2, 0, 0)))])
        row = rig.sections()[TV].rows[LILYCOVE]
        self.assertEqual(row.text, "Lilycove sale · on")
        self.assertIn("next daily reset", row.detail)
        self.assertIn("5F", row.detail)
        rig.controller.request("news_lilycove")
        rig.tick()
        self.assertIn("already on", rig.detail(TV, LILYCOVE))
        self.assertEqual(len(rig.process.writes), 1)

    def test_outbreak_button_writes_the_tv_block_and_cycles(self) -> None:
        rig = self.rig
        address = BLOCK_1 + OUTBREAK_OFFSET

        rig.controller.request("outbreak")
        rig.tick()

        seedot = bytes.fromhex("2a01 1100 0300 0000 7500 6a00 4900 0000 0032 0200")
        self.assertEqual(rig.ram.read_memory(address, OUTBREAK_SIZE), seedot)
        tv = rig.sections()[TV]
        self.assertEqual(tv.rows[OUTBREAK].text, "Mass outbreak · Seedot · Route 102 · 2 days left")
        self.assertEqual(tv.actions[-1].label, "Outbreak: Nuzleaf · Route 114")
        for _ in OUTBREAKS:
            rig.controller.request("outbreak")
            rig.tick()
        self.assertEqual(rig.ram.read_memory(address, OUTBREAK_SIZE), seedot)

    def test_pyramid_light_is_pinned_only_inside_the_pyramid(self) -> None:
        rig = self.rig
        rig.controller.toggle("pyramid")
        radius = BLOCK_2 + 0xE68
        rig.ram.poke(radius, bytes((40,)))

        rig.ram.poke(BLOCK_1 + 4, bytes((1, 2)))
        rig.tick()
        self.assertEqual(rig.ram.read_memory(radius, 1), b"\x28")

        rig.ram.poke(BLOCK_1 + 4, bytes(PYRAMID_MAP))
        rig.tick()
        self.assertEqual(rig.ram.read_memory(radius, 1), b"\x78")
        writes = len(rig.process.writes)
        rig.tick()
        self.assertEqual(len(rig.process.writes), writes)

    def test_keeper_restores_a_lost_streak_and_a_retired_one_in_order(self) -> None:
        rig = self.rig
        rig.controller.toggle("keeper")
        rig.poke_streak(0xCE0, 7)
        rig.set_active_flags(1)
        rig.tick()

        rig.set_active_flags(0)
        rig.tick()
        rig.tick(2.0)

        self.assertEqual(rig.active_flags(), 1)
        self.assertEqual([address for address, _ in rig.process.writes], [BLOCK_2 + ACTIVE_FLAGS_OFFSET])

        rig.process.writes.clear()
        rig.poke_streak(0xCE0, 0)
        rig.set_active_flags(0)
        rig.tick()
        rig.tick(2.0)

        self.assertEqual(
            [address for address, _ in rig.process.writes],
            [BLOCK_2 + 0xCE0, BLOCK_2 + ACTIVE_FLAGS_OFFSET],
        )
        self.assertEqual(rig.ram.read_memory(BLOCK_2 + 0xCE0, 2), (7).to_bytes(2, "little"))
        self.assertEqual(rig.active_flags(), 1)

    def test_keeper_waits_while_the_lobby_script_is_running(self) -> None:
        rig = self.rig
        rig.controller.toggle("keeper")
        rig.poke_streak(0xCE0, 7)
        rig.set_active_flags(1)
        rig.tick()

        rig.set_active_flags(0)
        rig.set_var("VAR_TEMP_CHALLENGE_STATUS", 4)
        rig.tick()
        rig.tick(5.0)

        self.assertEqual(rig.active_flags(), 0)
        self.assertEqual(rig.process.writes, [])

    def test_keeper_leaves_a_completed_facility_alone(self) -> None:
        rig = self.rig
        rig.set_flag("FLAG_SYS_TOWER_SILVER")
        rig.set_flag("FLAG_SYS_TOWER_GOLD")
        rig.controller.toggle("keeper")
        rig.poke_streak(0xCE0, 7)
        rig.set_active_flags(1)
        rig.tick()

        rig.set_active_flags(0)
        rig.tick()
        rig.tick(5.0)

        self.assertEqual(rig.active_flags(), 0)

    def test_nothing_is_written_during_a_battle(self) -> None:
        rig = self.rig
        rig.controller.toggle("keeper")
        rig.poke_streak(0xCE0, 7)
        rig.set_active_flags(1)
        rig.tick()
        rig.set_active_flags(0)
        rig.set_battle(True)

        rig.tick()
        rig.tick(5.0)

        self.assertEqual(rig.process.writes, [])
        self.assertEqual(rig.detail(0, 0), "Watching win streaks")

    def test_keeper_banks_in_a_battle_and_restores_after_it(self) -> None:
        rig = self.rig
        rig.poke_streak(0xCE0, 7)
        rig.set_active_flags(1)
        rig.set_battle(True)
        rig.controller.toggle("keeper")
        rig.tick()

        self.assertIn(
            "Battle Tower singles · Lv50 · 7 banked",
            [row.text for row in rig.controller.frontier_section().rows],
        )
        self.assertEqual(rig.process.writes, [])

        rig.set_battle(False)
        rig.set_active_flags(0)
        rig.tick()
        rig.tick(2.0)

        self.assertEqual(rig.active_flags(), 1)
        self.assertEqual([address for address, _ in rig.process.writes], [BLOCK_2 + ACTIVE_FLAGS_OFFSET])

    def test_forget_works_during_a_battle(self) -> None:
        rig = self.rig
        rig.set_flag("FLAG_SYS_CLOCK_SET")
        rig.set_var("VAR_DAYS", 5)
        rig.controller.toggle("keeper")
        rig.poke_streak(0xCE0, 7)
        rig.set_active_flags(1)
        rig.tick()
        rig.poke_streak(0xCE0, 0)
        rig.set_active_flags(0)
        rig.set_battle(True)

        rig.controller.request("forget")
        rig.controller.request("day")
        rig.tick()

        frontier = rig.controller.frontier_section()
        self.assertFalse(any("banked" in row.text for row in frontier.rows))
        self.assertEqual(frontier.rows[0].detail, "Banked streaks cleared")
        self.assertIn("battle", rig.detail(FIELD, DAY))
        self.assertEqual(rig.process.writes, [])

    def pair(self, offset: int) -> tuple[int, int]:
        read = self.rig.ram.read_memory
        return tuple(int.from_bytes(read(BLOCK_2 + offset + level * 2, 2), "little") for level in (0, 1))

    def streaks(self, key: str) -> tuple[int, int]:
        return self.pair(SLOT[key].streak_offset)

    def pyramid_bag(self, level: int) -> tuple[tuple[int, ...], tuple[int, ...]]:
        read = self.rig.ram.read_memory
        items = read(BLOCK_2 + PYRAMID_BAG + level * 20, 20)
        return (
            tuple(int.from_bytes(items[index : index + 2], "little") for index in range(0, 20, 2)),
            tuple(read(BLOCK_2 + PYRAMID_BAG + 40 + level * 10, 10)),
        )

    def poke_pyramid_bag(self, level: int, items: tuple[int, ...], quantities: tuple[int, ...]) -> None:
        self.rig.ram.poke(
            BLOCK_2 + PYRAMID_BAG + level * 20, b"".join(item.to_bytes(2, "little") for item in items)
        )
        self.rig.ram.poke(BLOCK_2 + PYRAMID_BAG + 40 + level * 10, bytes(quantities))

    def press_brains(self) -> str:
        self.rig.controller.request("brains")
        self.rig.tick()
        return self.rig.controller.frontier_section().rows[1].detail

    def test_brain_setter_puts_each_missing_silver_one_run_away(self) -> None:
        rig = self.rig
        rig.poke_streak(0xCE0, 34)
        rig.poke_streak(0xCE2, 21)
        rig.poke_streak(0xCE4, 9)
        rig.set_active_flags(1 | 1 << 14)
        rig.poke_streak(FACTORY_RENTS, 20)
        rig.poke_streak(FACTORY_RENTS + 2, 7)
        rig.poke_streak(FACTORY_RENTS + 4, 5)
        self.poke_pyramid_bag(0, (13, 0, 44), (3, 0, 2))

        detail = self.press_brains()

        self.assertEqual(
            {key: self.streaks(key) for key in SILVER_STREAKS},
            {key: (value, value) for key, value in SILVER_STREAKS.items()},
        )
        bits = 1 << 14
        for key in SILVER_STREAKS:
            bits |= 3 << SLOT[key].active_bit
        self.assertEqual(rig.active_flags(), bits)
        # Arming a bit skips the lobby's own reset of the rentals and the bag.
        self.assertEqual(self.pair(FACTORY_RENTS), (0, 0))
        self.assertEqual(self.pair(FACTORY_RENTS + 4)[0], 5)
        self.assertEqual(self.pyramid_bag(0), START_BAG)
        self.assertEqual(self.pyramid_bag(1), START_BAG)
        self.assertEqual(
            {address for address, _ in rig.process.writes},
            {
                BLOCK_2 + SLOT[key].streak_offset + level * 2
                for key in SILVER_STREAKS
                for level in (0, 1)
            }
            | {BLOCK_2 + FACTORY_RENTS + level * 2 for level in (0, 1)}
            | {BLOCK_2 + PYRAMID_BAG + offset for offset in (0, 20, 40, 50)}
            | {BLOCK_2 + ACTIVE_FLAGS_OFFSET},
        )
        self.assertEqual(rig.process.writes[-1][0], BLOCK_2 + ACTIVE_FLAGS_OFFSET)
        self.assertIn("Tower 33 · Anabel (Silver) is battle 2", detail)
        self.assertIn("Dome 4 · Tucker (Silver) is the final of the next tournament", detail)
        self.assertIn("Pike 26 · Lucy (Silver) is behind every door of the first room", detail)
        self.assertIn("Pyramid 14 · Brandon (Silver) is on top, after 7 floors", detail)

    def test_brain_setter_aims_for_gold_after_silver_and_skips_finished_facilities(self) -> None:
        rig = self.rig
        for facility in FACILITIES:
            rig.set_flag(f"FLAG_SYS_{facility}_SILVER")
        rig.set_flag("FLAG_SYS_PALACE_GOLD")
        rig.poke_streak(0xDC8, 5)
        # A run already under way keeps its rentals and bag.
        rig.set_active_flags(1 << SLOT["factory-singles"].active_bit | 1 << SLOT["pyramid"].active_bit)
        rig.poke_streak(FACTORY_RENTS, 20)
        kept_bag = ((13, 44) + (0,) * 8, (3, 2) + (0,) * 8)
        self.poke_pyramid_bag(0, *kept_bag)

        detail = self.press_brains()

        gold = {key: value for key, value in GOLD_STREAKS.items() if key != "palace-singles"}
        self.assertEqual(
            {key: self.streaks(key) for key in gold},
            {key: (value, value) for key, value in gold.items()},
        )
        self.assertEqual(self.streaks("palace-singles"), (5, 0))
        self.assertEqual(rig.active_flags() >> SLOT["palace-singles"].active_bit & 3, 0)
        self.assertEqual(self.pair(FACTORY_RENTS), (20, 0))
        self.assertFalse(
            {BLOCK_2 + FACTORY_RENTS + level * 2 for level in (0, 1)}
            & {address for address, _ in rig.process.writes}
        )
        self.assertEqual(self.pyramid_bag(0), kept_bag)
        self.assertEqual(self.pyramid_bag(1), START_BAG)
        self.assertIn("Tower 68 · Anabel (Gold) is battle 2", detail)
        self.assertNotIn("Palace", detail)

    def test_brain_setter_reports_when_nothing_is_left_to_write(self) -> None:
        rig = self.rig
        self.press_brains()
        rig.process.writes.clear()

        self.assertIn("Already set", self.press_brains())
        self.assertEqual(rig.process.writes, [])

        for facility in FACILITIES:
            rig.set_flag(f"FLAG_SYS_{facility}_SILVER")
            rig.set_flag(f"FLAG_SYS_{facility}_GOLD")
        self.assertEqual(self.press_brains(), "Every Brain symbol is earned")
        self.assertEqual(rig.process.writes, [])

    def test_brain_setter_waits_for_challenges_lobbies_and_battles(self) -> None:
        rig = self.rig
        rig.ram.poke(BLOCK_2 + STATUS_OFFSET, b"\x01")
        self.assertIn("Not during a Frontier challenge", self.press_brains())

        rig.ram.poke(BLOCK_2 + STATUS_OFFSET, b"\x00")
        rig.ram.poke(BLOCK_1 + 4, bytes(MAP_IDS["BattleFrontier_BattlePyramidFloor"]))
        self.assertIn("Not during a Frontier challenge", self.press_brains())

        rig.ram.poke(BLOCK_1 + 4, bytes(MAP_IDS["BattleFrontier_BattleTowerLobby"]))
        rig.set_var("VAR_TEMP_CHALLENGE_STATUS", 3)
        self.assertEqual(self.press_brains(), "Wait for the lobby to finish")

        rig.set_var("VAR_TEMP_CHALLENGE_STATUS", 255)
        rig.set_battle(True)
        self.assertEqual(self.press_brains(), "Not while a battle is running")
        self.assertEqual(rig.process.writes, [])

        # Outside a lobby VAR_TEMP_0 is any map script's scratch variable.
        rig.set_battle(False)
        rig.ram.poke(BLOCK_1 + 4, bytes(MAP_IDS["BattleFrontier_OutsideWest"]))
        rig.set_var("VAR_TEMP_CHALLENGE_STATUS", 3)
        self.press_brains()
        self.assertEqual(self.streaks("tower-singles"), (33, 33))

    def test_brain_setter_puts_its_streaks_back_when_a_write_fails(self) -> None:
        rig = self.rig
        rig.poke_streak(0xCE0, 21)
        rig.set_active_flags(1)
        flags_address = BLOCK_2 + ACTIVE_FLAGS_OFFSET
        write_core = rig.process.write_core

        def overwritten(address: int, data: bytes) -> None:
            before = rig.ram.read_memory(address, len(data))
            write_core(address, data)
            if address == flags_address:
                rig.ram.poke(address, before)

        with mock.patch.object(rig.process, "write_core", side_effect=overwritten):
            detail = self.press_brains()

        self.assertEqual(
            {key: self.streaks(key) for key in SILVER_STREAKS},
            {key: (21, 0) if key == "tower-singles" else (0, 0) for key in SILVER_STREAKS},
        )
        self.assertEqual(self.pyramid_bag(1), ((0,) * 10, (0,) * 10))
        self.assertEqual(rig.active_flags(), 1)
        self.assertIn("overwrote", detail)

    def test_keeper_follows_the_brain_setter_instead_of_undoing_it(self) -> None:
        rig = self.rig
        rig.controller.toggle("keeper")
        rig.poke_streak(0xCE0, 34)
        rig.set_active_flags(1)
        rig.tick()

        self.press_brains()
        writes = len(rig.process.writes)
        rig.tick(SETTLE_SECONDS + 1)
        rig.tick()

        self.assertEqual(len(rig.process.writes), writes)
        self.assertEqual(self.streaks("tower-singles"), (33, 33))
        self.assertIn(
            "Battle Tower singles · Lv50 · 33 banked",
            [row.text for row in rig.controller.frontier_section().rows],
        )

    def test_toggling_off_and_session_reset_stop_the_assists(self) -> None:
        rig = self.rig
        rig.controller.toggle("keeper")
        self.assertEqual(rig.sections()[0].actions[0].label, "Streak keeper off")

        rig.controller.reset_session()

        self.assertEqual(rig.sections()[0].actions[0].label, "Streak keeper on")

    def test_sections_expose_the_buttons(self) -> None:
        frontier, field, tv = self.rig.sections()

        self.assertEqual(
            [action.label for action in frontier.actions],
            ["Streak keeper on", "Pyramid light on", "Forget banked streaks", "Set Brain streaks"],
        )
        self.assertEqual(
            [action.label for action in field.actions],
            ["Roll day", "Advance day", "Ripen berries", "Charge rematches", "Grant soot"],
        )
        self.assertEqual(
            [action.label for action in tv.actions],
            [
                "Slateport sale",
                "Game Corner day",
                "Lilycove sale",
                "Blend Master",
                "Outbreak: Seedot · Route 102",
            ],
        )
        self.assertTrue(
            all(action.command for action in frontier.actions + field.actions + tv.actions)
        )

    def test_forget_button_clears_banked_streaks(self) -> None:
        rig = self.rig
        rig.controller.toggle("keeper")
        rig.poke_streak(0xCE0, 7)
        rig.set_active_flags(1)
        rig.tick()
        self.assertTrue(any("7 banked" in row.text for row in rig.sections()[0].rows))

        rig.poke_streak(0xCE0, 0)
        rig.set_active_flags(0)
        rig.controller.request("forget")
        rig.tick()

        self.assertFalse(any("banked" in row.text for row in rig.sections()[0].rows))


if __name__ == "__main__":
    unittest.main()
