"""One explicit local capture document, composed of existing evidence contracts.

No runtime reader, source promotion, implicit item identity, inferred totals
or automatic use by a build advisor. Nested revisions must agree exactly.
"""
from collections import Counter
import hashlib
import json

from inventory import Coverage, InventoryError, Source, ObservationState
from inventory_delta import ITEM_FIELDS
from manual_inventory import _object, parse_manual_object
from inventory_stock import Location, template as stock_template, audit as stock_audit
from effect_catalogue import template as effect_template, audit_display

SCHEMA_VERSION = 1
LINK_SCHEMA_VERSION = 2


def template(snapshot):
    if snapshot.before.source != Source.MANUAL or snapshot.before != snapshot.after:
        raise InventoryError("Explicit immutable manual inventory required")
    return {"capture_schema_version": SCHEMA_VERSION, "source": "manual",
            "inventory": snapshot.to_dict(), "stock": stock_template(snapshot),
            "effects": effect_template(snapshot)}


def _field_evidence(snapshot, effect_rows):
    """Count schema observation states, not game-required fields or rating readiness."""
    totals = {field: Counter({state.value: 0 for state in ObservationState}) for field in ITEM_FIELDS}
    display_gaps = {}
    for row in effect_rows:
        if not row["display_observed"]:
            display_gaps.setdefault(row["instance_id"], []).append(row["effect_index"])
    gaps = []
    conflicts = 0
    for item in snapshot.items:
        missing, inconsistent = [], []
        for field in ITEM_FIELDS:
            state = getattr(item, field).state
            totals[field][state.value] += 1
            if state == ObservationState.MISSING:
                missing.append(field)
            elif state == ObservationState.INCONSISTENT:
                inconsistent.append(field)
        named, grace = item.intrinsic_set_id, item.assigned_grace_id
        conflicting = named.known and grace.known and named.value is not None and grace.value is not None
        conflicts += int(conflicting)
        unstructured = display_gaps.get(item.instance_id, [])
        if missing or inconsistent or conflicting or unstructured:
            gaps.append({"instance_id": item.instance_id, "missing_fields": missing,
                         "inconsistent_fields": inconsistent,
                         "conflicting_set_grace": conflicting,
                         "unstructured_effect_indices": unstructured})
    return {"field_states": {name: dict(counts) for name, counts in totals.items()},
            "items_with_gaps": gaps, "conflicting_set_grace_items": conflicts,
            "scope": "Declared schema field states only. Missing does not mean applicable, "
                     "zero or absent in game; observed null set/Grace is not missing. "
                     "No verified completeness or rating readiness."}


def audit(value):
    d = _object(value, ("capture_schema_version", "source", "inventory", "stock", "effects"))
    if type(d["capture_schema_version"]) is not int or d["capture_schema_version"] != SCHEMA_VERSION or d["source"] != "manual":
        raise InventoryError("Explicit manual capture bundle schema required")
    snap = parse_manual_object(d["inventory"])
    stock = stock_audit(snap, d["stock"])
    effects = audit_display(snap, d["effects"])
    # All four declared record scopes must be corroborated by their own counts.
    # This is consistency of manual declarations only: not proof of actual game completeness.
    scopes = []
    blockers = []
    if snap.coverage != Coverage.COMPLETE:
        blockers.append("base-capture-not-declared-complete")
    for loc in Location:
        for kind in ("gear", "stacks"):
            report = stock["locations"][loc.value][kind]
            scopes.append({"location": loc.value, "kind": kind, "status": report["status"],
                           "record_count_consistent": report["record_count_consistent"]})
            if not report["record_count_consistent"]:
                blockers.append(loc.value + ":" + kind + ":" + report["status"])
            if kind == "stacks" and not report["declared_quantity_totals_exact_for_scope"]:
                blockers.append(loc.value + ":stacks:quantity-totals-not-exact")
    unknown_slots = [slot.value for slot, obs in snap.equipped if not obs.known]
    if unknown_slots:
        blockers.append("unknown-equipment-slots")
    field_evidence = _field_evidence(snap, effects["rows"])
    missing_fields = {field: states["missing"] + states["inconsistent"]
                      for field, states in field_evidence["field_states"].items()
                      if states["missing"] or states["inconsistent"]}
    display_missing = sum(not row["display_observed"] for row in effects["rows"])
    return {"status": "manual-capture-audit", "revision": snap.before.revision,
            "source": "manual", "declared_inventory_rows": len(snap.items),
            "declared_stock_and_inventory_consistent": not blockers,
            "stock_blockers": blockers, "record_scopes": scopes,
            "unknown_slots": unknown_slots, "missing_item_field_counts": dict(sorted(missing_fields.items())),
            "item_field_evidence": field_evidence,
            "known_effect_rows": len(effects["rows"]), "unstructured_effect_rows": display_missing,
            "effects_unknown_for_items": effects["unknown_effect_items"],
            "stock": stock, "effects": effects,
            "inventory_modified": False, "live_verified": False,
            "scope": "Single explicit manual capture with same-revision location and display evidence. "
                     "Declared record-count consistency is not actual game completeness, ownership, or a recommendation."}


