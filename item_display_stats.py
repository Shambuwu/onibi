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

SCHEMA_VERSION = 3
# Display labels only; not a claim that every field applies to every item.
NUMERIC_FIELDS = (
    "attack", "base_attack", "break", "block", "defense", "base_defense",
    "toughness", "familiarity_max",
)
SCALING_FIELDS = tuple(attribute.value for attribute in Attribute)
LEGACY_CONTEXTS = ("equipped", "inventory", "comparison-candidate")
UNBOUND_CONTEXT = "comparison-unbound"
CONTEXTS = (*LEGACY_CONTEXTS, UNBOUND_CONTEXT)
MEMBERSHIP_KINDS = ("named-set", "grace", "unknown")
MEMBERSHIP_COMPLETENESS = ("complete", "clipped", "unknown")
MAX_DISPLAY_NUMBER = 2 ** 31 - 1  # Defensive parser limit, not a game cap.


def _context(snapshot, schema_version=SCHEMA_VERSION):
    if (not isinstance(snapshot, Snapshot) or snapshot.before.source != Source.MANUAL
            or snapshot.before != snapshot.after):
        raise InventoryError("Explicit immutable manual inventory required")
    stamp = snapshot.before
    raw = json.dumps(snapshot.to_dict(), sort_keys=True, ensure_ascii=True,
                     separators=(",", ":"), allow_nan=False).encode("ascii")
    return {"item_display_schema_version": schema_version, "source": "manual",
            "session": stamp.session, "character": stamp.character,
            "revision": stamp.revision, "build_sha256": stamp.build_sha256,
            "inventory_sha256": hashlib.sha256(raw).hexdigest(),
            "numeric_fields": list(NUMERIC_FIELDS), "scaling_attributes": list(SCALING_FIELDS),
            "display_contexts": list(LEGACY_CONTEXTS if schema_version == 1 else CONTEXTS)}


def _empty_row(schema_version):
    row = {"display_context": Observation.missing().to_dict(), "numbers": {}, "scaling": {}}
    if schema_version >= 3:
        row["membership_display"] = Observation.missing().to_dict()
    return row


