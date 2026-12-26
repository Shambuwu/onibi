"""One exact-revision declaration of provisional set and weight context.

It stores inputs to existing rules, not mechanical predictions or actual
gear changes. Comparison context is explicitly bound to a local slot and item.
"""
from dataclasses import dataclass
from inventory import InventoryError, Slot, Snapshot, Source, _id
from inventory_capture import _capture_fingerprint
from manual_inventory import _object
from gear_rules import declared_set_context
from weight_preview import WeightPreview, parse_weight_preview


def _binding(snapshot, comparison):
    if (not isinstance(snapshot, Snapshot) or snapshot.before.source != Source.MANUAL
            or snapshot.before != snapshot.after):
        raise InventoryError("Explicit immutable manual inventory required")
    target = None
    if comparison is not None:
        if (type(comparison) is not tuple or len(comparison) != 2 or
                not isinstance(comparison[0], Slot)):
            raise InventoryError("Invalid declared comparison target")
        slot, item_id = comparison
        _id(item_id)
        if item_id not in {i.instance_id for i in snapshot.items}:
            raise InventoryError("Comparison target must be a declared local instance")
        target = {"slot": slot.value, "candidate_id": item_id}
    stamp = snapshot.before
    return {"gear_context_schema_version": 1, "source": "manual",
            "session": stamp.session, "character": stamp.character,
            "revision": stamp.revision, "build_sha256": stamp.build_sha256,
            "inventory_sha256": _capture_fingerprint(snapshot.to_dict()),
            "comparison": target}


def template(snapshot, comparison=None):
    return {**_binding(snapshot, comparison), "set_tiers": [], "set_reducers": [],
            "weight_before": None, "weight_after": None}


@dataclass(frozen=True)
class GearContext:
    tiers: tuple
    confirmations: dict
    before: WeightPreview | None
    after: WeightPreview | None

    def swap_options(self):
        return {"tiers": self.tiers, "confirmations": self.confirmations,
                "weight_previews": (self.before, self.after) if self.after is not None else None}


def parse_context(snapshot, document, comparison=None):
    expected = _binding(snapshot, comparison)
    d = _object(document, (*expected, "set_tiers", "set_reducers", "weight_before", "weight_after"))
    for key, value in expected.items():
        if type(d[key]) is not type(value) or d[key] != value:
            raise InventoryError("Gear context must match exact inventory and comparison")
    if type(d["set_tiers"]) is not list or type(d["set_reducers"]) is not list:
        raise InventoryError("Gear context declarations must be arrays")
    tiers, confirmations = declared_set_context(snapshot, d["set_tiers"], d["set_reducers"])
    before = parse_weight_preview(d["weight_before"]) if d["weight_before"] is not None else None
    after = parse_weight_preview(d["weight_after"]) if d["weight_after"] is not None else None
    if comparison is None and after is not None:
        raise InventoryError("After-weight context requires explicitly bound comparison")
    if comparison is not None:
        if (before is None) != (after is None):
            raise InventoryError("Comparison requires both independent weight declarations or neither")
        if confirmations and not tiers:
            raise InventoryError("Comparison reducer declarations require declared tier thresholds")
    return GearContext(tiers, confirmations, before, after)