def _pair(before, after):
    """Validate both bundles and require a strictly newer same-session capture."""
    ra = audit(before)
    rb = audit(after)
    a = parse_manual_object(before["inventory"])
    b = parse_manual_object(after["inventory"])
    if a.before.identity != b.before.identity or b.before.revision <= a.before.revision:
        raise InventoryError("Capture identity changed or revisions are not increasing")
    return a, b, ra, rb


def _capture_fingerprint(document):
    """Fingerprint the validated complete JSON content, not formatting.

    This binds a declaration to exactly the two logical documents. It is not
    a signature or evidence of actual game identity.
    """
    try:
        canonical = json.dumps(document, sort_keys=True, ensure_ascii=True,
                               separators=(",", ":"), allow_nan=False).encode("ascii")
    except (ValueError, TypeError, RecursionError):
        raise InventoryError("Capture cannot be fingerprinted") from None
    return hashlib.sha256(canonical).hexdigest()


def links_template(before, after):
    a, b, _, _ = _pair(before, after)
    s = a.before
    return {"capture_link_schema_version": LINK_SCHEMA_VERSION, "source": "manual",
            "session": s.session, "character": s.character,
            "build_sha256": s.build_sha256, "before_revision": s.revision,
            "after_revision": b.before.revision,
            "before_capture_sha256": _capture_fingerprint(before),
            "after_capture_sha256": _capture_fingerprint(after), "confirmed_links": []}


def _duplicate_model_review(a, b, old, new, used_old, used_new, before, after, ra, rb):
    """Group unlinked exact display models without suggesting any instance pairing.

    Each instance appears at most once; no Cartesian products or similarity
    scores. All descriptors stay independent observations, including changes
    that could happen to an actual item between captures.
    """
    from collections import defaultdict
    from inventory import Observation
    from inventory_stock import _location

    def group(items, used):
        result=defaultdict(list)
        for key,item in items.items():
            if key not in used and item.name.known and item.kind.known:
                result[(item.name.value,item.kind.value)].append(item)
        return result

    def context(snapshot,bundle,report):
        equipped=defaultdict(list)
        for slot,obs in snapshot.equipped:
            if obs.known and obs.value is not None:
                equipped[obs.value].append(slot.value)
        conflicts=set(report["stock"]["equipped_storehouse_conflicts"])
        return equipped,conflicts,bundle,report

    def rows(items,ctx):
        equipped,conflicts,bundle,report=ctx
        out=[]
        for item in sorted(items,key=lambda i:i.instance_id):
            key=item.instance_id
            raw=bundle["stock"]["gear_locations"].get(key)
            loc=_location(raw) if raw is not None else Observation.missing()
            conflict=(key in conflicts or loc.known and
                      report["stock"]["locations"][loc.value.value]["gear"]["status"]=="conflicting-evidence")
            # Show the original declaration, but do not represent a conflicting
            # location as reliable or infer an unequipped item from absent slots.
            values=item.to_dict()
            out.append({"instance_id":key,
                        "observations":{f:values[f] for f in ITEM_FIELDS if f not in ("name","kind")},
                        "location":loc.to_dict(),
                        "location_status":"conflicting" if conflict else "declared" if loc.known else loc.state.value,
                        "reported_slot_references":equipped[key]})
        return out

    left,right=group(old,used_old),group(new,used_new)
    groups=[]
    ca,cb=context(a,before,ra),context(b,after,rb)
    # Only groups with visible model on both sides and ambiguity on at least
    # one side. Unique names remain ordinary unlinked candidates.
    for name,kind in sorted(left.keys() & right.keys()):
        l,r=left[(name,kind)],right[(name,kind)]
        if len(l)==len(r)==1:
            continue
        groups.append({"name":name,"kind":kind,
                       "before":rows(l,ca),"after":rows(r,cb),
                       "status":"unlinked-duplicate-model"})
    return {"groups":groups,"group_count":len(groups),
            "scope":"Independent declared descriptors for ambiguous exact displayed models. "
                     "Every row is still unlinked; mutable fields, slot references and locations "
                     "do not establish identity, ownership, acquisitions or transfers.",
            "live_verified":False}