def template(snapshot):
    """Sparse template, so the defensive maximum inventory remains practical."""
    return {**_context(snapshot), "items": {item.instance_id: _empty_row(SCHEMA_VERSION)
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


def _display_context(value, contexts):
    if type(value) is not str or value not in contexts:
        raise InventoryError("Invalid explicit item display context")
    return value


def _membership_display(value):
    # A literal observed line is not a canonical set/Grace ID or even proof of
    # membership. Retain clipped text as supplied, never complete it by guess.
    if value is None:
        return None
    d = _object(value, ("text", "kind", "completeness"))
    label = d["text"]
    if (type(label) is not str or not 1 <= len(label) <= 500
            or not label.strip() or not label.isprintable()):
        raise InventoryError("Invalid literal membership display text")
    if type(d["kind"]) is not str or d["kind"] not in MEMBERSHIP_KINDS:
        raise InventoryError("Invalid declared membership display kind")
    if type(d["completeness"]) is not str or d["completeness"] not in MEMBERSHIP_COMPLETENESS:
        raise InventoryError("Invalid membership display completeness")
    return dict(d)


def _membership_class(observation):
    if not observation.known:
        return observation.state.value
    if observation.value is None:
        return "not-displayed"
    return observation.value["completeness"]


def _membership_review(rows, items):
    """Review independently observed full labels beside independently supplied IDs.

    Never derive an ID from text. Group only exact labels of complete declared
    kind and independently supplied ID; report unresolved records separately.
    """
    groups = {}
    unbound = 0
    for row in rows:
        obs = row["membership_display"]
        if obs["state"] != "observed" or obs["value"] is None:
            continue
        v = obs["value"]
        item = items[row["instance_id"]]
        group_id = (item.intrinsic_set_id if v["kind"] == "named-set" else
                    item.assigned_grace_id if v["kind"] == "grace" else None)
        if (v["completeness"] != "complete" or group_id is None or
                not group_id.known or group_id.value is None):
            unbound += 1
            continue
        # A conflicting normalized membership cannot corroborate a label/group
        # relationship either. Keep the literal evidence, not an association.
        if (item.intrinsic_set_id.known and item.assigned_grace_id.known
                and item.intrinsic_set_id.value is not None
                and item.assigned_grace_id.value is not None):
            unbound += 1
            continue
        key = (v["kind"], v["text"])
        groups.setdefault(key, set()).add(group_id.value)
    return {"unbound_label_rows": unbound,
            "exact_label_multiple_declared_ids": [
                {"kind": kind, "display_text": text, "declared_ids": sorted(ids)}
                for (kind, text), ids in sorted(groups.items()) if len(ids) > 1],
            "scope": "Exact complete display labels and independent local IDs only. "
                     "Multiple IDs are review candidates, never a merge or identity mapping. "
                     "No actual membership, tier, ownership or activation inferred."}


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
    # Old sidecars keep their exact version-specific shape and accepted roles.
    # Never allow older documents to smuggle in fields or modified metadata.
    version = document.get("item_display_schema_version") if type(document) is dict else None
    if type(version) is not int or version not in (1, 2, SCHEMA_VERSION):
        raise InventoryError("Unsupported item display schema version")
    expected = _context(snapshot, version)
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
    membership_counts = Counter(dict.fromkeys((*MEMBERSHIP_COMPLETENESS, "not-displayed", "missing", "inconsistent"), 0))
    rows = []
    empty = _empty_row(version)
    for key, item in by_id.items():
        row = _object(items.get(key, empty), tuple(empty))
        context = _observation(row["display_context"],
                               lambda value: _display_context(value, expected["display_contexts"]))
        nums = _fields(row["numbers"], NUMERIC_FIELDS, _number)
        scaling = _fields(row["scaling"], SCALING_FIELDS, _grade)
        membership = (_observation(row["membership_display"], _membership_display)
                      if version >= 3 else Observation.missing())
        if not context.known and any(o.known for o in (*nums.values(), *scaling.values(), membership)):
            raise InventoryError("Observed display fields require explicit item display context")
        membership_counts[_membership_class(membership)] += 1
        for name, obs in nums.items():
            numeric_counts[name][_classification(obs)] += 1
        for name, obs in scaling.items():
            scaling_counts[name][_classification(obs)] += 1
        # Retain exact user-declared instance identities, even if names match.
        rows.append({"instance_id": key, "display_context": context.to_dict(),
                     "identity_metadata_known": item.name.known and item.kind.known,
                     "membership_display": membership.to_dict(),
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
            "membership_display_counts": dict(membership_counts),
            "membership_label_review": _membership_review(rows, by_id),
            "inventory_modified": False, "live_verified": False, "recommendation": None,
            "scope": "Declared display fields for exact manual inventory instances. Null is an explicit "
                     "not-displayed declaration, not zero. Missing is not inapplicable. No actual item "
                     "ownership, context/profile verification, scaling formula, damage or gear rating. "
                     "Comparison-unbound records observed comparison presentation only; no role or target is inferred. "
                     "Membership display text, including clipped text, is never a canonical ID or evidence of activation."}

# These are arithmetic differences between declared display numbers only.
# Attack/defense can depend on the character or the comparison target, so
# never subtract those here. A display delta is not a game-stat prediction.
_DISPLAY_DELTA_FIELDS = frozenset(("base_attack", "break", "block", "base_defense",
                                   "toughness", "familiarity_max"))


def _pair_status(left, right):
    if left is None or right is None:
        return "no-current-item"
    states = (left["state"], right["state"])
    if "inconsistent" in states:
        return "inconsistent"
    if "missing" in states:
        return "unobserved"
    if left["value"] is None or right["value"] is None:
        return "not-displayed"
    return "two-observed-values"


def _describe_swap_display(validated_audit, current_id, candidate_id):
    """Called only after validating the sidecar and the manual swap structure."""
    rows = {r["instance_id"]: r for r in validated_audit["items"]}
    current = rows[current_id] if current_id is not None else None
    candidate = rows[candidate_id]
    paired = (current is not None and current["identity_metadata_known"]
              and candidate["identity_metadata_known"]
              and current["display_context"] == Observation.observed("equipped").to_dict()
              and candidate["display_context"] == Observation.observed("comparison-candidate").to_dict())
    missing = Observation.missing().to_dict()
    numbers = []
    for field in NUMERIC_FIELDS:
        lhs = current["numbers"].get(field, missing) if current else None
        rhs = candidate["numbers"].get(field, missing)
        status = _pair_status(lhs, rhs)
        delta = None
        if status == "two-observed-values":
            if not paired:
                status = "context-unconfirmed"
            elif field not in _DISPLAY_DELTA_FIELDS:
                status = "context-dependent-no-delta"
            else:
                status = "declared-display-difference"
                delta = rhs["value"] - lhs["value"]
        numbers.append({"field": field, "before": lhs, "after": rhs,
                        "status": status, "display_delta": delta})
    scaling = []
    for field in SCALING_FIELDS:
        lhs = current["scaling"].get(field, missing) if current else None
        rhs = candidate["scaling"].get(field, missing)
        status = _pair_status(lhs, rhs)
        if status == "two-observed-values":
            status = ("context-unconfirmed" if not paired else
                      "same-display-label" if lhs["value"] == rhs["value"] else "different-display-label")
        scaling.append({"attribute": field, "before": lhs, "after": rhs, "status": status})
    return {"status": "declared-display-pair" if paired else
                      "no-current-item" if current is None else "context-unconfirmed",
            "revision": validated_audit["revision"], "inventory_sha256": validated_audit["inventory_sha256"],
            "current_id": current_id, "candidate_id": candidate_id,
            "current_context": current["display_context"] if current else None,
            "candidate_context": candidate["display_context"],
            "numeric_fields": numbers, "scaling_labels": scaling,
            "membership_display": {"before": current["membership_display"] if current else None,
                                   "after": candidate["membership_display"],
                                   "status": "separate-label-observations"},
            "comparison_target_verified": False, "profile_verified_for_display": False,
            "inventory_modified": False, "live_verified": False, "recommendation": None,
            "scope": "Declared display text and limited arithmetic only. Context labels do not establish "
                     "the same comparison target or live character profile. Attack and Defense are not "
                     "subtracted, scaling labels are not ranked, and no damage, rating or equip advice follows."}

def compare_linked_displays(before_audit, after_audit, confirmed_links):
    """Report only link-reviewed observations; never infer identity or game changes."""
    before, after = ({r["instance_id"]: r for r in a["items"]}
                     for a in (before_audit, after_audit))
    missing = Observation.missing().to_dict()
    rows = []
    for link in confirmed_links:
        x, y = link["before_id"], link["after_id"]
        row = {"before_id": x, "after_id": y, "status": "withheld-identity",
               "numeric_fields": [], "scaling_labels": []}
        rows.append(row)
        if link["status"] != "declared-link-metadata-consistent":
            continue
        a, b = before[x], after[y]
        left, right = a["display_context"], b["display_context"]
        same_context = (left == right and left["state"] == "observed"
                        and left["value"] in ("equipped", "inventory"))
        row.update(status="same-declared-context" if same_context else "context-unconfirmed",
                   before_context=left, after_context=right,
                   membership_display={"before": a["membership_display"], "after": b["membership_display"],
                                       "status": "separate-label-observations"})
        for group, fields, output, label in (
                ("numbers", NUMERIC_FIELDS, "numeric_fields", "field"),
                ("scaling", SCALING_FIELDS, "scaling_labels", "attribute")):
            for field in fields:
                p, q = a[group].get(field, missing), b[group].get(field, missing)
                status, delta = _pair_status(p, q), None
                if status == "two-observed-values":
                    if not same_context:
                        status = "context-unconfirmed"
                    elif group == "scaling":
                        status = "same-display-label" if p["value"] == q["value"] else "different-display-label"
                    elif field not in _DISPLAY_DELTA_FIELDS:
                        status = "context-dependent-no-delta"
                    else:
                        status = "declared-display-difference"
                        delta = q["value"] - p["value"]
                field_row = {label: field, "before": p, "after": q, "status": status}
                if group == "numbers":
                    field_row["display_delta"] = delta
                row[output].append(field_row)
    return {"status": "declared-linked-display-evidence", "rows": rows,
            "profile_verified": False, "comparison_target_verified": False,
            "live_verified": False, "recommendation": None,
            "scope": "Explicit linked display declarations only. No comparison-context delta "
                     "across revisions, no total Attack/Defense subtraction, no grade ordering, "
                     "ownership, damage, upgrade or rating inference."}
