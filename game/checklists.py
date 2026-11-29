"""Named checklists for achievements that need specific items, wins or records.

The overworld "Collections" counters only say how many slots are used. These
goals name what is still missing, where it comes from, and hide themselves once
RetroAchievements reports the matching achievement as earned. Anything the save
cannot prove (a purchase, a Cut, a Blend Master) is deliberately absent rather
than guessed.
"""

from collections.abc import Callable
from dataclasses import dataclass

from retroarch_overlay.core.contracts import MemoryReader
from retroarch_overlay.models import PanelAction, PanelRow, PanelSection
from retroarch_overlay.retroarch import RetroArchError

from .frontier import FRONTIER_OFFSET
from .ledger import TENT_NAMES, ProgressLedger
from .overworld import (
    DECORATION_INVENTORY_OFFSET,
    DECORATION_INVENTORY_SIZE,
    FLUTE_ITEM_IDS,
    ITEM_POCKET_OFFSET,
    ITEM_POCKET_SIZE,
    SECRET_BASE_DECORATIONS_OFFSET,
    SECRET_BASE_DECORATIONS_SIZE,
)
from .rtc_events import DAILY_REWARDS
from .state import CONTEST_NAMES, PokemonState

ROOM_DECORATIONS_OFFSET = 0x271C
ROOM_DECORATION_SLOTS = 12
CONTEST_WINNERS_OFFSET = 0x2E90
CONTEST_WINNER_SIZE = 0x20
CONTEST_WINNER_COUNT = 13
MUSEUM_FIRST_ENTRY = 8
CONTEST_RANK_MASTER = 3
TRAINER_HILL_TIMES_OFFSET = 0x3718
TRAINER_HILL_UNSET_TIME = 215999
APPRENTICES_OFFSET = 0xDC
APPRENTICE_SIZE = 0x50
APPRENTICE_COUNT = 4
TRAINER_ID_OFFSET = 0x0A
FRONTIER_STREAKS_OFFSET = 0x694
FRONTIER_TENT_PRIZES_OFFSET = 0x81E
APPRENTICE_THRESHOLDS = (1, 2, 3, 4, 5, 8, 9, 10, 11, 12)
STAGES_PER_CHALLENGE = 7
RIBBON_RANKS = ("none", "Normal", "Super", "Hyper", "Master")
HILL_MODES = (
    (57276, "Normal Team Games", "Normal"),
    (57277, "Wide Variety of Opponents", "Variety"),
    (57278, "Unique Challenge", "Unique"),
    (57279, "Taking On Experts", "Expert"),
)
TENT_ACHIEVEMENTS = {"slateport": 537128, "verdanturf": 537129, "fallarbor": 537130}
TENT_LABELS = {
    "slateport": "Slateport",
    "verdanturf": "Verdanturf",
    "fallarbor": "Fallarbor",
}
TENT_PRIZE_OFFSETS = {"verdanturf": 0, "fallarbor": 2, "slateport": 4}
ACHIEVEMENTS = {
    57266: ("Home Away From Home", 5),
    537124: ("No Place like Home", 5),
    537125: ("Gifted Kid", 10),
    537148: ("Furniture Collector", 50),
    537149: ("Fun Collector", 25),
    537150: ("Comfort Collector", 10),
    537151: ("FREN Collector", 50),
    57276: ("Normal Team Games", 10),
    57277: ("Wide Variety of Opponents", 10),
    57278: ("Unique Challenge", 10),
    57279: ("Taking On Experts", 10),
    57280: ("Master Rank Cool", 25),
    57281: ("Master Rank Beauty", 25),
    57282: ("Master Rank Cute", 25),
    57283: ("Master Rank Smart", 25),
    57284: ("Master Rank Tough", 25),
    537128: ("Slateport Battle Tent", 5),
    537129: ("Verdanturf Battle Tent", 5),
    537130: ("Fallarbor Battle Tent", 5),
    537152: ("Melodies of the Ashen One", 10),
    537221: ("Oeuvre D'Art", 25),
    537232: ("A Rainbow of Possibilities", 25),
    537234: ("Got the Schmoves", 10),
    537235: ("A Berry Special Gift", 4),
    537236: ("Thank You Berry Much", 5),
    537237: ("Wax On, Wax Off", 10),
    537238: ("Not Ready for Sensei", 5),
    537239: ("Extra Training", 5),
    537240: ("Scott RetroAchievements", 25),
}
MASTER_ACHIEVEMENTS = (57280, 57281, 57282, 57283, 57284)
DAILY_BERRY_GIFTS = tuple(
    reward for reward in DAILY_REWARDS if reward[0] != "FLAG_DAILY_PICKED_LOTO_TICKET"
)
SCARVES = (
    ("FLAG_RECEIVED_RED_SCARF", "Red", 0),
    ("FLAG_RECEIVED_BLUE_SCARF", "Blue", 1),
    ("FLAG_RECEIVED_PINK_SCARF", "Pink", 2),
    ("FLAG_RECEIVED_GREEN_SCARF", "Green", 3),
    ("FLAG_RECEIVED_YELLOW_SCARF", "Yellow", 4),
)
SCARF_CONDITION = 200
TUTORS = (
    ("FLAG_MOVE_TUTOR_TAUGHT_SWAGGER", "Swagger", "Slateport · Pokémon Fan Club"),
    ("FLAG_MOVE_TUTOR_TAUGHT_ROLLOUT", "Rollout", "Mauville City"),
    ("FLAG_MOVE_TUTOR_TAUGHT_FURY_CUTTER", "Fury Cutter", "Verdanturf · Pokémon Center"),
    ("FLAG_MOVE_TUTOR_TAUGHT_MIMIC", "Mimic", "Lavaridge · house"),
    ("FLAG_MOVE_TUTOR_TAUGHT_METRONOME", "Metronome", "Fallarbor · Poké Mart"),
    ("FLAG_MOVE_TUTOR_TAUGHT_SLEEP_TALK", "Sleep Talk", "Fortree · house"),
    ("FLAG_MOVE_TUTOR_TAUGHT_SUBSTITUTE", "Substitute", "Lilycove · Dept. Store roof"),
    ("FLAG_MOVE_TUTOR_TAUGHT_DYNAMICPUNCH", "DynamicPunch", "Mossdeep City"),
    ("FLAG_MOVE_TUTOR_TAUGHT_DOUBLE_EDGE", "Double-Edge", "Sootopolis · Pokémon Center"),
    ("FLAG_MOVE_TUTOR_TAUGHT_EXPLOSION", "Explosion", "Pacifidlog · Pokémon Center"),
)
GIFTS = (
    ("FLAG_RECEIVED_MIRACLE_SEED", "Miracle Seed", "Petalburg Woods · girl"),
    ("FLAG_RECEIVED_TM_BULLET_SEED", "TM09 Bullet Seed", "Route 104 · boy below the flower shop"),
    ("FLAG_RECEIVED_CHESTO_BERRY_ROUTE_104", "Chesto Berry", "Route 104 · woman near Rustboro"),
    (
        "FLAG_RECEIVED_WHITE_HERB",
        "White Herb",
        "Route 104 · florist outside the flower shop (appears once you have met the "
        "shop owner and hold the Dynamo Badge)",
    ),
    ("FLAG_RECEIVED_PREMIER_BALL_RUSTBORO", "Premier Ball", "Rustboro · Flat2 2F, boy"),
    (
        "FLAG_RECEIVED_REPEAT_BALL",
        "Repeat Ball",
        "Route 116 · Devon employee by Rusturf Tunnel (after you deliver the Devon Goods)",
    ),
    ("FLAG_RECEIVED_SILK_SCARF", "Silk Scarf", "Dewford · House2, man"),
    (
        "FLAG_RECEIVED_TM_SLUDGE_BOMB",
        "TM36 Sludge Bomb",
        "Dewford · Hall, man (appears after you beat Norman)",
    ),
    ("FLAG_RECEIVED_SOFT_SAND", "Soft Sand", "Route 109 · girl on the beach"),
    ("FLAG_RECEIVED_TM_TORMENT", "TM41 Torment", "Slateport · Battle Tent lobby"),
    ("FLAG_RECEIVED_TM_THIEF", "TM46 Thief", "Slateport · Oceanic Museum 1F, Aqua grunt"),
    (
        "FLAG_RECEIVED_20_COINS",
        "20 Coins",
        "Mauville · Game Corner man (needs a Coin Case holding 0 coins)",
    ),
    ("FLAG_RECEIVED_STARTER_DOLL", "Starter doll", "Mauville · Game Corner girl (answer YES)"),
    ("FLAG_RECEIVED_TM_ATTRACT", "TM45 Attract", "Verdanturf · Battle Tent lobby"),
    ("FLAG_RECEIVED_TM_ROAR", "TM05 Roar", "Route 114 · gentleman near the Fossil Maniac's house"),
    ("FLAG_RECEIVED_TM_DIG", "TM28 Dig", "Route 114 · Fossil Maniac's house"),
    (
        "FLAG_RECEIVED_SECRET_POWER",
        "TM43 Secret Power",
        "Route 111 · boy north of the desert (making a Secret Base also counts)",
    ),
    ("FLAG_RECEIVED_CHARCOAL", "Charcoal", "Lavaridge · Herb Shop, old man"),
    (
        "FLAG_RECEIVED_TM_GIGA_DRAIN",
        "TM19 Giga Drain",
        "Route 123 · girl at the east end (needs a Grass-type in the party)",
    ),
    ("FLAG_RECEIVED_TM_REST", "TM44 Rest", "Lilycove · House2, man"),
    ("FLAG_RECEIVED_CLEANSE_TAG", "Cleanse Tag", "Mt. Pyre 1F · old woman"),
    ("FLAG_RECEIVED_TM_SNATCH", "TM49 Snatch", "S.S. Tidal · cabins, man"),
    ("FLAG_RECEIVED_SUN_STONE_MOSSDEEP", "Sun Stone", "Mossdeep · Space Center 1F, sailor"),
    ("FLAG_RECEIVED_KINGS_ROCK", "King's Rock", "Mossdeep · boy by Steven's house (answer YES)"),
    (
        "FLAG_RECEIVED_FOCUS_BAND",
        "Focus Band",
        "Shoal Cave · low-tide lower room, Black Belt (enter at low tide: game clock "
        "03:00–08:59 or 15:00–20:59)",
    ),
    ("FLAG_RECEIVED_TM_BRICK_BREAK", "TM31 Brick Break", "Sootopolis · House1, Black Belt"),
    ("FLAG_RECEIVED_WAILMER_DOLL", "Wailmer Doll", "Sootopolis · House6, woman (answer YES)"),
)
WIFE_BERRIES = (
    ("FLAG_RECEIVED_SPELON_BERRY", "Spelon Berry", "Great Battle"),
    ("FLAG_RECEIVED_PAMTRE_BERRY", "Pamtre Berry", "Challenge Contest"),
    ("FLAG_RECEIVED_WATMEL_BERRY", "Watmel Berry", "Overwhelming Latias"),
    ("FLAG_RECEIVED_DURIN_BERRY", "Durin Berry", "Cool Latios"),
    ("FLAG_RECEIVED_BELUE_BERRY", "Belue Berry", "Super Hustle"),
)
WIFE_BERRIES_REQUIRED = 4
SCOTT_REWARDS = (
    ("FLAG_SCOTT_GIVES_BATTLE_POINTS", "Battle Points"),
    ("FLAG_COLLECTED_ALL_SILVER_SYMBOLS", "Lansat Berry (all Silver Symbols)"),
    ("FLAG_COLLECTED_ALL_GOLD_SYMBOLS", "Starf Berry (all Gold Symbols)"),
    ("FLAG_RECEIVED_SILVER_SHIELD", "Silver Shield (50-win Tower streak)"),
    ("FLAG_RECEIVED_GOLD_SHIELD", "Gold Shield (100-win Tower streak)"),
)
TENT_CHOICE_IDS = (31, 32)
DOLLS_EXCLUDED = frozenset(
    {
        "DECOR_SEEDOT_DOLL",
        "DECOR_REGIROCK_DOLL",
        "DECOR_REGICE_DOLL",
        "DECOR_REGISTEEL_DOLL",
    }
)
DECORATION_SETS = (
    (537148, "Furniture", ("desk", "chair", "plant")),
    (537149, "Fun set", ("ornament", "poster")),
    (537150, "Comfort set", ("mat", "cushion")),
    (537151, "Dolls", ("doll",)),
)
MISSING_PREVIEW = 4
SOURCE_PREVIEW = 2


