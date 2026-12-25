# Onibi 🔥

A personal, read-only Windows companion for Nioh 2 singleplayer. A small animated Scampuss-inspired cat will offer contextual build advice as the player progresses toward the Underworld and Depths.

## v0.1.22 — multi-goal set and Grace planner

This initial prototype does **not** decode Nioh 2's inventory. No live offsets have been verified. It provides exact executable discovery, minimal process access, fail-closed read bounds, and a synthetic cross-process verification. It never writes game memory, injects code, automates gameplay, dumps memory, or requests elevated privileges. No OCR. No game files or proprietary assets are included. v0.1.1 adds a standalone original Scampuss-inspired cat preview: idle, thinking, happy and alert. Start-menu **Onibi - Mascot preview** opens the local preview. It is not yet a live overlay.

On 64-bit Windows with Python 3.12+:

```powershell
py -3 onibi.py self-test
py -3 onibi.py probe
py -3 onibi.py probe --fingerprint
py -3 onibi.py inventory-demo
py -3 onibi.py inventory-template
py -3 onibi.py gear-demo
py -3 onibi.py character-demo
py -3 onibi.py planner-demo
py -3 -m unittest -v
```

Or download `Onibi-0.1.22-Setup.exe` from a successful GitHub Actions run. The unsigned installer is per-user and does not request administrator privileges. Start-menu shortcuts open the self-test or game preflight; it does not install a game mod. The portable Windows diagnostic is also available (extract the full folder). Start Nioh 2 before `probe`. A successful probe says `access-ready`, `inventory: unverified`, `read_bytes: 0`; this does not establish a working inventory reader. Use **Onibi - Identify game build** in the Start menu (with Nioh 2 open), or run `Onibi.exe probe --fingerprint`. It hashes the executable on disk in bounded chunks (maximum 512 MiB) and outputs only SHA-256 and size, not executable contents, installation path, or process memory. This identifies the installed file, not a verified live layout. Unknown layouts remain unsupported. The self-test reads only a synthetic buffer in a child process that Onibi owns. On Linux the probe intentionally reports unavailable.

## Inventory contract (schema v1)

`Onibi.exe inventory-demo` or the Start-menu **Onibi - Inventory demo** prints an explicitly synthetic example without opening Nioh 2. It shows the eleven equipment slots and independent typed observations of item kind, name, rarity, level, +value, familiarity, set/grace, weight (thousandths of a displayed weight unit) and effect text. Missing and inconsistent observations carry null; observed null on a slot or set/grace means known absent. Observed effects may be empty; unobserved effects are not an empty list. Effect text is not a mechanic ID or a calculated bonus.

The immutable model requires opaque session/character/instance identifiers, a declared capture source (synthetic/manual only today), revision and optional build fingerprint. Validate matching before/after stamps, unique item instances, explicit slots, item-type compatibility, and valid references before publishing. Complete coverage permits structural comparison only; the rule engine must separately validate required fields. Partial/unavailable or rejected/stale captures cannot supply fresh recommendation input. One serialized owner explicitly resets the gate after a confirmed identity change. No native capture parser, live adapter or actual game data are included. Manual import is a separate, explicit local source; it is never promoted to verified live.

## Manual inventory input

From a PowerShell terminal in the installation directory:

```powershell
& .\Onibi.exe inventory-template | Set-Content -Encoding utf8 .\manual.json
& .\Onibi.exe inventory-import .\manual.json
```

The blank template deliberately declares all 11 equipment slots missing and coverage partial. Edit a copy in a text editor, using opaque local instance IDs rather than real account names or addresses. For each owned item, use the following shape (fictional illustration):

```json
{
  "instance_id": "weapon-1",
  "kind": {"state": "observed", "value": "melee"},
  "name": {"state": "observed", "value": "Example weapon"},
  "rarity": {"state": "missing", "value": null},
  "level": {"state": "observed", "value": 12},
  "plus_value": {"state": "observed", "value": 0},
  "familiarity": {"state": "missing", "value": null},
  "intrinsic_set_id": {"state": "observed", "value": null},
  "assigned_grace_id": {"state": "missing", "value": null},
  "weight_milli": {"state": "missing", "value": null},
  "effects": {"state": "missing", "value": null},
  "locked": {"state": "missing", "value": null},
  "effect_requirements": {"state": "missing", "value": null}
}
```

