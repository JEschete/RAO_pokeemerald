import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from PIL import Image

from game.adapter import EmeraldAdapter
from game.map_builder import load_map_catalog
from game.mapdata import (
    KIND_BUILDING,
    KIND_ITEM,
    KIND_TRAINER,
    MAP_KINDS,
    EmeraldMapImages,
    LayoutSpec,
    tileset_directory,
)
from game.pyramid import (
    CHALLENGE_BATTLE_NUM,
    FLOOR_MAP_ID,
    FLOOR_PALETTE,
    FLOOR_TEMPLATE_OFFSETS,
    ITEM_BALL_GRAPHICS,
    LAYOUT_OFFSETS,
    METATILE_EXIT,
    METATILE_FLOOR,
    OBJECT_EVENT_TEMPLATE_SIZE,
    OBJECT_EVENT_TEMPLATES_OFFSET,
    PYRAMID_RANDOMS,
    PYRAMID_TRAINER_FLAGS,
    TEMPLATE_OPTIONS,
    TEMPLATES_SIZE,
    PyramidFloorMap,
    compose_floor,
    floor_waypoints,
    pyramid_floor,
    read_floor,
)
from map_renderer import load_palette, load_tileset, render_layout
from retroarch_overlay.models import MapDocument, MapWaypoint
from test_emerald import POKEEMERALD_ROOT, FakeMemory, requires_pokeemerald
from test_emerald_map import solid_tileset


# Floor 5 of a live challenge; the floor rebuilt from these matched the
# game's gBackupMapLayout cell for cell.
LIVE_RANDOMS = (0xBC44, 0x49A2, 0xAADD, 0x150D)
NEXT_RANDOMS = (0x1357, 0x2468, 0x9BDF, 0x0ACE)
FLOOR_KEY = "battle_frontier_battle_pyramid_floor"
TRAINER_GRAPHICS = 100


def template(
    local_id: int,
    graphics: int,
    x: int,
    y: int,
    movement: int = 0x08,
    sight: int = 3,
) -> bytes:
    """One SaveBlock1.objectEventTemplates entry (global.fieldmap.h)."""
    entry = bytearray(OBJECT_EVENT_TEMPLATE_SIZE)
    entry[0] = local_id
    entry[1] = graphics
    entry[4:6] = x.to_bytes(2, "little", signed=True)
    entry[6:8] = y.to_bytes(2, "little", signed=True)
    entry[9] = movement
    entry[0x0E:0x10] = sight.to_bytes(2, "little")
    return bytes(entry)


def templates(*entries: bytes) -> bytes:
    return b"".join(entries).ljust(TEMPLATES_SIZE, b"\0")


class PyramidMemory(FakeMemory):
    def __init__(
        self,
        map_id: tuple[int, int] = (0, 0),
        position: tuple[int, int] = (1, 1),
    ) -> None:
        super().__init__(*map_id, player_position=position)
        self.templates = templates()
        self.set_floor(4, LIVE_RANDOMS)

    def set_floor(
        self, number: int, randoms: tuple[int, ...], trainer_flags: int = 0
    ) -> None:
        frontier = bytearray(self.frontier)
        frontier[CHALLENGE_BATTLE_NUM : CHALLENGE_BATTLE_NUM + 2] = number.to_bytes(
            2, "little"
        )
        for index, value in enumerate(randoms):
            offset = PYRAMID_RANDOMS + index * 2
            frontier[offset : offset + 2] = value.to_bytes(2, "little")
        frontier[PYRAMID_TRAINER_FLAGS] = trainer_flags
        self.frontier = bytes(frontier)

    def read_memory(self, address: int, size: int) -> bytes:
        if (address, size) == (
            self.save_block_1 + OBJECT_EVENT_TEMPLATES_OFFSET,
            TEMPLATES_SIZE,
        ):
            return self.templates
        return super().read_memory(address, size)


