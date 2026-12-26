"""Explicit, local observations of displayed equipment statistics.

This is not a game reader, mechanical stat formula, or gear-rating system.
Display context is declared; comparison values are not automatically attributed.
"""
from collections import Counter
import hashlib
import json
from inventory import (Attribute, InventoryError, MAX_ITEMS, Observation,
                       ObservationState, Snapshot, Source)
from manual_inventory import _object, _observation

SCHEMA_VERSION = 1
# Display labels only; not a claim that every field applies to every item.
NUMERIC_FIELDS = (
    "attack", "base_attack", "break", "block", "defense", "base_defense",
    "toughness", "familiarity_max",
)
SCALING_FIELDS = tuple(attribute.value for attribute in Attribute)
CONTEXTS = ("equipped", "inventory", "comparison-candidate")
MAX_DISPLAY_NUMBER = 2 ** 31 - 1  # Defensive parser limit, not a game cap.


def _context(snapshot):
    if (not isinstance(snapshot, Snapshot) or snapshot.before.source != Source.MANUAL
            or snapshot.before != snapshot.after):
        raise InventoryError("Explicit immutable manual inventory required")
    stamp = snapshot.before
    raw = json.dumps(snapshot.to_dict(), sort_keys=True, ensure_ascii=True,
                     separators=(",", ":"), allow_nan=False).encode("ascii")
    return {"item_display_schema_version": SCHEMA_VERSION, "source": "manual",
            "session": stamp.session, "character": stamp.character,
            "revision": stamp.revision, "build_sha256": stamp.build_sha256,
            "inventory_sha256": hashlib.sha256(raw).hexdigest(),
            "numeric_fields": list(NUMERIC_FIELDS), "scaling_attributes": list(SCALING_FIELDS),
            "display_contexts": list(CONTEXTS)}


def template(snapshot):
    """Sparse template, so the defensive maximum inventory remains practical."""
    return {**_context(snapshot), "items": {item.instance_id: {
        "display_context": Observation.missing().to_dict(), "numbers": {}, "scaling": {}}
        for item in snapshot.items}}


def _number(value):
    if value is not None and (type(value) is not int or not 0 <= value <= MAX_DISPLAY_NUMBER):
        raise InventoryError("Invalid displayed nonnegative integer or explicit not-displayed null")
    return value


def _grade(value):
    # Store display text exactly, without an ordering, numeric coefficient or
    # an assumption that all games/localizations use the same grade alphabet.
    if value is not None and (type(value) is not str or not 1 <= len(value) <= 16
                              or value != value.strip() or not value.isprintable()):
        raise InventoryError("Invalid displayed scaling label or explicit not-displayed null")
    return value


def _display_context(value):
    if type(value) is not str or value not in CONTEXTS:
        raise InventoryError("Invalid explicit item display context")
    return value


def _fields(raw, names, converter):
    d = _object(raw, (), names)
    return {name: _observation(d[name], converter) if name in d else Observation.missing()
            for name in names}


def _classification(observation):
    if not observation.known:
        return observation.state.value
    return "not-displayed" if observation.value is None else "value-observed"


def audit(snapshot, document):
    """Record field evidence only, not a score, damage estimate or item match."""
    expected = _context(snapshot)
    d = _object(document, (*expected, "items"))
    for key, value in expected.items():
        if type(d[key]) is not type(value) or d[key] != value:
            raise InventoryError("Display evidence does not match exact inventory context")
    by_id = {item.instance_id: item for item in snapshot.items}
    items = d["items"]
    if type(items) is not dict or len(items) > MAX_ITEMS or any(k not in by_id for k in items):
        raise InventoryError("Display observations require declared inventory instances")
    classes = ("value-observed", "not-displayed", "missing", "inconsistent")
    numeric_counts = {k: Counter(dict.fromkeys(classes, 0)) for k in NUMERIC_FIELDS}
    scaling_counts = {k: Counter(dict.fromkeys(classes, 0)) for k in SCALING_FIELDS}
    rows = []
    for key, item in by_id.items():
        row = _object(items.get(key, {"display_context": Observation.missing().to_dict(),
                                      "numbers": {}, "scaling": {}}),
                      ("display_context", "numbers", "scaling"))
        context = _observation(row["display_context"], _display_context)
        nums = _fields(row["numbers"], NUMERIC_FIELDS, _number)
        scaling = _fields(row["scaling"], SCALING_FIELDS, _grade)
        if not context.known and any(o.known for o in (*nums.values(), *scaling.values())):
            raise InventoryError("Observed display fields require explicit item display context")
        for name, obs in nums.items():
            numeric_counts[name][_classification(obs)] += 1
        for name, obs in scaling.items():
            scaling_counts[name][_classification(obs)] += 1
        # Retain exact user-declared instance identities, even if names match.
        rows.append({"instance_id": key, "display_context": context.to_dict(),
                     "identity_metadata_known": item.name.known and item.kind.known,
                     "numbers": {name: obs.to_dict() for name, obs in nums.items()
                                 if obs.state != ObservationState.MISSING},
                     "scaling": {name: obs.to_dict() for name, obs in scaling.items()
                                 if obs.state != ObservationState.MISSING},
                     "missing_numeric_fields": [k for k, v in nums.items() if v.state == ObservationState.MISSING],
                     "missing_scaling_attributes": [k for k, v in scaling.items() if v.state == ObservationState.MISSING]})
    return {"status": "manual-item-display-audit", "revision": snapshot.before.revision,
            "inventory_sha256": expected["inventory_sha256"], "items": rows,
            "numeric_counts": {k: dict(v) for k, v in numeric_counts.items()},
            "scaling_counts": {k: dict(v) for k, v in scaling_counts.items()},
            "inventory_modified": False, "live_verified": False, "recommendation": None,
            "scope": "Declared display fields for exact manual inventory instances. Null is an explicit "
                     "not-displayed declaration, not zero. Missing is not inapplicable. No actual item "
                     "ownership, context/profile verification, scaling formula, damage or gear rating."}
