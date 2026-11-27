import unittest

from unittest import mock

from game.exp_multiplier import (
    BATTLE_STRUCT_EXP_GETTER_OFFSET,
    BATTLE_STRUCT_EXP_VALUE_OFFSET,
    BATTLE_TYPE_FLAGS_ADDRESS,
    EXP_RATES,
    G_BATTLE_MOVE_DAMAGE_ADDRESS,
    G_BATTLE_SCRIPTING_ADDRESS,
    G_BATTLE_STRUCT_POINTER_ADDRESS,
    GIVE_EXP_STATE_OFFSET,
    MAIN_IN_BATTLE_ADDRESS,
    MAIN_IN_BATTLE_MASK,
    PARTY_MON_HP_OFFSET,
    PARTY_MON_LEVEL_OFFSET,
    PLAYER_PARTY_ADDRESS,
    PROCESS_EWRAM_SIZE,
    PROCESS_IWRAM_START,
    PROCESS_RAM_SIZE,
    RAM_PROBE_WINDOW,
    POKEMON_SIZE,
    ExpMultiplierController,
    ExpMultiplierPending,
    _core_memory_offset,
    _score_ram_block,
)
from game.memory import EWRAM_START


class FakeMemoryReader:
    def __init__(self) -> None:
        self.in_battle = True

    def read_memory(self, address: int, size: int) -> bytes:
        if address == MAIN_IN_BATTLE_ADDRESS:
            return bytes((MAIN_IN_BATTLE_MASK if self.in_battle else 0,))
        if address == BATTLE_TYPE_FLAGS_ADDRESS:
            return bytes(4)
        return bytes(size)


class FakeProcessMemory:
    def __init__(self) -> None:
        self.battle_struct = EWRAM_START + 0x100
        self.in_battle = True
        self.state = 2
        self.battle_flags = 0
        self.exp = 102
        self.recipient = 0
        self.recipient_hp = 10
        self.recipient_level = 5
        self.base_exp = 68
        self.writes: list[int] = []
        self.closed = False
        self.fail_reads = False

    def read_core(self, address: int, size: int) -> bytes:
        if self.fail_reads:
            raise OSError("handle is no longer valid")
        if address == MAIN_IN_BATTLE_ADDRESS:
            return bytes((MAIN_IN_BATTLE_MASK if self.in_battle else 0,))
        if address == BATTLE_TYPE_FLAGS_ADDRESS:
            return self.battle_flags.to_bytes(size, "little")
        if address == G_BATTLE_SCRIPTING_ADDRESS + GIVE_EXP_STATE_OFFSET:
            return bytes((self.state,))
        if address == G_BATTLE_STRUCT_POINTER_ADDRESS:
            return self.battle_struct.to_bytes(size, "little")
        if address == G_BATTLE_MOVE_DAMAGE_ADDRESS:
            return self.exp.to_bytes(size, "little", signed=True)
        if address == PLAYER_PARTY_ADDRESS:
            data = bytearray(PARTY_MON_HP_OFFSET + 2)
            data[PARTY_MON_LEVEL_OFFSET] = self.recipient_level
            data[PARTY_MON_HP_OFFSET : PARTY_MON_HP_OFFSET + 2] = (
                self.recipient_hp
            ).to_bytes(2, "little")
            return bytes(data[:size])
        if address == PLAYER_PARTY_ADDRESS + POKEMON_SIZE:
            return bytes(size)
        if address == self.battle_struct + BATTLE_STRUCT_EXP_GETTER_OFFSET:
            data = bytearray(BATTLE_STRUCT_EXP_VALUE_OFFSET - BATTLE_STRUCT_EXP_GETTER_OFFSET + 2)
            data[0] = self.recipient
            start = BATTLE_STRUCT_EXP_VALUE_OFFSET - BATTLE_STRUCT_EXP_GETTER_OFFSET
            data[start : start + 2] = self.base_exp.to_bytes(2, "little")
            return bytes(data[:size])
        raise AssertionError(f"Unexpected read at 0x{address:08X}")

    def write_exp(self, value: int) -> None:
        self.writes.append(value)
        self.exp = value

    def close(self) -> None:
        self.closed = True


