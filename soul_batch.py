"""Conservative independent Soul Match batch budget; never executes a craft."""
from dataclasses import replace
from pathlib import Path
from inventory import InventoryError, Observation, Snapshot
from manual_inventory import _object, _observation, read_json_document
from soul_match import SoulMatch, parse_manual_soul, example_soul
from temper_preview import _resources, _parse_resources, _check_obs, _bool

MAX_ACTIONS = 32


def check_batch(snapshot, actions, balances, reserves, stable_quotes):
    """Check a simultaneous declared plan, not a sequential game simulation.

    Every operand must be distinct across actions. Quotes belong to the same
    inventory revision; future quote validity must be explicitly supplied.
    Amounts are exact integers, otherwise only nonnegative lower bounds.
    """
    if not isinstance(snapshot, Snapshot):
        raise InventoryError("Invalid batch snapshot")
    if not isinstance(actions, tuple) or not 1 <= len(actions) <= MAX_ACTIONS:
        raise InventoryError("Batch must contain 1–32 Soul Match previews")
    _resources(balances)
    _check_obs(reserves, _resources)
    _check_obs(stable_quotes, _bool)
    balance_map = {r.key: r.amount for r in balances}
    reserve_map = {r.key: r.amount for r in reserves.value} if reserves.known else {}
    used = {}
    conflicts = []
    results = []
    maps = []
    for index, action in enumerate(actions):
        if not isinstance(action, SoulMatch):
            raise InventoryError("Invalid batch action")
        result = action.evaluate(snapshot)
        reasons = []
        if result["status"] != "declared-preview":
            reasons.append(result["reason"] or "preview-incomplete")
        if not action.material_consumed.known or not action.material_consumed.value:
            reasons.append("consumption-unconfirmed")
        if action.projected.known and not action.projected.value.kind.known:
            reasons.append("projected-kind-unknown")
        for role, item_id in (("base", action.base_id), ("donor", action.material_id)):
            if item_id in used:
                conflicts.append({"instance_id": item_id, "first": used[item_id],
                                  "second": {"action": index, "role": role}})
            else:
                used[item_id] = {"action": index, "role": role}
        for r in action.balances:
            other = balance_map.get(r.key)
            if other is not None and other.known and r.amount.known and other.value != r.amount.value:
                reasons.append("balance-mismatch:" + r.kind.value + ":" + r.resource_id)
        # Withheld input cannot supply a valid quote. Missing remains unknown.
        cost = action.costs if not reasons else Observation.missing()
        maps.append({r.key: r.amount for r in cost.value} if cost.known else None)
        results.append({"action": index, "base_id": action.base_id, "material_id": action.material_id,
                        "issues": reasons, "preview": result})
    keys = set(reserve_map)
    for m in maps:
        if m is not None:
            keys.update(m)
    exact_quotes = len(actions) == 1 or (stable_quotes.known and stable_quotes.value)
    rows = []
    for key in sorted(keys, key=lambda k: (k[0].value, k[1])):
        amounts = []
        for m in maps:
            if m is None:
                amounts.append(None)
            elif key not in m:
                amounts.append(0)
            else:
                obs = m[key]
                amounts.append(obs.value if obs.known else None)
        reserve_obs = reserve_map.get(key)
        reserve = (reserve_obs.value if reserve_obs.known else None) if reserve_obs is not None else (0 if reserves.known else None)
        available_obs = balance_map.get(key, Observation.missing())
        available = available_obs.value if available_obs.known else None
        quoted = sum(x or 0 for x in amounts)
        # Without quote stability, only the first action's observed cost is
        # a lower bound on executing the ordered series, not the summed quotes.
        lower = (quoted if exact_quotes else amounts[0] or 0) + (reserve or 0)
        exact = quoted + reserve if exact_quotes and None not in amounts and reserve is not None else None
        state = ("insufficient" if available is not None and lower > available else
                 "enough" if exact is not None and (exact == 0 or available is not None and available >= exact) else "unknown")
        rows.append({"kind": key[0].value, "id": key[1], "quoted_total_lower": quoted,
                     "reserve": reserve, "required_lower": lower, "required_exact": exact,
                     "available": available, "minimum_deficit": max(0, lower-available) if available is not None else None,
                     "status": state})
    flags = {r["status"] for r in rows}
    affordability = ("insufficient" if "insufficient" in flags else
                     "affordable-with-declared-reserves" if exact_quotes and reserves.known
                     and all(m is not None for m in maps) and flags <= {"enough"} else "unknown")
    structural = "blocked" if conflicts or any(r["issues"] for r in results) else "independent-declared-actions"
    status = ("blocked" if structural == "blocked" else
              "insufficient" if affordability == "insufficient" else
              "declared-budget-fits" if affordability == "affordable-with-declared-reserves" else "unknown")
    return {"status": status, "structure": structural, "affordability": affordability,
            "quote_scope": "declared-stable-quotes" if exact_quotes else "first-action-only",
            "conflicts": conflicts, "rows": rows, "actions": results,
            "recommendation": None, "full_legality": "unknown", "performed": False,
            "caution": "Independent previews only; donors may be permanently consumed. Check current quotes and gear preservation before every action."}


def read_batch_file(path: Path, snapshot):
    d = _object(read_json_document(path), ("batch_schema_version", "actions", "balances", "reserves", "stable_quotes"))
    if type(d["batch_schema_version"]) is not int or d["batch_schema_version"] != 1:
        raise InventoryError("Unsupported batch schema")
    if not isinstance(d["actions"], list) or not 1 <= len(d["actions"]) <= MAX_ACTIONS:
        raise InventoryError("Batch must contain 1–32 Soul Match previews")
    return check_batch(snapshot, tuple(parse_manual_soul(a) for a in d["actions"]),
                       _parse_resources(d["balances"]), _observation(d["reserves"], _parse_resources),
                       _observation(d["stable_quotes"]))


def example_batch():
    O = Observation.observed
    snap, first = example_soul()
    base, donor = snap.items
    b2 = replace(base, instance_id="base-two")
    d2 = replace(donor, instance_id="donor-two")
    snap = replace(snap, items=snap.items+(b2,d2))
    balances = (replace(first.balances[0], amount=O(2500)),)
    reserves = O((replace(balances[0], amount=O(300)),))
    first = replace(first, balances=balances)
    second = replace(first, base_id=b2.instance_id, material_id=d2.instance_id,
                     projected=O(replace(first.projected.value, instance_id=b2.instance_id)))
    return snap, (first,second), balances, reserves, O(True)


def batch_demo():
    return check_batch(*example_batch())