@dataclass(frozen=True, slots=True)
class Goal:
    title: str
    have: int
    total: int
    achievements: tuple[int, ...] = ()
    missing: tuple[str, ...] = ()
    hint: str = ""
    note: str = ""

    @property
    def done(self) -> bool:
        return self.have >= self.total


@dataclass(frozen=True, slots=True)
class ApprenticeRecord:
    level_mode: int
    questions: int
    species: tuple[int, ...]

    @property
    def threshold(self) -> int:
        return APPRENTICE_THRESHOLDS[self.questions]

    @property
    def level_label(self) -> str:
        return "Lv 50" if self.level_mode == 1 else "Open Lv"


def _u16(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset : offset + 2], "little")


def _u32(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset : offset + 4], "little")


def _has_flag(flag_ids: dict[str, int], flags: bytes, name: str) -> bool:
    flag_id = flag_ids.get(name)
    return (
        flag_id is not None
        and flag_id // 8 < len(flags)
        and bool(flags[flag_id // 8] & (1 << (flag_id % 8)))
    )


def _read(memory: MemoryReader, address: int, size: int, label: str) -> bytes:
    data = memory.read_memory(address, size)
    if len(data) != size:
        raise RetroArchError(f"Emerald {label} read was incomplete")
    return data


def format_hill_time(frames: int) -> str:
    minutes, rest = divmod(frames, 3600)
    return f"{minutes}:{rest // 60:02d}.{(rest % 60) * 168 // 100:02d}"


def decode_apprentices(data: bytes, trainer_id: bytes) -> tuple[ApprenticeRecord, ...]:
    """Saved apprentices trained by this player; a bad checksum is wiped by the game."""
    records = []
    for index in range(APPRENTICE_COUNT):
        record = data[index * APPRENTICE_SIZE : (index + 1) * APPRENTICE_SIZE]
        level_mode = (record[0] >> 5) & 3
        questions = record[1]
        if (
            not level_mode
            or level_mode > 2
            or questions >= len(APPRENTICE_THRESHOLDS)
            or record[0x44] == 0xFF
            or record[0x40:0x44] != trainer_id
        ):
            continue
        records.append(
            ApprenticeRecord(
                level_mode,
                questions,
                tuple(_u16(record, 4 + slot * 12) for slot in range(4)),
            )
        )
    return tuple(records)


def master_categories(
    winners: bytes, party: tuple[PokemonState, ...], trainer_id: int
) -> frozenset[int]:
    """Categories with a Master Rank win the save or the party can still prove.

    Contest Hall entries 0-7 start as NPC winners (including Master ones), so a
    hall entry only counts when its trainer ID is the player's. Museum entries
    8-12 are only ever written for the player's own Master win.
    """
    found: set[int] = set()
    for index in range(CONTEST_WINNER_COUNT):
        entry = winners[index * CONTEST_WINNER_SIZE : (index + 1) * CONTEST_WINNER_SIZE]
        if not _u16(entry, 8) or entry[0x1E] != CONTEST_RANK_MASTER:
            continue
        if index >= MUSEUM_FIRST_ENTRY:
            category = index - MUSEUM_FIRST_ENTRY
        elif _u32(entry, 4) == trainer_id:
            category = entry[0x0A]
        else:
            continue
        if category < len(CONTEST_NAMES):
            found.add(category)
    for member in party:
        for category in range(len(CONTEST_NAMES)):
            if (member.ribbons >> (category * 3)) & 7 >= len(RIBBON_RANKS) - 1:
                found.add(category)
    return frozenset(found)


class ChecklistBuilder:
    def __init__(
        self,
        decorations: dict[str, dict],
        flag_ids: dict[str, int],
        item_names: dict[int, str],
        species_name: Callable[[int], str],
        ledger: ProgressLedger,
        defer_effect: Callable[[Callable[[], None]], None],
    ) -> None:
        self._decorations = {int(key): value for key, value in decorations.items()}
        self._flag_ids = flag_ids
        self._item_names = item_names
        self._species_name = species_name
        self._ledger = ledger
        self._defer_effect = defer_effect

    def sections(
        self,
        memory: MemoryReader,
        save_block_1: int,
        save_block_2: int,
        flags: bytes,
        party: tuple[PokemonState, ...],
        unlocked: frozenset[int],
    ) -> tuple[PanelSection, ...]:
        trainer_id = _read(memory, save_block_2 + TRAINER_ID_OFFSET, 4, "Trainer ID")
        room_and_inventory = _read(
            memory,
            save_block_1 + ROOM_DECORATIONS_OFFSET,
            DECORATION_INVENTORY_OFFSET
            + DECORATION_INVENTORY_SIZE
            - ROOM_DECORATIONS_OFFSET,
            "decoration",
        )
        room = room_and_inventory[:ROOM_DECORATION_SLOTS]
        inventory = room_and_inventory[
            DECORATION_INVENTORY_OFFSET - ROOM_DECORATIONS_OFFSET :
        ]
        base = _read(
            memory,
            save_block_1 + SECRET_BASE_DECORATIONS_OFFSET,
            SECRET_BASE_DECORATIONS_SIZE,
            "Secret Base",
        )
        items = _read(
            memory, save_block_1 + ITEM_POCKET_OFFSET, ITEM_POCKET_SIZE, "bag"
        )
        winners = _read(
            memory,
            save_block_1 + CONTEST_WINNERS_OFFSET,
            CONTEST_WINNER_COUNT * CONTEST_WINNER_SIZE,
            "contest winners",
        )
        hill = _read(memory, save_block_1 + TRAINER_HILL_TIMES_OFFSET, 16, "Trainer Hill")
        apprentices = _read(
            memory,
            save_block_2 + APPRENTICES_OFFSET,
            APPRENTICE_COUNT * APPRENTICE_SIZE,
            "apprentice",
        )
        streaks = _read(
            memory,
            save_block_2 + FRONTIER_OFFSET + FRONTIER_STREAKS_OFFSET,
            12,
            "Tower streak",
        )
        tent_data = _read(
            memory,
            save_block_2 + FRONTIER_OFFSET + FRONTIER_TENT_PRIZES_OFFSET,
            6,
            "Battle Tent",
        )

        masters = master_categories(
            winners, party, int.from_bytes(trainer_id, "little")
        )
        daily_now = frozenset(
            flag for flag, _ in DAILY_BERRY_GIFTS if self._flag(flags, flag)
        )
        tent_prizes = {
            tent: _u16(tent_data, TENT_PRIZE_OFFSETS[tent]) for tent in TENT_NAMES
        }
        self._defer_effect(
            lambda: self._record(daily_now, masters, tent_prizes)
        )

        paintings = frozenset(
            index
            for index in range(CONTEST_WINNER_COUNT - MUSEUM_FIRST_ENTRY)
            if _u16(
                winners,
                (MUSEUM_FIRST_ENTRY + index) * CONTEST_WINNER_SIZE + 8,
            )
        )
        collection = self._collection_goals(
            flags,
            party,
            inventory,
            room,
            base,
            items,
            paintings,
            self._ledger.daily_gifts | daily_now,
        )
        contest = self._contest_goals(
            masters | self._ledger.master_categories, party
        )
        frontier = self._frontier_goals(
            flags, hill, decode_apprentices(apprentices, trainer_id), streaks, tent_prizes
        )
        return tuple(
            section
            for section in (
                self._section(
                    "Collection goals",
                    "collection-goals",
                    "OPEN COLLECTION CHECKLIST",
                    collection,
                    unlocked,
                    priority=47,
                ),
                self._section(
                    "Master Rank contests",
                    "contest-master",
                    "OPEN CONTEST CHECKLIST",
                    contest,
                    unlocked,
                    priority=46,
                ),
                self._section(
                    "Frontier side goals",
                    "frontier-side-goals",
                    "OPEN SIDE GOALS",
                    frontier,
                    unlocked,
                    priority=21,
                ),
            )
            if section is not None
        )

    def _record(
        self,
        daily: frozenset[str],
        masters: frozenset[int],
        tent_prizes: dict[str, int],
    ) -> None:
        self._ledger.observe_daily(daily)
        self._ledger.observe_master(masters)
        self._ledger.observe_tents(tent_prizes)

    def _flag(self, flags: bytes, name: str) -> bool:
        return _has_flag(self._flag_ids, flags, name)

    def _collection_goals(
        self,
        flags: bytes,
        party: tuple[PokemonState, ...],
        inventory: bytes,
        room: bytes,
        base: bytes,
        items: bytes,
        paintings: frozenset[int],
        daily: frozenset[str],
    ) -> tuple[Goal, ...]:
        goals = [self._scarf_goal(flags, party)]
        tutors = [
            (name, place) for flag, name, place in TUTORS if not self._flag(flags, flag)
        ]
        goals.append(
            Goal(
                "Move tutors",
                len(TUTORS) - len(tutors),
                len(TUTORS),
                (537234,),
                tuple(f"{name} — {place}" for name, place in tutors),
            )
        )
        gifts = [
            (name, place) for flag, name, place in GIFTS if not self._flag(flags, flag)
        ]
        goals.append(
            Goal(
                "NPC gift items",
                len(GIFTS) - len(gifts),
                len(GIFTS),
                (537125,),
                tuple(f"{name} — {place}" for name, place in gifts),
                "Each NPC gives once; with a full bag the gift waits until you come "
                "back with room.",
                "The list is the achievement's own 27 gift flags; it unlocks when the "
                "last one is set.",
            )
        )
        phrases = [
            (berry, phrase)
            for flag, berry, phrase in WIFE_BERRIES
            if not self._flag(flags, flag)
        ]
        received = len(WIFE_BERRIES) - len(phrases)
        goals.append(
            Goal(
                "Berry Master's wife berries",
                min(received, WIFE_BERRIES_REQUIRED),
                WIFE_BERRIES_REQUIRED,
                (537235,),
                tuple(f"{berry} — say “{phrase}”" for berry, phrase in phrases),
                "Her phrase is chosen with Easy Chat; each phrase gives one berry.",
                "Phrase-to-berry mapping is from the game scripts; the 4-of-5 "
                "target is read from the achievement text.",
            )
        )
        goals.append(
            Goal(
                "Daily berry gifts seen",
                len(daily),
                len(DAILY_BERRY_GIFTS),
                (537236,),
                tuple(label for flag, label in DAILY_BERRY_GIFTS if flag not in daily),
                "Counted only while this overlay is running; each gift flag "
                "resets daily, so a gift taken with the overlay closed is not seen.",
            )
        )
        goals.append(self._ornament_goal(flags, paintings))
        owned = {item for item in inventory if item}
        for achievement, title, categories in DECORATION_SETS:
            goals.append(self._decoration_goal(achievement, title, categories, owned))
        for achievement, title, placed in (
            (537124, "Player room furniture", room),
            (57266, "Secret Base furniture", base),
        ):
            goals.append(
                Goal(
                    f"{title} placed",
                    sum(bool(value) for value in placed),
                    len(placed),
                    (achievement,),
                    hint="Counts filled placement slots; \"fully furnished\" "
                    "is read as every slot filled.",
                )
            )
        flutes = sorted(
            FLUTE_ITEM_IDS
            - {
                _u16(items, offset)
                for offset in range(0, len(items), 4)
            }
        )
        goals.append(
            Goal(
                "Flutes",
                len(FLUTE_ITEM_IDS) - len(flutes),
                len(FLUTE_ITEM_IDS),
                (537152,),
                tuple(
                    f"{self._item_names.get(item, f'Item {item}')} — Glass Workshop, "
                    "Route 113 (trade soot ash)"
                    for item in flutes
                ),
            )
        )
        return tuple(goals)

    def _scarf_goal(
        self, flags: bytes, party: tuple[PokemonState, ...]
    ) -> Goal:
        missing = []
        ready = 0
        lead = next((member for member in party if not member.is_egg), None)
        for flag, color, category in SCARVES:
            if self._flag(flags, flag):
                continue
            label = f"{color} scarf ({CONTEST_NAMES[category]})"
            candidates = [member for member in party if not member.is_egg]
            if lead is not None and candidates:
                best_member = max(candidates, key=lambda m: m.contest[category])
                value = lead.contest[category]
                if value >= SCARF_CONDITION:
                    ready += 1
                    label += f" — READY: lead {value}/{SCARF_CONDITION}"
                else:
                    label += (
                        f" — lead {value}/{SCARF_CONDITION}, best in party "
                        f"{self._species_name(best_member.species_id)} "
                        f"{best_member.contest[category]}"
                    )
            missing.append(label)
        hint = (
            "Slateport Pokémon Fan Club chairman: one scarf per conversation, "
            f"checked on your lead Pokémon for {SCARF_CONDITION}+ "
            "(Cool, Beauty, Cute, Smart, then Tough)."
        )
        if ready:
            hint = f"{ready} scarf(s) are ready right now. " + hint
        return Goal(
            "Rainbow scarves",
            len(SCARVES) - len(missing),
            len(SCARVES),
            (537232,),
            tuple(missing),
            hint,
        )

    def _ornament_goal(self, flags: bytes, paintings: frozenset[int]) -> Goal:
        received = self._flag(flags, "FLAG_RECEIVED_GLASS_ORNAMENT")
        missing = (
            ()
            if received
            else tuple(
                f"{CONTEST_NAMES[index]} painting"
                for index in range(len(CONTEST_NAMES))
                if index not in paintings
            )
        )
        return Goal(
            "Glass Ornament",
            len(CONTEST_NAMES) if received else len(paintings),
            len(CONTEST_NAMES),
            (537221,),
            missing,
            "A painting is offered after a Master Rank win with 800+ points; "
            "accept it at the Lilycove Museum artist.",
        )

    def _decoration_goal(
        self,
        achievement: int,
        title: str,
        categories: tuple[str, ...],
        owned: set[int],
    ) -> Goal:
        required = {
            item_id
            for item_id, entry in self._decorations.items()
            if entry["category"] in categories
            and entry["constant"] not in DOLLS_EXCLUDED
            and item_id not in TENT_CHOICE_IDS
        }
        missing = [self._decoration_label(item_id) for item_id in sorted(required - owned)]
        have = len(required & owned)
        total = len(required)
        if achievement == 537149:
            total += 1
            if owned & set(TENT_CHOICE_IDS):
                have += 1
            else:
                missing.append("Red Tent or Blue Tent — Route 110 · Trick House (pick one)")
        return Goal(title, have, total, (achievement,), tuple(missing))

    def _decoration_label(self, item_id: int) -> str:
        entry = self._decorations[item_id]
        sources = entry["sources"]
        where = "; ".join(sources[:SOURCE_PREVIEW]) if sources else "no shop; special reward"
        extra = len(sources) - SOURCE_PREVIEW
        return f"{entry['name']} — {where}{f' +{extra}' if extra > 0 else ''}"

    def _contest_goals(
        self, masters: frozenset[int], party: tuple[PokemonState, ...]
    ) -> tuple[Goal, ...]:
        goals = []
        for category, achievement in enumerate(MASTER_ACHIEVEMENTS):
            name = CONTEST_NAMES[category]
            ranks = [
                ((member.ribbons >> (category * 3)) & 7, member) for member in party
            ]
            ranks = [entry for entry in ranks if entry[0]]
            ranks.sort(key=lambda entry: -entry[0])
            eligible = [
                self._species_name(member.species_id)
                for rank, member in ranks
                if rank >= len(RIBBON_RANKS) - 2
            ]
            if category in masters:
                note = "Master Rank win recorded"
            elif eligible:
                note = "Can enter Master now: " + ", ".join(eligible)
            elif ranks:
                rank, member = ranks[0]
                note = (
                    f"Needs the Hyper ribbon first — best is "
                    f"{self._species_name(member.species_id)} "
                    f"({RIBBON_RANKS[min(rank, 4)]})"
                )
            else:
                note = "No party Pokémon has a ribbon in this category yet"
            condition = max(
                ((member.contest[category], member) for member in party),
                key=lambda entry: entry[0],
                default=None,
            )
            hint = (
                f"Highest {name} condition: "
                f"{self._species_name(condition[1].species_id)} {condition[0]}"
                if condition
                else ""
            )
            goals.append(
                Goal(
                    f"{name} Master Rank",
                    int(category in masters),
                    1,
                    (achievement,),
                    () if category in masters else (note,),
                    hint,
                )
            )
        return tuple(goals)

    def _frontier_goals(
        self,
        flags: bytes,
        hill: bytes,
        apprentices: tuple[ApprenticeRecord, ...],
        streaks: bytes,
        tent_prizes: dict[str, int],
    ) -> tuple[Goal, ...]:
        goals = []
        for index, (achievement, title, mode) in enumerate(HILL_MODES):
            time = _u32(hill, index * 4)
            cleared = 0 < time < TRAINER_HILL_UNSET_TIME
            goals.append(
                Goal(
                    f"Trainer Hill · {mode}",
                    int(cleared),
                    1,
                    (achievement,),
                    () if cleared else (f"{title}: not cleared",),
                    f"Best time {format_hill_time(time)}" if cleared else "",
                )
            )
        goals.extend(self._apprentice_goals(apprentices, streaks))
        for tent in TENT_NAMES:
            won = self._ledger.tent_won(tent) or bool(tent_prizes.get(tent))
            collected = self._ledger.tent_collected(tent)
            if collected:
                status = ""
            elif tent_prizes.get(tent):
                status = "Won — collect the prize from the attendant"
            elif won:
                status = "Win seen; prize collection was not observed"
            else:
                status = "No win seen yet"
            goals.append(
                Goal(
                    f"{TENT_LABELS[tent]} Battle Tent",
                    int(collected),
                    1,
                    (TENT_ACHIEVEMENTS[tent],),
                    (status,) if status else (),
                    "The save keeps no win flag; this is only what the overlay "
                    "saw happen while it was running.",
                )
            )
        rewards = [
            label for flag, label in SCOTT_REWARDS if not self._flag(flags, flag)
        ]
        goals.append(
            Goal(
                "Scott's rewards",
                len(SCOTT_REWARDS) - len(rewards),
                len(SCOTT_REWARDS),
                (537240,),
                tuple(rewards),
                note="Reward list is taken from Scott's House scripts; the "
                "achievement text only says every reward.",
            )
        )
        return tuple(goals)

    def _apprentice_goals(
        self, records: tuple[ApprenticeRecord, ...], streaks: bytes
    ) -> tuple[Goal, ...]:
        goals = [
            Goal(
                "Apprentice trained",
                int(bool(records)),
                1,
                (537237,),
                () if records else ("No finished apprentice in this save",),
            )
        ]
        singles = []
        multis = []
        for record in records:
            level = record.level_mode - 1
            streak = _u16(streaks, level * 2)
            multis_streak = _u16(streaks, 8 + level * 2)
            threshold = record.threshold
            if streak == threshold:
                singles.append(
                    f"{record.level_label}: the next Tower Singles opponent is "
                    f"your apprentice (streak {streak})"
                )
            elif streak < threshold:
                singles.append(
                    f"{record.level_label}: win until the Tower Singles streak is "
                    f"{threshold} ({threshold - streak} more); your apprentice is "
                    "the next opponent"
                )
            else:
                singles.append(
                    f"{record.level_label}: streak {streak} is already past "
                    f"{threshold}; only a new streak can meet it"
                )
            names = ", ".join(self._species_name(species) for species in record.species)
            if threshold // STAGES_PER_CHALLENGE <= multis_streak // STAGES_PER_CHALLENGE:
                gate = "eligible now"
            else:
                gate = f"needs a Multis streak of {STAGES_PER_CHALLENGE} first"
            multis.append(
                f"{record.level_label}: {gate}; bring two Pokémon so that at "
                f"least 3 of [{names}] are absent from them"
            )
        goals.append(
            Goal(
                "Defeat apprentice (Tower Singles)",
                0,
                1,
                (537238,),
                tuple(singles) or ("Train an apprentice first",),
            )
        )
        goals.append(
            Goal(
                "Team up with apprentice (Tower Multis)",
                0,
                1,
                (537239,),
                tuple(multis) or ("Train an apprentice first",),
                "An apprentice partner appears in the Multis lobby when eligible.",
            )
        )
        return tuple(goals)

    def _section(
        self,
        title: str,
        key: str,
        action_label: str,
        goals: tuple[Goal, ...],
        unlocked: frozenset[int],
        priority: int,
    ) -> PanelSection | None:
        visible = [
            goal
            for goal in goals
            if not goal.achievements
            or not all(item in unlocked for item in goal.achievements)
        ]
        if not visible:
            return None
        rows = tuple(self._goal_row(goal) for goal in visible)
        details: list[PanelRow] = []
        for goal in visible:
            details.append(PanelRow(self._heading(goal), emphasis="heading"))
            details.extend(
                PanelRow(line, goal.done) for line in goal.missing
            )
            if goal.hint:
                details.append(PanelRow(goal.hint, emphasis="muted"))
            if goal.note:
                details.append(PanelRow(f"Assumption: {goal.note}", emphasis="muted"))
        pending = sum(not goal.done for goal in visible)
        return PanelSection(
            f"{title} · {pending} open",
            rows,
            preview_limit=5,
            actions=(
                PanelAction(action_label, title, tuple(details), key=f"{key}-details"),
            ),
            priority=priority,
            role="goals",
            compact_rows=(rows[0],),
            key=key,
        )

    @staticmethod
    def _heading(goal: Goal) -> str:
        names = ", ".join(
            f"{ACHIEVEMENTS[item][0]} ({ACHIEVEMENTS[item][1]} pts)"
            for item in goal.achievements
            if item in ACHIEVEMENTS
        )
        return f"{goal.title} {goal.have}/{goal.total}" + (f" · {names}" if names else "")

    @staticmethod
    def _goal_row(goal: Goal) -> PanelRow:
        preview = ", ".join(line.split(" — ")[0] for line in goal.missing[:MISSING_PREVIEW])
        extra = len(goal.missing) - MISSING_PREVIEW
        detail = ""
        if not goal.done and goal.missing:
            detail = preview + (f" +{extra} more" if extra > 0 else "")
        ready = sum(" — READY" in line for line in goal.missing)
        if ready:
            detail = f"{ready} ready now · {detail}"
        return PanelRow(
            f"{goal.title} {goal.have}/{goal.total}",
            goal.done,
            emphasis="success" if goal.done else "warning" if ready else "",
            progress=goal.have / goal.total if goal.total else None,
            detail=detail,
        )
