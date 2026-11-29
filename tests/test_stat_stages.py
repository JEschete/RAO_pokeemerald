import unittest
from collections.abc import Callable

from game.battle_view import (
    BATTLE_MON_SIZE,
    BATTLE_MONS_ADDRESS,
    BATTLE_TYPE_FLAGS_ADDRESS,
    BATTLE_TYPE_LINK,
    BATTLE_TYPE_RECORDED,
    BATTLE_TYPE_RECORDED_LINK,
    BATTLE_TYPE_SAFARI,
    BATTLE_TYPE_TRAINER,
    BATTLE_TYPE_WALLY_TUTORIAL,
    BATTLERS_COUNT_ADDRESS,
    MAIN_IN_BATTLE_ADDRESS,
    MAIN_IN_BATTLE_MASK,
)
from game.exp_multiplier import ExpMultiplierError, ExpMultiplierPending
from game.stat_stages import StatStageController
from retroarch_overlay.retroarch import RetroArchError

EWRAM_START = 0x02000000
IWRAM_START = 0x03000000
BATTLE_TYPE_DOUBLE = 1 << 0
# struct BattlePokemon in include/pokemon.h: s8 statStages[8] at 0x18, u16 hp at 0x28.
STAT_STAGES = 0x18
HP = 0x28
SPECIES_BY_ID = {
    1: "SPECIES_SWAMPERT",
    2: "SPECIES_MIGHTYENA",
    3: "SPECIES_LATIOS",
    4: "SPECIES_ZIGZAGOON",
}
NEUTRAL = bytes((6,) * 8)
# statStages[0] is the unused HP stage, so it stays at 6.
RAISED = bytes((6,) + (12,) * 7)
LOWERED = bytes((6,) + (0,) * 7)
MAPPING_STALE = "Unavailable · RetroArch's Emerald RAM mapping went stale"


def battle_mon(species_id: int, hp: int = 80) -> bytes:
    record = bytearray(BATTLE_MON_SIZE)
    record[0:2] = species_id.to_bytes(2, "little")
    record[STAT_STAGES : STAT_STAGES + 8] = NEUTRAL
    record[HP : HP + 2] = hp.to_bytes(2, "little")
    record[0x2A] = 50
    record[0x2C:0x2E] = (100).to_bytes(2, "little")
    return bytes(record)


def record_address(battler: int) -> int:
    return BATTLE_MONS_ADDRESS + battler * BATTLE_MON_SIZE


class Ram:
    def __init__(self) -> None:
        self.ewram = bytearray(0x40000)
        self.iwram = bytearray(0x8000)
        self.on_read: Callable[[int, int], None] | None = None

    def _locate(self, address: int, size: int) -> tuple[bytearray, int]:
        for start, buffer in ((EWRAM_START, self.ewram), (IWRAM_START, self.iwram)):
            if start <= address and address + size <= start + len(buffer):
                return buffer, address - start
        raise AssertionError(f"Unmapped read: 0x{address:08X}, {size}")

    def peek(self, address: int, size: int) -> bytes:
        buffer, index = self._locate(address, size)
        return bytes(buffer[index : index + size])

    def read_memory(self, address: int, size: int) -> bytes:
        """The UDP view; the hook stands in for the game running between reads."""
        if self.on_read is not None:
            self.on_read(address, size)
        return self.peek(address, size)

    def poke(self, address: int, data: bytes) -> None:
        buffer, index = self._locate(address, len(data))
        buffer[index : index + len(data)] = data


class Process:
    def __init__(self, ram: Ram) -> None:
        self.ram = ram
        self.writes: list[tuple[int, bytes]] = []
        self.closed = False
        self.stale = False
        self.drop_writes = False
        self.close_error: OSError | None = None

    def read_core(self, address: int, size: int) -> bytes:
        if self.stale:
            return b"\xff" * size
        return self.ram.peek(address, size)

    def write_core(self, address: int, data: bytes) -> None:
        self.writes.append((address, bytes(data)))
        if not self.drop_writes:
            self.ram.poke(address, data)

    def close(self) -> None:
        self.closed = True
        if self.close_error is not None:
            raise self.close_error