Allowed item kinds: melee, ranged, head, torso, arms, legs, feet, accessory. In the corresponding slot write `{"state":"observed","value":"weapon-1"}` only if that specific item is equipped there. Known empty slots are observed null; unknown slots stay missing. A known lock state uses true/false, never guessed. Effect text is an array of observed strings, not parsed values. Set `coverage` to complete only if the owned-item list and each slot are known; remove the derived `ready_for_comparison` property when editing coverage, or keep it consistent. Do not copy game memory or personal identifiers.

Import validates schema v1, duplicate keys, type/range constraints, provenance, item and slot identity, and bounded UTF-8 input (8 MiB maximum; not a game limit). Older v1 records without locked or effect_requirements explicitly normalize those observations to missing. Invalid data fails closed with no path in error output. A successful response is labeled manual-import, live_verified=false and read_bytes=0. It neither writes the input file nor contacts the game. There is not yet a manual input GUI or build recommendation from imported data; the next section describes structural checks.

## Gear structure and provisional rules

`Onibi.exe gear-demo` or **Onibi - Gear demo** in the Start menu shows an explicitly fictional two-piece equipment example, a confirmed synthetic one-piece reduction, and an example weight/capacity estimate. No game memory is read. To check a local manually populated inventory, use `Onibi.exe gear-check .\manual.json`. This checks the current equipped configuration and counts known set memberships. It does not infer a reducer from unparsed text and does not infer total weight/capacity from item weights.

The internal evaluator can compare a candidate across all eleven slots against a complete declared owned inventory. Reused instances, incompatible kinds, unowned references and missing slots fail; an unread kind or a partial snapshot withholds comparison. This is **slot compatibility, not full legality**: unlock conditions, actual set tables, active effect scopes and damage are not yet modeled. Explicit item-effect attribute minima can be compared separately.

