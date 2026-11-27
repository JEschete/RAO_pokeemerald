# RAO pokeemerald Plugin

Pokemon Emerald integration for the RetroArch Overlay core harness.

## Checkout

```powershell
git clone --recurse-submodules https://github.com/JEschete/RAO_pokeemerald.git
```

If the repository was cloned without submodules:

```powershell
git submodule update --init --recursive
```

The plugin reads game state through RetroArch's read-only network command interface. It does not include a Pokemon Emerald ROM. The pinned `pret/pokeemerald` checkout under `decomp_reference/pokeemerald` supplies structural data used by the adapter. The optional Windows battle EXP multiplier uses the local RetroArch process memory to change the current reward; it does not edit the ROM or use RetroArch's memory-write command.

## Features

The main rail is divided into Area, Party, and Goals views. Urgent battle, missable, Feebas, and roaming-Pokemon notices remain visible regardless of the selected view.

### Area

- Wild species, levels, encounter rates, and caught status for land, water, Rock Smash, and each fishing rod.
- Route trainers, visible and hidden items, nearby objectives, ready rematches, and player-relative item ordering.
- A "Hidden Pokemon" map layer for the camouflaged Pokemon behind RetroAchievements' "Eagle Eye": eight Devon Scope Kecleon (two on Route 119 and six on Route 120, one of them on the bridge where Steven reveals it), the Fortree Kecleon (it flees instead of battling), two Electrode disguised as item balls in Aqua Hideout B1F, three Voltorb disguised as item balls in New Mauville, and the tree-disguised Sudowoodo in the Battle Frontier (water it with the Wailmer Pail). A marker greys out when the encounter is done, and the Hoenn map counts the ones still hiding in each section. Sudowoodo's marker tracks `FLAG_DEFEATED_SUDOWOODO`, because the game clears its hide flag on every visit.
- Gym and Trick House missable alerts.
- Route 119 Feebas tile planning everywhere on the route, promoted to an alert when the facing tile is active.
- Base solo experience estimates and the best training areas observed in the current playthrough.
- A repel planner: with a repel active it lists which species can still appear at the lead Pokémon's level; without one it shows what the current lead would isolate.
- Persistent hunt statistics per playthrough: encounters this session plus lifetime seen/caught/KO/fled counts per species, classified from observable battle outcomes.

### Party and Battle

- Clickable party inspection with HP, status, nature, Gen III ability, held item, friendship, original/traded status, moves, PP, EVs, IVs, and Pokerus.
- Wild catch probabilities for every carried supported ball, live against current HP and status, with the best ball marked and a hint for what sleep would add.
- Wild Pokémon IV readouts with an upgrade verdict against the best party or
	boxed Pokémon in the same evolution line. All 14 live PC boxes are decoded
	once per wild encounter; invalid checksums are ignored and unavailable storage
	falls back to a labeled party-only comparison.
- Gen III integer damage estimates for the best party move against each opponent and the worst incoming threat, using live stats and stat stages.
- A Pickup dashboard that lists holders and reports freshly picked-up items.
- Switch-aware experience participation across a battle.
- Projected per-member experience including Exp. Share, Lucky Egg, trainer-battle, and traded-Pokemon modifiers in the game's integer operation order.
- An optional Windows-only battle EXP multiplier with 1×, 2×, 5×, and 10× controls. Non-1× settings change the active reward in the local RetroArch process; multiplayer/no-reward battles are ignored.
- Projected EV gains including Exp. Share recipients, Pokerus, Macho Brace, per-stat limits, and the 510 total limit.
- Type-based battle advice using current party moves and the actual loaded enemy party.
- A "Held items" battle section that reads each opposing Pokémon's live held item (wild or trainer), lists what the rest of a trainer's roster is holding, and gives Thief/Covet guidance: which target has an item you can take, or why not (you already hold an item, the target has no item, Mail, Enigma Berry, Sticky Hold, or Covet versus a Ghost). Hover a wild Pokémon's item for the species' roll table.
- Clickable complete opponent rosters from runtime memory. This reads generated Battle Frontier and Battle Pyramid teams after the game creates them instead of trying to predict facility RNG.

### Goals