class Rig:
    def __init__(self) -> None:
        self.ram = Ram()
        self.process = Process(self.ram)
        # Steps are binary fractions so the retry windows compare exactly.
        self.now = 100.0
        self.factory_calls = 0
        self.factory_error: Exception | None = None
        self.on_discover: Callable[[], None] | None = None
        self.controller = StatStageController(
            SPECIES_BY_ID, self._factory, clock=lambda: self.now
        )

    def _factory(self, memory: Ram) -> Process:
        self.factory_calls += 1
        if self.on_discover is not None:
            self.on_discover()
        if self.factory_error is not None:
            raise self.factory_error
        return self.process

    def start_battle(
        self,
        species: tuple[int, ...] = (1, 2),
        flags: int = BATTLE_TYPE_TRAINER,
    ) -> None:
        self.ram.poke(MAIN_IN_BATTLE_ADDRESS, bytes((MAIN_IN_BATTLE_MASK,)))
        self.ram.poke(BATTLE_TYPE_FLAGS_ADDRESS, flags.to_bytes(4, "little"))
        self.ram.poke(BATTLERS_COUNT_ADDRESS, bytes((len(species),)))
        for battler, species_id in enumerate(species):
            self.ram.poke(record_address(battler), battle_mon(species_id))

    def end_battle(self) -> None:
        self.ram.poke(MAIN_IN_BATTLE_ADDRESS, b"\x00")

    def stages(self, battler: int) -> bytes:
        return self.ram.peek(record_address(battler) + STAT_STAGES, 8)

    def set_stages(self, battler: int, stages: bytes) -> None:
        self.ram.poke(record_address(battler) + STAT_STAGES, stages)

    def hp(self, battler: int) -> int:
        return int.from_bytes(self.ram.peek(record_address(battler) + HP, 2), "little")

    def set_hp(self, battler: int, hp: int) -> None:
        self.ram.poke(record_address(battler) + HP, hp.to_bytes(2, "little"))

    def tick(self, seconds: float = 0.125) -> None:
        self.now += seconds
        self.controller.capture(self.ram)


class StatStageControllerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.rig = Rig()
        self.controller = self.rig.controller

    def test_doubles_raise_your_side_and_lower_the_foes(self) -> None:
        # Battler 2 is your partner's Pokémon, such as Steven's, so it is raised too.
        self.rig.start_battle((1, 2, 3, 4), BATTLE_TYPE_DOUBLE | BATTLE_TYPE_TRAINER)
        self.controller.set_level(6)
        self.rig.tick()

        held = (RAISED, LOWERED, RAISED, LOWERED)
        self.assertEqual(tuple(self.rig.stages(battler) for battler in range(4)), held)
        self.assertEqual(
            self.rig.process.writes,
            [
                (record_address(battler) + STAT_STAGES + 1, stages[1:])
                for battler, stages in enumerate(held)
            ],
        )
        self.assertEqual(
            self.controller.status,
            "Holding you at +6 and the foe at -6 · 4 writes this battle",
        )

    def test_a_lower_level_keeps_stages_already_past_it(self) -> None:
        self.rig.start_battle()
        self.rig.set_stages(0, bytes((6, 10, 6, 6, 4, 6, 6, 6)))
        self.rig.set_stages(1, bytes((6, 6, 2, 6, 6, 9, 6, 6)))
        self.controller.set_level(2)
        self.rig.tick()

        self.assertEqual(self.rig.stages(0), bytes((6, 10, 8, 8, 8, 8, 8, 8)))
        self.assertEqual(self.rig.stages(1), bytes((6, 4, 2, 4, 4, 4, 4, 4)))

    def test_stages_the_game_puts_back_are_held_again(self) -> None:
        self.rig.start_battle()
        self.controller.set_level(6)
        self.rig.tick()
        self.rig.tick()
        self.assertEqual(len(self.rig.process.writes), 2)

        # A switch-in, Haze or White Herb puts the stages back to neutral.
        self.rig.set_stages(0, NEUTRAL)
        self.rig.tick()

        self.assertEqual(self.rig.stages(0), RAISED)
        self.assertEqual(len(self.rig.process.writes), 3)
        self.assertEqual(
            self.controller.status,
            "Holding you at +6 and the foe at -6 · 3 writes this battle",
        )

    def test_fainted_and_empty_battlers_are_left_alone(self) -> None:
        self.rig.start_battle((1, 2, 0, 4), BATTLE_TYPE_DOUBLE)
        self.rig.set_hp(3, 0)
        self.controller.set_level(6)
        self.rig.tick()

        self.assertEqual(
            tuple(self.rig.stages(battler) for battler in range(4)),
            (RAISED, LOWERED, NEUTRAL, NEUTRAL),
        )

    def test_records_past_the_battler_count_are_left_alone(self) -> None:
        # gBattleMons keeps the last double battle's records in a single battle.
        self.rig.start_battle((1, 2, 3, 4), BATTLE_TYPE_DOUBLE)
        self.rig.ram.poke(BATTLERS_COUNT_ADDRESS, b"\x02")
        self.controller.set_level(6)
        self.rig.tick()

        self.assertEqual(
            tuple(self.rig.stages(battler) for battler in range(4)),
            (RAISED, LOWERED, NEUTRAL, NEUTRAL),
        )

    def test_link_recorded_safari_and_wally_battles_are_refused(self) -> None:
        for flags, refusal in (
            (BATTLE_TYPE_LINK | BATTLE_TYPE_TRAINER, "Not in link battles"),
            (BATTLE_TYPE_RECORDED | BATTLE_TYPE_TRAINER, "Not in recorded battles"),
            (BATTLE_TYPE_RECORDED_LINK | BATTLE_TYPE_TRAINER, "Not in recorded battles"),
            (BATTLE_TYPE_SAFARI, "Not in Safari battles"),
            (BATTLE_TYPE_WALLY_TUTORIAL, "Not in Wally's catching tutorial"),
        ):
            with self.subTest(refusal=refusal, flags=flags):
                rig = Rig()
                rig.start_battle(flags=flags)
                rig.controller.set_level(6)
                rig.tick()

                self.assertEqual(rig.process.writes, [])
                self.assertEqual(rig.controller.status, refusal)
                self.assertEqual(len(rig.controller.section(rig.ram).rows), 1)

    def test_off_never_looks_for_retroarch(self) -> None:
        self.rig.start_battle()
        self.rig.tick()

        self.assertEqual(self.rig.factory_calls, 0)
        self.assertEqual(self.controller.status, "Off")
        self.assertEqual(self.rig.stages(0), NEUTRAL)

    def test_the_write_count_starts_again_each_battle(self) -> None:
        self.controller.set_level(4)
        self.rig.tick()
        self.assertEqual(self.controller.status, "Ready · applies in your next battle")

        self.rig.start_battle()
        self.rig.tick()
        self.assertEqual(
            self.controller.status,
            "Holding you at +4 and the foe at -4 · 2 writes this battle",
        )

        self.rig.end_battle()
        self.rig.tick()
        self.assertEqual(self.controller.status, "Ready · applies in your next battle")

        self.rig.start_battle()
        self.rig.tick()
        self.assertEqual(
            self.controller.status,
            "Holding you at +4 and the foe at -4 · 2 writes this battle",
        )

        # While off, the battle is not followed, so its end is not seen either.
        self.controller.set_level(0)
        self.rig.end_battle()
        self.rig.tick()
        self.controller.set_level(4)
        self.assertEqual(self.controller.status, "Ready · applies in your next battle")

    def test_a_record_that_changes_before_the_write_waits_a_tick(self) -> None:
        self.rig.start_battle()
        self.controller.set_level(6)
        landed: list[int] = []

        def damage_lands(address: int, size: int) -> None:
            if address == BATTLE_MONS_ADDRESS and not landed:
                landed.append(address)
                self.rig.set_hp(1, 40)

        self.rig.ram.on_read = damage_lands
        self.rig.tick()

        self.assertEqual(self.rig.process.writes, [])
        self.assertEqual(
            self.controller.status,
            "Holding you at +6 and the foe at -6 · 0 writes this battle"
            " · Game memory changed under the write · retrying",
        )

        self.rig.tick()
        self.assertEqual((self.rig.stages(0), self.rig.stages(1)), (RAISED, LOWERED))
        self.assertEqual(self.rig.hp(1), 40)
        self.assertEqual(
            self.controller.status,
            "Holding you at +6 and the foe at -6 · 2 writes this battle",
        )

    def test_repeated_changes_drop_the_process_and_find_it_again(self) -> None:
        self.rig.start_battle()
        self.controller.set_level(6)

        def keeps_changing(address: int, size: int) -> None:
            if address == BATTLE_MONS_ADDRESS:
                self.rig.set_hp(1, self.rig.hp(1) - 1)

        self.rig.ram.on_read = keeps_changing
        for _ in range(3):
            self.rig.tick()

        self.assertEqual(self.rig.process.writes, [])
        self.assertTrue(self.rig.process.closed)
        self.assertEqual(self.controller.status, MAPPING_STALE)

        self.rig.ram.on_read = None
        self.rig.tick(1.875)
        self.assertEqual(self.rig.factory_calls, 1)
        self.rig.tick()
        self.assertEqual(self.rig.factory_calls, 2)
        self.assertEqual(self.rig.stages(1), LOWERED)

    def test_a_stale_mapping_is_dropped_before_anything_is_written(self) -> None:
        self.rig.start_battle()
        self.controller.set_level(6)
        self.rig.process.stale = True
        for _ in range(3):
            self.rig.tick()

        self.assertEqual(self.rig.process.writes, [])
        self.assertTrue(self.rig.process.closed)
        self.assertEqual(self.controller.status, MAPPING_STALE)

    def test_a_write_the_game_did_not_keep_is_made_again(self) -> None:
        self.rig.start_battle()
        self.controller.set_level(6)
        self.rig.process.drop_writes = True
        self.rig.tick()

        self.assertEqual(self.rig.stages(0), NEUTRAL)
        self.assertEqual(
            self.controller.status,
            "Holding you at +6 and the foe at -6 · 2 writes this battle"
            " · The game did not keep the last write · retrying",
        )

        self.rig.process.drop_writes = False
        self.rig.tick()
        self.assertEqual((self.rig.stages(0), self.rig.stages(1)), (RAISED, LOWERED))
        self.assertEqual(
            self.controller.status,
            "Holding you at +6 and the foe at -6 · 4 writes this battle",
        )

    def test_changing_the_level_before_the_write_cancels_it(self) -> None:
        self.rig.start_battle()
        self.controller.set_level(6)

        def press_off(address: int, size: int) -> None:
            if address == BATTLE_MONS_ADDRESS:
                self.controller.set_level(0)

        self.rig.ram.on_read = press_off
        self.rig.tick()

        self.assertEqual(self.rig.process.writes, [])
        self.assertEqual(self.rig.stages(0), NEUTRAL)

    def test_pending_discovery_is_tried_again_after_a_second(self) -> None:
        self.rig.factory_error = ExpMultiplierPending("Emerald RAM is still loading")
        self.controller.set_level(6)
        self.rig.tick()
        self.assertEqual(self.controller.status, "Locating Emerald RAM…")

        self.rig.tick(0.875)
        self.assertEqual(self.rig.factory_calls, 1)
        self.rig.tick()
        self.assertEqual(self.rig.factory_calls, 2)

    def test_discovery_errors_are_shown_and_tried_again_after_two_seconds(self) -> None:
        self.rig.factory_error = ExpMultiplierError("RetroArch is not running")
        self.controller.set_level(6)
        self.rig.tick()
        self.assertEqual(self.controller.status, "Unavailable · RetroArch is not running")

        self.rig.factory_error = None
        self.rig.tick(1.875)
        self.assertEqual(self.rig.factory_calls, 1)
        self.rig.tick()
        self.assertEqual(self.rig.factory_calls, 2)
        self.assertEqual(self.controller.status, "Ready · applies in your next battle")

    def test_a_failed_read_is_shown_until_the_next_good_tick(self) -> None:
        self.rig.start_battle()
        self.controller.set_level(6)

        def times_out(address: int, size: int) -> None:
            if address == BATTLE_MONS_ADDRESS:
                raise RetroArchError("RetroArch did not answer")

        self.rig.ram.on_read = times_out
        self.rig.tick()
        self.assertEqual(self.controller.status, "Unavailable · RetroArch did not answer")
        self.assertFalse(self.rig.process.closed)

        self.rig.ram.on_read = None
        self.rig.tick()
        self.assertEqual(
            self.controller.status,
            "Holding you at +6 and the foe at -6 · 2 writes this battle",
        )

    def test_turning_off_while_retroarch_is_found_closes_it_again(self) -> None:
        self.rig.on_discover = lambda: self.controller.set_level(0)
        self.controller.set_level(6)
        self.rig.tick()

        self.assertTrue(self.rig.process.closed)
        self.assertEqual(self.controller.status, "Off")

        self.rig.on_discover = None
        self.controller.set_level(6)
        self.rig.tick()
        self.assertEqual(self.rig.factory_calls, 2)
        self.assertEqual(self.controller.status, "Ready · applies in your next battle")

    def test_section_shows_each_battler_as_the_game_holds_it(self) -> None:
        self.rig.start_battle()
        off = self.controller.section(self.rig.ram)
        self.assertEqual(
            [(row.text, row.emphasis, row.detail) for row in off.rows],
            [("Current · Off", "muted", "Off")],
        )
        self.assertEqual(off.compact_rows[0].text, "Stat stages · Off")
        self.assertEqual(
            [(action.label, action.key) for action in off.actions],
            [
                ("Set off", "stat-stages-0"),
                ("Set ±2", "stat-stages-2"),
                ("Set ±4", "stat-stages-4"),
                ("Set ±6", "stat-stages-6"),
            ],
        )

        command = off.actions[3].command
        assert command is not None
        command()
        waiting = self.controller.section(self.rig.ram)
        self.assertEqual(
            [(row.text, row.emphasis) for row in waiting.rows[1:]],
            [("You · Swampert", "warning"), ("Foe · Mightyena", "warning")],
        )
        self.assertEqual(
            waiting.rows[1].detail,
            "Atk +0 · Def +0 · Spe +0 · SpA +0 · SpD +0 · Acc +0 · Eva +0",
        )

        self.rig.tick()
        held = self.controller.section(self.rig.ram)
        self.assertEqual(
            [(row.text, row.emphasis, row.detail) for row in held.rows],
            [
                (
                    "Current · ±6",
                    "success",
                    "Holding you at +6 and the foe at -6 · 2 writes this battle",
                ),
                (
                    "You · Swampert",
                    "success",
                    "Atk +6 · Def +6 · Spe +6 · SpA +6 · SpD +6 · Acc +6 · Eva +6",
                ),
                (
                    "Foe · Mightyena",
                    "success",
                    "Atk -6 · Def -6 · Spe -6 · SpA -6 · SpD -6 · Acc -6 · Eva -6",
                ),
            ],
        )
        self.assertEqual(held.compact_rows[0].text, "Stat stages · ±6")
        self.assertEqual(len(self.controller.section().rows), 1)

    def test_resetting_closes_the_process_and_deactivating_turns_it_off(self) -> None:
        self.rig.start_battle()
        self.controller.set_level(6)
        self.rig.tick()
        self.rig.process.close_error = OSError("The handle is invalid")

        self.controller.reset_runtime()
        self.assertTrue(self.rig.process.closed)
        self.assertEqual(self.controller.status, "Locating Emerald RAM…")
        self.rig.tick()
        self.assertEqual(self.rig.factory_calls, 2)

        self.controller.reset_runtime(reset_level=True)
        self.assertEqual(self.controller.status, "Off")


if __name__ == "__main__":
    unittest.main()
