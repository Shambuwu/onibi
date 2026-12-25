"""Bounded structural set-goal preview from observed owned instances only."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import replace

from character_profile import CharacterProfile
from gear_rules import (CheckState, Group, GroupKind, Structure, analyze_gear,
                        check_configuration, group_counts, reduction_bounds, tier_estimate)
from inventory import InventoryError, Kind, Observation, Slot, Snapshot, synthetic_demo

MAX_NODES = 50_000


def plan_set(snapshot: Snapshot, group: Group, required: int,
             confirmations: Mapping[str, Observation[bool]] | None = None,
             profile: CharacterProfile | None = None, node_budget: int = MAX_NODES) -> dict:
    """Maximize confirmed progress up to requested tier, then minimize changed slots.

    Preserve observed occupied/empty slots, use distinct owned instances, and
    never score unknown memberships or reducers as confirmed. Search completion
    refers only to the structural objective and known-kind search domain.
    """
    if not isinstance(snapshot, Snapshot) or not isinstance(group, Group):
        raise InventoryError("Expected normalized snapshot and target group")
    if type(required) is not int or required < 1:
        raise InventoryError("Invalid requested tier threshold")
    if type(node_budget) is not int or not 1 <= node_budget <= MAX_NODES:
        raise InventoryError("Invalid planner node budget")
    if profile is not None:
        if not isinstance(profile, CharacterProfile):
            raise InventoryError("Invalid character profile")
        profile.assert_bound_to(snapshot)
    result = {
        "source": snapshot.before.source.value, "target": {
            "kind": group.kind.value, "id": group.group_id, "required": required},
        "status": "withheld", "issue": None, "search_complete": False,
        "nodes": 0, "node_budget": node_budget, "unknown_kind_excluded": 0,
        "unknown_membership_items": 0, "current_tier": None, "candidate_tier": None,
        "candidate": None, "changes": [], "gear": None,
        "full_legality": "unknown", "recommendation": None,
        "scope": "Structural set-goal preview; preserves occupied slots. No damage or effect activation claim.",
    }
    current = {slot: obs.value for slot, obs in snapshot.equipped if obs.known}
    structural = check_configuration(snapshot, current)
    if structural.state != CheckState.COMPATIBLE:
        result["issue"] = structural.issue
        return result

    confirmations = {} if confirmations is None else confirmations
    # Validates all confirmation values, including those for unequipped items.
    reduction = reduction_bounds(structural, confirmations)
    current_tier = tier_estimate(group_counts(structural), group, required, reduction)
    result["current_tier"] = current_tier
    slots = [slot for slot in Slot if current[slot] is not None]
    by_kind = defaultdict(list)
    member = {}
    reducer = {}
    for item in snapshot.items:
        counts = group_counts(Structure(CheckState.COMPATIBLE, None, (item,)))
        member[item.instance_id] = counts.bounds(group)[0]
        if counts.unknown_pieces:
            result["unknown_membership_items"] += 1
        obs = confirmations.get(item.instance_id, Observation.missing())
        reducer[item.instance_id] = bool(obs.known and obs.value)
        if item.kind.known:
            by_kind[item.kind.value].append(item.instance_id)
        else:
            result["unknown_kind_excluded"] += 1

    # Sorting is deterministic regardless of inventory order; goal pieces first.
    candidates = [
        sorted(by_kind[slot.kind], key=lambda i: (-member[i], -reducer[i], i != current[slot], i))
        for slot in slots
    ]
    n = len(slots)
    possible_members = [0] * (n + 1)
    possible_reducer = [False] * (n + 1)
    for k in range(n - 1, -1, -1):
        possible_members[k] = possible_members[k+1] + int(any(member[i] for i in candidates[k]))
        possible_reducer[k] = possible_reducer[k+1] or any(reducer[i] for i in candidates[k])

    def progress(pieces, reduced):
        return min(required, pieces + int(reduced) if pieces else 0)

    best = current.copy()
    best_score = (min(required, current_tier["effective_pieces"][0]), 0)
    chosen = current.copy()
    used = set()
    nodes = 0
    truncated = False

    def visit(k, pieces, reduced, swaps):
        nonlocal best, best_score, nodes, truncated
        upper = progress(pieces + possible_members[k], reduced or possible_reducer[k])
        if (upper, -swaps) <= best_score:
            return
        if k == n:
            best_score = (progress(pieces, reduced), -swaps)
            best = chosen.copy()
            return
        for instance in candidates[k]:
            if nodes >= node_budget:
                truncated = True
                return
            nodes += 1  # Include rejected reuse checks in the budget.
            if instance in used:
                continue
            used.add(instance)
            slot = slots[k]
            chosen[slot] = instance
            visit(k+1, pieces + member[instance], reduced or reducer[instance],
                  swaps + (instance != current[slot]))
            used.remove(instance)
            if truncated:
                return

    visit(0, 0, False, 0)
    gear = analyze_gear(snapshot, best, confirmations, ((group, required),), profile=profile)
    assert gear["slot_check"] == CheckState.COMPATIBLE.value
    result.update({
        "status": "budget-limited" if truncated else "structural-preview",
        "search_complete": not truncated, "nodes": nodes,
        "candidate_tier": gear["tiers"][0],
        "candidate": {s.value: best[s] for s in Slot},
        "changes": [{"slot": s.value, "from": current[s], "to": best[s]}
                    for s in Slot if current[s] != best[s]],
        "gear": gear,
    })
    return result


def planner_demo() -> dict:
    base = synthetic_demo()
    known = Observation.observed
    a = replace(base.items[0], intrinsic_set_id=known(None), assigned_grace_id=known(None))
    b = replace(a, instance_id="fixture-set-sword", intrinsic_set_id=known("example-set"))
    c = replace(b, instance_id="fixture-set-accessory", kind=known(Kind.ACCESSORY))
    equipped = tuple((s, known(a.instance_id if s == Slot.MELEE_1 else
                               c.instance_id if s == Slot.ACCESSORY_1 else None)) for s in Slot)
    snapshot = replace(base, items=(a,b,c), equipped=equipped)
    return plan_set(snapshot, Group(GroupKind.NAMED_SET, "example-set"), 3,
                    {c.instance_id: known(True)})
