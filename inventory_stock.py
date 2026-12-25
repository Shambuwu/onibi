"""Location-specific, non-promoting inventory evidence for future capture adapters.

No implicit game counts, catalog IDs, ownership, or live source. Explicit local
capture records retain separate stack quantities, gear instances and locations.
A count is an independently declared record count, not capacity or unit count.
"""
from collections import Counter
from dataclasses import replace
from enum import StrEnum

from inventory import (CaptureStamp, Coverage, InventoryError, MAX_ITEMS,
                       Observation, Source, _id, _nonnegative, synthetic_demo)
from manual_inventory import _enum, _object, _observation

SCHEMA_VERSION = 1

class Location(StrEnum):
    CARRIED = "carried"
    STOREHOUSE = "storehouse"

def _validated(value, check):
    check(value)
    return value

def _scope(value):
    d = _object(value, ("coverage", "independent_record_count"))
    return (_enum(Coverage, d["coverage"], "location coverage"),
            _observation(d["independent_record_count"],
                         lambda x: _validated(x, _nonnegative)))

def _location(value):
    return _observation(value, lambda x: _enum(Location, x, "inventory location"))

def template(snapshot):
    if snapshot.before.source != Source.MANUAL:
        raise InventoryError("Explicit manual capture required")
    s = snapshot.before
    def scope():
        return {"coverage": "unavailable",
                "independent_record_count": Observation.missing().to_dict()}
    return {"stock_schema_version": SCHEMA_VERSION, "source": "manual",
            "session": s.session, "character": s.character,
            "revision": s.revision, "build_sha256": s.build_sha256,
            "locations": {loc.value: {"gear": scope(), "stacks": scope()} for loc in Location},
            "gear_locations": {i.instance_id: Observation.missing().to_dict() for i in snapshot.items},
            "stacks": []}

def _evaluate_scope(declaration, matched_rows, unknown_location_count, contradictions=()):
    coverage, count = declaration
    reasons = list(contradictions)
    if coverage == Coverage.UNAVAILABLE and (matched_rows or count.known):
        reasons.append("unavailable-scope-contains-observations")
    if count.known and matched_rows > count.value:
        reasons.append("record-count-below-observed")
    if coverage == Coverage.COMPLETE and count.known and count.value != matched_rows:
        reasons.append("complete-record-count-mismatch")
    if reasons:
        status = "conflicting-evidence"
    elif coverage == Coverage.UNAVAILABLE:
        status = "unavailable"
    elif coverage == Coverage.PARTIAL:
        status = "partial"
    elif not count.known:
        status = "independent-count-missing"
    elif unknown_location_count:
        status = "unlocated-records"
    else:
        status = "declared-record-count-matches"
    return {"coverage": coverage.value, "record_count_observation": count.to_dict(),
            "observed_records": matched_rows, "status": status, "contradictions": reasons,
            "record_count_consistent": status == "declared-record-count-matches"}

