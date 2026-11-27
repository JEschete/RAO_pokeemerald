import re
from dataclasses import dataclass
from typing import Any

from retroarch_overlay.models import PanelRow

from .poc_windows import CHAMPION_STAGE, OPEN, UPCOMING, PocWindow

BADGE_FLAG_START = 0x867
CHAMPION_FLAGS = ("FLAG_SYS_GAME_CLEAR", "FLAG_IS_CHAMPION")


@dataclass(frozen=True, slots=True)
class PocGate:
    badge: int
    leader: str
    target: int


POC_GATES = (
    PocGate(0, "Roxanne", 39),
    PocGate(2, "Wattson", 66),
    PocGate(3, "Flannery", 90),
    PocGate(1, "Brawly", 101),
    PocGate(4, "Norman", 101),
    PocGate(6, "Tate & Liza", 156),
    PocGate(7, "Juan", 167),
    PocGate(5, "Winona", 171),
)
FINAL_TARGET = 212
STARTER_FAMILIES = (
    ("SPECIES_TREECKO", "SPECIES_GROVYLE", "SPECIES_SCEPTILE"),
    ("SPECIES_TORCHIC", "SPECIES_COMBUSKEN", "SPECIES_BLAZIKEN"),
    ("SPECIES_MUDKIP", "SPECIES_MARSHTOMP", "SPECIES_SWAMPERT"),
)
ROOT_FOSSIL_FAMILY = frozenset(("SPECIES_LILEEP", "SPECIES_CRADILY"))
CLAW_FOSSIL_FAMILY = frozenset(("SPECIES_ANORITH", "SPECIES_ARMALDO"))
# Only one of these can be registered, and either satisfies the achievement.
EXCLUSIVE_GROUPS = (("SPECIES_LATIAS", "SPECIES_LATIOS"),)
FEEBAS_MAP = "MAP_ROUTE119"
MEOWTH_TRADE_MAP = "BattleFrontier_Lounge6"
ROAMING_LOCATION = "Roaming Hoenn"
OPEN_LIMIT = 80
ROD_LIMIT = 40
LATER_LIMIT = 30
CLOSED_LIMIT = 30


def stage_label(stage: int) -> str:
    """Where a stage sits between two gate leaders."""
    if stage <= 0:
        return f"before {POC_GATES[0].leader}"
    if stage >= CHAMPION_STAGE:
        return "after Champion"
    if stage >= len(POC_GATES):
        return f"after {POC_GATES[-1].leader}"
    return f"{POC_GATES[stage - 1].leader} → {POC_GATES[stage].leader}"


def closing_label(last_stage: int) -> str:
    """When an open window shuts, phrased for a tooltip."""
    if last_stage >= CHAMPION_STAGE:
        return "stays open"
    if last_stage >= len(POC_GATES):
        return "closes when you become Champion"
    return f"closes when you beat {POC_GATES[last_stage].leader}"


@dataclass(frozen=True, slots=True)
class AcquisitionSource:
    species: str
    stage: int
    method: str
    location: str
    rods: tuple[str, ...] = ()
    derived: bool = False


@dataclass(frozen=True, slots=True)
class Catchable:
    """A missing species that can be met at `source` while its window is open."""

    source: AcquisitionSource
    last_stage: int
    how: str


