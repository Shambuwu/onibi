"""Conservative cross-revision inventory reconciliation.

Compare declared capture evidence, not game memory. IDs are capture-local
instance claims; repeated names are not identity, and partial absence is not
a removal. A same-ID changed name/kind is a possible reuse, not a match.
"""
from collections import Counter
from dataclasses import fields, replace

from inventory import (Coverage, InventoryError, Item, Observation, Slot,
                       Snapshot, synthetic_demo)

ITEM_FIELDS = tuple(f.name for f in fields(Item) if f.name != "instance_id")


def _difference(old, new):
    # Observed null is meaningful; unknown null is not. Neither direction of
    # a coverage/field-state transition constitutes a value change.
    if old.known and new.known:
        return "unchanged" if old == new else "changed"
    if old.state != new.state:
        return "observation-state-changed"
    return "unobserved"


def compare(before: Snapshot, after: Snapshot):
    if not isinstance(before, Snapshot) or not isinstance(after, Snapshot):
        raise InventoryError("Two valid inventory snapshots required")
    if before.before.identity != after.before.identity:
        raise InventoryError("Capture source, session, character or build changed")
    if after.before.revision <= before.before.revision:
        raise InventoryError("Second capture must have a newer revision")
    old = {i.instance_id: i for i in before.items}
    new = {i.instance_id: i for i in after.items}
    rows = []
    counts = Counter()
    conflicts = set()
    uncorroborated = set()
    for key in sorted(old.keys() | new.keys()):
        if key not in old:
            status = ("newly-listed" if before.coverage == Coverage.COMPLETE
                      else "not-observed-before")
        elif key not in new:
            status = ("no-longer-listed" if after.coverage == Coverage.COMPLETE
                      else "not-observed-after")
        else:
            a, b = old[key], new[key]
            identity_changes = [name for name in ("name", "kind")
                                if _difference(getattr(a, name), getattr(b, name)) == "changed"]
            if identity_changes:
                conflicts.add(key)
                status = "possible-id-reuse"
                rows.append({"instance_id": key, "status": status,
                             "conflicting_identity_fields": identity_changes,
                             "changed_fields": [], "uncertain_fields": []})
                counts[status] += 1
                continue
            changed, uncertain = [], []
            for name in ITEM_FIELDS:
                x, y = getattr(a, name), getattr(b, name)
                kind = _difference(x, y)
                if kind == "changed":
                    changed.append(name)
                elif kind != "unchanged":
                    uncertain.append({"field": name, "before": x.state.value,
                                      "after": y.state.value})
            # A common opaque ID lacking a known name or kind on either side
            # is uncorroborated even if other fields happen to match.
            identity_known = all(getattr(i, name).known for i in (a, b)
                                 for name in ("name", "kind"))
            if not identity_known:
                uncorroborated.add(key)
            status = ("uncorroborated-id" if not identity_known else
                      "observed-fields-changed" if changed else
                      "no-observed-value-changes")
            rows.append({"instance_id": key, "status": status,
                         "changed_fields": changed if identity_known else [],
                         "candidate_changed_fields": changed if not identity_known else [],
                         "uncertain_fields": uncertain,
                         "identity_metadata_agrees": identity_known})
            counts[status] += 1
            continue
        rows.append({"instance_id": key, "status": status,
                     "changed_fields": [], "uncertain_fields": []})
        counts[status] += 1
    old_slots, new_slots = dict(before.equipped), dict(after.equipped)
    slots = []
    for slot in Slot:
        a, b = old_slots[slot], new_slots[slot]
        status = _difference(a, b)
        # Reused IDs invalidate same-ID slot identity observations, even if
        # the slot's text did not change.
        if (a.known and a.value in conflicts) or (b.known and b.value in conflicts):
            status = "possible-id-reuse"
        elif (a.known and a.value in uncorroborated) or (b.known and b.value in uncorroborated):
            status = "uncorroborated-id"
        slots.append({"slot": slot.value, "status": status,
                      "before": a.to_dict(), "after": b.to_dict()})
    return {"status": "declared-inventory-delta",
            "before_revision": before.before.revision,
            "after_revision": after.before.revision,
            "before_coverage": before.coverage.value,
            "after_coverage": after.coverage.value,
            "complete_pair": before.coverage == after.coverage == Coverage.COMPLETE,
            "counts": dict(sorted(counts.items())), "items": rows, "slots": slots,
            "inventory_modified": False, "live_verified": False,
            "scope": "Capture-local ID and explicit observation comparison only. "
                     "No proof of acquisition, disposal, ownership, or live layout."}


def demo():
    first = synthetic_demo()
    a = first.items[0]
    extra = replace(a, instance_id="fictional-second-instance")
    first = replace(first, items=(a, extra))
    stamp = replace(first.before, revision=2)
    second = replace(first, before=stamp, after=stamp, coverage=Coverage.PARTIAL,
                     items=(replace(a, familiarity=Observation.observed(42)),),
                     equipped=tuple((slot, Observation.missing() if slot == Slot.MELEE_1 else obs)
                                    for slot, obs in first.equipped))
    # One duplicate model disappears from a partial list without proving loss;
    # previously unknown familiarity becomes observed, not a gain.
    return compare(first, second)
