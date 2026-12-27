# Musubi bag evidence contract

## Evidence and limits

The public Musubi API describes an inventory/bag service for the Steam release
1.28.08 (PE ProductVersion 1.28.8.0). This contract is pinned to commit
[`97c30e94`](https://github.com/SandManRe/Musubi-Loader/tree/97c30e94dec91b0fc84595907f5e278cf882fe0d).
Its [README](https://github.com/SandManRe/Musubi-Loader/blob/97c30e94dec91b0fc84595907f5e278cf882fe0d/README.md)
specifies API 1.16.1 and ABI 1. The developer-facing
[public header](https://github.com/SandManRe/Musubi-Loader/blob/97c30e94dec91b0fc84595907f5e278cf882fe0d/sdk/Hybrid.h)
defines the 96-byte version-1 inventory service, including read-only preparation.
The internal loader header has an older inventory table: use the **public** SDK
documentation when evaluating interoperability.

The [documented interface](https://github.com/SandManRe/Musubi-Loader/blob/97c30e94dec91b0fc84595907f5e278cf882fe0d/docs/API.md#hybridinventory)
supports reading ID-specific totals or returning occupied slots for query ID 0.
The pinned [implementation](https://github.com/SandManRe/Musubi-Loader/blob/97c30e94dec91b0fc84595907f5e278cf882fe0d/api/Inventory.inc)
has a 400-slot bound, a 16-bit item ID and quantity representation, and a
two-copy consistency check over its local bag. These are implementation-specific
limits, not the game's inventory capacity or an independent validation of its live layout.
The public result does not contain level, rarity, Familiarity, special effects,
gear type, equipment ownership, persistent instance identity, or storage location.

No SDK source, header, binary or foreign game data is copied into Onibi. Onibi
does not load the SDK or game, install any hooks, modify saves, or assume live
access. The SDK's public header is MIT, core implementation MPL-2.0; see its
[license index](https://github.com/SandManRe/Musubi-Loader/blob/97c30e94dec91b0fc84595907f5e278cf882fe0d/LICENSE).
A future separately validated producer would use only the supported read-only
service, not inventory filters, write hooks, or gameplay callbacks. Its live
compatibility, access, independent provenance and coverage still need checking.

## Local input

Run `Onibi.exe sdk-bag-demo` to see a fictional `fixture_document` and its audit.
This is the shape for separately collected local SDK results; it is **not**
a live capture. Use only declared observations. It has a strict source commit,
API/ABI/table version and size, product version, local opaque session/character,
revision and disk fingerprint. These declarations are not runtime attestation.

`prepare_result` records the SDK's reported read-only preparation result.
`query_id` must be 0. `samples` must contain exactly two separately obtained
full-list results, each with a documented result label, reported_count and list
of index/itemId/quantity rows, or no samples if preparation did not succeed. A count-only call is not a full list. Failed
calls must not supply rows; a TooSmall result can report the required count.
Retry unavailable calls separately, rather than relabeling them successful.
`quantity_checks` optionally contains ID-specific result, ID and total
observations; unsuccessful totals must be null. No time synchronization or
independence can be established from a JSON file.

`sdk-bag-audit` checks the exact file; malformed input returns 2, while valid
declared unsuccessful or conflicting observations are explained in the result.
Equal successful lists retain separate rows (including repeated IDs), and provide
raw sums. A nonmatching list withholds all sums. A conflicting quantity check
withholds sums while preserving the equal list evidence for review. A failed
quantity check cannot prove zero. Equal empty lists establish only the declared
result, never no owned items. Do not copy raw numerical IDs into the existing
gear catalogue or promote these rows to manual stock availability, gear
identities, costs, selection, or build advice. A future validation must compare
known visible item quantities on the matching game build, verify the scope
independently, and keep gear and storehouse discovery separate.

## Comparing revisions

`Onibi.exe sdk-bag-diff earlier.json --after-inventory later.json` audits both
original declared documents before comparing them. It requires identical
source, session, character, SDK contract and disk fingerprint, and an increasing
revision. `sdk-bag-audit` reports whether the declared fingerprint matches the
[pinned SDK build](https://github.com/SandManRe/Musubi-Loader/blob/97c30e94dec91b0fc84595907f5e278cf882fe0d/api/GameCheck.h).
The comparison withholds deltas when this declaration differs, or either list
is unavailable, inconsistent or contradicted by a separate quantity result.
It does not replace a failed list with an empty one.

For two valid, matching declarations the report compares only raw SDK ID sums,
including whether each ID was present in the corresponding list. An absent ID
has a sum of zero *in that declared list*, not zero ownership elsewhere. A
separate count of changed slot rows does not attempt to link items across
indices. Equal sums with different slot rows are reported without inferring
reordering, item acquisition, disposal or persistent identity. Each changed ID
retains the status of its separately requested quantity check (including
not-requested or unavailable). Coverage counts refer to the union of observed
raw IDs, not the game's inventory. Matching checks were separate calls, so even
both matching does not constitute an atomic capture. No live or complete
inventory, gear classification, crafting availability or recommendations are
established by this comparison.


## Checking declared reference quantities

`Onibi.exe sdk-bag-reference-audit bag.json --sdk-reference reference.json`
compares independently supplied reference declarations against a stable local
SDK bag audit. The reference document must carry exactly `sdk_reference_schema`
(integer 1), `source` ("declared-local-bag-quantity-reference"), `session`,
`character`, `revision`, `build_sha256` (all matching the audited capture),
and `references` (1–64 unique rows with integer `itemId` and `total`).
Use only separately observed quantities in the same declared local bag scope
and an explicitly supplied raw ID association; the tool does not discover it.
Do not derive the reference from the bag report itself.

Each reference is compared against the sum of all matching raw ID rows, with
absent ID treated as zero only in a stable declared list. Separate quantity API
check coverage is reported independently, including unrequested/unavailable
checks. A positive/zero contrast is only reported when the references include
both a positive and a zero total and every total matches. This is a declared
contrast, not an attestation of independent observation, live identity,
ownership, completeness, or a supported mapping from game item names. The
comparison withholds all row-level results if the build declaration differs,
either enumeration is unavailable or unstable, or any separate quantity check
contradicts the list. Malformed or stale inputs are rejected.

## Offline collector core and integration test

`native_sdk_bag/collector.hpp` is original C++17 code accepting an externally
supplied, compatible host table; it is not a DLL, plugin, loader, installer,
or process discovery tool. The caller must independently verify game/API
compatibility and provide a valid host/token. It checks the public ABI/table
sizes and version, calls read-only preparation, performs two bounded enumeration
calls (400 slots each), and optionally queries nominated raw item IDs. It never
calls the inventory enable function, registers callbacks, or writes game state.
It rejects malformed returns; preparation failure makes no read calls and
returns no invented enumeration or quantity results. It emits only declared
metadata and API row results to a caller-supplied stream. The synthetic host
test exercises the entry point, including incompatibility, no preparation
support, invalid IDs, failed preparation, invalid result count, stable and
changing observations, and a sentinel that must never enable inventory hooks.
Onibi's CLI then audits the actual JSON emitted by that compiled fixture.

For source-only build verification, provide the exact public SDK header
directory (no runtime binaries are required). The two included public headers
are identified by Git blob and SHA-256:

| File | Git blob | SHA-256 |
| --- | --- | --- |
| Hybrid.h | b1396adbfe42b93ed62b1fb2cd6c40def8765040 | 03709984d314a906a3f48a62ffbf051c8ea617ba4b8c50ef2358d05122500b90 |
| NativeRules.h | 9f9833c5d20c8fb00ebbeab9bdaab07a75bae137 | f726a28a382d992a2bf6f6bbc48361ca1c649ec17dc1d3f6e833f221a7f0407a |

Use a 64-bit C++17 compiler. Example offline test on Linux:
```sh
g++ -std=c++17 -Wall -Wextra -Werror -pedantic -I/path/to/pinned/sdk native_sdk_bag/mock_test.cpp -o mock-sdk
./mock-sdk > stable.json
./mock-sdk changed > changed.json
./mock-sdk unsupported > unsupported.json
python onibi.py sdk-bag-audit stable.json
python onibi.py sdk-bag-audit changed.json
python onibi.py sdk-bag-audit unsupported.json
```
The source-only fixture is not deployed with the Windows build and must not
be interpreted as validation of the real SDK, game state, or actual gear rows.
