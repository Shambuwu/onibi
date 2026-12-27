"""Audit explicitly supplied Musubi SDK bag results, never a game reader.

Pinned to the documented API 1.16.1 / ABI 1 inventory service at
SandManRe/Musubi-Loader 97c30e94dec91b0fc84595907f5e278cf882fe0d.
No third-party source code, DLL, interop or game access is included.
"""
from collections import Counter

from inventory import CaptureStamp, InventoryError, Source
from manual_inventory import _object

SDK_COMMIT = "97c30e94dec91b0fc84595907f5e278cf882fe0d"
SDK_API = "1.16.1"
GAME_PRODUCT_VERSION = "1.28.8.0"
# Public source declaration, not a local runtime attestation (api/GameCheck.h).
PINNED_GAME_SHA256 = "d8aedf1a5ba4d5bd5dc5cb84904c60988ad1574c06ed214d254fd0c673aa39a7"
BAG_SLOTS = 400
MAX_ID = 65534
MAX_ROW_QUANTITY = 65535
RESULTS = frozenset(("Ok", "NotReady", "Invalid", "TooSmall", "Updating", "Unsupported", "Conflict"))


def _integer(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise InventoryError("Invalid SDK " + label)
    return value


def _result(value):
    if type(value) is not str or value not in RESULTS:
        raise InventoryError("Unknown SDK result")
    return value


def _sample(value):
    d = _object(value, ("result", "reported_count", "slots"))
    status = _result(d["result"])
    rows = d["slots"]
    if type(rows) is not list or len(rows) > BAG_SLOTS:
        raise InventoryError("SDK slot list exceeds declared type")
    count = _integer(d["reported_count"], 0, BAG_SLOTS, "reported count")
    if status != "Ok":
        if rows or (status != "TooSmall" and count != 0):
            raise InventoryError("SDK result cannot supply usable rows")
        return status, ()
    if len(rows) != count:
        raise InventoryError("SDK returned count does not match supplied rows")
    by_slot = {}
    for value in rows:
        row = _object(value, ("index", "itemId", "quantity"))
        index = _integer(row["index"], 0, BAG_SLOTS - 1, "slot index")
        item_id = _integer(row["itemId"], 1, MAX_ID, "item ID")
        quantity = _integer(row["quantity"], 1, MAX_ROW_QUANTITY, "quantity")
        if index in by_slot:
            raise InventoryError("Duplicate SDK slot index")
        by_slot[index] = (item_id, quantity)
    return status, tuple((index, *values) for index, values in sorted(by_slot.items()))


def audit(value):
    d = _object(value, ("sdk_bag_schema", "source", "sdk_commit", "sdk_api",
                       "sdk_abi", "inventory_service_version", "inventory_service_size",
                       "game_product_version", "session", "character", "revision", "build_sha256",
                       "prepare_result", "query_id", "samples", "quantity_checks"))
    if (type(d["sdk_bag_schema"]) is not int or d["sdk_bag_schema"] != 1
            or d["source"] != "declared-musubi-sdk-results"
            or d["sdk_commit"] != SDK_COMMIT or d["sdk_api"] != SDK_API
            or d["game_product_version"] != GAME_PRODUCT_VERSION
            or type(d["sdk_abi"]) is not int or d["sdk_abi"] != 1
            or type(d["inventory_service_version"]) is not int or d["inventory_service_version"] != 1
            or type(d["inventory_service_size"]) is not int or d["inventory_service_size"] != 96
            or type(d["query_id"]) is not int or d["query_id"] != 0):
        raise InventoryError("Unsupported or non-enumerating SDK declaration")
    if d["build_sha256"] is None:
        raise InventoryError("Explicit local build fingerprint required")
    stamp = CaptureStamp(Source.MANUAL, d["session"], d["character"], d["revision"], d["build_sha256"])
    prep = _result(d["prepare_result"])
    if type(d["samples"]) is not list or len(d["samples"]) != (2 if prep == "Ok" else 0):
        raise InventoryError("Successful preparation requires exactly two SDK enumeration results; otherwise none")
    samples = tuple(_sample(sample) for sample in d["samples"])
    a, b = samples if samples else ((None, ()), (None, ()))
    checks = d["quantity_checks"]
    if type(checks) is not list or len(checks) > BAG_SLOTS or (prep != "Ok" and checks):
        raise InventoryError("Invalid SDK quantity check list")
    by_id = {}
    for check in checks:
        check = _object(check, ("itemId", "result", "total"))
        item_id = _integer(check["itemId"], 1, MAX_ID, "item ID")
        check_result = _result(check["result"])
        total = check["total"]
        if item_id in by_id:
            raise InventoryError("Duplicate SDK quantity check")
        if check_result == "Ok":
            if prep != "Ok":
                raise InventoryError("Successful quantity check without preparation")
            _integer(total, 0, BAG_SLOTS * MAX_ROW_QUANTITY, "quantity total")
        elif total is not None:
            raise InventoryError("Failed SDK quantity check cannot supply a total")
        by_id[item_id] = (check_result, total)
    stable = prep == "Ok" and a[0] == b[0] == "Ok" and a[1] == b[1]
    observed = Counter()
    if stable:
        for _, item_id, quantity in a[1]:
            observed[item_id] += quantity
    # Totals are an independent API call, not a simultaneous atomic read.
    # A mismatch may be a changing bag; never silently reconcile it.
    crosschecks = []
    for item_id, (check_result, total) in sorted(by_id.items()):
        status = ("unavailable" if check_result != "Ok" or not stable
                  else "matches-declared-list" if total == observed[item_id]
                  else "differs-from-declared-list")
        crosschecks.append({"itemId": item_id, "total_result": check_result,
                            "reported_total": total, "status": status})
    conflict = any(c["status"] == "differs-from-declared-list" for c in crosschecks)
    status = ("declared-preparation-unavailable" if prep != "Ok"
              else "declared-enumeration-unavailable" if a[0] != "Ok" or b[0] != "Ok"
              else "declared-enumerations-differ" if not stable
              else "declared-quantity-conflict" if conflict
              else "declared-enumerations-match")
    return {
        "status": status, "source": d["source"], "sdk_commit": SDK_COMMIT,
        "sdk_api": SDK_API, "game_product_version": GAME_PRODUCT_VERSION,
        "session": stamp.session, "character": stamp.character, "revision": stamp.revision,
        "build_sha256": stamp.build_sha256, "prepare_result": prep,
        "declared_build_matches_pinned_sdk": stamp.build_sha256 == PINNED_GAME_SHA256,
        "sample_results": [sample[0] for sample in samples], "declared_rows_equal": stable,
        "observed_records": len(a[1]) if stable else None,
        "rows": [{"index": i, "itemId": j, "quantity": q} for i, j, q in a[1]] if stable else [],
        "observed_sums_by_sdk_id": [{"itemId": i, "sum": q} for i, q in sorted(observed.items())]
        if stable and not conflict else [],
        "quantity_checks": crosschecks, "gear_fields_available": False,
        "full_inventory_verified": False, "live_verified": False, "inventory_modified": False,
        "scope": "Declared SDK local bag results only. Slots are not persistent item identities; "
                 "IDs are not mapped to Onibi catalogue IDs; no gear/stack classification, carried/storehouse "
                 "completeness, ownership, crafting availability, or game access is established."
    }


def compare(before_document, after_document):
    """Compare only two independently declared SDK list observations.

    Slot indices are positions, not persistent item identities. Even a matching
    quantity read is another API call, not atomic proof of game ownership.
    """
    before, after = audit(before_document), audit(after_document)
    identity = ("source", "session", "character", "build_sha256", "sdk_commit", "sdk_api")
    if any(before[k] != after[k] for k in identity):
        raise InventoryError("SDK bag comparison requires matching source, session, character and build")
    if after["revision"] <= before["revision"]:
        raise InventoryError("SDK bag comparison requires an increasing revision")
    result = {
        "session": before["session"], "character": before["character"],
        "build_sha256": before["build_sha256"],
        "declared_build_matches_pinned_sdk": before["declared_build_matches_pinned_sdk"],
        "before_revision": before["revision"], "after_revision": after["revision"],
        "before_audit_status": before["status"], "after_audit_status": after["status"],
        "changed_slot_count": None, "changed_raw_id_count": None,
        "same_raw_id_sums_different_slot_rows": None,
        "quantity_crosscheck_coverage": None, "raw_id_changes": [],
        "inventory_modified": False, "live_verified": False,
        "full_inventory_verified": False, "persistent_item_identity_verified": False,
        "scope": "Comparison of declared SDK bag rows only. Zero denotes absence from an equal "
                 "declared local list, not absence from owned inventory or storehouse. Slot positions "
                 "do not identify items; no acquisition, disposal, crafting availability, gear type, "
                 "or game access is verified. Quantity checks are separately declared calls, not atomic."
    }
    if not result["declared_build_matches_pinned_sdk"]:
        return {**result, "status": "declared-build-not-pinned"}
    if any(x["status"] != "declared-enumerations-match" for x in (before, after)):
        return {**result, "status": "comparison-withheld"}
    def totals(x):
        return {row["itemId"]: row["sum"] for row in x["observed_sums_by_sdk_id"]}
    def checks(x):
        return {row["itemId"]: row["status"] for row in x["quantity_checks"]}
    def slots(x):
        return {row["index"]: (row["itemId"], row["quantity"]) for row in x["rows"]}
    a, b = totals(before), totals(after)
    ac, bc = checks(before), checks(after)
    av, bv = slots(before), slots(after)
    ids = sorted(set(a) | set(b))
    changes = []
    for item_id in ids:
        old, new = a.get(item_id, 0), b.get(item_id, 0)
        if old != new:
            changes.append({"itemId": item_id, "before_declared_sum": old,
                            "after_declared_sum": new, "declared_delta": new-old,
                            "present_before": item_id in a, "present_after": item_id in b,
                            "before_quantity_check": ac.get(item_id, "not-requested"),
                            "after_quantity_check": bc.get(item_id, "not-requested")})
    changed_slots = sum(av.get(index) != bv.get(index) for index in set(av) | set(bv))
    matched = "matches-declared-list"
    return {**result, "status": "declared-bag-comparison",
            "changed_slot_count": changed_slots, "changed_raw_id_count": len(changes),
            "same_raw_id_sums_different_slot_rows": bool(changed_slots and not changes),
            "quantity_crosscheck_coverage": {
                "observed_id_union_count": len(ids),
                "matched_before": sum(ac.get(i) == matched for i in ids),
                "matched_after": sum(bc.get(i) == matched for i in ids),
                "matched_both": sum(ac.get(i) == bc.get(i) == matched for i in ids)},
            "raw_id_changes": changes}



def compare_reference(capture_document, reference_document):
    """Check user-declared reference totals against one same-revision bag.

    The reference's raw ID association is supplied, not independently decoded.
    No name or persistent identity mapping is established by quantity agreement.
    """
    bag = audit(capture_document)
    d = _object(reference_document, ("sdk_reference_schema", "source", "session",
                                    "character", "revision", "build_sha256", "references"))
    if (type(d["sdk_reference_schema"]) is not int or d["sdk_reference_schema"] != 1
            or d["source"] != "declared-local-bag-quantity-reference"):
        raise InventoryError("Unsupported SDK reference declaration")
    stamp = CaptureStamp(Source.MANUAL, d["session"], d["character"], d["revision"], d["build_sha256"])
    if (stamp.session, stamp.character, stamp.revision, stamp.build_sha256) != (
            bag["session"], bag["character"], bag["revision"], bag["build_sha256"]):
        raise InventoryError("SDK reference requires the exact capture identity and revision")
    refs = d["references"]
    if type(refs) is not list or not 1 <= len(refs) <= 64:
        raise InventoryError("SDK reference requires 1 to 64 declared quantities")
    expected = {}
    for value in refs:
        row = _object(value, ("itemId", "total"))
        item_id = _integer(row["itemId"], 1, MAX_ID, "reference item ID")
        total = _integer(row["total"], 0, BAG_SLOTS * MAX_ROW_QUANTITY, "reference total")
        if item_id in expected:
            raise InventoryError("Duplicate SDK reference item ID")
        expected[item_id] = total
    result = {
        "session": bag["session"], "character": bag["character"],
        "revision": bag["revision"], "build_sha256": bag["build_sha256"],
        "bag_audit_status": bag["status"], "reference_count": len(expected),
        "positive_reference_count": sum(v > 0 for v in expected.values()),
        "zero_reference_count": sum(v == 0 for v in expected.values()),
        "quantity_matches": None, "quantity_mismatches": None,
        "separate_api_matches": None, "all_references_match": None,
        "positive_zero_contrast_matches": None, "rows": [],
        "live_verified": False, "full_inventory_verified": False,
        "raw_id_mapping_verified": False, "inventory_modified": False,
        "scope": "Explicit local-bag reference declarations only; the raw ID association and "
                 "reference provenance are not independently verified. Zero is absence from "
                 "this declared bag, not owned inventory or storehouse. Even matching separate "
                 "API checks do not prove an atomic capture or a gear identity."
    }
    if not bag["declared_build_matches_pinned_sdk"]:
        return {**result, "status": "declared-build-not-pinned"}
    if bag["status"] != "declared-enumerations-match":
        return {**result, "status": "reference-comparison-withheld"}
    totals = {row["itemId"]: row["sum"] for row in bag["observed_sums_by_sdk_id"]}
    checks = {row["itemId"]: row["status"] for row in bag["quantity_checks"]}
    rows = []
    for item_id, total in sorted(expected.items()):
        observed = totals.get(item_id, 0)
        rows.append({"itemId": item_id, "declared_reference_total": total,
                     "declared_bag_sum": observed, "present_in_declared_bag": item_id in totals,
                     "reference_status": "matches" if total == observed else "differs",
                     "separate_api_check": checks.get(item_id, "not-requested")})
    matches = sum(row["reference_status"] == "matches" for row in rows)
    checks_match = sum(row["separate_api_check"] == "matches-declared-list" for row in rows)
    all_match = matches == len(rows)
    contrast = all_match and result["positive_reference_count"] > 0 and result["zero_reference_count"] > 0
    return {**result, "status": "declared-reference-comparison",
            "rows": rows, "quantity_matches": matches, "quantity_mismatches": len(rows)-matches,
            "separate_api_matches": checks_match, "all_references_match": all_match,
            "positive_zero_contrast_matches": contrast}

def demo_document():
    rows = [{"index": 2, "itemId": 10, "quantity": 3},
            {"index": 19, "itemId": 10, "quantity": 5},
            {"index": 399, "itemId": 20, "quantity": 1}]
    return {"sdk_bag_schema": 1, "source": "declared-musubi-sdk-results",
            "sdk_commit": SDK_COMMIT, "sdk_api": SDK_API, "sdk_abi": 1,
            "inventory_service_version": 1, "inventory_service_size": 96,
            "game_product_version": GAME_PRODUCT_VERSION, "session": "synthetic-sdk-session",
            "character": "synthetic-sdk-character", "revision": 0, "build_sha256": "0"*64,
            "prepare_result": "Ok", "query_id": 0,
            "samples": [{"result": "Ok", "reported_count": len(rows),
                         "slots": [dict(row) for row in rows]} for _ in range(2)],
            "quantity_checks": [{"itemId": 10, "result": "Ok", "total": 8}]}