class PyramidFloorTests(unittest.TestCase):
    def test_live_floor_matches_the_game(self) -> None:
        floor = pyramid_floor(4, LIVE_RANDOMS)

        self.assertEqual(floor.template, 7)
        self.assertEqual(
            floor.squares,
            (11, 7, 8, 13, 10, 12, 7, 12, 9, 12, 13, 13, 7, 9, 12, 7),
        )
        self.assertEqual((floor.entrance_square, floor.exit_square), (13, 4))
        self.assertEqual(floor.square_layout(0), "LAYOUT_BATTLE_PYRAMID_SQUARE12")

    def test_entrance_moves_off_a_shared_exit_square(self) -> None:
        floor = pyramid_floor(0, (5, 0, 0, 0x15))

        self.assertEqual((floor.entrance_square, floor.exit_square), (6, 4))

    def test_warp_to_the_top_reads_as_no_floor(self) -> None:
        memory = PyramidMemory()
        memory.set_floor(7, LIVE_RANDOMS)

        self.assertIsNone(read_floor(memory, memory.save_block_2))

    def test_only_the_exit_square_keeps_its_stairs(self) -> None:
        floor = pyramid_floor(4, LIVE_RANDOMS)
        square = bytearray(128)
        # Every square's exit sits at its local (1, 1) above collision bits.
        square[18:20] = (0x3000 | METATILE_EXIT).to_bytes(2, "little")

        blocks, exit_tile = compose_floor(floor, [bytes(square)] * 16)

        cells = [
            int.from_bytes(blocks[index : index + 2], "little")
            for index in range(0, len(blocks), 2)
        ]
        self.assertEqual(exit_tile, (1, 9))
        self.assertEqual(cells[9 * 32 + 1], 0x3000 | METATILE_EXIT)
        self.assertEqual(cells.count(0x3000 | METATILE_FLOOR), 15)
        with self.assertRaises(ValueError):
            compose_floor(floor, [bytes(128)] * 16)

    def test_waypoints_show_trainers_items_and_the_stairs(self) -> None:
        objects = templates(
            template(1, TRAINER_GRAPHICS, 3, 4),
            template(2, TRAINER_GRAPHICS, 5, 6, movement=0x0E, sight=1),
            template(3, TRAINER_GRAPHICS, 7, 8, movement=0x01, sight=7),
            template(4, ITEM_BALL_GRAPHICS, 9, 10),
            # A picked-up ball is parked at INT16_MAX.
            template(5, ITEM_BALL_GRAPHICS, 0x7FFF, 0x7FFF),
            bytes(OBJECT_EVENT_TEMPLATE_SIZE),
            template(6, TRAINER_GRAPHICS, 11, 12),
        )

        waypoints = floor_waypoints(
            pyramid_floor(4, LIVE_RANDOMS), (4, 12), objects, 0b1
        )

        self.assertEqual(
            waypoints,
            (
                MapWaypoint(
                    3, 4, "Trainer 1", "Defeated", KIND_TRAINER, True, "person"
                ),
                MapWaypoint(
                    5,
                    6,
                    "Trainer 2",
                    "Not yet battled\nFaces left and right · sees 1 tile",
                    KIND_TRAINER,
                    False,
                    "person",
                ),
                MapWaypoint(
                    7,
                    8,
                    "Trainer 3",
                    "Not yet battled\nSees 7 tiles",
                    KIND_TRAINER,
                    False,
                    "person",
                ),
                MapWaypoint(
                    9, 10, "Item ball", "Still on the ground", KIND_ITEM, False, "item"
                ),
                MapWaypoint(
                    4,
                    12,
                    "Exit",
                    "Stairs up to floor 6",
                    KIND_BUILDING,
                    None,
                    "stairs-up",
                ),
            ),
        )
        top = floor_waypoints(pyramid_floor(6, LIVE_RANDOMS), (4, 12), templates(), 0)
        self.assertEqual(top[-1].detail, "Stairs up to the top")