- RetroAchievements account progress and nearby curated achievements.
- Scott meeting checklist for the missable "Teacher's Pet" and "Reward by Reputation" achievements. It reads the save's `VAR_SCOTT_STATE` counter and lists all 13 meetings as met, go now, later, or missed, along with the best count still reachable. Three meetings can also be closed by story events: the Slateport Battle Tent door (closed by Wattson), Mossdeep (closed by the Space Center battle), and Ever Grande (closed by entering the Elite Four). Those show as "met or missed" until the counter settles it. It also warns before you claim Scott's one-time Battle Frontier BP early.
- Professor Oak Challenge planning driven by the RetroAchievements subset's own rules. Each species has an exact badge window ("before the Stone Badge", "while holding only …", "or after becoming Champion"), so the plan says what is open now, what needs a rod you lack, what opens later, and what has closed, with the leader whose defeat closes each window. Gate counts: Roxanne 39, Wattson 66, Flannery 90, Brawly 101, Norman 101, Tate and Liza 156, Juan 167, Winona 171, and final 212.
- A generated acquisition guide ranked by current progression and location. Fishing sources name the rod that reaches the species (Old, Good, or Super) and whether you own it, based on the `FLAG_RECEIVED_*_ROD` event flags; species you can't fish yet are listed separately under "Needs a rod you lack", and evolutions inherit the rod of the Pokémon they evolve from. Feebas, the Meowth trade, the Latias/Latios roamer, and the baby Pokémon bred from Marill, Jigglypuff and Pikachu are included.
- A "Catchables" layer on the Hoenn map: icons of the species you are still missing that can be met now, drawn on the route or city where they appear and ordered by how soon their window closes. Hover an icon for the method, place, deadline, and the other species there. Roaming Pokémon, Marine Cave, and Terra Cave have no place on the region map, so they get no icon.
- A completion- and map-proximity-aware main-story/sidequest navigator.
- A vanilla solo-play legendary dashboard for Rayquaza, Groudon, Kyogre, Regirock, Regice, Registeel, and the chosen roaming Latios or Latias. Event-ticket species are intentionally excluded.
- A roamer tracker that reads Latias/Latios's current route from EWRAM (`sRoamerLocation`) and alerts when it is on your map. It predicts where the next map load sends it, using the exact `src/roamer.c` rules. Crossing a seamless route border hops it to a neighbour in its location set 15/16 of the time; that neighbour can't be the map you were on two loads ago. Any warp, Fly, cave, door, or loading a save jumps it uniformly to one of the other 19 routes. When you stand next to a roamer route, the tracker also names the best border to walk across.
- Berry-tree stages, timers, watering, mass outbreaks, Mirage Island party match, Lilycove lottery number, Shoal Cave tide, and daily reward state.
- Contest conditions, sheen, named ribbons, Feebas's 170 Beauty target, and complete Pokeblock flavor/feel details.
- Daycare deposits, projected levels, the game's exact compatibility score (from each parent's first egg group, gender, and original trainer), steps until the next egg check, pending egg state, and party egg-cycle estimates with Flame Body/Magma Armor support.
- Battle Frontier BP, all symbols, Level 50/Open Level streaks, active facility/challenge, selected slots, Factory rentals, and Pyramid floor/trainer/bag/light state.
- Battle Factory rental details (species, moves, item, nature, IVs from the rental records) and swap advice scored by type coverage against shared weaknesses, using the decomp's facility Pokémon table.
- A region-wide Match Call dashboard listing every ready rematch and where it is.
- A per-playthrough session journal: catches, level-ups, evolutions, badges, symbols, and Pickup finds, kept as JSONL with a Markdown copy under the plugin state directory.
- Collection totals for HMs, flutes, berries, Secret Base furniture, dolls, and placed decorations.

## Accuracy Boundaries

- The Professor Oak Challenge badge windows come from the public achievement descriptions of the RetroAchievements subset (game 24186), parsed into `game/data/poc_achievements.json`; "Registered" is read from the Pokédex caught flags. Where a window opens the plugin still needs a place to meet the species, and that place comes from the pinned decomp's encounters, gifts, static battles, evolutions, and a few hand-listed extras (Feebas, the Meowth trade, roamers, breeding). Those places are estimated from the decomp, not from RetroAchievements trigger definitions, so a species can be listed at a location that is physically reachable somewhat later than its window opens (for example Shoal Cave or the legendary caves). The map icons hide such later duplicates when a nearer source exists. If the data file cannot be loaded the plugin falls back to the older estimated per-gate plan.
- Route experience is labeled `base solo XP`. The party-to-next-level projection uses the current map's land, water (surfing or diving), or fishing table based on the live player avatar; fishing stays selected between casts until the player leaves that tile. Maps without encounters for that activity fall back to the best area seen. Per-Pokemon Lucky Egg, traded, and passive Exp. Share adjustments are estimates for repeated encounters. Live battle rewards use observed participants and the exact Gen III split/bonus order.
- The optional battle EXP multiplier adjusts the reward at the battle-controller handoff. The in-game message may still display the unmultiplied amount; the overlay reports the actual adjusted reward. It locates RetroArch's Emerald RAM (the core's single 288 KB EWRAM+IWRAM allocation, as used by the mGBA core) as soon as a non-1× rate is selected, in about 0.2 s, and re-locates it if the mapping goes stale.
- Battle advice uses the Gen III integer damage formula with live stats, stat stages, burn, STAB, and the type chart, and shows the 85-100% roll spread. It does not model abilities, held items, screens, weather, crits, or AI choices.
- Held-item detection reads the live battle structs, so stolen, knocked-off, or consumed items vanish from the readout. The Thief/Covet rules come from `MOVE_EFFECT_STEAL_ITEM` in the pinned decomp. Substitute and an earlier Knock Off on your own Pokémon are not tracked, and the guidance is hidden in Trainer Hill (where the game blocks stealing) and the Safari Zone. The wild roll table (50% common, 5% rare, 60%/20% with a Compound Eyes lead) is the standard one and ignores the Altering Cave override.
- Hunt outcome classification is observational: a catch that goes straight to a PC box for an already-registered species cannot be distinguished from an escape and counts as fled.
- Factory swap advice scores type coverage and shared weaknesses only; rental abilities and movesets beyond typing are not simulated.
- Opponent teams come from runtime memory. A trainer or Frontier opponent is not exposed until the game has generated and loaded that roster.
- RTC details report save-backed world-event state. `Last processed` is the last game time-event update, not a direct read of the host hardware clock.
- Egg steps are an upper-bound estimate from remaining cycles and the shared step counter.

