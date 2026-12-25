# Onibi 🔥

A personal, read-only Windows companion for Nioh 2 singleplayer. A small animated Scampuss-inspired cat will offer contextual build advice as the player progresses toward the Underworld and Depths.

## v0.1.3 — inventory contract and executable identification

This initial prototype does **not** decode Nioh 2's inventory. No live offsets have been verified. It provides exact executable discovery, minimal process access, fail-closed read bounds, and a synthetic cross-process verification. It never writes game memory, injects code, automates gameplay, dumps memory, or requests elevated privileges. No OCR. No game files or proprietary assets are included. v0.1.1 adds a standalone original Scampuss-inspired cat preview: idle, thinking, happy and alert. Start-menu **Onibi - Mascot preview** opens the local preview. It is not yet a live overlay.

On 64-bit Windows with Python 3.12+:

```powershell
py -3 onibi.py self-test
py -3 onibi.py probe
py -3 onibi.py probe --fingerprint
py -3 onibi.py inventory-demo
py -3 -m unittest -v
```

Or download `Onibi-0.1.3-Setup.exe` from a successful GitHub Actions run. The unsigned installer is per-user and does not request administrator privileges. Start-menu shortcuts open the self-test or game preflight; it does not install a game mod. The portable Windows diagnostic is also available (extract the full folder). Start Nioh 2 before `probe`. A successful probe says `access-ready`, `inventory: unverified`, `read_bytes: 0`; this does not establish a working inventory reader. Use **Onibi - Identify game build** in the Start menu (with Nioh 2 open), or run `Onibi.exe probe --fingerprint`. It hashes the executable on disk in bounded chunks (maximum 512 MiB) and outputs only SHA-256 and size, not executable contents, installation path, or process memory. This identifies the installed file, not a verified live layout. Unknown layouts remain unsupported. The self-test reads only a synthetic buffer in a child process that Onibi owns. On Linux the probe intentionally reports unavailable.

## Inventory contract (schema v1)

`Onibi.exe inventory-demo` or the Start-menu **Onibi - Inventory demo** prints an explicitly synthetic example without opening Nioh 2. It shows the eleven equipment slots and independent typed observations of item kind, name, rarity, level, +value, familiarity, set/grace, weight (thousandths of a displayed weight unit) and effect text. Missing and inconsistent observations carry null; observed null on a slot or set/grace means known absent. Observed effects may be empty; unobserved effects are not an empty list. Effect text is not a mechanic ID or a calculated bonus.

The immutable model requires opaque session/character/instance identifiers, a declared capture source (synthetic/manual only today), revision and optional build fingerprint. Validate matching before/after stamps, unique item instances, explicit slots, item-type compatibility, and valid references before publishing. Complete coverage permits structural comparison only; the rule engine must separately validate required fields. Partial/unavailable or rejected/stale captures cannot supply fresh recommendation input. One serialized owner explicitly resets the gate after a confirmed identity change. No native capture parser, live adapter or actual game data are included; the model reserves a manual source but there is not yet a manual input UI/importer.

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

v0.1.0 passed Linux and Windows CI, including installed-app fixture checks; the user independently confirmed both the native synthetic fixture and read-only access to the actual Nioh 2 process on their Windows PC. v0.1.1 adds automated mascot controller and Chromium visual tests. v0.1.2 adds a packaged synthetic executable-identity regression. v0.1.3 tests the normalized synthetic snapshot via the actual packaged/installed CLI; live game inventory remains unverified.