_NO_DISPLAY = object()


def compare(before, after, links, *, before_display=_NO_DISPLAY, after_display=_NO_DISPLAY):
    """Only explicit one-to-one user-declared links are comparable.

    Equal IDs and equal model descriptions are not automatically identities.
    Unknown or contradictory metadata withholds even a declared link.
    """
    from inventory import MAX_ITEMS, Observation
    from inventory_stock import _location
    from inventory_delta import ITEM_FIELDS, _difference

    a, b, ra, rb = _pair(before, after)
    display_pair = None
    if before_display is not _NO_DISPLAY or after_display is not _NO_DISPLAY:
        if before_display is _NO_DISPLAY or after_display is _NO_DISPLAY:
            raise InventoryError("Both explicit display sidecars are required")
        from item_display_stats import audit as audit_display
        display_pair = (audit_display(a, before_display), audit_display(b, after_display))
    d = _object(links, ("capture_link_schema_version", "source", "session", "character",
                        "build_sha256", "before_revision", "after_revision", "before_capture_sha256",
                        "after_capture_sha256", "confirmed_links"))
    s = a.before
    if (type(d["capture_link_schema_version"]) is not int or d["capture_link_schema_version"] != LINK_SCHEMA_VERSION
            or d["source"] != "manual" or d["session"] != s.session or d["character"] != s.character
            or d["build_sha256"] != s.build_sha256 or type(d["before_revision"]) is not int
            or type(d["after_revision"]) is not int or d["before_revision"] != s.revision
            or d["after_revision"] != b.before.revision):
        raise InventoryError("Explicit link identity or revision does not match captures")
    if (d["before_capture_sha256"] != _capture_fingerprint(before)
            or d["after_capture_sha256"] != _capture_fingerprint(after)):
        raise InventoryError("Capture contents changed; regenerate and reconfirm links")
    if type(d["confirmed_links"]) is not list or len(d["confirmed_links"]) > MAX_ITEMS:
        raise InventoryError("Invalid bounded link list")
    old, new = ({i.instance_id: i for i in snap.items} for snap in (a,b))
    from effect_display_delta import index_effects, compare_effects
    (effects_a, unknown_a), (effects_b, unknown_b) = (
        index_effects(r["effects"]) for r in (ra, rb))
    used_old, used_new = set(), set()
    rows = []
    def location(bundle, key):
        value = bundle["stock"]["gear_locations"].get(key)
        return _location(value) if value is not None else Observation.missing()
    def model_key(item):
        if item.name.known and item.kind.known:
            return item.name.value, item.kind.value
        return None

    for raw in d["confirmed_links"]:
        row = _object(raw, ("before_id", "after_id"))
        x, y = row["before_id"], row["after_id"]
        if (type(x) is not str or type(y) is not str or x not in old or y not in new
                or x in used_old or y in used_new):
            raise InventoryError("Confirmed links must be one-to-one between declared instances")
        used_old.add(x); used_new.add(y)
        lhs, rhs = old[x], new[y]
        lm, rm = model_key(lhs), model_key(rhs)
        status = ("unconfirmed-metadata" if lm is None or rm is None else
                  "conflicting-declared-identity" if lm != rm else "declared-link-metadata-consistent")
        report = {"before_id": x, "after_id": y, "status": status, "changed_fields": [],
                  "uncertain_fields": [], "location_transition": None}
        if status == "declared-link-metadata-consistent":
            for field in ITEM_FIELDS:
                p, q = getattr(lhs,field), getattr(rhs,field)
                diff = _difference(p,q)
                if diff == "changed":
                    report["changed_fields"].append(field)
                elif diff != "unchanged":
                    report["uncertain_fields"].append(field)
            report["effect_display_comparison"] = compare_effects(
                effects_a.get(x, []), effects_b.get(y, []),
                unknown_left=x in unknown_a, unknown_right=y in unknown_b)
            left,right = location(before,x),location(after,y)
            if (left.known and right.known
                    and x not in ra["stock"]["equipped_storehouse_conflicts"]
                    and y not in rb["stock"]["equipped_storehouse_conflicts"]
                    and ra["stock"]["locations"][left.value.value]["gear"]["status"] != "conflicting-evidence"
                    and rb["stock"]["locations"][right.value.value]["gear"]["status"] != "conflicting-evidence"):
                report["location_transition"] = {"before":left.value.value,"after":right.value.value,
                                                 "changed":left.value!=right.value}
        rows.append(report)
    # Counts of unlinked rows sharing a displayed model and kind are only
    # candidate multiplicities, never automatic identity links.
    prev_counts = Counter(model_key(i) for k,i in old.items() if k not in used_old and model_key(i) is not None)
    next_counts = Counter(model_key(i) for k,i in new.items() if k not in used_new and model_key(i) is not None)
    def unlinked(items, used, opposite):
        return [{"instance_id":key,"status":"unlinked",
                 "same_display_model_candidates":opposite[model_key(item)] if model_key(item) is not None else None}
                for key,item in sorted(items.items()) if key not in used]
    result = {"status":"manual-capture-comparison","before_revision":s.revision,
            "after_revision":b.before.revision,"confirmed_links":rows,
            "unlinked_before":unlinked(old,used_old,next_counts),
            "unlinked_after":unlinked(new,used_new,prev_counts),
            "duplicate_model_review":_duplicate_model_review(a,b,old,new,used_old,used_new,before,after,ra,rb),
            "inventory_modified":False,"live_verified":False,
            "scope":"Explicit one-to-one declared links and independently observed fields only; "
                    "unlinked records do not imply acquisitions, losses, ownership or actual moves."}

    if display_pair is not None:
        from item_display_stats import compare_linked_displays
        # These are independent per-capture display descriptors, not deltas or
        # a proposed match. Do not copy entire audit reports or pair candidates.
        indexes=({r["instance_id"]:r for r in display["items"]} for display in display_pair)
        x,y=indexes
        def display_rows(rows,index):
            return [{k:index[row["instance_id"]][k] for k in ("instance_id","display_context","numbers","scaling","membership_display")}
                    for row in rows]
        for_review=[{"name":g["name"],"kind":g["kind"],"before":display_rows(g["before"],x),
                     "after":display_rows(g["after"],y),"status":"unlinked-display-descriptors"}
                    for g in result["duplicate_model_review"]["groups"]]
        result["display_evidence"] = {
            "before_display_sha256": _capture_fingerprint(before_display),
            "after_display_sha256": _capture_fingerprint(after_display),
            "duplicate_model_descriptors": for_review,
            "duplicate_model_descriptors_scope":"Independent display declarations for unlinked duplicate models; no pairing, differences or identity claims.",
            **compare_linked_displays(*display_pair, rows)}
    return result