## Generated Knowledge

Runtime construction loads `game/data/emerald_knowledge.json`. It contains versioned indexes generated from the exact pinned decomp revision: maps and connections, encounters, species mechanics, items, moves, trainers, route completion, static acquisitions, evolution edges, Feebas tiles, the Gen III type chart, and the Battle Frontier facility Pokémon table used to decode Factory rentals.

Regenerate and verify it after intentionally updating the pinned decomp:

```powershell
python tools\generate_knowledge.py
python tools\generate_knowledge.py --check
python -m game.map_builder
python -m game.map_builder --check
```

Both generators are deterministic. CI fails when either checked-in artifact is stale or generated from a different recorded revision.

`game/data/poc_achievements.json` is generated separately from the RetroAchievements subset and needs the RetroAchievements API key that the host stores in the system keyring, so it is not part of CI. Refresh it only when the subset changes:

```powershell
python tools\generate_poc_windows.py --config <path\to\retroarch.cfg>
python tools\generate_poc_windows.py --config <path\to\retroarch.cfg> --check
```

## Local State

Best training areas, hunt statistics (`hunt-<trainer>.json`), the session journal (`journal-<trainer>.jsonl` plus a Markdown copy), and rendered species icons are cached per player Trainer ID under `%LOCALAPPDATA%/RetroArchOverlay/plugin-state/org.jeschete.retroarch-overlay.pokeemerald/`. A second save no longer inherits routes observed by another playthrough.

Optional feature reads are isolated. If one memory region is temporarily unavailable, its section reports the failure while location, encounter, and other independent sections continue updating. Snapshot side effects are committed only after the save-block pointers are verified, preventing a torn read from writing false journal or tracker data. Full tracebacks are available in the host rotating log.

## Troubleshooting

- Enable RetroArch's network command interface and use the configured UDP port, normally `55355`.
- Maps, icons, and source-data generators use the optional pinned decomp checkout. Without it, the plugin still loads its checked-in knowledge and runs without those assets. To enable them, run `git submodule update --init --recursive` in this repository.
- If the generated artifact is stale, confirm the submodule is at the revision in `plugin.toml`, then run the generator commands above.
- If party or facility data appears unavailable during a transition, wait for the next stable snapshot. The ROM game code is checked on the first snapshot, and save-block pointers are checked before and after each document to reject mixed state.
- Use the host log at `%LOCALAPPDATA%/RetroArchOverlay/logs/retroarch-overlay.log` for plugin load, polling, and feature tracebacks.

## Qt host integration

The plugin is UI-toolkit neutral and emits immutable keyed panel and map
documents. The default PySide6 host preserves expanded details and native widget
identity across live value updates, provides Area, Party, Goals, and Urgent
views, and renders the same route, city, indoor, cave, underwater, and Hoenn map
layers.

Generated map and species-icon PNGs are committed with atomic replacement. Their
cache directories are keyed by the pinned decomp revision and renderer source,
so renderer changes cannot silently reuse stale images. The in-memory species
icon path cache is LRU-bounded to 128 entries.

Locally authored plugin code is available under the MIT License. That license does not cover the decomp reference, game assets, patches, or trademarks; see the provenance report for their separate status.

## Test

From a checkout nested under `RetroArchOverlay/plugins`:

```powershell
$env:PYTHONPATH = "..\..\src;."
..\..\.venv\Scripts\python.exe -m pytest -q tests
..\..\.venv\Scripts\python.exe tools\generate_knowledge.py --check
..\..\.venv\Scripts\python.exe -m game.map_builder --check
```

See [RIGHTS_AND_PROVENANCE.md](RIGHTS_AND_PROVENANCE.md) before redistributing this repository.

The plugin suite currently passes 259 tests plus 516 subtests.
