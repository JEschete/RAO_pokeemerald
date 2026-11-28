import json
import random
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
    AssistController,
    AssistTables,
    age_clock,
    plan_berries,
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
from game.rtc_events import BERRY_TREES_OFFSET, BERRY_TREES_SIZE, LAST_TIME_UPDATE_OFFSET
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
KNOWLEDGE = EmeraldKnowledge.load(
    Path(game.__file__).resolve().parent / "data" / "emerald_knowledge.json"
)
TABLES = AssistTables.from_knowledge(KNOWLEDGE, frozenset({PYRAMID_MAP}))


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


FIELD, DAY, BERRIES, REMATCH, SOOT = 1, 0, 1, 2, 3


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

        self.assertEqual(aged, (9).to_bytes(2, "little") + bytes((23, 10)))

    def test_refuses_to_go_before_the_epoch(self) -> None:
        raw = (0).to_bytes(2, "little") + bytes((0, 30, 0)) + bytes(3)

        with self.assertRaises(AssistRefused):
            age_clock(raw, 31)

    def test_rejects_impossible_clock_values(self) -> None:
        with self.assertRaises(ValueError):
            age_clock((1).to_bytes(2, "little") + bytes((99, 0, 0)) + bytes(3), 1)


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
        rig.tick(31)

        self.assertIn("No clock tick", rig.detail(FIELD, DAY))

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

    def test_toggling_off_and_session_reset_stop_the_assists(self) -> None:
        rig = self.rig
        rig.controller.toggle("keeper")
        self.assertEqual(rig.sections()[0].actions[0].label, "Streak keeper off")

        rig.controller.reset_session()

        self.assertEqual(rig.sections()[0].actions[0].label, "Streak keeper on")

    def test_sections_expose_the_buttons(self) -> None:
        frontier, field = self.rig.sections()

        self.assertEqual(
            [action.label for action in frontier.actions],
            ["Streak keeper on", "Pyramid light on", "Forget banked streaks"],
        )
        self.assertEqual(
            [action.label for action in field.actions],
            ["Roll day", "Ripen berries", "Charge rematches", "Grant soot"],
        )
        self.assertTrue(all(action.command for action in frontier.actions + field.actions))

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
