"""Declared Soul Core and Picture Scroll collections, separate from gear/stack rows."""
from collections import Counter

from inventory import (CaptureStamp, Coverage, InventoryError, MAX_ITEMS,
                       Observation, Source, _id, _text, _nonnegative, _effects)
from inventory_capture import audit as capture_audit, _capture_fingerprint
from inventory_stock import _scope, _location, _evaluate_scope, Location
from manual_inventory import _object, _observation, _effect_list, parse_manual_object

SCHEMA_VERSION = 1
SCOPES = ("carried-cores", "storehouse-cores", "scroll-list")
SOURCE_PATCH = "https://www.gamecity.ne.jp/nioh2/update.html"
SOURCE_MANUAL = "https://www.gamecity.ne.jp/manual/t2wNiSht/steam/usa/4000.html"


def _validated(value, check):
    check(value)
    return value


def _boolean(value):
    if type(value) is not bool:
        raise InventoryError("Invalid declared boolean")


CORE_FIELDS = {"name": _text, "level": _nonnegative, "rank": _nonnegative,
               "rarity": _text, "purified": _boolean,
               "attunement_cost_milli": _nonnegative, "effects": _effects}
SCROLL_FIELDS = {"name": _text, "level": _nonnegative, "cleared": _boolean,
                 "effects": _effects}


def _observations(row, fields):
    result = {}
    for key, check in fields.items():
        def convert(value, key=key, check=check):
            return _validated(_effect_list(value) if key == "effects" else value, check)
        result[key] = _observation(row[key], convert)
    return result


def _base(capture):
    report = capture_audit(capture)
    return parse_manual_object(capture["inventory"]), report


def template(capture):
    snapshot, _ = _base(capture)
    s = snapshot.before
    missing = Observation.missing().to_dict
    return {"auxiliary_schema_version": SCHEMA_VERSION, "source": "manual",
            "session": s.session, "character": s.character, "revision": s.revision,
            "build_sha256": s.build_sha256, "capture_sha256": _capture_fingerprint(capture),
            "scopes": {scope: {"coverage": "unavailable",
                              "independent_record_count": missing()} for scope in SCOPES},
            "soul_cores": [], "picture_scrolls": [], "equipped_scroll": missing()}


def audit(capture, value):
    snapshot, base_report = _base(capture)
    d = _object(value, ("auxiliary_schema_version", "source", "session", "character",
                        "revision", "build_sha256", "capture_sha256", "scopes",
                        "soul_cores", "picture_scrolls", "equipped_scroll"))
    if (type(d["auxiliary_schema_version"]) is not int
            or d["auxiliary_schema_version"] != SCHEMA_VERSION or d["source"] != "manual"):
        raise InventoryError("Explicit manual auxiliary inventory schema required")
    stamp = CaptureStamp(Source.MANUAL, d["session"], d["character"], d["revision"], d["build_sha256"])
    if stamp != snapshot.before or d["capture_sha256"] != _capture_fingerprint(capture):
        raise InventoryError("Auxiliary inventory requires the exact capture and revision")
    scopes = {k: _scope(v) for k, v in _object(d["scopes"], SCOPES).items()}
    collections = (d["soul_cores"], d["picture_scrolls"])
    if any(type(rows) is not list for rows in collections) or sum(map(len, collections)) > MAX_ITEMS:
        raise InventoryError("Invalid bounded auxiliary inventory collections")
    # Shared IDs within the declared capture must not hide a second row.
    # This checks declarations only, never proves game-level deduplication.
    seen = {i.instance_id for i in snapshot.items}
    seen.update(row["record_id"] for row in capture["stock"]["stacks"])
    cores, scrolls = {}, {}
    for row in d["soul_cores"]:
        row = _object(row, ("instance_id", "location", *CORE_FIELDS))
        key = row["instance_id"]
        _id(key)
        if key in seen:
            raise InventoryError("Duplicate declared gear, stack or auxiliary record identity")
        seen.add(key)
        cores[key] = (_location(row["location"]), _observations(row, CORE_FIELDS))
    for row in d["picture_scrolls"]:
        row = _object(row, ("instance_id", *SCROLL_FIELDS))
        key = row["instance_id"]
        _id(key)
        if key in seen:
            raise InventoryError("Duplicate declared gear, stack or auxiliary record identity")
        seen.add(key)
        scrolls[key] = _observations(row, SCROLL_FIELDS)

    equipped = _observation(d["equipped_scroll"], lambda x: _validated(x, _id) if x is not None else None)
    if equipped.known and equipped.value is not None and equipped.value not in scrolls:
        raise InventoryError("Equipped scroll must reference a declared scroll instance")
    conflict = []
    clear_status = "not-observed"
    if equipped.known:
        if equipped.value is None:
            clear_status = "none-declared"
        else:
            cleared = scrolls[equipped.value]["cleared"]
            if cleared.known:
                clear_status = "declared-cleared" if cleared.value else "conflicting-uncleared"
                if not cleared.value:
                    conflict.append("equipped-scroll-declared-uncleared")
            else:
                clear_status = "clear-status-unobserved"

    count = Counter(loc.value for loc, _ in cores.values() if loc.known)
    unlocated = sum(not loc.known for loc, _ in cores.values())
    reports = {"carried-cores": _evaluate_scope(scopes["carried-cores"], count[Location.CARRIED], unlocated),
               "storehouse-cores": _evaluate_scope(scopes["storehouse-cores"], count[Location.STOREHOUSE], unlocated),
               "scroll-list": _evaluate_scope(scopes["scroll-list"], len(scrolls), 0, conflict)}
    def fields_report(records, fields):
        return {key: dict(Counter({state: sum(row[key].state.value == state for row in records)
                                   for state in ("observed","missing","inconsistent")}))
                for key in fields}
    core_rows = [{"instance_id": key, "location": loc.to_dict(),
                  **{field: obs.to_dict() for field, obs in values.items()}}
                 for key, (loc, values) in sorted(cores.items())]
    scroll_rows = [{"instance_id": key, **{field: obs.to_dict() for field, obs in values.items()}}
                   for key, values in sorted(scrolls.items())]
    return {"status": "manual-auxiliary-inventory-audit", "revision": stamp.revision,
            "declared_core_records": len(cores), "declared_scroll_records": len(scrolls),
            "unlocated_core_records": unlocated, "scopes": reports,
            "auxiliary_record_counts_consistent": all(r["record_count_consistent"] for r in reports.values()),
            "base_stock_and_inventory_consistent": base_report["declared_stock_and_inventory_consistent"],
            "equipped_scroll": equipped.to_dict(), "equipped_scroll_clear_status": clear_status,
            "core_field_states": fields_report([v for _, v in cores.values()], CORE_FIELDS),
            "scroll_field_states": fields_report(list(scrolls.values()), SCROLL_FIELDS),
            "soul_cores": core_rows, "picture_scrolls": scroll_rows,
            "full_inventory_verified": False, "live_verified": False, "inventory_modified": False,
            "sources": [SOURCE_PATCH, SOURCE_MANUAL],
            "scope": "Declared unique Soul Core rows by location and separate Picture Scroll list. "
                     "Counts are record counts, not capacities or total ownership. The equipped scroll is "
                     "a reference, not another record. Unpurified or unread fields stay explicit. "
                     "No scroll storage location, core attunement, eligibility, effects or identity "
                     "in game are inferred; no inventory or save is accessed."}