Named-set and grace memberships are distinct groups. Both must be observed before an item contributes; contradictory double membership contributes no confirmed piece. Uncertain memberships give lower/upper bounds, not assumed zero. When an equipped instance explicitly confirms a valid requirements-reducing effect, the estimate applies at most one reduction; multiple confirmations never stack and zero physical pieces never activates a set. No actual tier catalog is shipped. The [community Build Bible](https://www.reddit.com/r/Nioh/comments/knaqwq/) is the evidence reference, pending verification against the actual game build.

The agility estimator uses supplied total weight and capacity (integer thousandths of the same weight unit) and never silently guesses a total. It compares exact integer ratios at 20/30/70/100%; at or below 20% an unknown active Ultimate Stamina effect leaves A versus AA unknown. Display-rounded numbers may change the result near a boundary. This is a provisional estimate based on [community measurement](https://www.reddit.com/r/Nioh/comments/q7aews/) and [Ultimate Stats tests](https://www.youtube.com/watch?v=D5F6DxG4zNg), not proven on your installed game build. There is deliberately no invented DPS, item score or recommendation.

## Character profile and declared effect minima

`Onibi.exe character-demo` or **Onibi - Character demo** in the Start menu shows a fictional item with two explicit stat requirements, one met and one four points below. It is not a real item or a live character.

For optional manual input, generate a blank profile from the matching inventory document, then populate only actually observed attribute values:

```powershell
& .\Onibi.exe character-template .\manual.json | Set-Content -Encoding utf8 .\character.json
& .\Onibi.exe gear-check .\manual.json --profile .\character.json
```

All eight attributes (Constitution, Heart, Courage, Stamina, Strength, Skill, Dexterity, Magic) are explicit typed observations; missing and inconsistent values remain unknown. No game-specific caps, scaling or point-budget formulas are assumed. The profile must match the inventory source, session, character, revision and disk fingerprint exactly, including missing fingerprint. Stale or different-identity profiles are rejected rather than silently mixed. Manual input remains unverified even if stamps match; updating the character or gear requires collecting a new matching pair.

An item's `effect_requirements` observation may contain an array of explicit declared minima, e.g. `{"state":"observed","value":[{"attribute":"constitution","minimum":10},{"attribute":"skill","minimum":12}]}` (fictional values). Use observed empty only when you have confirmed no requirements; otherwise missing. The comparison reports met, below-minimum (with known points short), or unknown. A known below-minimum can deactivate item effects, but the model does **not** assert an equip prohibition or actual effect activation. No requirement is inferred from rarity, name or tooltip text. The [community stat research](https://www.reddit.com/r/Nioh/comments/ljisrq/core_stat_scaling_and_caps_for_nioh_2/) informs the model; these manual comparisons are not verified on the live game build. No score/recommendation is emitted.

## Roadmap / validation gates

1. Verify native Windows preflight and synthetic read. Validate exact executable/build identity with the user's own offline installation. Stop if ordinary access is refused; no bypasses or privileges escalation.
2. Establish version-keyed read-only inventory observations, independently cross-checking each field with in-game UI: equipped weapon/armor/accessory slots, item level and +value, rarity, special effects, set/grace, familiarity. Include storage only after validation. No guessing missing item fields. Bounded acquisition, consistent snapshot, invalidate on restart/character switch.
3. Independently validate attributes, weapon proficiency/learned skills, guardian spirits, attuned Soul Cores, current difficulty and progress. Unsupported fields display unknown.
4. Model actual owned inventory; constrained gear optimization respecting slots, set-requirement reduction, attribute/weight/attunement limits, stat conflicts, conditional bonuses. Recommend viable near-term upgrades and what to farm next instead of fabricating DPS. Cite rule origins and label uncertainties.
5. Transparent, click-through, optionally pinned desktop overlay with an original animated round calico cat inspired by Scampuss (idle, blinking, thinking, alert, excited). Brief actionable tips, details on demand, pause during combat, low sampling frequency and local-only data by default. No dependence on online game services.
6. Compare recommendations against real inventory and in-game stats, measure frame impact, confirm Windows install, then version and package.

## Sources for further research

- [Official game manual](https://www.gamecity.ne.jp/manual/t2wNiSht/steam/usa/4000.html)
- [Nioh 2 Build Bible community research](https://www.reddit.com/r/Nioh/comments/knaqwq/) — verify each relevant rule against observed gameplay; do not redistribute source databases without permission.
- [Nioh 2 Steam license](https://store.steampowered.com/eula/1325200_eula_0) — read-only offline use does not remove all legal questions; validate the permissible scope before game-specific reverse engineering.
- [Microsoft ReadProcessMemory](https://learn.microsoft.com/windows/win32/api/memoryapi/nf-memoryapi-readprocessmemory) and [process access rights](https://learn.microsoft.com/en-us/windows/desktop/ProcThread/process-security-and-access-rights)

## Testing status

v0.1.0 passed Linux and Windows CI, including installed-app fixture checks; the user independently confirmed both the native synthetic fixture and read-only access to the actual Nioh 2 process on their Windows PC. v0.1.1 adds automated mascot controller and Chromium visual tests. v0.1.2 adds a packaged synthetic executable-identity regression. v0.1.3 tests the normalized synthetic snapshot via the actual packaged/installed CLI. v0.1.4–0.1.6 exercise explicit manual import, gear checks and character profile checks via packaged and installed entrypoints; live game inventory remains unverified.

### Set-goal planner (structural preview)

`Onibi.exe planner-demo` or **Onibi - Set planner demo** shows a fictional one-swap plan for a requested three-piece tier. For a manually supplied complete inventory, run `Onibi.exe gear-plan manual.json --set-kind named-set --set-id example-set --pieces 3` (or `--set-kind grace`), optionally with `--profile character.json`. The ID is the exact ID declared in your local snapshot, not an online item catalog. This preserves current occupied/empty slots, uses distinct owned known-kind instances, maximizes explicitly confirmed progress toward the requested tier and then minimizes changed slots. Unknown memberships and reductions cannot increase confirmed progress. Only explicit per-instance reduction observations in the core API are considered; the CLI does not infer a reducer. The 50,000 candidate-check budget includes reuse checks; a budget-limited result is the best tested candidate, not an optimum. Search completion means only the known-kind structural objective; unknown kinds and memberships are reported separately. It is not proof of full equip legality, active effects, damage or live inventory support.

### Local companion dashboard

Open **Onibi - Companion preview** from the Start menu, or open `dashboard.html` in the extracted Windows portable folder. The dashboard generates ten **independent fictional examples** from the actual planner, gear and character demo functions; it is not connected to the game. Choose Set planner, Attributes, Gear check, Loadout, Blacksmith, Roadmap, Skills, Soul Match, Forge or Remodel to see proposed owned-instance changes, observed/missing attributes, or supplied weight/set estimates. Onibi's original animated cat reacts to each example; reduced-motion settings are respected. No external scripts, tracking, server, or game memory access. From source, run `python dashboard.py --output dashboard.html` and open the output in the repository root alongside `mascot/`. No actual gear or in-game overlay is verified.

### Declared loadout budgets

`Onibi.exe loadout-demo` or the **Loadout** dashboard example compares four separate capacity pools: Ninjutsu, Onmyo, primary Guardian Spirit and secondary Guardian Spirit. Values are integer thousandths of capacity units, so fractional declared costs are exact without floating-point rounding. Each allocation count means the number of capacity-bearing selections, **not** spell charges; a Soul Core line is one declared core. Capacity is distinct from Anima cost. The known cost lower bound can prove over-budget even on partial input, but only complete observations can prove within the declared budget. Missing/unavailable values are never zero. No unlock, ownership, slot capacity, active effect, rank or full legality claim.

Optional manual workflow: `Onibi.exe loadout-template manual.json` prints a blank, unobserved four-pool document bound to that inventory capture. Save it as `loadout.json`, populate explicit declared capacities/coverage and uniquely identified allocation lines, then run `Onibi.exe loadout-check manual.json --loadout loadout.json`. Source/session/character/revision/build must match. Unknown guardian identity and unassigned secondary Spirit remain distinct. No game memory is read.

### Declared Tempering preview

`Onibi.exe temper-demo` or the **Blacksmith** dashboard example compares independent fictional menu offers for one existing effect. It checks declared currency and material costs separately, distinguishes insufficient from unknown, and does not infer a candidate from a general effect pool. It never writes to the game or recommends a destructive change. The target must be an owned instance from a complete matching snapshot, with the exact current effect text at the selected zero-based index. Locked or unknown-lock items, fixed/inheritable effects, or unknown replaceability are protected; only explicitly shown conflict-free normal replacements qualify as observed previews, not full legality. An affordable option is not a recommendation. Forge recipes, Soul Match, inheritance and Remodel require separate validated models.

Optional manual workflow: `Onibi.exe temper-template manual.json --target ITEM_ID --effect-index 0` prints a blank preview bound to the exact capture; save as `temper.json`, declare current offer visibility, effect category/replaceability, individual balances and costs, then run `Onibi.exe temper-check manual.json --temper temper.json`. A cost list marked observed declares the complete cost list; use missing/inconsistent when unobserved, and explicit unknown amounts for partially read costs. The existing inventory lock and effect list must be observed; no guesses.

### Progression roadmap

`Onibi.exe progress-demo` or the **Roadmap** dashboard example gives stage-based goals and practical build priorities, from Samurai through Depths. A Wise-stage fixture deliberately has unconfirmed access to Nioh; the roadmap does not assume DLC ownership, previous clears, gear tier access or unlocks. General unlock context follows the [official manual](https://www.gamecity.ne.jp/manual/t2wNiSht/steam/usa/4000.html), [Koei Tecmo mission-completion support](https://support.gamecity.ne.jp/hc/ja/articles/41129628844569), [DLC](https://www.gamecity.ne.jp/nioh2/dlc.html) and [patch history](https://www.gamecity.ne.jp/nioh2/update.html). Floor targets 108 and 30 are community references, not verified live limits; intermediate checkpoint goals are planning suggestions, not unlock mechanics. No fixed mission count or drop probability is inferred. Official v1.20 establishes concurrent Nioh/Underworld access (not a Nioh clear); the v1.22 Eye of the Beholder reward of 108 Lapis Lazuli is an optional detour, not an entrance gate. Actual access must still be observed.

Optional: `Onibi.exe progress-template manual.json` prints explicitly unknown current stage, access and completion flags, and highest cleared floor observations. Save as `progress.json`, populate only observed values, then run `Onibi.exe progress-check manual.json --progress progress.json`. Exact capture stamp must match inventory; unknown current stage yields no stage-specific advice and a contradictory current/access flag is withheld. Stage access and completion are independent, including when revisiting an earlier difficulty.

### Floating native companion (preview)

Open **Onibi - Floating companion** from the Start menu or run `Onibi.exe companion-preview`. A small ordinary movable desktop window displays the original calico mascot with three animated preview frames per pose and real outputs from three independent fictional examples. Start-menu launch may also show the console while the preview is open. The native window is not yet a transparent or click-through in-game overlay, and no game detection, gameplay input, network, automatic launch or game memory read occurs. **Keep above** is opt-in and off every launch; uncheck it to return to ordinary window behavior. **Animate** can stop motion; minimizing pauses the timer. Close the window or press Escape. All examples are labelled DEMO, not actual advice for your character. The full browser dashboard remains available separately.

The compact native PNG frames derive from the original `mascot/mascot.html` vector via `mascot/render_sprites.cjs` (frames idle 0/21/24; thinking 0/10/17; happy and alert 0/5/8; reduced to 144x124 with 48-colour RGBA quantization). No game assets. A real Windows packaged and installed GUI self-test is bounded to 20 seconds by the CI runner and checks window visibility, navigation, animation stop and pin opt-in/out. It does not measure game-frame impact or prove fullscreen compatibility.

### Declared skill acquisition and command preview

`Onibi.exe skill-demo` or the **Skills** dashboard example evaluates a small fictional prerequisite graph. Each declared tree has its own observed nonnegative point balance; points never transfer between trees. A node has explicit learned status, point cost, external acquisition gate and prerequisite groups (AND across groups, OR within a group); an observed empty list means no prerequisite nodes. An external gate is true only when the non-graph, non-point prerequisites including acquisition method are explicitly confirmed. Unknown values never unlock skills. A declared learned node costs no new points. A bounded breadth-first search of target ancestors (128-node input and 8,192 candidate-check budgets, not game limits) finds a shortest sequence among declared eligible actions, not a minimum-cost or globally optimal build. Budget-limited and no-confirmed-route results do not prove impossibility. Missing references, cycles and duplicate IDs are rejected; use explicit unknown placeholders for unavailable node details. Each declared command slot represents one actual conflict domain (weapon/stance/command); its assignment and allowed skill list are separate observations. The same learned skill may appear in multiple distinct slots, and unknown assignment differs from confirmed empty. Conflict, assigned-unlearned and unknown are not silently accepted as legal.

Optional: `Onibi.exe skill-template manual.json` prints a blank bound local document. Save as `skills.json`, supply explicitly observed balances, nodes, command records and target; run `Onibi.exe skill-check manual.json --skills skills.json`. All stamps match the inventory capture exactly, including revision and fingerprint. The [manual](https://www.gamecity.ne.jp/manual/t2wNiSht/steam/bri/2020.html) and [skill customization walkthrough](https://gamefaqs.gamespot.com/ps4/241160-nioh-2/faqs/78230/learning-skills-and-skill-customization) inform the conceptual separation, not a shipped actual skill catalog. Hidden drops, real unlocks, exact skill costs, Mystic Arts, custom modifiers, proficiency, actual command legality and combat usability remain unverified. No game memory read or game changes occur.

### Declared Soul Match preview

`Onibi.exe soul-demo` or the **Soul Match** dashboard example compares a fictional menu result with the exact selected base. A donor and base must be distinct owned instances in a complete matching inventory; known locked or unknown-lock base/donor, equipped donor, missing item type, or unconfirmed menu selection are withheld. The projected item display is bound to the same base ID (not a new actual item); known contradictory projected kind is withheld. View declared costs independently of projected preservation. A projected result need not be fully known; unobserved values never mean zero or absent. Compare level, plus value, rarity, familiarity, weight, identity/name, set/grace, lock and declared effect minima separately. The effect text comparison uses multisets, so losing one of two equal strings is detected; changed strings do not prove a specific inheritance or mechanic. Material effect list and a possible permanent consumption warning are reported independently. Review any missing or changed fields, cost deficit and donor value in other builds; no claim of safety or recommendation is made even when no declared base loss is detected.

Optional: `Onibi.exe soul-template manual.json --base BASE_ID --material DONOR_ID` prints a blank exact-stamp local document. Save as `soul.json`, supply explicitly confirmed menu visibility/selection, declared material consumption, the projected base display using the same item schema and base ID (not actual resulting inventory), balances and complete cost list. Run `Onibi.exe soul-check manual.json --soul soul.json`. The [blacksmith walkthrough](https://gamefaqs.gamespot.com/ps4/241160-nioh-2/faqs/78230/blacksmith) motivates the separation, not a shipped formula for plus, rarity, inheritance or gold. White/orange inheritance, familiarity thresholds, rarity/grace inheritance, conflict groups, and chains reusing donors require separate verified previews. No inventory or game change occurs.

### Declared inheritance evidence

The Soul Match example now includes an explicit transfer intent. The optional schema-v1 `inheritance` observation is unaffecting when absent in old documents (new templates show missing). To compare an actual menu preview, declare the observed `kind` marker (`white`, `orange`, `rarity`, `grace`), zero-based `donor_index` and exact `donor_text` from the selected material, observed `familiarity_met` and `conflict_free` for the intended transfer, and observed `target_index` / `target_text` for the existing effect being replaced (both explicitly observed null for a declared addition). For ordinary white/orange effect transfer, declare `output_index` and exact `output_value` from the projected main item. For rarity/grace, all three indices/text related to replacing/output effect must be observed null; output_value is the displayed rarity string or exact assigned grace ID, which must also be present on the donor. Grace comparison with unknown or conflicting intrinsic set membership is withheld. No marker, familiarity threshold, compatibility, free slot or result is inferred from text or an empty slot.

The preview first respects Soul Match's complete snapshot, exact selection, donor lock/equipped and projected item guards. Unconfirmed consumption, missing/false gates, stale donor/target/projected index or text, or inconsistent fields withhold positive confirmation. A multiset comparison checks for unexpected or missing text changes in addition to the declared replacement/addition; equal-text replacement cannot prove a visible transfer. A declared-result match means the supplied evidence is internally consistent, **not** proof of eligibility, actual acquisition, legality or a recommendation. Separately review all base field changes and the donor's possible permanent loss. Community white/orange behavior is reference only; the engine does not hardcode mechanics. No game memory read or change.

### Declared Forge recipe and resource reserve preview

`Onibi.exe forge-demo` or the **Forge** dashboard shows an independent fictional quote: one attempt is affordable, but three attempts with an explicitly declared repeatable same quote exceed the gold and material reserves. Recipe unlocked, menu shown and exact recipe/material-variant selection confirmed are separate observations. A locked or unknown recipe is not considered available even when a displayed quote is affordable. Output name/kind, displayed possible rarity list, named set (known null vs missing), and shown fixed-effect text are declarations, not guaranteed final rolls. No actual recipe catalogue, smithing-text source, rarity conversion, RNG distribution, expected attempts or game actions are inferred.

Optional: `Onibi.exe forge-template manual.json --recipe RECIPE_ID --variant VARIANT_ID` prints a blank bound local document. Save as `forge.json`, supply explicitly observed recipe and selected menu evidence, cost and balance entries, requested attempt count (1–1,000 is a defensive input limit) and separately declared user reserves. Run `Onibi.exe forge-check manual.json --forge forge.json`. A cost list marked observed declares the complete cost list; use unknown for incomplete costs or amounts. Reserve list observed empty means no requested reserves; missing reserves cannot prove remaining budget. A resource absent from a complete cost/reserve list has zero cost/reserve, not zero owned. Counts above one multiply costs only with explicitly confirmed repeatable same quote; otherwise the first attempt cost is a lower bound for a sequence starting with that attempt. Known lower bounds can establish insufficiency even on partial amounts; affordability with reserves requires complete cost/reserve information and a verified declared quote scope. No recommendation or item/currency changes.

### Declared Remodel preview

`Onibi.exe remodel-demo` or the **Remodel** dashboard view compares separate fictional weapon and armor examples. Weapon scaling grade strings and Transform attribute are distinct observations, not numeric coefficients or an Attack Bonus formula. Displayed attack/defense deltas are available only for explicitly confirmed equal stat context and an exact matching character profile with a matching projected item kind. Known display values remain visible otherwise, but no delta is inferred. Weight, effect text and requirements are independent; projected minima use the same matching profile without pretending the projected item is actually owned. Unknown grade or attribute remains unknown; missing scaling list differs from a known complete attribute list. Explicit menu/selection, supported weapon/armor category, owned unlocked target and complete matching inventory are required before comparing. Cost is separate from preview/tradeoff; no actual combat DPS, equip prohibition, effect activation or recommendation is claimed.

Optional: `Onibi.exe remodel-template manual.json --target ITEM_ID --option OPTION_ID` prints a blank bound local document. Save as `remodel.json`, populate explicit selected menu option/category, before/after display and projected base item (same ID), cost and balances and equal-stat-context observation. Run `Onibi.exe remodel-check manual.json --remodel remodel.json --profile character.json`; the profile is optional but without it displayed attack/defense delta is withheld. Source/session/character/revision/build must match. These comparisons do not infer actual letter weights, Transform Bonus effects or blacksmith eligibility. No game operation is performed.

### Read-only anchor observation (experimental; offline only)

The `anchor-observe` command requires an explicit `--offline` confirmation, the exact previously observed executable SHA-256 and size, and six known displayed item anchors: exact name, level, familiarity, base attack, break and block. It uses only an ordinary read/query handle (PROCESS_VM_READ and PROCESS_QUERY_INFORMATION, needed for [VirtualQueryEx](https://learn.microsoft.com/en-us/windows/win32/api/memoryapi/nf-memoryapi-virtualqueryex)); it does not request admin rights, suspend, inject, alter protection, write, or dump. It checks executable identity before/after and stops on denial/partial read. It considers only committed private read-only/read-write non-guard, non-executable pages and reads at most 64 MiB in up to 4096-byte chunks with a six-second cooperative time limit; a single OS call can exceed that cooperative deadline. Optional segment 0–63 selects an ordinal 64 MiB range of eligible pages, not an address. Regions are bounded. This is a one-shot, user-invoked test, not a background reader.

Only counts of exact UTF-8/UTF-16LE string matches and nearby aligned 16/32-bit known scalar co-occurrences are reported, plus bounded relative offset **hypotheses** (not virtual addresses, paths, raw bytes or unrelated values). Page-local comparisons may miss cross-page values, other encodings or structures. A match can be static UI/cache/unrelated data and is not proof of inventory ownership or valid field offsets. No match in a partial segment does not prove absence. `anchor-self-test` tests the real native query/read against a synthetic child process without opening the game. A true decoder requires independent controlled comparison, not automatically adopting a hypothesis.

### Differential UI observation (experimental; offline only)

`diff-observe --offline --expected-build SHA256 --expected-size SIZE --diff-a "First name|level|familiarity|attack|base attack|break|block" --diff-b "Second name|level|familiarity|attack|base attack|break|block"` is a one-shot, user-invoked A/B/A diagnostic. Start with the first item selected in the equipment menu. It checks the exact build fingerprint and normal read/query rights, scans only eligible committed private non-executable pages in 4 KiB chunks (at most nine 64 MiB equivalents or a 12-second cooperative deadline), retains at most 1,024 ephemeral candidate positions per exact pattern, and then prompts the user to select the second item manually and press Enter in the console, then the first again and Enter. Each confirmation times out after 90 seconds; Escape cancels. No game input, hooks, game writes, suspension, page protection changes, raw memory dumps, stored addresses, paths, or unknown values are output. Candidate reads are bounded and regions revalidated, errors/partial reads stop. Per-page and reservoir caps mean incomplete sampling; a zero match is not proof of absence.

Output is aggregate counts per user-supplied field/encoding of baseline matches sampled, matches changing to B, and those returning to A, plus number of pages with multiple dynamic fields. A/B/A transitions strengthen evidence of **visible changing UI values only**, not stored inventory records, verified offsets, item ownership or a universal decoder. `diff-self-test` tests the real native query/read against a synthetic child that changes its own fictional memory after signals, with packaged and installed Windows tests. No real game data is used in CI.

### Name-reference corroboration (experimental; offline only)

`reference-observe --offline --expected-build SHA256 --expected-size SIZE --diff-a "First name|level|familiarity|attack|base attack|break|block" --diff-b "Second name|level|familiarity|attack|base attack|break|block"` uses the two already observed equipped items in one running offline game. No menu switching is needed. It validates expected executable identity and uses ordinary read/query access only. Two bounded passes over eligible private committed non-executable pages (at most 640 MiB and 10 cooperative seconds per pass, 4096-byte reads) find the exact supplied UTF-8/UTF-16LE names and then naturally aligned 64-bit literal references to verified string starts within that same process. At most 16 names per item/encoding, 4,096 reference windows per item/encoding, and bounded relative profile counts; references are rechecked with known name bytes before and after the pass. Stops on denied or partial reads; no game modification, code injection, suspension, raw bytes or virtual addresses output, memory dumps, arbitrary pointer-chain traversal or persisted addresses.

Aggregate output describes name count, retained matches, exact references and only shared relative level/familiarity hypotheses across both items (with additional matching known display anchors if any). Missing or ambiguous fields are not accepted; limits and page boundaries can miss valid candidates. String references can be localized/static/UI/cache data; matching layouts are corroboration only, not a proof of owned inventory, actual field encoding or an approved reader. A synthetic native child containing two original fictional names+references and value records exercises real packaged and installed Windows query/read. No real-game offsets are hardcoded.

### Serialized record hypothesis (experimental; offline only)

`record-observe --offline --expected-build SHA256 --expected-size SIZE --record-a "CatalogueHex|level|familiarity" --record-b "CatalogueHex|level|familiarity"` accepts two separately observed item levels/familiarities and provisional catalogue identifiers. Earlier name/display values are not assumed persistent. The [Apache-2.0 licensed community serialized-record research](https://github.com/alfizari/Nioh-2-Save-Editor/blob/main/main.py#L2692-L2722) describes a two-byte item identifier, level word six bytes from it and four-byte familiarity twelve bytes from it, plus a 144-byte serialized record pitch. These are **serialized save hypotheses only**, not adopted runtime addresses or record layout. The application does not include that project's code, data catalog, decryption, integrity-check modifications, save editor or write functions. It does not open a save file.

The bounded, user-started, exact fingerprint read-only test searches eligible private non-executable pages up to one GiB/12 cooperative seconds, 4 KiB reads. It counts exact catalogue-order and reversed ID hypotheses separately; corroborates only user-supplied stable level/familiarity values in the documented relative header or unambiguous nearby patterns; rechecks at most 128 exact catalogue-order headers per item; reports aggregate shared relative profiles and same-region candidate pairs whose distance is an integer multiple of the reference serialized stride. No absolute address, unknown field, raw record or data dump is emitted. A bounded overlap handles headers crossing consecutive read chunks within the same eligible region, counting each ID start once; region boundaries, time limits, stale/partial read, and unknown runtime layout remain limitations; even two matching headers are corroboration, not proof of actual owned/equipped inventory. Synthetic child fixture exercises actual packaged/installed Windows read/query; no actual game modifications or bypasses.

## Full coverage offline diagnostic

`full-observe` combines two exact user-visible samples with two provisional catalogue IDs in one streaming pass over ordinary committed non-executable readable private, mapped and image-data regions of the verified game process. It reports initial eligible byte counts by memory kind, actual coverage, read/map changes and stop conditions, exact UTF-8/UTF-16 names, six-value co-occurrence hypotheses and independently rechecked serialized records where coverage and map permit. Safety limits: 32 GiB, 180 seconds (cooperative), 4 KiB reads, no executable/guard/no-access pages, no writes, elevation, suspension, raw dump, arbitrary data or address output. Ctrl+C cancels. Coverage is not atomic; even matching candidates are not a verified inventory. The Windows page categories are documented by [Microsoft](https://learn.microsoft.com/en-us/windows/win32/memory/memory-protection-constants).

Use only while offline in singleplayer, with both displayed item samples unchanged. `--diff-a` and `--diff-b` take `name|level|familiarity|attack|base attack|break|block`, `--record-a` and `--record-b` take `catalogue hex|level|familiarity`. Also supply `--offline`, `--expected-build` and `--expected-size`. `full-self-test` reads only a synthetic child buffer, including a chunk-boundary record.

## Multi-goal set and Grace planner

`Onibi.exe planner-multi-demo` previews a fictional combination of a named set and a Grace, each with a three-piece target, reached by two equipment changes using one explicitly known requirement-reduction effect. `gear-plan-multi manual.json --goal "named-set|example-set|3" --goal "grace|example-grace|3"` uses the existing complete normalized local inventory. Goals are ordered by priority (first is strongest); the search maximizes each confirmed lower bound capped at its required tier before considering the next, then minimizes changed slots. It holds observed empty slots empty and never equips the same instance twice. For structurally equivalent unequipped candidates, enough representative instances are retained to fill each occupied kind; equipped items are always retained. The 50,000-candidate budget is explicit, and results distinguish completed search from best-tested-only. Unknown group membership or requirement reduction never counts as confirmed. Manual input does not establish a reducer; only explicit trusted per-instance observations in the planner API can. No damage ranking, full equip legality, verified live set effect or automatic game operation is implied.

Record-fixture reliability: aligned synthetic buffer and canonical initial-region recheck prevent page-suffix queries from splitting same-region stride evidence; this is a Windows query/fixture correction, not live layout validation.
