"""Precompute Emerald map/marker data so the runtime never parses the decomp.

Parsing the ~1100 decompilation files costs about a minute when the plugin lives
on a network share, which stalls the overlay's first connection. Mirrors the
knowledge_builder.py / emerald_knowledge.json arrangement.

    python -m game.map_builder [decomp_root] [output]
"""

import json
import sys
from pathlib import Path

from .knowledge_builder import SOURCE_REVISION
from .mapdata import MAP_SCHEMA_VERSION, EmeraldMapCatalog


DEFAULT_OUTPUT = Path(__file__).resolve().parent / "data" / "emerald_map.json"


def build_map_data(decomp_root: Path) -> dict:
    return EmeraldMapCatalog(decomp_root).to_document(SOURCE_REVISION)


def write_map_data(decomp_root: Path, output: Path = DEFAULT_OUTPUT) -> Path:
    document = build_map_data(decomp_root)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(document, separators=(",", ":")), encoding="utf-8"
    )
    return output


def load_map_catalog(
    decomp_root: Path, path: Path = DEFAULT_OUTPUT
) -> EmeraldMapCatalog:
    """Load the precomputed catalog, falling back to parsing the decomp."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return EmeraldMapCatalog(decomp_root)
    try:
        return EmeraldMapCatalog.from_document(
            decomp_root, document, SOURCE_REVISION
        )
    except (ValueError, TypeError):
        return EmeraldMapCatalog(decomp_root)


def main(argv: list[str]) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Generate pinned Pokemon Emerald map data")
    parser.add_argument(
        "decomp_root",
        nargs="?",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "decomp_reference" / "pokeemerald",
    )
    parser.add_argument("output", nargs="?", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    if args.check:
        expected = json.dumps(
            build_map_data(args.decomp_root), separators=(",", ":")
        )
        if not args.output.is_file() or args.output.read_text(encoding="utf-8") != expected:
            print(f"Generated map data is stale: {args.output}", file=sys.stderr)
            return 1
        size = len(expected.encode("utf-8"))
        output = args.output
    else:
        output = write_map_data(args.decomp_root, args.output)
        size = output.stat().st_size
    print(f"schema {MAP_SCHEMA_VERSION} revision {SOURCE_REVISION[:12]}")
    print(f"{'verified' if args.check else 'wrote'} {output} ({size // 1024} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
