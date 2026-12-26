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
