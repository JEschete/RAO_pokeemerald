import tomllib
from pathlib import Path


_PLUGIN_MANIFEST = tomllib.loads(
    (Path(__file__).resolve().parents[1] / "plugin.toml").read_text(
        encoding="utf-8"
    )
)

RA_GAME_ID = int(_PLUGIN_MANIFEST["ra_game_id"])
RA_HASHES = frozenset(_PLUGIN_MANIFEST["match"]["hashes"])
