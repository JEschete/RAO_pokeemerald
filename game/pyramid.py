"""Battle Pyramid floors, rebuilt the way battle_pyramid.c stitches them.

A floor is a 4x4 grid of 8x8 LAYOUT_BATTLE_PYRAMID_SQUARE blocks picked from
frontier.pyramidRandoms, so the catalog's 8x8 placeholder layout can neither
show it nor place the player. This regenerates the real 32x32 floor, its
palette and its object events for the map window.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from retroarch_overlay.core.contracts import MemoryReader
from retroarch_overlay.models import MapDocument, MapLayer, MapOverlay, MapWaypoint
from retroarch_overlay.retroarch import RetroArchError

from .frontier import FRONTIER_OFFSET, FRONTIER_SIZE
from .mapdata import (
    KIND_BUILDING,
    KIND_ITEM,
    KIND_TRAINER,
    EmeraldMapCatalog,
    EmeraldMapImages,
)
from .mapoverlays import COMPLETED_TEXT


FLOOR_MAP_ID = "MAP_BATTLE_FRONTIER_BATTLE_PYRAMID_FLOOR"
SQUARE_LAYOUT = "LAYOUT_BATTLE_PYRAMID_SQUARE{:02d}"
FLOOR_COUNT = 7  # FRONTIER_STAGES_PER_CHALLENGE; 7 means warping to the Top
SQUARES_WIDE = 4  # PYRAMID_FLOOR_SQUARES_WIDE and _HIGH
SQUARE_COUNT = SQUARES_WIDE * SQUARES_WIDE
SQUARE_SIZE = 8
FLOOR_SIZE = SQUARES_WIDE * SQUARE_SIZE
# BattlePyramid_WarpToNextFloor lands the player on (1, 1) for a couple of
# frames before the new floor moves them onto its entrance.
WARP_LANDING = (1, 1)

# Offsets inside the frontier block (global.h).
CHALLENGE_BATTLE_NUM = 0x666
PYRAMID_RANDOMS = 0x7D6
PYRAMID_TRAINER_FLAGS = 0x7DE
OBJECT_EVENT_TEMPLATES_OFFSET = 0xC70  # SaveBlock1.objectEventTemplates
OBJECT_EVENT_TEMPLATE_SIZE = 0x18
OBJECT_EVENTS_COUNT = 16
TEMPLATES_SIZE = OBJECT_EVENTS_COUNT * OBJECT_EVENT_TEMPLATE_SIZE
ITEM_BALL_GRAPHICS = 59  # OBJ_EVENT_GFX_ITEM_BALL

METATILE_ID_MASK = 0x03FF
COLLISION_ELEVATION_MASK = 0xFC00
METATILE_EXIT = 0x28E  # METATILE_BattlePyramid_Exit
METATILE_FLOOR = 0x28D  # METATILE_BattlePyramid_Floor

FLOOR_PALETTE = "graphics/battle_frontier/pyramid_floor.pal"
FLOOR_PALETTE_SLOT = 6  # Task_SetPyramidFloorPalette fills BG palette 6
PALETTE_COLORS = 16
IMAGE_PREFIX = "battle_pyramid_floor_"

# sPyramidFloorTemplates[].layoutOffsets: the squares each template draws from.
LAYOUT_OFFSETS = (
    (0, 0, 1, 1, 2, 2, 3, 3),
    (1, 1, 2, 2, 3, 3, 4, 4),
    (2, 2, 3, 3, 4, 4, 5, 5),
    (3, 3, 4, 4, 5, 5, 6, 6),
    (4, 4, 5, 5, 6, 6, 7, 7),
    (5, 6, 7, 8, 9, 10, 11, 12),
    (6, 7, 8, 9, 10, 11, 12, 13),
    (7, 8, 9, 10, 11, 12, 13, 14),
    (8, 9, 10, 11, 12, 13, 14, 15),
    (8, 9, 10, 11, 12, 13, 14, 15),
    (12, 13, 14, 12, 13, 14, 12, 13),
    (11,) * 8,
    (12,) * 8,
    (13,) * 8,
    (14,) * 8,
    (15,) * 8,
)
# sPyramidFloorTemplateOptions: (pyramidRandoms[3] % 100 below this, template).
TEMPLATE_OPTIONS = (
    (40, 0), (70, 1), (90, 2), (100, 3),
    (35, 1), (55, 2), (75, 3), (90, 4), (100, 10),
    (35, 2), (55, 3), (75, 4), (90, 5), (100, 11),
    (35, 3), (55, 4), (75, 5), (90, 6), (100, 12),
    (35, 4), (55, 5), (75, 6), (90, 7), (100, 13),
    (35, 5), (55, 6), (75, 7), (90, 8), (100, 14),
    (35, 6), (55, 7), (75, 8), (90, 9), (100, 15),
)
# sFloorTemplateOffsets: each floor's first option.
FLOOR_TEMPLATE_OFFSETS = (0, 4, 9, 14, 19, 24, 29)
# Fixed-facing trainer movement types (event_object_movement.h).
FACINGS = {
    0x07: "up",
    0x08: "down",
    0x09: "left",
    0x0A: "right",
    0x0D: "down and up",
    0x0E: "left and right",
    0x0F: "up and left",
    0x10: "up and right",
    0x11: "down and left",
    0x12: "down and right",
    0x13: "down, up and left",
    0x14: "down, up and right",
    0x15: "up, left and right",
    0x16: "down, left and right",
}


@dataclass(frozen=True, slots=True)
class PyramidFloor:
    number: int  # curChallengeBattleNum: 0 is floor 1
    randoms: tuple[int, int, int, int]
    template: int
    squares: tuple[int, ...]  # layout offset of each square, row by row
    entrance_square: int
    exit_square: int

    @property
    def key(self) -> str:
        return f"{self.number + 1}_" + "".join(f"{value:04x}" for value in self.randoms)

    def square_layout(self, square: int) -> str:
        # gMapLayouts[offset + LAYOUT_..._PYRAMID_FLOOR]: SQUARE01 follows FLOOR.
        return SQUARE_LAYOUT.format(self.squares[square] + 1)


def pyramid_floor(number: int, randoms: Sequence[int]) -> PyramidFloor:
    """GetPyramidFloorTemplateId, GetPyramidFloorLayoutOffsets and
    GetPyramidEntranceAndExitSquareIds for one floor."""
    if not 0 <= number < FLOOR_COUNT:
        raise ValueError(f"Battle Pyramid floor index {number} is out of range")
    if len(randoms) != 4:
        raise ValueError("Battle Pyramid floors need four pyramidRandoms")
    r0, r1, r2, r3 = (value & 0xFFFF for value in randoms)
    roll = r3 % 100
    template = next(
        (
            template
            for limit, template in TEMPLATE_OPTIONS[FLOOR_TEMPLATE_OFFSETS[number]:]
            if roll < limit
        ),
        0,
    )
    offsets = LAYOUT_OFFSETS[template]
    # The game shifts signed ints, but no square reads past bit 31, so
    # unsigned shifts pick the same bits.
    first = r0 | (r1 << 16)
    second = (r2 | (r3 << 16)) >> 8
    squares = tuple(offsets[(first >> (3 * i)) & 7] for i in range(8)) + tuple(
        offsets[(second >> (3 * i)) & 7] for i in range(8)
    )
    entrance = r3 % SQUARE_COUNT
    exit_square = r0 % SQUARE_COUNT
    if entrance == exit_square:
        entrance = (r3 + 1) % SQUARE_COUNT
        exit_square = (r0 + SQUARE_COUNT - 1) % SQUARE_COUNT
    return PyramidFloor(
        number, (r0, r1, r2, r3), template, squares, entrance, exit_square
    )


def read_floor(
    memory: MemoryReader, save_block_2: int
) -> tuple[PyramidFloor, int] | None:
    """The floor being played and its defeated-trainer bits, or None while the
    exit is warping the player up to the Top."""
    data = memory.read_memory(save_block_2 + FRONTIER_OFFSET, FRONTIER_SIZE)
    if len(data) != FRONTIER_SIZE:
        raise RetroArchError("Battle Pyramid floor read was incomplete")
    number = int.from_bytes(
        data[CHALLENGE_BATTLE_NUM : CHALLENGE_BATTLE_NUM + 2], "little"
    )
    if number >= FLOOR_COUNT:
        return None
    randoms = tuple(
        int.from_bytes(
            data[PYRAMID_RANDOMS + index * 2 : PYRAMID_RANDOMS + index * 2 + 2],
            "little",
        )
        for index in range(4)
    )
    return pyramid_floor(number, randoms), data[PYRAMID_TRAINER_FLAGS]


def compose_floor(
    floor: PyramidFloor, square_blocks: Sequence[bytes]
) -> tuple[bytes, tuple[int, int]]:
    """GenerateBattlePyramidFloorLayout: the 32x32 blockdata and the exit tile.
    Only the exit square keeps its exit; every other one becomes floor."""
    if len(square_blocks) != SQUARE_COUNT:
        raise ValueError(f"Battle Pyramid floors need {SQUARE_COUNT} squares")
    grid = bytearray(FLOOR_SIZE * FLOOR_SIZE * 2)
    exit_tile = None
    for square, blocks in enumerate(square_blocks):
        if len(blocks) < SQUARE_SIZE * SQUARE_SIZE * 2:
            raise ValueError(f"{floor.square_layout(square)} blockdata is short")
        left = (square % SQUARES_WIDE) * SQUARE_SIZE
        top = (square // SQUARES_WIDE) * SQUARE_SIZE
        for index in range(SQUARE_SIZE * SQUARE_SIZE):
            block = int.from_bytes(blocks[index * 2 : index * 2 + 2], "little")
            x = left + index % SQUARE_SIZE
            y = top + index // SQUARE_SIZE
            if (block & METATILE_ID_MASK) == METATILE_EXIT:
                if square == floor.exit_square:
                    exit_tile = (x, y)
                else:
                    block = (block & COLLISION_ELEVATION_MASK) | METATILE_FLOOR
            target = (y * FLOOR_SIZE + x) * 2
            grid[target : target + 2] = block.to_bytes(2, "little")
    if exit_tile is None:
        raise ValueError(f"Battle Pyramid floor {floor.number + 1} has no exit tile")
    return bytes(grid), exit_tile


def floor_waypoints(
    floor: PyramidFloor,
    exit_tile: tuple[int, int],
    templates: bytes,
    trainer_flags: int,
) -> tuple[MapWaypoint, ...]:
    """Trainers and item balls from SaveBlock1.objectEventTemplates, plus the
    exit stairs."""
    waypoints = []
    defeated_text, pending_text = COMPLETED_TEXT[KIND_TRAINER]
    for index in range(OBJECT_EVENTS_COUNT):
        entry = templates[
            index * OBJECT_EVENT_TEMPLATE_SIZE : (index + 1) * OBJECT_EVENT_TEMPLATE_SIZE
        ]
        # GetNumBattlePyramidObjectEvents stops at the first empty slot.
        if len(entry) < OBJECT_EVENT_TEMPLATE_SIZE or entry[0] == 0:
            break
        local_id = entry[0]
        x = int.from_bytes(entry[4:6], "little", signed=True)
        y = int.from_bytes(entry[6:8], "little", signed=True)
        if not (0 <= x < FLOOR_SIZE and 0 <= y < FLOOR_SIZE):
            # HidePyramidItem parks a picked-up ball at INT16_MAX.
            continue
        if entry[1] == ITEM_BALL_GRAPHICS:
            waypoints.append(
                MapWaypoint(
                    x, y, "Item ball", COMPLETED_TEXT[KIND_ITEM][1], KIND_ITEM, False, "item"
                )
            )
            continue
        # pyramidTrainerFlags bit n is the trainer with localId n + 1.
        defeated = bool((trainer_flags >> (local_id - 1)) & 1)
        if defeated:
            detail = defeated_text
        else:
            sight = int.from_bytes(entry[0x0E:0x10], "little")
            reach = f"sees {sight} tile{'' if sight == 1 else 's'}"
            facing = FACINGS.get(entry[9])
            detail = f"{pending_text}\n" + (
                f"Faces {facing} · {reach}" if facing else reach.capitalize()
            )
        waypoints.append(
            MapWaypoint(
                x, y, f"Trainer {local_id}", detail, KIND_TRAINER, defeated, "person"
            )
        )
    next_floor = floor.number + 2
    stairs = (
        f"Stairs up to floor {next_floor}"
        if next_floor <= FLOOR_COUNT
        else "Stairs up to the top"
    )
    # Never completed: hide-completed must keep the way out on the map.
    waypoints.append(
        MapWaypoint(*exit_tile, "Exit", stairs, KIND_BUILDING, None, "stairs-up")
    )
    return tuple(waypoints)


class PyramidFloorMap:
    """Swaps the placeholder floor layer for the floor being played."""

    def __init__(
        self,
        catalog: EmeraldMapCatalog,
        images: EmeraldMapImages,
        document: MapDocument,
    ) -> None:
        entry = next(
            (entry for entry in catalog.entries if entry.map_id == FLOOR_MAP_ID), None
        )
        if entry is None:
            raise ValueError("Emerald map catalog has no Battle Pyramid floor")
        layer = next(
            (layer for layer in document.layers if layer.key == entry.key), None
        )
        if layer is None:
            raise ValueError("Emerald map document has no Battle Pyramid floor layer")
        self._entry = entry
        self._images = images
        self._base_layer = replace(layer, procedural=True)
        self._base_document = self._with_layer(document, self._base_layer)
        self._document = self._base_document
        self._floor: PyramidFloor | None = None
        self._exit_tile = (0, 0)
        self._templates = b""
        self._hero: tuple[int, int] | None = None
        self._warping = False
        self._overlay_state: tuple[int, bytes] | None = None
        self._overlay: MapOverlay | None = None
        self._squares: dict[str, bytes] = {}

    @property
    def document(self) -> MapDocument:
        return self._document

    @property
    def overlay(self) -> MapOverlay | None:
        return self._overlay

    def handles(self, map_group: int, map_number: int) -> bool:
        return (map_group, map_number) == (self._entry.group, self._entry.number)

    def size(self, key: str) -> tuple[int, int] | None:
        if self._floor is None or key != self._entry.key:
            return None
        return FLOOR_SIZE, FLOOR_SIZE

    def hero_position(self, key: str, x: int, y: int) -> tuple[int, int]:
        """Where to draw the player standing on SaveBlock1.pos (x, y).

        On the warp landing the coordinates already belong to the next floor,
        so the hero stays where they left the floor still on screen.
        """
        if key == self._entry.key and self._warping and self._hero is not None:
            return self._hero
        return x, y

    def update(
        self, memory: MemoryReader, save_block_1: int, save_block_2: int
    ) -> None:
        state = read_floor(memory, save_block_2)
        if state is None:
            # Keep showing the floor just cleared while the exit warps upward.
            self._warping = False
            return
        floor, trainer_flags = state
        templates = memory.read_memory(
            save_block_1 + OBJECT_EVENT_TEMPLATES_OFFSET, TEMPLATES_SIZE
        )
        position = memory.read_memory(save_block_1, 4)
        if len(templates) != TEMPLATES_SIZE or len(position) != 4:
            raise RetroArchError("Battle Pyramid object read was incomplete")
        hero = (
            int.from_bytes(position[0:2], "little", signed=True),
            int.from_bytes(position[2:4], "little", signed=True),
        )
        changed = self._floor is None or floor.key != self._floor.key
        # LoadMapFromWarp loads the next floor's objects before
        # InitBattlePyramidMap moves the player from (1, 1) onto its entrance.
        # (1, 1) is plain floor in most squares, so it only means a warp here.
        self._warping = changed and hero == WARP_LANDING
        if not self._warping:
            self._hero = hero
        if changed:
            # On the stairs the next floor's numbers arrive before its objects.
            if templates == self._templates or self._warping:
                return
            self._show(floor)
        self._templates = templates
        if (trainer_flags, templates) != self._overlay_state:
            self._overlay_state = (trainer_flags, templates)
            self._overlay = MapOverlay(
                self._entry.key,
                floor_waypoints(floor, self._exit_tile, templates, trainer_flags),
            )

    def _show(self, floor: PyramidFloor) -> None:
        blocks, exit_tile = compose_floor(
            floor,
            [self._square(floor.square_layout(square)) for square in range(SQUARE_COUNT)],
        )
        name = IMAGE_PREFIX + floor.key
        layer = replace(
            self._base_layer,
            title=f"{self._base_layer.title} {floor.number + 1}",
            image_path=self._images.named_image_path(name),
            wrap_width=FLOOR_SIZE,
            wrap_height=FLOOR_SIZE,
            image_loader=lambda: self._render(name, floor.number, blocks),
        )
        self._document = self._with_layer(self._base_document, layer)
        self._floor = floor
        self._exit_tile = exit_tile
        self._overlay_state = None

    def _render(self, name: str, number: int, blocks: bytes) -> Path:
        colors = self._images.palette(FLOOR_PALETTE)
        palette = colors[number * PALETTE_COLORS : (number + 1) * PALETTE_COLORS]
        if len(palette) != PALETTE_COLORS:
            raise ValueError(f"Battle Pyramid palette has no floor {number + 1} colors")
        path = self._images.render_blocks(
            name,
            blocks,
            FLOOR_SIZE,
            FLOOR_SIZE,
            self._entry.layout_id,
            {FLOOR_PALETTE_SLOT: palette},
        )
        # Floors are one-offs: keep only the image of the floor on screen.
        for stale in path.parent.glob(f"{IMAGE_PREFIX}*.png"):
            if stale != path:
                try:
                    stale.unlink()
                except OSError:
                    pass
        return path

    def _square(self, layout_id: str) -> bytes:
        if layout_id not in self._squares:
            self._squares[layout_id] = self._images.blockdata(layout_id)
        return self._squares[layout_id]

    @staticmethod
    def _with_layer(document: MapDocument, layer: MapLayer) -> MapDocument:
        return replace(
            document,
            layers=tuple(
                layer if existing.key == layer.key else existing
                for existing in document.layers
            ),
        )
