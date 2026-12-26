"""Conservative gear-structure checks and explicitly provisional rule estimates.

These helpers use a normalized snapshot. They are not a live game adapter,
complete legality check, build score, or a verified damage formula.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, replace
from enum import StrEnum

from character_profile import CharacterProfile, item_effect_check
from inventory import (InventoryError, Item, Kind, Observation, Slot, Snapshot,
                       synthetic_demo)


# Evidence is community-derived, not verified against the user's live build.
SET_RULE = {
    "rule": "one-piece-requirement-reduction",
    "evidence": "community-research",
    "source": "https://www.reddit.com/r/Nioh/comments/knaqwq/",
    "verified_game_build": None,
}
AGILITY_RULE = {
    "rule": "equipment-weight-agility-thresholds",
    "evidence": "community-measurement",
    "source": "https://www.reddit.com/r/Nioh/comments/q7aews/",
    "ultimate_source": "https://www.youtube.com/watch?v=D5F6DxG4zNg",
    "verified_game_build": None,
}


class CheckState(StrEnum):
    COMPATIBLE = "slot-compatible"
    INVALID = "invalid"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Structure:
    state: CheckState
    issue: str | None
    selected: tuple[Item, ...] = ()


def check_configuration(snapshot: Snapshot, candidate: Mapping[Slot, str | None]) -> Structure:
    """Check only observed ownership, slot capacity, and allowed item kind."""
    if not isinstance(snapshot, Snapshot):
        raise InventoryError("Expected normalized snapshot")
    if not snapshot.ready_for_comparison:
        return Structure(CheckState.UNKNOWN, "inventory_not_complete")
    if not isinstance(candidate, Mapping) or any(not isinstance(s, Slot) for s in candidate):
        return Structure(CheckState.INVALID, "invalid_slot")
    if set(candidate) != set(Slot):
        return Structure(CheckState.INVALID, "all_slots_required")
    by_id = {i.instance_id: i for i in snapshot.items}
    seen = set()
    selected = []
    unknown_kind = False
    for slot in Slot:
        item_id = candidate[slot]
        if item_id is None:
            continue
        if not isinstance(item_id, str) or item_id not in by_id:
            return Structure(CheckState.INVALID, "instance_not_owned")
        if item_id in seen:
            return Structure(CheckState.INVALID, "instance_reused")
        seen.add(item_id)
        item = by_id[item_id]
        if not item.kind.known:
            unknown_kind = True
        elif item.kind.value != slot.kind:
            return Structure(CheckState.INVALID, "incompatible_slot")
        selected.append(item)
    if unknown_kind:
        return Structure(CheckState.UNKNOWN, "item_kind_unknown")
    return Structure(CheckState.COMPATIBLE, None, tuple(selected))


class GroupKind(StrEnum):
    NAMED_SET = "named-set"
    GRACE = "grace"


@dataclass(frozen=True, order=True)
class Group:
    kind: GroupKind
    group_id: str

    def __post_init__(self):
        if not isinstance(self.kind, GroupKind) or not isinstance(self.group_id, str) or not self.group_id:
            raise InventoryError("Invalid group")


@dataclass(frozen=True)
class GroupCounts:
    known: tuple[tuple[Group, int], ...]
    unknown_pieces: int
    conflicting_pieces: int

    def bounds(self, group: Group) -> tuple[int, int]:
        settled = dict(self.known).get(group, 0)
        return settled, settled + self.unknown_pieces

    def to_dict(self):
        return {
            "known": [{"kind": group.kind.value, "id": group.group_id, "physical_pieces": n}
                      for group, n in self.known],
            "unknown_pieces": self.unknown_pieces,
            "conflicting_pieces": self.conflicting_pieces,
            "complete": self.unknown_pieces == 0,
        }


def group_counts(structure: Structure) -> GroupCounts:
    if structure.state != CheckState.COMPATIBLE:
        raise InventoryError("Configuration not structurally compatible")
    counts = Counter()
    unknown = conflicts = 0
    for item in structure.selected:
        named, grace = item.intrinsic_set_id, item.assigned_grace_id
        if not named.known or not grace.known:
            unknown += 1
        elif named.value is not None and grace.value is not None:
            # Contradictory observation: never double count or guess a winner.
            unknown += 1
            conflicts += 1
        elif named.value is not None:
            counts[Group(GroupKind.NAMED_SET, named.value)] += 1
        elif grace.value is not None:
            counts[Group(GroupKind.GRACE, grace.value)] += 1
    return GroupCounts(tuple(sorted(counts.items())), unknown, conflicts)


def _checked_boolean(obs: Observation[bool]):
    if not isinstance(obs, Observation) or (obs.known and type(obs.value) is not bool):
        raise InventoryError("Expected explicit boolean observation")


def reduction_bounds(structure: Structure, confirmations: Mapping[str, Observation[bool]]) -> tuple[int, int]:
    """Only explicit per-equipped-instance confirmation; absent key is unknown.

    Do not infer this effect from item rarity, name or unparsed tooltip text.
    """
    if structure.state != CheckState.COMPATIBLE:
        raise InventoryError("Configuration not structurally compatible")
    if not isinstance(confirmations, Mapping):
        raise InventoryError("Expected per-instance reduction observations")
    for item_id, obs in confirmations.items():
        if not isinstance(item_id, str):
            raise InventoryError("Invalid confirmed instance")
        _checked_boolean(obs)
    # Confirmations for unequipped inventory items never activate the effect.
    observations = [confirmations.get(i.instance_id, Observation.missing()) for i in structure.selected]
    if any(o.known and o.value for o in observations):
        return (1, 1)
    if any(not o.known for o in observations):
        return (0, 1)
    return (0, 0)


def tier_estimate(counts: GroupCounts, group: Group, required: int,
                  reduction: tuple[int, int]) -> dict:
    if type(required) is not int or required < 1:
        raise InventoryError("Invalid requested tier threshold")
    if reduction not in ((0, 0), (0, 1), (1, 1)) or any(type(n) is not int for n in reduction):
        raise InventoryError("Invalid reduction bounds")
    lower, upper = counts.bounds(group)
    # A reducer cannot create set membership. At least one real piece is necessary.
    effective_lower = lower + reduction[0] if lower > 0 else 0
    effective_upper = upper + reduction[1] if upper > 0 else 0
    status = ("estimated-active" if effective_lower >= required else
              "estimated-inactive" if effective_upper < required else "unknown")
    return {"kind": group.kind.value, "id": group.group_id, "required": required,
            "physical_pieces": [lower, upper], "effective_pieces": [effective_lower, effective_upper],
            "reduction": list(reduction), "status": status, "evidence": SET_RULE.copy()}


def declared_set_context(snapshot, raw_tiers=(), raw_reducers=()):
    """Bound one-shot CLI declarations to distinct inventory instance IDs.

    Group IDs refer to the local normalized schema. Explicit false is evidence;
    all unmentioned IDs stay unknown. No inference from item names or effects.
    """
    from inventory import MAX_ITEMS, _id
    if (not isinstance(snapshot,Snapshot) or not isinstance(raw_tiers,(tuple,list))
            or not isinstance(raw_reducers,(tuple,list)) or len(raw_tiers)>128 or len(raw_reducers)>MAX_ITEMS):
        raise InventoryError("Set context exceeds input budget")
    tiers=[]
    seen=set()
    for raw in raw_tiers:
        if type(raw) is not str:
            raise InventoryError("Invalid declared tier")
        parts=raw.split("|")
        if len(parts)!=3:
            raise InventoryError("Tier must be kind|id|required pieces")
        kind,group_id,count=parts
        _id(group_id)
        if not count.isascii() or not count.isdecimal() or len(count)>2:
            raise InventoryError("Invalid declared tier threshold")
        try:
            group=Group(GroupKind(kind),group_id)
        except ValueError:
            raise InventoryError("Invalid declared tier group") from None
        threshold=int(count)
        key=(group,threshold)
        if not 1<=threshold<=len(Slot)+1 or key in seen:
            raise InventoryError("Invalid or duplicate declared tier")
        seen.add(key)
        tiers.append(key)
    owned={item.instance_id for item in snapshot.items}
    confirmations={}
    for raw in raw_reducers:
        if type(raw) is not str:
            raise InventoryError("Invalid reducer declaration")
        parts=raw.split("|")
        if len(parts)!=2:
            raise InventoryError("Reducer must be instance_id|true or instance_id|false")
        key,value=parts
        _id(key)
        if key not in owned or key in confirmations or value not in ("true","false"):
            raise InventoryError("Invalid, unowned or duplicate reducer declaration")
        confirmations[key]=Observation.observed(value=="true")
    return tuple(tiers),confirmations


def compare_declared_tiers(before,after,tiers,confirmations):
    """Compare two structural previews under the same explicit tier assumptions."""
    if before.state!=CheckState.COMPATIBLE or after.state!=CheckState.COMPATIBLE:
        raise InventoryError("Tier comparison requires structurally compatible configurations")
    if (not isinstance(tiers,tuple) or len(tiers)>128 or any(
            not isinstance(g,tuple) or len(g)!=2 or not isinstance(g[0],Group) or type(g[1]) is not int
            or not 1<=g[1]<=len(Slot)+1 for g in tiers) or len(set(tiers))!=len(tiers)):
        raise InventoryError("Invalid or duplicate declared tiers")
    counts_a,counts_b=group_counts(before),group_counts(after)
    reduce_a,reduce_b=reduction_bounds(before,confirmations),reduction_bounds(after,confirmations)
    rows=[]
    for group,required in tiers:
        a=tier_estimate(counts_a,group,required,reduce_a)
        b=tier_estimate(counts_b,group,required,reduce_b)
        if "unknown" in (a["status"],b["status"]):
            status="unknown"
        elif a["status"]==b["status"]:
            status="same-estimated-status"
        else:
            status="estimated-gain" if b["status"]=="estimated-active" else "estimated-loss"
        rows.append({"kind":group.kind.value,"id":group.group_id,"required":required,
                     "before":a,"after":b,"transition":status})
    return {"rows":rows,"scope":"Declared thresholds and per-instance reducer evidence under the provisional one-piece rule only; no actual set activation or effect values verified."}


def _weight(obs: Observation[int], positive=False):
    if not isinstance(obs, Observation):
        raise InventoryError("Expected explicit weight observation")
    if obs.known and (type(obs.value) is not int or obs.value < (1 if positive else 0)):
        raise InventoryError("Invalid supplied weight or capacity")


def agility_estimate(total_milli: Observation[int], capacity_milli: Observation[int],
                     ultimate_active: Observation[bool]) -> dict:
    """Use explicitly supplied totals only; do not infer weight by summing gear.

    Compare integers exactly. UI-rounding error and evidence status remain.
    """
    _weight(total_milli)
    _weight(capacity_milli, positive=True)
    _checked_boolean(ultimate_active)
    grades = []
    if total_milli.known and capacity_milli.known:
        scaled = total_milli.value * 100
        capacity = capacity_milli.value
        if scaled <= 20 * capacity:
            grades = (["AA"] if ultimate_active.known and ultimate_active.value else
                      ["A"] if ultimate_active.known else ["AA", "A"])
        elif scaled <= 30 * capacity:
            grades = ["A"]
        elif scaled <= 70 * capacity:
            grades = ["B"]
        elif scaled <= 100 * capacity:
            grades = ["C"]
        else:
            grades = ["D"]
    return {
        "status": "estimate" if len(grades) == 1 else "unknown",
        "grade": grades[0] if len(grades) == 1 else None,
        "possible_grades": grades,
        "total_weight_milli": total_milli.to_dict(),
        "capacity_milli": capacity_milli.to_dict(),
        "ultimate_stamina_active": ultimate_active.to_dict(),
        "caution": "Uses supplied values, not verified live; displayed rounding can affect grade near a boundary.",
        "evidence": AGILITY_RULE.copy(),
    }


def analyze_gear(snapshot: Snapshot, candidate: Mapping[Slot, str | None] | None = None,
                 confirmations: Mapping[str, Observation[bool]] | None = None,
                 tiers: tuple[tuple[Group, int], ...] = (),
                 total_milli: Observation[int] = Observation.missing(),
                 capacity_milli: Observation[int] = Observation.missing(),
                 ultimate_active: Observation[bool] = Observation.missing(),
                 profile: CharacterProfile | None = None) -> dict:
    if profile is not None:
        if not isinstance(profile, CharacterProfile):
            raise InventoryError("Invalid character profile")
        profile.assert_bound_to(snapshot)
    if candidate is None:
        candidate = {slot: obs.value for slot, obs in snapshot.equipped if obs.known}
    structural = check_configuration(snapshot, candidate)
    result = {
        "source": snapshot.before.source.value,
        "slot_check": structural.state.value,
        "issue": structural.issue,
        # Attributes, unlocks, actual set tables and other legality are unimplemented.
        "full_legality": "unknown",
        "recommendation": None,
        "set_counts": None, "reduction_bounds": None, "tiers": [], "agility": None,
        "profile_status": "matched" if profile is not None else "missing",
        "effect_requirements": None,
    }
    if structural.state != CheckState.COMPATIBLE:
        return result
    counts = group_counts(structural)
    reduction = reduction_bounds(structural, {} if confirmations is None else confirmations)
    result["set_counts"] = counts.to_dict()
    result["reduction_bounds"] = list(reduction)
    result["tiers"] = [tier_estimate(counts, g, n, reduction) for g, n in tiers]
    result["agility"] = agility_estimate(total_milli, capacity_milli, ultimate_active)
    if profile is not None:
        result["effect_requirements"] = [item_effect_check(snapshot, item, profile) for item in structural.selected]
    return result


def gear_demo() -> dict:
    original = synthetic_demo()
    known = Observation.observed
    weapon = replace(original.items[0], intrinsic_set_id=known("example-set"), assigned_grace_id=known(None))
    accessory = replace(weapon, instance_id="fixture-accessory", kind=known(Kind.ACCESSORY),
                        name=known("Example accessory"))
    equipped = tuple((slot, known(weapon.instance_id if slot == Slot.MELEE_1 else
                                  accessory.instance_id if slot == Slot.ACCESSORY_1 else None)) for slot in Slot)
    snapshot = replace(original, items=(weapon, accessory), equipped=equipped)
    return analyze_gear(snapshot, confirmations={accessory.instance_id: known(True)},
        tiers=((Group(GroupKind.NAMED_SET, "example-set"), 3),),
        total_milli=known(70000), capacity_milli=known(100000), ultimate_active=known(False))