class RenderBlocksTests(unittest.TestCase):
    def test_generated_blocks_render_with_runtime_palettes_swapped_in(self) -> None:
        primary = solid_tileset((1, 2, 3))
        secondary = solid_tileset((4, 5, 6))
        floor_colors = ((7, 8, 9),) * 16

        class Catalog:
            entries = ()

            @staticmethod
            def layout(layout_id: str) -> LayoutSpec:
                return LayoutSpec(
                    layout_id,
                    8,
                    8,
                    "gTileset_Building",
                    "gTileset_BattlePyramid",
                    "floor.bin",
                )

        def render(*args):
            args[-1].parent.mkdir(parents=True, exist_ok=True)
            args[-1].write_bytes(b"png")
            return args[-1]

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for kind, name in (("primary", "building"), ("secondary", "battle_pyramid")):
                (root / "data" / "tilesets" / kind / name).mkdir(parents=True)
            renderer = Mock(side_effect=render)
            images = EmeraldMapImages(
                Catalog(),
                root,
                root / "cache",
                Mock(
                    side_effect=lambda path: (
                        primary if path.parent.name == "primary" else secondary
                    )
                ),
                renderer,
            )

            path = images.render_blocks(
                "floor", bytes(8), 2, 2, "LAYOUT_FLOOR", {6: floor_colors}
            )
            images.render_blocks(
                "floor", bytes(8), 2, 2, "LAYOUT_FLOOR", {6: floor_colors}
            )

            renderer.assert_called_once()
            blocks, width, height, used_primary, used_secondary, output = (
                renderer.call_args.args
            )
            self.assertEqual(path, root / "cache" / "maps" / "floor.png")
            self.assertEqual((blocks, width, height, output), (bytes(8), 2, 2, path))
            self.assertIs(used_primary, primary)
            self.assertEqual(used_secondary.palettes[6], floor_colors)
            self.assertEqual(
                used_secondary.palettes[:6] + used_secondary.palettes[7:],
                secondary.palettes[:6] + secondary.palettes[7:],
            )


@requires_pokeemerald
class PyramidDecompTests(unittest.TestCase):
    def test_floor_generation_tables_match_the_decomp(self) -> None:
        source = (POKEEMERALD_ROOT / "src" / "battle_pyramid.c").read_text(
            encoding="utf-8"
        )

        def table(name: str) -> str:
            match = re.search(
                rf"{name}\[[^\]]*\](?:\[\d+\])?\s*=\s*\{{(.*?)\n\}};", source, re.S
            )
            assert match is not None, name
            return match.group(1)

        self.assertEqual(
            tuple(
                tuple(int(value) for value in offsets.split(","))
                for offsets in re.findall(
                    r"\.layoutOffsets = \{([^}]*)\}", table("sPyramidFloorTemplates")
                )
            ),
            LAYOUT_OFFSETS,
        )
        self.assertEqual(
            tuple(
                (int(limit), int(template_id))
                for limit, template_id in re.findall(
                    r"\{\s*(\d+),\s*(\d+)\}", table("sPyramidFloorTemplateOptions")
                )
            ),
            TEMPLATE_OPTIONS,
        )
        self.assertEqual(
            tuple(int(value) for value in re.findall(r"\d+", table("sFloorTemplateOffsets"))),
            FLOOR_TEMPLATE_OFFSETS,
        )
        layouts = json.loads(
            (POKEEMERALD_ROOT / "data" / "layouts" / "layouts.json").read_text(
                encoding="utf-8"
            )
        )["layouts"]
        ids = [layout.get("id") for layout in layouts]
        floor = ids.index("LAYOUT_BATTLE_FRONTIER_BATTLE_PYRAMID_FLOOR")
        # gMapLayouts[offset + LAYOUT_..._FLOOR] is layout id offset + FLOOR + 1.
        self.assertEqual(
            ids[floor + 1 : floor + 17],
            [f"LAYOUT_BATTLE_PYRAMID_SQUARE{number:02d}" for number in range(1, 17)],
        )


