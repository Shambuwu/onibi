"""Conservative comparison of declared, structured effect displays.

No effect identity, internal magnitude, activation, or gameplay change inferred.
"""
from collections import defaultdict


def index_effects(audit):
    by_item = defaultdict(list)
    for row in audit["rows"]:
        by_item[row["instance_id"]].append(row)
    return by_item, set(audit["unknown_effect_items"])


def compare_effects(left, right, *, unknown_left=False, unknown_right=False):
    """Call only for a reviewed explicit item link; compare unique labels.

    Partial structured transcription can hide a duplicate name. Withhold
    all name pairing in that case, including otherwise matching labels.
    """
    base = {"status": "withheld-unstructured-effects", "rows": [],
            "before_count": None if unknown_left else len(left),
            "after_count": None if unknown_right else len(right),
            "live_verified": False, "game_effect_identity_verified": False,
            "semantic_units_verified": False}
    if unknown_left or unknown_right:
        base["status"] = "effects-unobserved"
        return base
    if any(not r["display_observed"] for r in (*left, *right)):
        return base
    groups = []
    for side in (left, right):
        d = defaultdict(list)
        for row in side:
            d[row["declared_name"]].append(row)
        groups.append(d)
    a, b = groups
    base["status"] = "declared-effect-label-comparison"
    for name in sorted(a.keys() | b.keys()):
        old, new = a.get(name, []), b.get(name, [])
        out = {"label": name, "before_indices": [r["effect_index"] for r in old],
               "after_indices": [r["effect_index"] for r in new],
               "display_difference": None, "before": None, "after": None}
        base["rows"].append(out)
        if len(old) > 1 or len(new) > 1:
            out["status"] = "duplicate-label-ambiguous"
            continue
        if not old or not new:
            out["status"] = "label-not-listed-before" if not old else "label-not-listed-after"
            # Absence from the declaration is not an acquisition or loss.
            continue
        p, q = old[0], new[0]
        if (p.get("declared_code") is not None and q.get("declared_code") is not None
                and (p["declared_code"], p["declared_order"]) !=
                    (q["declared_code"], q["declared_order"])):
            out["status"] = "conflicting-code-declarations"
            continue
        x, y = p["structured_display_value"], q["structured_display_value"]
        out.update(before=x, after=y)
        if x["kind"] != y["kind"]:
            out["status"] = "display-kind-changed"
        elif x["kind"] in ("percentage-display", "number-display"):
            # Exact signed decimal subtraction of literal display values.
            # Unspecified numeric units remain unspecified.
            precision = max(x["decimal_places"], y["decimal_places"])
            delta = (y["coefficient"] * 10 ** (precision-y["decimal_places"])
                     - x["coefficient"] * 10 ** (precision-x["decimal_places"]))
            out.update(status="declared-display-difference",
                       display_difference={"coefficient": delta, "decimal_places": precision,
                                           "display_unit": x["display_unit"]})
        elif x["kind"] == "letter-grade":
            out["status"] = "same-display-label" if x["grade"] == y["grade"] else "different-display-label"
        elif x["kind"] == "no-value-text":
            out["status"] = "no-value-text-both"
        else:
            out["status"] = "same-literal-text" if x["literal"] == y["literal"] else "different-literal-text"
    return base
