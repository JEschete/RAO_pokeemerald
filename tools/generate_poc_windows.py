"""Regenerate game/data/poc_achievements.json from the RetroAchievements set.

Needs a RetroArch config with a RetroAchievements username and a Web API key
stored in the system keyring (the host app stores it the first time it asks).
"""

import argparse
import json
import sys
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(PLUGIN_ROOT), str(PLUGIN_ROOT.parents[1] / "src")]

from game.poc_windows import parse_window, species_rule

POC_SUBSET_GAME_ID = 24186


def build_document(game) -> dict:
    achievements = []
    for item in sorted(game.achievements, key=lambda entry: entry.achievement_id):
        parsed = species_rule(item.description)
        if parsed is None:
            continue
        species, rule = parsed
        parse_window(rule)
        achievements.append(
            {"id": item.achievement_id, "species": list(species), "rule": rule}
        )
    return {
        "source": {
            "game_id": game.game_id,
            "title": game.title,
            "url": f"https://retroachievements.org/game/{game.game_id}",
        },
        "achievements": achievements,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate Professor Oak Challenge badge windows"
    )
    parser.add_argument("--config", type=Path, required=True, help="retroarch.cfg")
    parser.add_argument("--game-id", type=int, default=POC_SUBSET_GAME_ID)
    parser.add_argument(
        "--output",
        type=Path,
        default=PLUGIN_ROOT / "game" / "data" / "poc_achievements.json",
    )
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()

    from retroarch_overlay.infrastructure.retroachievements import (
        RetroAchievementsClient,
        retroarch_setting,
    )
    from retroarch_overlay.retroachievements import get_ra_api_key

    username = retroarch_setting(args.config, "cheevos_username")
    api_key = get_ra_api_key(args.config, prompt=lambda _name: "")
    if not username or not api_key:
        print("No RetroAchievements username/API key available.", file=sys.stderr)
        return 2
    game = RetroAchievementsClient(username, api_key).get_game_extended(args.game_id)
    rendered = json.dumps(build_document(game), indent=1, ensure_ascii=True) + "\n"
    if args.check:
        if not args.output.is_file() or args.output.read_text(encoding="utf-8") != rendered:
            print(f"Generated windows are stale: {args.output}", file=sys.stderr)
            return 1
        return 0
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.output.with_suffix(".tmp")
    temporary.write_text(rendered, encoding="utf-8")
    temporary.replace(args.output)
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
