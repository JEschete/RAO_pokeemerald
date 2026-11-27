import tomllib
import unittest
from pathlib import Path

from game.manifest import RA_GAME_ID, RA_HASHES


class ManifestTests(unittest.TestCase):
    def test_adapter_matching_uses_plugin_manifest_values(self) -> None:
        manifest_path = Path(__file__).resolve().parents[1] / "plugin.toml"
        manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))

        self.assertEqual(RA_GAME_ID, manifest["ra_game_id"])
        self.assertEqual(RA_HASHES, frozenset(manifest["match"]["hashes"]))
