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

The plugin reads game state through RetroArch's read-only network command interface. It does not include a Pokemon Emerald ROM. The pinned `pret/pokeemerald` checkout under `decomp_reference/pokeemerald` supplies structural data used by the adapter. The optional Windows battle EXP multiplier, the battle stat-stage control and the opt-in assists (see "Assists") use the local RetroArch process memory to change game state; they do not edit the ROM or use RetroArch's memory-write command. Nothing is written unless you press one of their buttons.

## Features

The main rail is divided into Area, Party, and Goals views. Urgent battle, missable, Feebas, and roaming-Pokemon notices remain visible regardless of the selected view.

### Area

- Wild species, levels, encounter rates, and caught status for land, water, Rock Smash, and each fishing rod.
- Route trainers, visible and hidden items, nearby objectives, ready rematches, and player-relative item ordering.
- A "Hidden Pokemon" map layer for the camouflaged Pokemon behind RetroAchievements' "Eagle Eye": eight Devon Scope Kecleon (two on Route 119 and six on Route 120, one of them on the bridge where Steven reveals it), the Fortree Kecleon (it flees instead of battling), two Electrode disguised as item balls in Aqua Hideout B1F, three Voltorb disguised as item balls in New Mauville, and the tree-disguised Sudowoodo in the Battle Frontier (water it with the Wailmer Pail). A marker greys out when the encounter is done, and the Hoenn map counts the ones still hiding in each section. Sudowoodo's marker tracks `FLAG_DEFEATED_SUDOWOODO`, because the game clears its hide flag on every visit.
- A Battle Pyramid floor map. The game builds each floor from `pyramidRandoms` as a 4×4 grid of the decomp's 8×8 Pyramid squares. The overlay builds the same 32×32 floor in that floor's colors and places the player on it, so the Map and Minimap buttons stay available on every floor. Markers show each trainer (defeated, or not yet battled with its facing and sight range), the item balls still on the floor, and the exit stairs. The hero trail restarts on every floor and is never saved. Only the image of the floor on screen is kept in the map cache. While the stairs warp you up, the map keeps the floor you just cleared, with you on the stairs, until the next floor's trainers and items have loaded.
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
- An optional Windows-only "Battle stat stages" control with Off, ±2, ±4 and ±6 settings. During a battle it keeps the Attack, Defense, Speed, Sp. Atk, Sp. Def, accuracy and evasion stages of your side (including a partner such as Steven) at +2, +4 or +6 or higher, and those of the foe's side at −2, −4 or −6 or lower, so boosts you earn and drops the foe takes are kept. The game puts stages back to 0 on every switch-in, faint, Haze and White Herb, so the level is applied again on every capture tick, many times a second while RetroArch is playing. To check it is working, the section lists every Pokémon in the battle with its stages as read back from the game, green when they are held and amber until the next write lands, and counts the writes made this battle. It uses the assists' process mapping (mGBA or VBA Next) and refuses link, recorded, Safari and Wally's catching-tutorial battles.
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
- "Collection goals", "Master Rank contests" and "Frontier side goals" checklists that name what is still missing instead of giving totals: the Slateport Fan Club scarves (flagged "ready" when the lead Pokémon already meets the 200 condition), move tutors, the 27 NPC gift items that Gifted Kid counts (each with where the giver stands and what they need first, such as a badge, a Grass-type in the party or low tide), Berry Master's wife berries, a persistent record of daily berry gifts, the Glass Ornament paintings, the named furniture / Fun / Comfort / doll items still needed and where each is sold, placed room and Secret Base slots, flutes, the five Master Rank categories with the party's ribbon eligibility and best condition, Trainer Hill clears, apprentice requirements, Battle Tent wins and Scott's rewards. Goals whose achievement is already unlocked on your RetroAchievements account are hidden.
- A read-only Battle Frontier planner inside the Battle Frontier panel: the straight-win count at which each Frontier Brain appears (Tower 34/69, Pike 27/139 and so on), your Level 50 and Open streaks against that count, each Brain's team with held item, nature, abilities and moves, which of your party's strong moves hit it super-effectively, a Tower plan that lines up both Anabel symbols with the Silver and Gold Shield milestones, and alerts when a reset would wipe an active streak or the Brain is the next opponent. The planner itself never writes to the game.