class ExpMultiplierTests(unittest.TestCase):
    def setUp(self) -> None:
        self.process = FakeProcessMemory()
        self.memory = FakeMemoryReader()
        self.discoveries = 0
        self.controller = ExpMultiplierController(self._discover)

    def _discover(self, _memory: FakeMemoryReader) -> FakeProcessMemory:
        self.discoveries += 1
        return self.process

    def test_award_repeating_the_same_values_is_multiplied_again(self) -> None:
        self.controller.set_rate(2)
        self.controller.capture(self.memory)
        self.process.state = 3
        self.controller.capture(self.memory)
        self.process.state = 6
        self.controller.capture(self.memory)

        self.process.exp = 102
        self.process.state = 3
        self.controller.capture(self.memory)

        self.assertEqual(self.process.writes, [204, 204])

    def test_ram_is_located_before_a_battle_starts(self) -> None:
        self.controller.set_rate(2)
        self.process.in_battle = self.memory.in_battle = False

        self.controller.capture(self.memory)

        self.assertEqual(self.discoveries, 1)
        self.assertEqual(
            self.controller.status, "Ready · applies in your next battle"
        )
        self.process.in_battle = self.memory.in_battle = True
        self.process.state = 3
        self.controller.capture(self.memory)
        self.assertEqual(self.process.writes, [204])

    def test_quiet_ram_retries_without_reporting_an_error(self) -> None:
        pending = [ExpMultiplierPending("Emerald RAM is not ready yet")]

        def discover(_memory: FakeMemoryReader) -> FakeProcessMemory:
            if pending:
                raise pending.pop()
            return self.process

        controller = ExpMultiplierController(discover)
        controller.set_rate(2)
        with mock.patch("game.exp_multiplier.time.monotonic") as clock:
            clock.return_value = 100.0
            controller.capture(self.memory)
            self.assertEqual(controller.status, "Locating Emerald RAM…")
            controller.capture(self.memory)
            self.assertEqual(controller.status, "Locating Emerald RAM…")
            clock.return_value = 101.5
            controller.capture(self.memory)

        self.assertEqual(
            controller.status, "Ready · applies to upcoming EXP awards"
        )

    def test_stale_mapping_is_dropped_and_located_again(self) -> None:
        self.controller.set_rate(2)

        with mock.patch("game.exp_multiplier.time.monotonic") as clock:
            clock.return_value = 100.0
            self.controller.capture(self.memory)
            self.process.in_battle = False
            clock.return_value = 101.5
            for _ in range(3):
                self.controller.capture(self.memory)
            self.assertTrue(self.process.closed)
            self.assertIn("stale", self.controller.status)

            self.process = FakeProcessMemory()
            clock.return_value = 104.0
            self.controller.capture(self.memory)

        self.assertEqual(self.discoveries, 2)
        self.assertEqual(
            self.controller.status, "Ready · applies to upcoming EXP awards"
        )

    def test_unreadable_process_is_dropped(self) -> None:
        self.controller.set_rate(2)
        self.controller.capture(self.memory)
        self.process.fail_reads = True

        self.controller.capture(self.memory)

        self.assertTrue(self.process.closed)
        self.assertIn("Unavailable", self.controller.status)

    def test_unexpected_game_values_do_not_drop_the_process(self) -> None:
        self.controller.set_rate(2)
        self.controller.capture(self.memory)
        self.process.state = 3
        self.process.battle_struct = 0

        self.controller.capture(self.memory)

        self.assertFalse(self.process.closed)
        self.assertIn("Invalid battle-structure", self.controller.status)

        self.process.state = 0
        self.process.battle_struct = EWRAM_START + 0x100
        self.controller.capture(self.memory)
        self.assertEqual(
            self.controller.status, "Ready · applies to upcoming EXP awards"
        )
        self.assertEqual(self.discoveries, 1)

    def test_ram_blocks_are_scored_by_stable_live_windows(self) -> None:
        window = RAM_PROBE_WINDOW
        before = bytearray(PROCESS_RAM_SIZE)
        for offset in (0, 0x1000, 0x2000):
            before[offset : offset + window] = bytes(range(window))
        churn_offset = 0x3000
        before[churn_offset : churn_offset + window] = bytes(range(1, window + 1))
        after = bytearray(before)
        after[churn_offset] ^= 0xFF
        live = {
            offset: bytes(range(window)) for offset in (0, 0x1000, 0x2000)
        }
        live[churn_offset] = bytes(range(2, window + 2))

        self.assertEqual(
            _score_ram_block(bytes(before), bytes(after), live), (3, 3)
        )
        self.assertEqual(
            _score_ram_block(bytes(PROCESS_RAM_SIZE), bytes(PROCESS_RAM_SIZE), live),
            (4, 0),
        )

    def test_selectable_rates_apply_once_per_award(self) -> None:
        self.assertEqual(EXP_RATES, (1, 2, 5, 10))
        self.controller.set_rate(2)
        self.controller.capture(self.memory)
        self.process.state = 3

        self.controller.capture(self.memory)
        self.controller.capture(self.memory)

        self.assertEqual(self.process.exp, 204)
        self.assertEqual(self.process.writes, [204])

    def test_level_up_remainder_is_not_multiplied_again(self) -> None:
        self.controller.set_rate(5)
        self.controller.capture(self.memory)
        self.process.state = 3
        self.controller.capture(self.memory)

        self.process.state = 5
        self.controller.capture(self.memory)
        self.process.exp = 136
        self.process.state = 3
        self.controller.capture(self.memory)

        self.assertEqual(self.process.exp, 136)
        self.assertEqual(self.process.writes, [510])

    def test_ineligible_recipients_do_not_multiply_stale_damage(self) -> None:
        self.controller.set_rate(2)
        self.process.recipient_hp = 0
        self.controller.capture(self.memory)
        self.process.state = 3

        self.controller.capture(self.memory)

        self.assertEqual(self.process.exp, 102)
        self.assertEqual(self.process.writes, [])

    def test_next_state_two_reward_can_be_multiplied(self) -> None:
        self.controller.set_rate(2)
        self.controller.capture(self.memory)
        self.process.state = 3
        self.controller.capture(self.memory)
        self.process.state = 2
        self.controller.capture(self.memory)
        self.process.exp = 90
        self.process.state = 3
        self.controller.capture(self.memory)

        self.assertEqual(self.process.exp, 180)
        self.assertEqual(self.process.writes, [204, 180])

    def test_selecting_vanilla_does_not_repeat_an_applied_award(self) -> None:
        self.controller.set_rate(2)
        self.controller.capture(self.memory)
        self.process.state = 3
        self.controller.capture(self.memory)

        self.controller.set_rate(1)
        self.controller.capture(self.memory)
        self.controller.set_rate(2)
        self.controller.capture(self.memory)

        self.assertEqual(self.process.exp, 204)
        self.assertEqual(self.process.writes, [204])

    def test_no_reward_battles_are_ignored(self) -> None:
        self.controller.set_rate(2)
        self.process.battle_flags = 1 << 1
        self.controller.capture(self.memory)
        self.process.state = 3
        self.controller.capture(self.memory)

        self.assertEqual(self.process.exp, 102)
        self.assertEqual(self.process.writes, [])

    def test_only_emerald_ram_addresses_are_mapped(self) -> None:
        self.assertEqual(_core_memory_offset(EWRAM_START, 1), 0)
        self.assertEqual(
            _core_memory_offset(PROCESS_IWRAM_START, 1),
            PROCESS_EWRAM_SIZE,
        )
        with self.assertRaisesRegex(ValueError, "outside Emerald RAM"):
            _core_memory_offset(0x08000000, 1)

    def test_rate_must_be_supported(self) -> None:
        with self.assertRaisesRegex(ValueError, "EXP rate"):
            self.controller.set_rate(3)


if __name__ == "__main__":
    unittest.main()
