"""Wild Pokémon IV readout with an upgrade verdict.

The wild battler's IVs are read directly from battle memory. The verdict
compares its IV total against the best party or boxed Pokémon in the same evolution
family (family membership comes from the pinned decomp's evolution edges),
so a wild Ralts is measured against your Gardevoir.
"""

from retroarch_overlay.models import PanelChip, PanelRow, PanelSection

from .state import (
    BattlePokemonState,
    NATURE_NAMES,
    PokemonState,
    STAT_NAMES,
    StoredPokemonState,
)
from .text import display_species


def build_family_map(
    evolutions: dict[str, list[dict[str, str]]]
) -> dict[str, str]:
    """Species → stable family identifier via union-find over evolution edges."""
    parent: dict[str, str] = {}

    def find(species: str) -> str:
        parent.setdefault(species, species)
        while parent[species] != species:
            parent[species] = parent[parent[species]]
            species = parent[species]
        return species

    def union(first: str, second: str) -> None:
        root_first, root_second = find(first), find(second)
        if root_first != root_second:
            parent[root_second] = root_first

    for species, edges in evolutions.items():
        for edge in edges:
            target = edge.get("target")
            if target:
                union(species, target)
    # Canonicalize every component to its lexicographically first member so
    # the identifier does not depend on iteration order.
    members: dict[str, list[str]] = {}
    for species in parent:
        members.setdefault(find(species), []).append(species)
    canonical = {}
    for group in members.values():
        family = min(group)
        for species in group:
            canonical[species] = family
    return canonical


class WildScout:
    def __init__(self, family_map: dict[str, str]) -> None:
        self._family_map = family_map

    def family_of(self, species: str) -> str:
        return self._family_map.get(species, species)

    def section(
        self,
        opponent: BattlePokemonState,
        party: tuple[PokemonState, ...],
        boxed: tuple[StoredPokemonState, ...] = (),
        *,
        box_error: str = "",
        box_scan_progress: tuple[int, int] | None = None,
    ) -> PanelSection | None:
        ivs = opponent.ivs
        total = sum(ivs)
        nature = NATURE_NAMES[opponent.personality % len(NATURE_NAMES)]
        rows = [
            PanelRow(
                " · ".join(
                    f"{name} {value}" for name, value in zip(STAT_NAMES, ivs)
                ),
                tooltip="Individual values read from battle memory (0-31 each).",
            ),
            PanelRow(
                f"IV total {total}/186 · {nature}",
                progress=total / 186,
                progress_color="accent",
            ),
        ]
        rows.append(self._verdict_row(opponent, party, boxed, total))
        if (
            box_scan_progress is not None
            and box_scan_progress[0] < box_scan_progress[1]
            and not box_error
        ):
            rows.append(
                PanelRow(
                    f"PC box scan {box_scan_progress[0]}/{box_scan_progress[1]}",
                    emphasis="muted",
                )
            )
        if box_error:
            rows.append(
                PanelRow(
                    f"Box comparison unavailable · {box_error}",
                    emphasis="muted",
                )
            )
        return PanelSection(
            f"Wild IVs · {display_species(opponent.species)}",
            tuple(rows),
            priority=7,
            role="urgent",
            compact_rows=(rows[1],),
            key="wild-ivs",
        )

    def _verdict_row(
        self,
        opponent: BattlePokemonState,
        party: tuple[PokemonState, ...],
        boxed: tuple[StoredPokemonState, ...],
        total: int,
    ) -> PanelRow:
        family = self.family_of(opponent.species)
        best = None
        for member in party:
            if member.is_egg or self.family_of(member.species) != family:
                continue
            member_total = sum(member.ivs)
            if best is None or member_total > best[0]:
                best = (
                    member_total,
                    member.species,
                    f"Party slot {member.slot + 1}",
                )
        for stored in boxed:
            member = stored.pokemon
            if member.is_egg or self.family_of(member.species) != family:
                continue
            member_total = sum(member.ivs)
            if best is None or member_total > best[0]:
                best = (
                    member_total,
                    member.species,
                    f"Box {stored.box}, slot {stored.slot}",
                )
        if best is None:
            return PanelRow(
                "No party or boxed Pokémon in this evolution line",
                emphasis="muted",
            )
        best_total, species, source = best
        difference = total - best_total
        if difference > 0:
            return PanelRow(
                f"Better than your {display_species(species)} ({best_total}) · {source}",
                emphasis="success",
                chips=(PanelChip(f"UPGRADE +{difference}", "#27824a"),),
            )
        if difference == 0:
            return PanelRow(
                f"Same IV total as your {display_species(species)} ({best_total}) · {source}",
                emphasis="muted",
                chips=(PanelChip("TIED", "#687064"),),
            )
        return PanelRow(
            f"Your {display_species(species)} is better ({best_total}) · {source}",
            emphasis="muted",
            chips=(PanelChip(f"{difference} IVs", "#687064"),),
        )