### Assists

Opt-in buttons that change the running game. They are Windows-only, write through a verified RetroArch process mapping, never write during a battle, check the live memory over both channels before writing and read every value back afterwards. The battle EXP multiplier and the battle stat-stage control (see "Party and Battle") are the only writers that work during a battle. The mapping is found by content: first the EXP multiplier's single-allocation layout (mGBA), then separate EWRAM and IWRAM allocations (VBA Next), which take about 3 s to locate the first time. Toggles start off and reset with the session. These break hardcore rules; the account risk is yours.

- **Frontier assists** panel:
  - *Streak keeper* banks the best win streak per facility and level (Tower, Dome, Palace, Arena, Factory, Pike, Pyramid; singles, doubles and multis; Lv50 and Open). When the game drops a streak (a lost round clears only the "active" bit; retiring also zeroes the counter), the keeper puts the streak, the Factory rental count and the bit back once the lobby is idle again. It does nothing for a facility whose Silver and Gold symbols you already own, and it never restores a streak it did not see active this session. Banks are kept per playthrough in `streak-bank-<trainer>.json`; *Forget banked streaks* clears them. Turn the keeper off when you want a genuinely fresh run.
  - *Pyramid light* holds the Battle Pyramid light radius at the game's maximum (120). The game rebuilds its light mask only when a floor or room loads, so the wider circle may appear at the next room or after a battle.
  - *Set Brain streaks* sets the singles streak (both Lv50 and Open Level) of every facility with a symbol still missing so that the next run there meets its Frontier Brain. For Silver: Tower 33, Dome 4, Palace 19, Arena 26, Factory 19, Pike 26, Pyramid 14. For Gold: Tower 68, Dome 9, Palace 40, Arena 54, Factory 40, Pike 138, Pyramid 63. The Brain then waits at battle 2 in the Tower, Palace, Arena and Factory, in the final of the next Dome tournament, behind every door of the first Pike room, and on top of the Pyramid after its 7 floors. The run ends right after the Brain with the streak a full run would have (Tower 35/70, Dome 5/10, Palace 21/42, Arena 28/56, Factory 21/42, Pike 28/140, Pyramid 21/70), and the game pays Battle Points for that streak. A longer streak is lowered too, because a Brain only comes at the exact count. The button also sets each streak's "active" bit, without which the lobby zeroes the streak. For a level that had no active run, it also does the rest of the lobby's new-run reset: the Factory rental count goes back to 0 and the Pyramid bag to one Hyper Potion and one Ether. It refuses during a challenge, while a lobby is still finishing one and during a battle. If you lose to the Brain the lobby ends the streak, so press it again. The symbol achievements only check the symbol flags. Scott's Silver and Gold Shields need Tower singles streaks of 50 and 100, which this does not give.
  - The panel also shows during Battle Frontier battles (and Battle Tent battles, which share their flags), so the keeper can be switched on and the banks forgotten mid-battle. The game moves its save blocks before it marks a battle as running, and only the facility scripts change a streak, after the battle, so the keeper banks streaks during a battle and holds any restore until it ends. The light and the other assists also wait for the battle to end.