@requires_pokeemerald
class PyramidFloorMapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.catalog = load_map_catalog(POKEEMERALD_ROOT)

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.cache = Path(directory.name)
        images = EmeraldMapImages(
            self.catalog,
            POKEEMERALD_ROOT,
            self.cache,
            load_tileset,
            render_layout,
            load_palette=load_palette,
        )
        self.floor_map = PyramidFloorMap(
            self.catalog,
            images,
            MapDocument("Pokemon Emerald", images.layers(), MAP_KINDS),
        )
        self.memory = PyramidMemory()

    def update(self) -> None:
        self.floor_map.update(
            self.memory, self.memory.save_block_1, self.memory.save_block_2
        )

    def floor_layer(self):
        return next(
            layer for layer in self.floor_map.document.layers if layer.key == FLOOR_KEY
        )

    def test_floor_map_follows_the_warp_between_floors(self) -> None:
        floor_5 = templates(
            template(1, TRAINER_GRAPHICS, 3, 4), template(2, ITEM_BALL_GRAPHICS, 9, 10)
        )
        floor_6 = templates(template(1, TRAINER_GRAPHICS, 20, 21))
        placeholder = self.floor_map.document

        # Arriving, the player waits on (1, 1) while the last map's objects linger.
        self.memory.templates = templates(template(1, TRAINER_GRAPHICS, 5, 5))
        self.update()
        self.assertIs(self.floor_map.document, placeholder)
        self.assertIsNone(self.floor_map.size(FLOOR_KEY))

        self.memory.templates = floor_5
        self.memory.player_position = (11, 29)
        self.update()
        layer = self.floor_layer()
        overlay = self.floor_map.overlay
        self.assertEqual(layer.title, "Battle Frontier Battle Pyramid Floor 5")
        self.assertEqual(
            layer.image_path.name, "battle_pyramid_floor_5_bc4449a2aadd150d.png"
        )
        self.assertTrue(layer.procedural)
        self.assertEqual(self.floor_map.size(FLOOR_KEY), (32, 32))
        self.assertEqual(
            [(waypoint.title, waypoint.x, waypoint.y) for waypoint in overlay.waypoints],
            [("Trainer 1", 3, 4), ("Item ball", 9, 10), ("Exit", 4, 12)],
        )

        document = self.floor_map.document
        self.update()
        self.assertIs(self.floor_map.document, document)
        self.assertIs(self.floor_map.overlay, overlay)

        self.memory.set_floor(4, LIVE_RANDOMS, trainer_flags=0b1)
        self.update()
        self.assertIs(self.floor_map.document, document)
        self.assertTrue(self.floor_map.overlay.waypoints[0].completed)

        # On the stairs the next floor's numbers arrive before its objects...
        self.memory.set_floor(5, NEXT_RANDOMS)
        self.memory.player_position = (4, 12)
        self.update()
        self.assertIs(self.floor_map.document, document)
        self.assertEqual(self.floor_map.hero_position(FLOOR_KEY, 4, 12), (4, 12))
        # ...and its objects before the player leaves (1, 1), which is already
        # the next floor's tile, so the hero stays on the stairs.
        self.memory.templates = floor_6
        self.memory.player_position = (1, 1)
        self.update()
        self.assertIs(self.floor_map.document, document)
        self.assertEqual(self.floor_map.hero_position(FLOOR_KEY, 1, 1), (4, 12))

        self.memory.player_position = (17, 6)
        self.update()
        self.assertEqual(
            self.floor_layer().title, "Battle Frontier Battle Pyramid Floor 6"
        )
        self.assertEqual(self.floor_map.hero_position(FLOOR_KEY, 17, 6), (17, 6))
        # Once the floor is on screen (1, 1) is plain floor in most squares.
        self.memory.player_position = (1, 1)
        self.update()
        self.assertEqual(self.floor_map.hero_position(FLOOR_KEY, 1, 1), (1, 1))
        self.assertEqual(
            [
                (waypoint.title, waypoint.x, waypoint.y, waypoint.completed)
                for waypoint in self.floor_map.overlay.waypoints[:-1]
            ],
            [("Trainer 1", 20, 21, False)],
        )
        self.assertEqual(
            self.floor_map.overlay.waypoints[-1].detail, "Stairs up to floor 7"
        )

        document = self.floor_map.document
        overlay = self.floor_map.overlay
        # The Top warp (curChallengeBattleNum 7) keeps the floor just cleared.
        self.memory.set_floor(7, NEXT_RANDOMS)
        self.update()
        self.assertIs(self.floor_map.document, document)
        self.assertIs(self.floor_map.overlay, overlay)

    def test_floor_image_uses_its_palette_and_replaces_the_last_floor(self) -> None:
        stale = self.cache / "maps" / "battle_pyramid_floor_4_0123456789abcdef.png"
        stale.parent.mkdir(parents=True)
        stale.write_bytes(b"png")
        self.memory.templates = templates(template(1, TRAINER_GRAPHICS, 3, 4))
        self.memory.player_position = (11, 29)
        self.update()

        path = self.floor_layer().image_loader()

        self.assertEqual(path, self.floor_layer().image_path)
        self.assertFalse(stale.exists())
        floor_colors = set(load_palette(POKEEMERALD_ROOT / FLOOR_PALETTE)[64:80])
        default_colors = set(
            load_tileset(
                tileset_directory(POKEEMERALD_ROOT, "gTileset_BattlePyramid")
            ).palettes[6]
        )
        with Image.open(path) as image:
            self.assertEqual(image.size, (512, 512))
            colors = {color for _, color in image.convert("RGB").getcolors(4096)}
        self.assertLessEqual(colors, floor_colors)
        self.assertTrue(colors - default_colors)