class PocPlanner:
    def __init__(
        self,
        knowledge: dict[str, Any],
        national_dex: dict[str, int],
        windows: dict[str, PocWindow] | None = None,
    ) -> None:
        self._national_dex = national_dex
        self._flag_ids = {
            name: int(value) for name, value in knowledge["flag_ids"].items()
        }
        self._windows = dict(windows or {})
        collected = self._collect_sources(knowledge)
        self._sources = self._propagate_evolutions(
            knowledge, {species: list(found) for species, found in collected.items()}
        )
        self._rods = tuple(_fishing_groups(knowledge))
        self._window_sources: dict[str, tuple[AcquisitionSource, ...]] = {}
        if self._windows:
            extended = {species: list(found) for species, found in collected.items()}
            for species, found in self._supplemental_sources(knowledge).items():
                extended.setdefault(species, []).extend(found)
            self._window_sources = self._propagate_evolutions(knowledge, extended)

    @property
    def has_windows(self) -> bool:
        return bool(self._windows)

    def stage(self, event_flags: bytes, flag_is_set: Any) -> int:
        """Leading gates beaten, or CHAMPION_STAGE once the game is cleared."""
        if any(
            name in self._flag_ids
            and flag_is_set(event_flags, self._flag_ids[name])
            for name in CHAMPION_FLAGS
        ):
            return CHAMPION_STAGE
        return next(
            (
                index
                for index, gate in enumerate(POC_GATES)
                if not flag_is_set(event_flags, BADGE_FLAG_START + gate.badge)
            ),
            len(POC_GATES),
        )

    def caught_count(self, caught_flags: bytes, event_flags: bytes) -> int:
        return sum(
            self._is_caught(species, caught_flags)
            for species in self.eligible_species(caught_flags, event_flags)
        )

    def eligible_species(
        self, caught_flags: bytes, event_flags: bytes
    ) -> frozenset[str]:
        eligible = set(self._sources)
        starter = next(
            (
                family
                for family in STARTER_FAMILIES
                if any(self._is_caught(species, caught_flags) for species in family)
            ),
            (),
        )
        eligible.update(starter)
        root_selected = self._named_flag(event_flags, "FLAG_CHOSE_ROOT_FOSSIL")
        claw_selected = self._named_flag(event_flags, "FLAG_CHOSE_CLAW_FOSSIL")
        if not root_selected and not claw_selected:
            root_selected = any(
                self._is_caught(species, caught_flags)
                for species in ROOT_FOSSIL_FAMILY
            )
            claw_selected = any(
                self._is_caught(species, caught_flags)
                for species in CLAW_FOSSIL_FAMILY
            )
        if root_selected:
            eligible.difference_update(CLAW_FOSSIL_FAMILY)
        elif claw_selected:
            eligible.difference_update(ROOT_FOSSIL_FAMILY)
        else:
            eligible.difference_update(ROOT_FOSSIL_FAMILY | CLAW_FOSSIL_FAMILY)
        return frozenset(eligible)

    def rows(
        self,
        caught_flags: bytes,
        event_flags: bytes,
        current_map: str,
        flag_is_set: Any,
    ) -> tuple[PanelRow, ...]:
        stage = self.stage(event_flags, flag_is_set)
        gate_index = min(stage, len(POC_GATES))
        gate = POC_GATES[gate_index] if gate_index < len(POC_GATES) else None
        owned_rods = self._owned_rods(event_flags, flag_is_set)
        windowed = bool(self._windows)
        if windowed:
            rows = [PanelRow("RA PROFESSOR OAK WINDOWS · TIMED BY BADGES")]
            target = (
                f"final target {FINAL_TARGET}"
                if gate is None
                else f"{gate.leader} needs {gate.target}"
            )
            rows.append(PanelRow(f"Window now · {stage_label(stage)} · {target}"))
        else:
            rows = [PanelRow("RA GATE ORDER · GENERATED ACQUISITION GUIDANCE")]
            if gate is None:
                rows.append(PanelRow(f"Final target · {FINAL_TARGET} caught"))
            else:
                rows.append(PanelRow(f"Before {gate.leader} · target {gate.target}"))
        if self._rods:
            rows.append(
                PanelRow(
                    "Rods · "
                    + " · ".join(
                        f"{_rod_name(rod)} {'have' if rod in owned_rods else 'missing'}"
                        for rod in self._rods
                    )
                )
            )
        candidates, source_index = self._candidates(caught_flags, event_flags)
        available: list[AcquisitionSource] = []
        needs_rod: list[AcquisitionSource] = []
        later: list[AcquisitionSource] = []
        closed: list[AcquisitionSource] = []

        def blocked(source: AcquisitionSource) -> bool:
            return bool(source.rods) and owned_rods.isdisjoint(source.rods)

        def category(source: AcquisitionSource) -> int:
            if windowed:
                state = self._windows[source.species].state(stage)
                if state == OPEN:
                    return 1 if blocked(source) else 0
                return 2 if state == UPCOMING else 3
            if source.stage > gate_index:
                return 2
            return 1 if blocked(source) else 0

        buckets = (available, needs_rod, later, closed)
        for species in candidates:
            sources = source_index.get(species)
            if not sources or self._is_registered(species, caught_flags):
                continue
            best = min(
                sources,
                key=lambda source: (
                    category(source),
                    blocked(source),
                    source.location != current_map,
                    source.stage,
                    source.method,
                    source.location,
                ),
            )
            buckets[category(best)].append(best)
        for bucket in (available, needs_rod):
            bucket.sort(
                key=lambda source: (
                    source.location != current_map,
                    source.stage,
                    self._national_dex.get(source.species, 9999),
                )
            )
        if windowed:
            later.sort(
                key=lambda source: (
                    self._windows[source.species].next_open(stage) or 99,
                    self._national_dex.get(source.species, 9999),
                )
            )
        else:
            later.sort(
                key=lambda source: (
                    source.stage,
                    self._national_dex.get(source.species, 9999),
                )
            )
        closed.sort(key=lambda source: self._national_dex.get(source.species, 9999))

        def listed(source: AcquisitionSource) -> PanelRow:
            window = self._windows.get(source.species) if windowed else None
            return self._row(
                source,
                owned_rods,
                f"window {window.describe(stage_label)}" if window else "",
            )

        heading = "OPEN NOW" if windowed else "AVAILABLE BY THIS GATE"
        rows.append(PanelRow(f"{heading} · {len(available)} MISSING"))
        rows.extend(listed(source) for source in available[:OPEN_LIMIT])
        if len(available) > OPEN_LIMIT:
            rows.append(
                PanelRow(f"...and {len(available) - OPEN_LIMIT} more available species")
            )
        if needs_rod:
            rows.append(PanelRow(f"NEEDS A ROD YOU LACK · {len(needs_rod)} MISSING"))
            rows.extend(listed(source) for source in needs_rod[:ROD_LIMIT])
            if len(needs_rod) > ROD_LIMIT:
                rows.append(
                    PanelRow(f"...and {len(needs_rod) - ROD_LIMIT} more need a rod")
                )
        if later:
            rows.append(
                PanelRow(f"OPENS LATER · {len(later)}" if windowed else "LATER SOURCES")
            )
            limit = LATER_LIMIT if windowed else 20
            rows.extend(listed(source) for source in later[:limit])
            if windowed and len(later) > limit:
                rows.append(PanelRow(f"...and {len(later) - limit} more later"))
        if closed:
            rows.append(PanelRow(f"WINDOW CLOSED · {len(closed)} MISSED"))
            rows.extend(listed(source) for source in closed[:CLOSED_LIMIT])
            if len(closed) > CLOSED_LIMIT:
                rows.append(PanelRow(f"...and {len(closed) - CLOSED_LIMIT} more closed"))
        return tuple(rows)

    def catchable_sources(
        self,
        caught_flags: bytes,
        event_flags: bytes,
        flag_is_set: Any,
    ) -> tuple[Catchable, ...]:
        """Where each missing species can be met right now, window permitting.

        Evolutions and breeding are left out: they happen wherever the player
        is, so they have no place on the map. Soonest-closing windows come
        first, then dex order.
        """
        if not self._windows:
            return ()
        stage = self.stage(event_flags, flag_is_set)
        owned_rods = self._owned_rods(event_flags, flag_is_set)
        candidates, source_index = self._candidates(caught_flags, event_flags)
        found = []
        for species in sorted(
            candidates, key=lambda name: self._national_dex.get(name, 9999)
        ):
            last_stage = self._windows[species].open_until(stage)
            if last_stage is None or self._is_registered(species, caught_flags):
                continue
            usable = [
                source
                for source in source_index.get(species, ())
                if not source.derived
                and not (source.rods and owned_rods.isdisjoint(source.rods))
            ]
            if not usable:
                continue
            # Later places are estimates, so they only hide behind a nearer one.
            earliest = min(source.stage for source in usable)
            for source in sorted(
                usable, key=lambda option: (option.location, option.method)
            ):
                if source.stage <= max(stage, earliest):
                    found.append(
                        Catchable(source, last_stage, _method_text(source, owned_rods))
                    )
        found.sort(key=lambda option: option.last_stage)
        return tuple(found)

    def _candidates(
        self, caught_flags: bytes, event_flags: bytes
    ) -> tuple[frozenset[str], dict[str, tuple[AcquisitionSource, ...]]]:
        eligible = self.eligible_species(caught_flags, event_flags)
        selected_starter = next(
            (
                family
                for family in STARTER_FAMILIES
                if any(species in eligible for species in family)
            ),
            (),
        )
        source_index = dict(self._window_sources if self._windows else self._sources)
        for index, species in enumerate(selected_starter):
            source_index.setdefault(
                species,
                (
                    AcquisitionSource(
                        species,
                        0 if index < 2 else 4,
                        "Starter evolution",
                        "LittlerootTown",
                        derived=True,
                    ),
                ),
            )
        if not self._windows:
            return eligible, source_index
        extras = set(self._window_sources) - set(self._sources)
        return frozenset((eligible | extras) & set(self._windows)), source_index

    def _is_registered(self, species: str, caught_flags: bytes) -> bool:
        if self._is_caught(species, caught_flags):
            return True
        return bool(self._windows) and any(
            species in group
            and any(self._is_caught(other, caught_flags) for other in group)
            for group in EXCLUSIVE_GROUPS
        )

    def _owned_rods(self, event_flags: bytes, flag_is_set: Any) -> frozenset[str]:
        owned = set()
        for rod in self._rods:
            flag_id = self._flag_ids.get(f"FLAG_RECEIVED_{rod.upper()}")
            if flag_id is None or flag_is_set(event_flags, flag_id):
                owned.add(rod)
        return frozenset(owned)

    def _named_flag(self, flags: bytes, name: str) -> bool:
        flag_id = self._flag_ids.get(name)
        return (
            flag_id is not None
            and flag_id // 8 < len(flags)
            and bool(flags[flag_id // 8] & (1 << (flag_id % 8)))
        )

    def _is_caught(self, species: str, caught_flags: bytes) -> bool:
        number = self._national_dex.get(species)
        if number is None or number <= 0:
            return False
        bit = number - 1
        return bit // 8 < len(caught_flags) and bool(caught_flags[bit // 8] & (1 << (bit % 8)))

    @staticmethod
    def _row(
        source: AcquisitionSource,
        owned_rods: frozenset[str],
        note: str = "",
    ) -> PanelRow:
        species = PocPlanner._species_name(source.species)
        location = location_name(source.location)
        text = f"{species} · {_method_text(source, owned_rods, True)} · {location}"
        return PanelRow(f"{text} · {note}" if note else text, False)

    @staticmethod
    def _build_sources(knowledge: dict[str, Any]) -> dict[str, tuple[AcquisitionSource, ...]]:
        return PocPlanner._propagate_evolutions(
            knowledge, PocPlanner._collect_sources(knowledge)
        )

    @staticmethod
    def _collect_sources(
        knowledge: dict[str, Any],
    ) -> dict[str, list[AcquisitionSource]]:
        sources: dict[str, list[AcquisitionSource]] = {}
        group = knowledge["encounter_group"]
        field_names = {field["type"] for field in group["fields"]}
        rod_groups = _fishing_groups(knowledge)
        rod_by_slot = {
            slot: rod for rod, slots in rod_groups.items() for slot in slots
        }
        for encounter in group["encounters"]:
            map_name = str(encounter["map"])
            stage = map_stage(map_name)
            for field_name in field_names:
                field = encounter.get(field_name)
                if not isinstance(field, dict):
                    continue
                method = field_name.replace("_mons", "").replace("_", " ").title()
                if field_name == "fishing_mons":
                    slot_rods: dict[str, set[str]] = {}
                    for slot, mon in enumerate(field.get("mons", ())):
                        slot_rods.setdefault(str(mon["species"]), set()).add(
                            rod_by_slot.get(slot, "")
                        )
                    for species, rods in slot_rods.items():
                        required = (
                            ()
                            if "" in rods
                            else tuple(rod for rod in rod_groups if rod in rods)
                        )
                        sources.setdefault(species, []).append(
                            AcquisitionSource(species, stage, method, map_name, required)
                        )
                    continue
                for mon in field.get("mons", ()):
                    source = AcquisitionSource(str(mon["species"]), stage, method, map_name)
                    sources.setdefault(source.species, []).append(source)
        excluded_maps = ("BIRTH_ISLAND", "FARAWAY_ISLAND", "NAVEL_ROCK", "SOUTHERN_ISLAND")
        for species, entries in knowledge["static_acquisitions"].items():
            for entry in entries:
                map_name = str(entry["map"])
                if any(value in map_name.upper() for value in excluded_maps):
                    continue
                sources.setdefault(species, []).append(
                    AcquisitionSource(
                        species,
                        map_stage(map_name),
                        str(entry["kind"]).title(),
                        map_name,
                    )
                )
        return sources

    @staticmethod
    def _propagate_evolutions(
        knowledge: dict[str, Any],
        sources: dict[str, list[AcquisitionSource]],
    ) -> dict[str, tuple[AcquisitionSource, ...]]:
        """Let evolutions inherit the earliest stage of the species they come from.

        An evolution is only added when it beats what the target already has
        in the same rod class, so every addition strictly lowers a stage and
        the loop ends.
        """
        changed = True
        while changed:
            changed = False
            for species, evolutions in knowledge["evolutions"].items():
                parents = sources.get(species, ())
                if not parents:
                    continue
                for evolution in evolutions:
                    if str(evolution["method"]).startswith("EVO_TRADE"):
                        continue
                    target = str(evolution["target"])
                    for needs_rod in (False, True):
                        group = [
                            source for source in parents if bool(source.rods) == needs_rod
                        ]
                        if not group:
                            continue
                        parent = min(group, key=lambda source: source.stage)
                        existing = [
                            source.stage
                            for source in sources.get(target, ())
                            if bool(source.rods) == needs_rod
                        ]
                        if existing and min(existing) <= parent.stage:
                            continue
                        sources.setdefault(target, []).append(
                            AcquisitionSource(
                                target,
                                parent.stage,
                                f"Evolve {PocPlanner._species_name(species)}",
                                parent.location,
                                parent.rods,
                                derived=True,
                            )
                        )
                        changed = True
        return {species: tuple(values) for species, values in sources.items()}

    def _supplemental_sources(
        self, knowledge: dict[str, Any]
    ) -> dict[str, list[AcquisitionSource]]:
        """Sources the encounter tables cannot show but the achievements require."""
        extra: dict[str, list[AcquisitionSource]] = {}

        def add(source: AcquisitionSource) -> None:
            if source.species not in self._sources:
                extra.setdefault(source.species, []).append(source)

        add(
            AcquisitionSource(
                "SPECIES_FEEBAS",
                map_stage(FEEBAS_MAP),
                "Fishing (Feebas tiles)",
                FEEBAS_MAP,
                self._rods,
            )
        )
        add(
            AcquisitionSource(
                "SPECIES_MEOWTH",
                map_stage(MEOWTH_TRADE_MAP),
                "Trade",
                MEOWTH_TRADE_MAP,
            )
        )
        for species in ("SPECIES_LATIAS", "SPECIES_LATIOS"):
            add(
                AcquisitionSource(
                    species,
                    CHAMPION_STAGE,
                    "Roamer (either counts)",
                    ROAMING_LOCATION,
                )
            )
        for species, evolutions in knowledge["evolutions"].items():
            if species in self._sources or species in extra:
                continue
            for evolution in evolutions:
                if str(evolution["method"]).startswith("EVO_TRADE"):
                    continue
                parents = self._sources.get(str(evolution["target"]), ())
                if not parents:
                    continue
                parent = min(parents, key=lambda source: source.stage)
                add(
                    AcquisitionSource(
                        species,
                        parent.stage,
                        f"Breed {PocPlanner._species_name(str(evolution['target']))}",
                        parent.location,
                        parent.rods,
                        derived=True,
                    )
                )
                break
        return extra

    @staticmethod
    def _species_name(species: str) -> str:
        return " ".join(word.capitalize() for word in species.removeprefix("SPECIES_").split("_"))


def _fishing_groups(knowledge: dict[str, Any]) -> dict[str, tuple[int, ...]]:
    for field in knowledge["encounter_group"]["fields"]:
        if field["type"] == "fishing_mons":
            groups = field.get("groups", {})
            return {
                name: tuple(int(slot) for slot in slots)
                for name, slots in sorted(
                    groups.items(), key=lambda item: min(item[1], default=99)
                )
            }
    return {}


def _rod_name(rod: str) -> str:
    return rod.replace("_", " ").title()


def _method_text(
    source: AcquisitionSource,
    owned_rods: frozenset[str],
    availability: bool = False,
) -> str:
    if not source.rods:
        return source.method
    usable = [rod for rod in source.rods if rod in owned_rods]
    rod = _rod_name(usable[0] if usable else source.rods[0])
    suffix = f" ({'have' if usable else 'need'})" if availability else ""
    return f"{source.method} · {rod}{suffix}"


def location_name(location: str) -> str:
    if location.startswith("MAP_") or location.isupper():
        return location.removeprefix("MAP_").replace("_", " ").title()
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", location).replace("_", " ")


def map_stage(map_name: str) -> int:
    normalized = map_name.upper().removeprefix("MAP_")
    route = re.match(r"ROUTE(\d+)", normalized)
    if route:
        number = int(route.group(1))
        if number <= 104 or number == 116:
            return 0
        if number <= 110 or number == 117:
            return 1
        if number <= 114:
            return 2
        if number == 115:
            return 3
        if number <= 123:
            return 5
        if number <= 128:
            return 6
        return 7
    stages = (
        (0, ("PETALBURG_WOODS", "RUSTURF_TUNNEL")),
        (1, ("DEWFORD", "GRANITE_CAVE", "SLATEPORT")),
        (2, ("FIERY_PATH", "JAGGED_PASS", "METEOR_FALLS", "MIRAGE_TOWER")),
        (5, ("LILYCOVE", "MT_PYRE", "SAFARI_ZONE", "MAGMA_HIDEOUT", "NEW_MAUVILLE", "ABANDONED_SHIP")),
        (6, ("MOSSDEEP", "SHOAL_CAVE", "SEAFLOOR_CAVERN", "UNDERWATER", "SOOTOPOLIS", "CAVE_OF_ORIGIN")),
        (7, ("PACIFIDLOG", "SKY_PILLAR")),
    )
    for stage, fragments in stages:
        if any(fragment in normalized for fragment in fragments):
            return stage
    return 8