- **Field assists** panel:
  - *Roll day* rewinds the day counter so the game's own once-a-day reset (daily gifts, berry masters, tickets) runs at its next clock check. The game checks at every door or route change and at least every 2½ minutes while you can walk around, never inside a Pokémon Center, and only once the in-game clock is set. When the counter has run ahead of the game's clock (the *Daily reset* row turns amber; no reset would run until the game's day passes it), it is set one below the game's day instead. The panel reports when the reset ran or when none arrived within 150 s.
  - *Advance day* moves the game's clock one day ahead through the save's clock offset, the value the game itself sets when its clock is reset, and keeps the day counter below the new day so exactly one daily reset runs. The berry clock moves with it, so berry trees keep their progress instead of aging a day; when the berry clock had run ahead of the game's clock, which pauses all growth, it is set to the new time so the trees grow again. Presses add up until the game next reads its clock, and that reset counts every pressed day as a day passed, like real days: party Pokérus counts down, and the Dewford trends can reshuffle, which can move the Feebas tiles (the finder follows). The *Game clock* row shows the game's day and time (including presses the game has not read yet), the days until the Pacifidlog Fan Club TM comes back, and whether the berry trees are paused. The new clock is kept when you save.
  - *Ripen berries* winds the berry clock back by the largest number of minutes that ripens as many growing trees as possible without letting any ripe tree lapse into regrowth (it keeps a one-minute margin). A berry clock that is ahead of the game's clock is wound back from the game's time. It refuses when nothing is growing or a ripe tree would be lost; harvest first.
  - *Charge rematches* flags every fought trainer and Gym Leader who has no rematch yet with the stage the game would choose, bypassing the Match Call registration and the random call roll. A trainer whose every team is already beaten gets the final stage, as in the game, and fights their last team again. Elite Four and Champion slots are left alone, and Wally's slot waits for his Victory Road fight.
  - *Grant soot* sets the Glass Workshop ash counter to the amount the missing flutes and the Pretty Chair and Pretty Desk still need (up to the game's 9999 cap), so one visit buys them. It needs the Soot Sack in the bag, and says when to top up again.
- **TV events** panel:
  - *Slateport sale*, *Game Corner day*, *Lilycove sale* and *Blend Master* write the game's own PokéNews entry in its running state, as if you had already watched that news on TV. The event lasts until the next daily reset (*Roll day* and *Advance day* count). A button refuses when its event is already on or all 16 news slots are taken. The Slateport sale halves the Energy Guru's vitamin prices in Slateport Market. The Game Corner day makes every slot machine Lucky or better and turns the 3-coin roulette table into the 6-coin special-rate table. The Lilycove sale opens the clearance stall on the Dept. Store rooftop. The Blend Master waits at the upper blender in the Lilycove Contest Lobby. The rooftop stall and the Blend Master only appear as you enter their map, so press the button first and then walk in: Sale Season checks the step from 5F onto the rooftop, Go Big or Go Home a 300-coin slot win (three red or three blue 7s) during the service day, and Smoothest Blocks You Will Ever See a finished blend with the Blend Master.
  - *Outbreak* starts the next of the five TV mass outbreaks: Seedot on Route 102, Nuzleaf on Route 114, Seedot on Route 117, Seedot on Route 120, then Skitty on Route 116. It writes the outbreak the way the game's own TV broadcast leaves it, so half the grass and Sweet Scent encounters on that route are the outbreak species, and it ends at the second daily reset, or at the first when it follows two stacked *Advance day* presses. Each press moves on to the next outbreak.

## Accuracy Boundaries

- The Professor Oak Challenge badge windows come from the public achievement descriptions of the RetroAchievements subset (game 24186), parsed into `game/data/poc_achievements.json`; "Registered" is read from the Pokédex caught flags. Where a window opens the plugin still needs a place to meet the species, and that place comes from the pinned decomp's encounters, gifts, static battles, evolutions, and a few hand-listed extras (Feebas, the Meowth trade, roamers, breeding). Those places are estimated from the decomp, not from RetroAchievements trigger definitions, so a species can be listed at a location that is physically reachable somewhat later than its window opens (for example Shoal Cave or the legendary caves). The map icons hide such later duplicates when a nearer source exists. If the data file cannot be loaded the plugin falls back to the older estimated per-gate plan.
- Route experience is labeled `base solo XP`. The party-to-next-level projection uses the current map's land, water (surfing or diving), or fishing table based on the live player avatar; fishing stays selected between casts until the player leaves that tile. Maps without encounters for that activity fall back to the best area seen. Per-Pokemon Lucky Egg, traded, and passive Exp. Share adjustments are estimates for repeated encounters. Live battle rewards use observed participants and the exact Gen III split/bonus order.
- The optional battle EXP multiplier adjusts the reward at the battle-controller handoff. The in-game message may still display the unmultiplied amount; the overlay reports the actual adjusted reward. It locates RetroArch's Emerald RAM (the core's single 288 KB EWRAM+IWRAM allocation, as used by the mGBA core) as soon as a non-1× rate is selected, in about 0.2 s, and re-locates it if the mapping goes stale.
- The battle stat-stage control writes stages 1–7 of `gBattleMons[].statStages` (the unused HP stage is left alone) for each battler with HP left. A stage of +2, +4 or +6 multiplies the stat by 2, 3 or 4, and −2, −4 or −6 divides it by the same (`gStatStageRatios`). Accuracy uses the attacker's accuracy stage minus the target's evasion stage, capped at ±6, so at ±4 and ±6 your moves hit at 3× their accuracy and the foe's at 33% of theirs (2.33× and 43% at ±2). It does not make you untouchable:
  - Moves that skip the accuracy roll still hit you: Swift, Faint Attack, Shadow Punch, Aerial Ace, Magical Leaf, Shock Wave, Vital Throw, Thunder in rain, and a move used after Lock-On or Mind Reader.
  - One-hit-KO moves use the level check instead of stages.
  - Fixed-damage moves such as Seismic Toss and Night Shade ignore Attack and Defense.
  - A critical hit ignores the attacker's lowered stages and the defender's raised ones, so the foe's crits land as if no stages were set, while yours keep the full bonus.
  - Priority moves and Quick Claw still act before Speed is compared.
- The game shows no message for the stages the stat-stage control writes. A foe's White Herb is used up undoing the drops, and stat moves at the cap say the stat "won't go higher" or "won't go lower". Lowering the level or turning it off leaves the stages already written in place until the Pokémon switches out or faints, Haze is used, or the battle ends. Before each write the battler's whole record is compared over both channels and the level is checked again; afterwards the stages are read back over UDP, and three mismatches in a row drop the mapping and locate it again. A battle saved to the Frontier Pass stores only the parties, the random seed and your choices, so its replay runs without the held stages and will not match the battle you fought. Like the assists, the control breaks hardcore rules. A read-only run during a live Battle Tower battle located the mapping and read both battlers' stages; its writes have been tested against fakes only.
- Battle advice uses the Gen III integer damage formula with live stats, stat stages, burn, STAB, and the type chart, and shows the 85-100% roll spread. It does not model abilities, held items, screens, weather, crits, or AI choices.
- Held-item detection reads the live battle structs, so stolen, knocked-off, or consumed items vanish from the readout. The Thief/Covet rules come from `MOVE_EFFECT_STEAL_ITEM` in the pinned decomp. Substitute and an earlier Knock Off on your own Pokémon are not tracked, and the guidance is hidden in Trainer Hill (where the game blocks stealing) and the Safari Zone. The wild roll table (50% common, 5% rare, 60%/20% with a Compound Eyes lead) is the standard one and ignores the Altering Cave override.
- Hunt outcome classification is observational: a catch that goes straight to a PC box for an already-registered species cannot be distinguished from an escape and counts as fled.
- Factory swap advice scores type coverage and shared weaknesses only; rental abilities and movesets beyond typing are not simulated.
- Opponent teams come from runtime memory. A trainer or Frontier opponent is not exposed until the game has generated and loaded that roster.
- The Battle Pyramid floor map follows the decomp's `GenerateBattlePyramidFloorLayout` and the object-event templates the game saves for the floor. A floor read from a running game matched the game's own map buffer (`gBackupMapLayout`) in all 1024 cells. Item ball contents are not shown. The move between floors and the trail reset were checked with recorded floor numbers in the real map window, not in a running game.
- RTC details report save-backed world-event state. `Last processed` is the last game time-event update, not a direct read of the host hardware clock.
- Egg steps are an upper-bound estimate from remaining cycles and the shared step counter.
- The Frontier planner is advisory and read-only. A Brain appears only when the facility's streak counter matches its target exactly, so the plan counts wins per the decomp's tables (Dome counts tournaments, Pike rooms, Pyramid floors). Brain Pokémon have a random ability slot and personality, so both abilities are listed. Counters and threats are type-only and ignore STAB, abilities and stats; moves under 50 power are not suggested. The Factory Brain's team is random and is not previewed.
- The assists write a few bytes straight into the live save blocks. The game's own save routine copies the block before it writes the checksum, so a write that lands inside that window of a save could produce a slot with a bad checksum; the game then falls back to the other slot. Avoid pressing an assist while the game is saving. The game also moves its save blocks at every warp and battle start; *Advance day* checks the block pointers before each of its writes, and when they moved it puts back what it already wrote, at the blocks' new place, and stops with "press again". The streak keeper's flag-bit layout, the streak, rental, berry-clock and clock-offset offsets, the game's local-time address and the rematch table come from the pinned decomp and are checked against the live game's reads. The write path (mapping discovery on VBA Next, the in-battle and mismatch checks, the read-back), the soot granter and the rematch charger (on mGBA) were exercised against a running game; whether `VAR_TEMP_CHALLENGE_STATUS` is cleared on every map load, how soon the Pyramid light redraws, which items Scott rewards on the second playthrough, and the exact Match Call behaviour that the rematch charger skips were not verified against a running game. The streak keeper, the Brain streak setter, day roll, day advance, berry aging, the TV event buttons and the outbreak button have not been run live.
- The checklists read what the save can prove. Battle Tent wins, Master Rank contest wins and daily berry gifts leave no permanent flag, so they are recorded only when the overlay sees them happen (a waiting tent prize, a Master win in the saved contest winners, or a gift flag set today) and are kept in `progress-ledger-<trainer>.json`. Anything done while the overlay is closed cannot be recovered. Gifted Kid is counted from the 27 gift flags its achievement checks; the achievement only fires when the last gift is received while RetroAchievements is running. Sale Season, Go Big or Go Home and Smoothest Blocks You Will Ever See leave nothing in the save, so they are not counted; the TV events buttons only set them up. Iai Mon, The House Always Wins, Size Matters, and the apprentice "defeat" and "team up" completions have no trackable state either and are not counted.
- Decoration sets follow the achievement text: Furniture is the desks, chairs and plants; Fun is the ornaments and posters plus one tent; FREN Collector excludes the dolls that cannot be obtained. The Berry Master's wife goal is read as four of her five phrase berries, "fully furnished" is read as every placement slot filled, and Scott's reward list is taken from his house scripts.

## Generated Knowledge

Runtime construction loads `game/data/emerald_knowledge.json`. It contains versioned indexes generated from the exact pinned decomp revision: maps and connections, encounters, species mechanics, items, moves, trainers, route completion, static acquisitions, evolution edges, Feebas tiles, the Gen III type chart, the Battle Facility Pokémon table used to decode Factory rentals, the Frontier Brain streak targets and teams, and the decoration catalogue with shop sources.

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

Best training areas, hunt statistics (`hunt-<trainer>.json`), the session journal (`journal-<trainer>.jsonl` plus a Markdown copy), the collection ledger (`progress-ledger-<trainer>.json`), the streak keeper's banks (`streak-bank-<trainer>.json`), and rendered species icons are cached per player Trainer ID under `%LOCALAPPDATA%/RetroArchOverlay/plugin-state/org.jeschete.retroarch-overlay.pokeemerald/`. A second save no longer inherits routes observed by another playthrough.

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

The plugin suite currently passes 389 tests plus 527 subtests.
