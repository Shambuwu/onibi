# Auxiliary inventory evidence: Soul Cores and Picture Scrolls

The [official Nioh 2 update history](https://www.gamecity.ne.jp/nioh2/update.html),
version 1.11 (30 July 2020), describes a separate Soul Core inventory tab,
transfer of Soul Cores to the storehouse through the starting-point Shrine,
and Picture Scroll missions that make their scroll equippable on completion.
A later update describes a separate scroll list. The [official manual](https://www.gamecity.ne.jp/manual/t2wNiSht/steam/usa/4000.html)
also distinguishes obtained Soul Cores from purified and attuned ones.
This contract therefore avoids counting cores or scrolls as ordinary
weapons/armor/accessories or stack quantities. It does not assert a scroll
storage location, actual hidden IDs, inventory capacity or game layout.

## Local input

Start from an existing version-1 manual capture bundle containing the inventory,
stock and effects documents, not a game save or live diagnostic. Generate a
same-capture sidecar:

```text
Onibi.exe inventory-aux-template capture.json
Onibi.exe inventory-aux-audit capture.json --auxiliary-evidence auxiliary.json
```

Save the generated `template` object (not the whole CLI envelope). It contains
the exact capture fingerprint and character/session/revision/build declaration,
three independently declared scopes, and empty arrays. All scopes begin
unavailable with missing counts. Edit only from your own separate observations
of those scopes. Each count is of distinct records in that scope, not units,
storage capacity, or duplicate model names. Use `complete` only if you have
actually declared the entire list, `partial` for a subset, and `unavailable`
when not observed. An unknown count remains missing.

The three scopes are `carried-cores`, `storehouse-cores`, and `scroll-list`.
Each has `coverage` and an `independent_record_count` observation. For example,
the following fictional declarations are only an illustration of the schema:

```json
{
  "coverage": "partial",
  "independent_record_count": {"state": "missing", "value": null}
}
```

A `soul_cores` record:

```json
{
  "instance_id": "fictional-core-1",
  "location": {"state": "observed", "value": "carried"},
  "name": {"state": "observed", "value": "Example core"},
  "level": {"state": "missing", "value": null},
  "rank": {"state": "missing", "value": null},
  "rarity": {"state": "missing", "value": null},
  "purified": {"state": "observed", "value": false},
  "attunement_cost_milli": {"state": "missing", "value": null},
  "effects": {"state": "missing", "value": null}
}
```

A `picture_scrolls` record:

```json
{
  "instance_id": "fictional-scroll-1",
  "name": {"state": "observed", "value": "Example scroll"},
  "level": {"state": "missing", "value": null},
  "cleared": {"state": "missing", "value": null},
  "effects": {"state": "missing", "value": null}
}
```

The two collections use local opaque instance IDs. Copies of the same model
must have different declared record IDs, and IDs may not be reused across
gear, stack, core or scroll records. This is a declared-data consistency check,
not automatic game item deduplication. Location for a core is carried or
storehouse; leave it missing/inconsistent if not known. A Picture Scroll
belongs to the separate declared scroll list; no location is inferred for it.
Level and rank are distinct nonnegative observed integers. If a cost is
observed, use integer thousandths of attunement capacity, not Anima cost.
Effects are a list of exactly observed strings; an observed empty list is
different from missing or inconsistent effects. No default or maximum
game value is guessed.

`equipped_scroll` is a separate observation of a reference to one of the
declared scroll record IDs. Observed null means the player specifically
declared no equipped scroll, whereas missing means not read. A referenced
scroll does not increase the count. A declared equipped-but-uncleared
scroll is flagged; unknown clearance remains unobserved, not automatically
uncleared.

The audit separates each count and field observation state, flags duplicate
identities, stale fingerprints, location ambiguities and inconsistent count
declarations, and preserves missing fields. Consistent auxiliary counts do
not override missing base gear/stack evidence. The report never claims actual
complete inventory, game identity, effect activation, attunement eligibility,
scroll legality or live capture. No data are read from the game or written to
it; the existing gear and Soul Core planners remain unchanged.

## Companion display

Use the same validated documents in the existing local-capture companion:

```text
Onibi.exe companion-capture capture.json --capture-bundle --auxiliary-evidence auxiliary.json
```

Navigate with Next card to see the three independent scope summaries, unknown
core location count (if any), gaps in declared metadata, and the declared
equipped-scroll reference. Unavailable scopes display "Not observed", rather
than an inferred zero inventory. Missing auxiliary fields do not turn into
eligibility or prevent unrelated, otherwise valid gear advice. This remains
local evidence, not a live reader or an in-game UI element.

The sidecar is optional and is only accepted alongside an explicit capture
bundle. Reload file reads both documents again; a malformed, stale,
mismatched or changed same-revision auxiliary file clears previous capture
cards. Restore the original valid documents or supply an exact newer revision
of both; no old/new merge or automatic refresh is attempted.