def audit(snapshot, value):
    d = _object(value, ("stock_schema_version", "source", "session", "character", "revision",
                        "build_sha256", "locations", "gear_locations", "stacks"))
    if type(d["stock_schema_version"]) is not int or d["stock_schema_version"] != SCHEMA_VERSION or d["source"] != "manual":
        raise InventoryError("Explicit manual stock evidence schema required")
    stamp = CaptureStamp(Source.MANUAL, d["session"], d["character"], d["revision"], d["build_sha256"])
    if stamp != snapshot.before or stamp != snapshot.after:
        raise InventoryError("Stock evidence identity or revision does not match inventory")
    locations = _object(d["locations"], (x.value for x in Location))
    scopes = {loc: {kind: _scope(v) for kind, v in
                    _object(locations[loc.value], ("gear", "stacks")).items()}
              for loc in Location}
    gear_ids = {i.instance_id for i in snapshot.items}
    supplied = d["gear_locations"]
    if type(supplied) is not dict or len(supplied) > MAX_ITEMS or not set(supplied) <= gear_ids:
        raise InventoryError("Gear locations must refer to declared inventory instances")
    gear = {key: _location(supplied[key]) if key in supplied else Observation.missing()
            for key in gear_ids}
    equipped = {o.value for _, o in snapshot.equipped if o.known and o.value is not None}
    storage_conflicts = sorted(i for i in equipped
                               if gear[i].known and gear[i].value == Location.STOREHOUSE)
    known_gear_counts = Counter(o.value for o in gear.values() if o.known)
    unknown_gear = sum(not o.known for o in gear.values())

    if type(d["stacks"]) is not list or len(d["stacks"]) > MAX_ITEMS:
        raise InventoryError("Invalid bounded stack observation list")
    seen = set(gear_ids)
    stacks = []
    for row in d["stacks"]:
        row = _object(row, ("record_id", "model_id", "location", "quantity"))
        key = row["record_id"]
        _id(key)
        if key in seen:
            raise InventoryError("Duplicate stack or gear record identity")
        seen.add(key)
        model = _observation(row["model_id"], lambda x: _validated(x, _id))
        quantity = _observation(row["quantity"], lambda x: _validated(x, _nonnegative))
        location = _location(row["location"])
        stacks.append((key, model, location, quantity))
    unknown_stacks = sum(not loc.known for _, _, loc, _ in stacks)
    # Values from unknown locations, IDs or quantities cannot silently
    # become zero or attach to a different location/model.
    reports = {}
    for loc in Location:
        gear_conflicts = []
        if storage_conflicts:
            gear_conflicts.append("equipped-item-declared-in-storehouse")
        if snapshot.coverage == Coverage.UNAVAILABLE and scopes[loc]["gear"][0] != Coverage.UNAVAILABLE:
            gear_conflicts.append("base-gear-capture-unavailable")
        gear_report = _evaluate_scope(scopes[loc]["gear"], known_gear_counts[loc],
                                      unknown_gear, gear_conflicts)
        rows = [r for r in stacks if r[2].known and r[2].value == loc]
        stack_report = _evaluate_scope(scopes[loc]["stacks"], len(rows), unknown_stacks)
        quantities = Counter()
        known_quantity_rows = Counter()
        models = set()
        unknown_models = 0
        unknown_quantities = 0
        for _, model, _, quantity in rows:
            if model.known:
                models.add(model.value)
            else:
                unknown_models += 1
            if not quantity.known:
                unknown_quantities += 1
            if model.known and quantity.known:
                quantities[model.value] += quantity.value
                known_quantity_rows[model.value] += 1
        exact = stack_report["record_count_consistent"] and not unknown_models and not unknown_quantities
        # A conflicting count invalidates even the claimed lower bound; retain
        # only raw declared sums, not usable quantities for recommendations.
        stack_report.update({"unknown_model_rows": unknown_models,
                             "unknown_quantity_rows": unknown_quantities,
                             "declared_quantity_totals_exact_for_scope": exact,
                             "models": [{"model_id": model,
                                        "observed_quantity_sum": quantities[model] if known_quantity_rows[model] else None,
                                        "known_quantity_rows": known_quantity_rows[model],
                                        "quantity_status": "exact-for-declared-scope" if exact else
                                        "conflicting-evidence" if stack_report["status"] == "conflicting-evidence" else
                                        "observed-sum-only"} for model in sorted(models)]})
        reports[loc.value] = {"gear": gear_report, "stacks": stack_report}
    return {"status": "manual-stock-evidence", "locations": reports,
            "unlocated_gear_records": unknown_gear, "unlocated_stack_records": unknown_stacks,
            "equipped_storehouse_conflicts": storage_conflicts,
            "inventory_modified": False, "live_verified": False,
            "scope": "Explicit local declared per-location records only. Counts are not game capacity, "
                     "missing locations are not empty, and no inventory completeness, ownership or crafting availability is inferred."}

def demo():
    s = synthetic_demo()
    stamp = replace(s.before, source=Source.MANUAL)
    s = replace(s, before=stamp, after=stamp)
    d = template(s)
    def observed(value):
        return Observation.observed(value).to_dict()
    d["gear_locations"][s.items[0].instance_id] = observed("carried")
    for kind, count in (("gear", 1), ("stacks", 2)):
        d["locations"]["carried"][kind] = {"coverage": "complete",
                                         "independent_record_count": observed(count)}
    d["stacks"] = [{"record_id": f"fictional-stack-{n}", "model_id": observed("fictional-model"),
                    "location": observed("carried"), "quantity": observed(q)}
                   for n, q in enumerate((5, 8))]
    return audit(s, d)