@requires_pokeemerald
class PyramidAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        catalog = load_map_catalog(POKEEMERALD_ROOT)
        images = EmeraldMapImages(
            catalog,
            POKEEMERALD_ROOT,
            Path(directory.name),
            Mock(),
            Mock(),
            load_palette=load_palette,
        )
        self.adapter = EmeraldAdapter(
            POKEEMERALD_ROOT,
            map_catalog=catalog,
            map_document=MapDocument("Pokemon Emerald", images.layers(), MAP_KINDS),
            map_images=images,
        )
        floor = next(entry for entry in catalog.entries if entry.map_id == FLOOR_MAP_ID)
        self.memory = PyramidMemory((floor.group, floor.number), position=(11, 29))

    def test_snapshot_places_the_player_on_the_generated_floor(self) -> None:
        self.memory.templates = templates(template(1, TRAINER_GRAPHICS, 3, 4))

        snapshot = self.adapter.snapshot(self.memory)

        position = snapshot.map_position
        self.assertIsNotNone(position)
        layer = next(
            layer
            for layer in snapshot.map_document.layers
            if layer.map_id == position.map_id
        )
        overlay = next(
            overlay
            for overlay in snapshot.map_overlays
            if overlay.layer_key == layer.key
        )
        self.assertEqual((position.x, position.y), (11, 29))
        self.assertEqual(layer.title, "Battle Frontier Battle Pyramid Floor 5")
        self.assertEqual((layer.wrap_width, layer.wrap_height), (32, 32))
        self.assertEqual(
            [waypoint.title for waypoint in overlay.waypoints], ["Trainer 1", "Exit"]
        )

        # Landing on the next floor's (1, 1), the hero waits on the floor shown.
        self.memory.set_floor(5, NEXT_RANDOMS)
        self.memory.templates = templates(template(1, TRAINER_GRAPHICS, 20, 21))
        self.memory.player_position = (1, 1)
        landing = self.adapter.snapshot(self.memory).map_position
        self.assertIsNotNone(landing)
        self.assertEqual((landing.x, landing.y), (11, 29))

    def test_unreadable_floor_objects_keep_the_snapshot_and_log_once(self) -> None:
        self.memory.templates = bytes(10)

        with self.assertLogs("game.coordinator", level="ERROR") as logs:
            first = self.adapter.snapshot(self.memory)
            self.adapter.snapshot(self.memory)

        self.assertIsNone(first.map_position)
        self.assertEqual(
            sum("Battle Pyramid" in record.getMessage() for record in logs.records), 1
        )


if __name__ == "__main__":
    unittest.main()
