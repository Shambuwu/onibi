"""Presentation state for explicit normalized local captures; no game polling."""
from pathlib import Path
import hashlib
import json
from inventory import InventoryError, Source
from gear_rules import analyze_gear, CheckState
from manual_inventory import read_manual_file, read_json_document, parse_manual_object
from inventory_capture import audit as audit_capture, _capture_fingerprint
from character_profile import read_profile_file
from loadout_budget import read_loadout_file
from progression import read_progress_file
from build_brief import build_brief
from gear_compare import compare_swap
from gear_context import parse_context
from item_display_stats import audit as audit_display
from forge_options import evaluate_options_document
from skill_plan import read_skill_file
from dataclasses import dataclass
from enum import Enum

class Pose(str, Enum):
    IDLE = "idle"
    HAPPY = "happy"
    THINKING = "thinking"
    ALERT = "alert"

@dataclass(frozen=True)
class Card:
    title: str
    detail: str
    pose: Pose

def clean(value,limit=60):
    # Plain Tk labels only, not HTML. Keep untrusted text on one line and
    # prevent invisible control characters or huge text from obscuring UI.
    s=" ".join("".join(c if c.isprintable() else " " for c in value).split())
    return s if len(s)<=limit else s[:limit-1]+"…"

def review_cards(brief):
    """Preserve the brief's ordered, declared-only priorities in readable cards."""
    cards=[]
    for i,row in enumerate(brief["priorities"],1):
        kind=row["kind"]
        label={"review":"Review","verify":"Verify","stage":"Stage guidance"}[kind]
        detail=row["text"]
        if row["code"]=="capacity-excess":
            milli=row["minimum_excess_milli"]
            # Exact decimal formatting: smallest known excess, not guessed cost.
            amount=f"{milli//1000}.{milli%1000:03d}".rstrip("0").rstrip(".")
            detail=f"{row['pool']}: at least {amount} over declared capacity. Review allocations."
        cards.append(Card(f"{i}. {label}",clean(detail,160),Pose.ALERT if kind=="review" else Pose.THINKING))
    return cards

def capacity_option_cards(brief):
    """Offer concrete arithmetic alternatives only on complete declared budgets."""
    def units(milli):
        return f"{milli//1000}.{milli%1000:03d}".rstrip("0").rstrip(".")
    cards=[]
    for pool in brief["capacity_review"]:
        if pool["status"]!="over-budget":
            continue
        relief=pool["single_line_relief"]
        if relief["status"]=="no-single-line-fit":
            cards.append(Card("Capacity · "+pool["pool"],
                              "No single declared count reduction fits the budget. Review multiple lines.",Pose.ALERT))
        for option in relief["options"]:
            cards.append(Card("Capacity · "+pool["pool"],
                              clean(f"Trial only: {clean(option['line_id'],32)} {option['before_count']} → {option['after_count']}; {units(option['remaining_milli'])} capacity remaining. Allowed count unverified.",160),
                              Pose.THINKING))
    return cards


def comparison_cards(result):
    if result["status"]=="withheld":
        return [Card("Swap review withheld","Candidate or target no longer valid in this capture; no comparison shown.",Pose.ALERT)]
    if result["status"]=="unchanged":
        return [Card("Swap review","The selected item is already equipped in that slot.",Pose.THINKING)]
    def name(item):
        if item is None:return "Empty"
        return clean(item["name"]["value"],43) if item["name"]["state"]=="observed" else "Unknown item"
    cards=[Card("Hypothetical swap",f"{name(result['current'])} → {name(result['candidate'])}. Not a verified upgrade.",Pose.THINKING)]
    for row in result["priorities"]:
        cards.append(Card("Swap · "+{"review":"Review","verify":"Verify","observe":"Observation"}[row["kind"]],
                          clean(row["text"],156),Pose.ALERT if row["kind"]=="review" else Pose.THINKING))
    labels={"level":"Level","plus_value":"+value","familiarity":"Familiarity","weight_milli":"Item weight"}
    rows={}
    def milli(v):
        sign="-" if v<0 else ""
        v=abs(v);return sign+f"{v//1000}.{v%1000:03d}".rstrip("0").rstrip(".")
    for row in result["numeric_changes"]:
        old=row["before"];new=row["after"];field=row["field"]
        def shown(obs):
            if obs is None or obs["state"]!="observed":return "?"
            return milli(obs["value"]) if field=="weight_milli" else str(obs["value"])
        delta=row["delta"]
        if delta is None:change=" (unknown)"
        elif field=="weight_milli":change=" ("+("+" if delta>0 else "")+milli(delta)+")"
        else:change=f" ({delta:+d})"
        rows[field]=labels[field]+": "+shown(old)+" → "+shown(new)+change
    cards.append(Card("Swap · Item progression",clean(rows["level"]+"; "+rows["plus_value"],150),Pose.THINKING))
    cards.append(Card("Swap · Weight & familiarity",clean(rows["weight_milli"]+"; "+rows["familiarity"],150),Pose.THINKING))
    effects=result["effects"]
    structured=result.get("effect_display_comparison")
    if structured and structured["status"]=="declared-effect-label-comparison":
        cards.extend(effect_pair_cards(structured))
    if structured and structured["status"] in ("effects-unobserved","withheld-unstructured-effects","no-current-item"):
        messages={"effects-unobserved":"One or both effect lists are unobserved; no label comparison.",
                  "withheld-unstructured-effects":"Structured row evidence incomplete; only literal text differences can be reviewed.",
                  "no-current-item":"No current item in the declared slot; no effect pairing."}
        cards.append(Card("Swap · Effect value evidence",messages[structured["status"]],Pose.THINKING))
    if (effects and effects["status"]=="observed-text-diff"
            and (not structured or structured["status"]!="declared-effect-label-comparison")):
        for key in ("removed","added"):
            rows=effects[key]
            if rows:
                lines="; ".join(clean(x,48) for x in rows[:2])
                suffix=f"; +{len(rows)-2} more in full comparison" if len(rows)>2 else ""
                cards.append(Card("Swap · "+key.title()+" effect text",clean(lines+suffix+" (literal text only).",150),Pose.ALERT if key=="removed" else Pose.THINKING))
    return cards

def effect_pair_cards(report):
    family = report["familiarity"]["status"]
    cards = [Card("Swap · Effect value evidence",
                  "Literal labels and displayed values only. Familiarity: " +
                  family.replace("-", " ") + ". No base-roll or damage ranking.",Pose.THINKING)]
    def number(diff):
        n = diff["coefficient"]
        places = diff["decimal_places"]
        sign = "-" if n < 0 else "+" if n > 0 else ""
        digits = str(abs(n)).zfill(places+1)
        value = digits if places == 0 else digits[:-places]+"."+digits[-places:]
        unit = " percentage points" if diff["display_unit"]=="percent-points" else " displayed units"
        return sign+value+unit
    for row in report["rows"]:
        status=row["status"]
        left="; ".join(clean(t,60) for t in row["before_display_texts"]) or "not listed"
        right="; ".join(clean(t,60) for t in row["candidate_display_texts"]) or "not listed"
        if row["display_difference"] is not None:
            prefix="Displayed difference: "+number(row["display_difference"])+". "
        elif status=="duplicate-label-ambiguous":
            prefix="Duplicate label; no pairing. "
        elif status=="conflicting-code-declarations":
            prefix="Code conflict; no pairing. "
        elif status=="display-kind-changed":
            prefix="Different display formats; no value delta. "
        elif status.startswith("label-not-listed"):
            prefix="Not listed in one declaration; no verified effect loss/gain. "
        else:
            prefix="Labels/text only. "
        detail=prefix+f"Current: {left}; candidate: {right}."
        cards.append(Card("Swap effect · "+clean(row["label"],42),clean(detail,160),
                          Pose.ALERT if status in ("label-not-listed-after","duplicate-label-ambiguous","conflicting-code-declarations") else Pose.THINKING))
    return cards


def _units_milli(v):
    sign="-" if v<0 else ""
    v=abs(v)
    return sign+f"{v//1000}.{v%1000:03d}".rstrip("0").rstrip(".")


def _bounds_text(bounds):
    return str(bounds[0]) if bounds[0]==bounds[1] else f"{bounds[0]}–{bounds[1]}"


def _weight_margin(bounds):
    low,high=(_units_milli(x) for x in bounds)
    return low if low==high else f"{low} to {high}"


def gear_current_context_cards(checked,context):
    cards=[]
    for row in checked["tiers"]:
        title=f"Set tier · {clean(row['id'],32)} ({row['required']})"
        cards.append(Card(title,f"{row['status']}; effective pieces {_bounds_text(row['effective_pieces'])}. Actual activation unverified.",
                          Pose.THINKING if row["status"]!="unknown" else Pose.ALERT))
    if context.before is not None:
        w=context.before.evaluate()
        cards.append(Card("Agility · declared weight","Possible grade: "+"/".join(w["possible_grades"])+". Provisional, not game-verified.",Pose.THINKING if w["grade"] else Pose.ALERT))
        for row in w["threshold_margins"]:
            cards.append(Card(f"Weight headroom · {row['threshold_percent']}%",
                              f"{_weight_margin(row['headroom_milli'])} weight units; {row['status']}. Negative is excess.",Pose.THINKING))
    return cards


def gear_swap_context_cards(swap):
    if swap["status"]!="declared-swap-review":
        return []
    cards=[]
    for row in swap.get("tier_review",{}).get("rows",()):
        cards.append(Card(f"Swap tier · {clean(row['id'],32)} ({row['required']})",
                          f"{row['transition']}; effective pieces {_bounds_text(row['before']['effective_pieces'])} → {_bounds_text(row['after']['effective_pieces'])}. Provisional.",
                          Pose.ALERT if row["transition"] in ("estimated-loss","unknown") else Pose.THINKING))
    w=swap.get("weight_review")
    if w and w["status"]=="declared-weight-comparison":
        cards.append(Card("Swap · Agility estimate",
                          f"{'/'.join(w['before']['possible_grades'])} → {'/'.join(w['after']['possible_grades'])}; {w['grade_transition']}. Not game-verified.",
                          Pose.ALERT if w["grade_transition"] in ("estimated-worse","uncertain") else Pose.THINKING))
        for row in w["threshold_transitions"]:
            cards.append(Card(f"Swap weight · {row['threshold_percent']}%",
                              f"Headroom: {_weight_margin(row['before_headroom_milli'])} → {_weight_margin(row['after_headroom_milli'])}; {row['transition']}.",
                              Pose.ALERT if row["transition"] in ("estimated-crossed-over","uncertain") else Pose.THINKING))
    return cards


def _display_value(obs):
    if obs is None:
        return "no item"
    if obs["state"] != "observed":
        return obs["state"]
    return "not displayed" if obs["value"] is None else clean(str(obs["value"]), 16)


def _membership_text(obs):
    if obs is None or obs["state"] != "observed" or obs["value"] is None:
        return _display_value(obs)
    v = obs["value"]
    return f"{clean(v['text'], 55)} ({v['kind']}, {v['completeness']})"


def display_pair_cards(display):
    if display["status"] == "withheld":
        return []
    unbound = any(c is not None and c.get("state") == "observed"
                  and c.get("value") == "comparison-unbound"
                  for c in (display["current_context"], display["candidate_context"]))
    cards = [Card("Swap · Display evidence",
                  ("Comparison role unbound; separately observed values only, no delta or rating." if unbound else
                   "Declared display values only. Target and character profile unverified; no damage or rating predicted."),
                  Pose.THINKING)]
    for row in display["numeric_fields"]:
        lhs, rhs = row["before"], row["after"]
        if (lhs is None or lhs["state"] == "missing") and rhs["state"] == "missing":
            continue
        detail = (f"First: {_display_value(lhs)}; second: {_display_value(rhs)}" if unbound else
                  f"{_display_value(lhs)} → {_display_value(rhs)}")
        if row["display_delta"] is not None:
            detail += f" ({row['display_delta']:+d} displayed difference)"
        elif row["status"] == "context-dependent-no-delta":
            detail += "; context-dependent, no delta"
        elif row["status"] == "context-unconfirmed":
            detail += "; context unconfirmed"
        cards.append(Card("Display · "+row["field"].replace("_"," ").title(),detail,Pose.THINKING))
    for row in display["scaling_labels"]:
        lhs, rhs = row["before"], row["after"]
        if (lhs is None or lhs["state"] == "missing") and rhs["state"] == "missing":
            continue
        detail = (f"First: {_display_value(lhs)}; second: {_display_value(rhs)}; context unconfirmed." if unbound else
                  f"{_display_value(lhs)} → {_display_value(rhs)}; labels only, not ranked.")
        cards.append(Card("Scaling · "+row["attribute"].title(),detail,Pose.THINKING))
    membership = display.get("membership_display")
    if membership and any(o is not None and o["state"] != "missing"
                          for o in (membership["before"], membership["after"])):
        cards.append(Card("Display · Set / Grace label",
                          f"First: {_membership_text(membership['before'])}; second: {_membership_text(membership['after'])}. Text only.",
                          Pose.THINKING))
    return cards


def display_summary_cards(report):
    counts = report["numeric_counts"]
    scaling = report["scaling_counts"]
    n = sum(c["value-observed"] for c in counts.values())
    g = sum(c["value-observed"] for c in scaling.values())
    unknown = sum(c["missing"] + c["inconsistent"] for c in (*counts.values(), *scaling.values()))
    unbound = sum(r["display_context"] == {"state": "observed", "value": "comparison-unbound"}
                  for r in report["items"])
    cards = [Card("Item display evidence",
                  f"{n} declared numbers; {g} scaling labels; {unknown} missing or inconsistent fields. Context not live-verified.",
                  Pose.THINKING)]
    if unbound:
        cards.append(Card("Unbound comparison cards",
                          f"{unbound} displayed comparison declarations lack a confirmed role or target; no contextual differences.",
                          Pose.THINKING))
    membership = report["membership_display_counts"]
    observed = sum(membership[k] for k in ("complete", "clipped", "unknown"))
    if observed or membership["not-displayed"] or membership["inconsistent"]:
        cards.append(Card("Set / Grace display labels",
                          f"{observed} visible labels; {membership['clipped']} clipped; {membership['unknown']} uncertain completeness. No set membership inferred.",
                          Pose.THINKING))
    review = report["membership_label_review"]
    if review["exact_label_multiple_declared_ids"]:
        cards.append(Card("Set / Grace label ambiguity",
                          f"{len(review['exact_label_multiple_declared_ids'])} exact labels have multiple separately declared IDs. Review only; no merge.",
                          Pose.ALERT))
    return cards


def forge_cards(result):
    cards=[Card("Forge · Keep your reserve",
                f"{result['attempt_count']} declared attempts per alternative. Budget only; no roll ranking or confirmed access.",
                Pose.THINKING)]
    for variant in result["alternatives"]:
        title="Forge · "+clean(variant["variant_id"],30)
        status=variant["batch"]["status"]
        if variant["status"]!="declared-preview":
            detail="Quote withheld: inventory, menu or selection unconfirmed."
            pose=Pose.ALERT
        elif status=="insufficient":
            deficits=[f"{'at least ' if r['required_exact'] is None else ''}{r['minimum_deficit']} {clean(r['id'],24)}" for r in variant["batch"]["rows"]
                      if r["minimum_deficit"] is not None and r["minimum_deficit"]>0]
            text=", ".join(deficits[:2])+(" and more" if len(deficits)>2 else "")
            detail=f"Reserve shortfall: {text}. "
            pose=Pose.ALERT
        elif status=="affordable-with-declared-reserves":
            detail="Fits declared budget and reserves. "
            pose=Pose.THINKING
        else:
            detail="Budget unconfirmed; missing costs, balances, reserve or repeat quote. "
            pose=Pose.THINKING
        if variant["status"]=="declared-preview":
            detail+=("Access declared unlocked." if variant["availability"]=="reported-unlocked" else
                     "Reported locked." if variant["availability"]=="reported-locked" else "Access unconfirmed.")
        cards.append(Card(title,clean(detail,160),pose))
    # One reference variant keeps a 16-option comparison navigable.
    # All pairwise details remain available through forge-options-check.
    first=result["alternatives"][0]["variant_id"]
    for row in result["pairwise_costs"]:
        if row["left_variant"]!=first:
            continue
        if row["status"]=="cost-comparison-withheld":
            continue
        differences=[f"{clean(x['id'],24)} {x['right_minus_left']:+d}" for x in row["resources"] if x["right_minus_left"]]
        text="; ".join(differences[:3]) or "Equal declared cost"
        if len(differences)>3:
            text+="; more in full comparison"
        cards.append(Card("Forge · "+clean(row["right_variant"],19)+" vs "+clean(first,19),
                          clean(text+" (batch cost difference only).",160),Pose.THINKING))
    return cards


def skill_cards(result):
    """Show declared unlock route, point costs and actionable command problems."""
    route=result["route"]
    cards=[]
    target=clean(route["target"],36) if route["target"] else "not specified"
    status=route["status"]
    if status=="declared-route-found":
        cards.append(Card("Skills · "+target,
                          f"{len(route['steps'])} declared unlock steps. Not a verified or cheapest path.",Pose.THINKING))
        rows={r["skill_id"]:r for r in result["skills"]}
        for number, sid in enumerate(route["steps"],1):
            row=rows[sid]
            cards.append(Card(f"Skill step {number} · "+clean(sid,32),
                              f"{row['point_cost']['value']} {'point' if row['point_cost']['value']==1 else 'points'} from {clean(row['tree'],40)}. Declared requirements only.",Pose.THINKING))
        for tree,spent in sorted(route["spent"].items()):
            balance=result["balances"][tree]["value"]
            cards.append(Card("Skill budget · "+clean(tree,36),
                              f"{spent} of {balance} declared points spent; {balance-spent} remaining.",Pose.THINKING))
    else:
        messages={"already-learned":"Target already declared learned.",
                  "target-unknown":"Choose a target in the supplied skill plan.",
                  "budget-limited":"Search limit reached; no confirmed path yet.",
                  "no-confirmed-route":"No verified path in declared data. Check missing requirements or point balances."}
        cards.append(Card("Skills · "+target,messages[status],Pose.THINKING if status in ("already-learned","target-unknown") else Pose.ALERT))
        if status=="no-confirmed-route":
            row=next(r for r in result["skills"] if r["skill_id"]==route["target"])
            labels={"learned-state-unknown":"Learned state unknown",
                    "external-gate-unknown":"Acquisition requirements unknown",
                    "external-gate-unmet":"Declared acquisition requirement unmet",
                    "prerequisites-unknown":"Prerequisite list unknown",
                    "prerequisites-not-confirmed":"Prerequisites not confirmed learned",
                    "cost-unknown":"Point cost unknown",
                    "balance-unknown":"Point balance unknown",
                    "insufficient-points":"Insufficient declared points",
                    "declared-ready":"Target appears ready in the declared data"}
            cards.append(Card("Skill target · Verify",labels[row["status"]]+". No real unlock verified.",Pose.ALERT))
    problems={"declared-command-conflict":"Assigned skill is outside the declared allowed list.",
              "assigned-unlearned":"Assigned skill is declared unlearned.",
              "eligibility-unknown":"Assignment eligibility not confirmed.",
              "assignment-unknown":"Assignment not known."}
    for cmd in result["commands"]:
        if cmd["status"] in problems:
            cards.append(Card("Command · "+clean(cmd["slot_id"],36),
                              problems[cmd["status"]],Pose.ALERT if cmd["status"] in ("declared-command-conflict","assigned-unlearned") else Pose.THINKING))
    return cards


_NO_DISPLAY = object()
_NO_FORGE = object()
_NO_GEAR = object()
_NO_EFFECT = object()


def capture_cards(snapshot,profile=None,budget=None,progress=None,comparison=None,*,display_document=_NO_DISPLAY,forge_document=_NO_FORGE,skill_plan=None,gear_document=_NO_GEAR,effect_document=_NO_EFFECT):
    if snapshot.before.source!=Source.MANUAL:
        raise InventoryError("Only explicit manual capture input is supported")
    display = audit_display(snapshot,display_document) if display_document is not _NO_DISPLAY else None
    forge = evaluate_options_document(forge_document,snapshot) if forge_document is not _NO_FORGE else None
    skills=skill_plan.evaluate(snapshot) if skill_plan is not None else None
    context=parse_context(snapshot,gear_document,comparison) if gear_document is not _NO_GEAR else None
    brief=build_brief(snapshot,profile,budget,progress)
    if not snapshot.ready_for_comparison:
        return (Card("Capture incomplete","No equipment advice. Reload a complete matching capture.",Pose.ALERT),)
    checked=analyze_gear(snapshot,profile=profile,**({"tiers":context.tiers,"confirmations":context.confirmations} if context is not None else {}))
    if checked["slot_check"]!=CheckState.COMPATIBLE.value:
        return (Card("Equipment check withheld","The supplied slots are inconsistent. No advice is shown.",Pose.ALERT),)
    by_id={i.instance_id:i for i in snapshot.items}
    equipped=[(slot,by_id[o.value]) for slot,o in snapshot.equipped if o.value is not None]
    cards=[Card("Local inventory",f"{len(snapshot.items)} declared items · {len(equipped)} equipped. Revision {clean(str(snapshot.before.revision),20)}. Not live.",Pose.IDLE)]
    if comparison is not None:
        options = {"display_document":display_document} if display is not None else {}
        if effect_document is not _NO_EFFECT:
            options["effect_document"]=effect_document
        if context is not None:
            options.update(context.swap_options())
        swap = compare_swap(snapshot,*comparison,profile=profile,**options)
        cards.extend(comparison_cards(swap))
        if context is not None:
            cards.extend(gear_swap_context_cards(swap))
        if display is not None:
            cards.extend(display_pair_cards(swap["display_evidence"]))
    if display is not None:
        cards.extend(display_summary_cards(display))
    if context is not None:
        cards.extend(gear_current_context_cards(checked,context))
    cards.extend(review_cards(brief))
    cards.extend(capacity_option_cards(brief))
    if forge is not None:
        cards.extend(forge_cards(forge))
    if skills is not None:
        cards.extend(skill_cards(skills))
    counts=checked["set_counts"]
    for row in counts["known"]:
        name=clean(row["id"],36)
        cards.append(Card("Set / Grace observation",f"{name}: {row['physical_pieces']} known pieces. Active tier not verified.",Pose.THINKING))
    if counts["unknown_pieces"]:
        cards.append(Card("Unconfirmed set details",f"{counts['unknown_pieces']} equipped pieces have unknown/conflicting membership. No assumed bonus.",Pose.ALERT))
    if not counts["known"] and not counts["unknown_pieces"]:
        cards.append(Card("Set / Grace observation","No declared set or Grace pieces equipped. Active effects not verified.",Pose.THINKING))
    requirements={r["instance_id"]:r for r in checked["effect_requirements"] or []}
    if profile is None:
        cards.append(Card("Attribute evidence","No matching profile supplied. Effect requirements are unknown.",Pose.THINKING))
    else:
        below=sum(r["status"]=="below-minimum" for r in requirements.values())
        unknown=sum(r["status"]=="unknown" for r in requirements.values())
        cards.append(Card("Attribute evidence",f"{below} equipped items below a declared minimum; {unknown} unknown. No equip prohibition inferred.",Pose.ALERT if below else Pose.THINKING))
    for slot,item in equipped:
        name=clean(item.name.value,40) if item.name.known else "Unknown item name"
        level=str(item.level.value) if item.level.known else "?"
        plus=str(item.plus_value.value) if item.plus_value.known else "?"
        summary=f"{name} · Lv {level} (+{plus})"
        req=requirements.get(item.instance_id)
        if req and req["status"]=="below-minimum":
            short=[f"{r['attribute']} {r['points_short']}" for r in req["requirements"] if r["status"]=="below-minimum"]
            summary+=". Short: "+clean(", ".join(short),45)
            pose=Pose.ALERT
        else:
            summary+=". Effect activation unverified."
            pose=Pose.THINKING
        cards.append(Card(clean(slot.value.replace("-"," ").title(),40),summary,pose))
    return tuple(cards)

def auxiliary_inventory_cards(report):
    """Render only validated auxiliary audit evidence, never actual ownership."""
    cards = []
    for key, title in (("carried-cores", "Soul Cores · carried"),
                       ("storehouse-cores", "Soul Cores · storehouse"),
                       ("scroll-list", "Picture Scrolls · list")):
        row = report["scopes"][key]
        status = row["status"]
        if status == "unavailable":
            detail = "Not observed. No inventory quantity inferred."
        else:
            description = {"declared-record-count-matches": "declared count matches",
                           "conflicting-evidence": "conflicting evidence",
                           "partial": "partial scope",
                           "independent-count-missing": "independent count unknown",
                           "unlocated-records": "unlocated records"}[status]
            detail = f"{row['observed_records']} declared rows; {description}. Not live."
        cards.append(Card(title, detail, Pose.THINKING if row["record_count_consistent"] else Pose.ALERT))
    if report["unlocated_core_records"]:
        cards.append(Card("Soul Core location",
                          f"{report['unlocated_core_records']} declared cores have unknown location. Not counted as carried or stored.",
                          Pose.ALERT))
    for label, key, fields in (
        ("Soul Core metadata", "core_field_states", ("rank", "purified", "attunement_cost_milli", "effects")),
        ("Scroll metadata", "scroll_field_states", ("level", "cleared", "effects"))):
        states = report[key]
        gaps = [f"{field.replace('_', ' ')}: {states[field]['missing'] + states[field]['inconsistent']} unknown"
                for field in fields if states[field]["missing"] or states[field]["inconsistent"]]
        if gaps:
            cards.append(Card(label, clean("; ".join(gaps)+". No effects or eligibility inferred.",160), Pose.ALERT))
    equipped = report["equipped_scroll"]
    status = report["equipped_scroll_clear_status"]
    if status == "none-declared":
        detail = "No equipped scroll declared. Not live."
    elif status == "conflicting-uncleared":
        detail = "Conflict: equipped scroll declared uncleared. No equipped state verified."
    elif status == "not-observed":
        detail = "Equipped scroll unknown."
    else:
        row = next(r for r in report["picture_scrolls"] if r["instance_id"] == equipped["value"])
        name = clean(row["name"]["value"],48) if row["name"]["state"] == "observed" else "Name unknown"
        detail = name + ("; declared cleared." if status == "declared-cleared" else "; clearance unknown.") + " Not live."
    cards.append(Card("Equipped scroll evidence", detail,
                      Pose.THINKING if status in ("none-declared","declared-cleared") else Pose.ALERT))
    return cards

def capture_bundle_cards(snapshot, report, profile=None, budget=None, progress=None, comparison=None, *, display_document=_NO_DISPLAY, forge_document=_NO_FORGE,skill_plan=None,gear_document=_NO_GEAR,effect_document=_NO_EFFECT,auxiliary_report=None):
    """Show declared evidence first; contradictory or partial stock cannot enable advice."""
    for auxiliary in (profile, budget, progress):
        if auxiliary is not None and (auxiliary.stamp != snapshot.before or auxiliary.stamp != snapshot.after):
            raise InventoryError("Capture auxiliary identity or revision does not match inventory")
    display = audit_display(snapshot,display_document) if display_document is not _NO_DISPLAY else None
    if forge_document is not _NO_FORGE:
        evaluate_options_document(forge_document,snapshot)
    if skill_plan is not None:
        skill_plan.evaluate(snapshot)
    if gear_document is not _NO_GEAR:
        parse_context(snapshot,gear_document,comparison)
    consistent = report["declared_stock_and_inventory_consistent"]
    cards = [Card("Inventory capture evidence",
                  f"Revision {snapshot.before.revision} · {report['declared_inventory_rows']} declared gear rows. "
                  + ("Declared counts consistent. Not live." if consistent else "Advice withheld: incomplete or conflicting stock evidence."),
                  Pose.THINKING if consistent else Pose.ALERT)]
    for location, location_label in (("carried","Carried"),("storehouse","Storehouse")):
        scopes = report["stock"]["locations"][location]
        labels = []
        for kind in ("gear","stacks"):
            row = scopes[kind]
            if row["record_count_consistent"]:
                status = "declared count matches"
            elif row["status"] == "conflicting-evidence":
                status = "conflicting"
            else:
                status = "incomplete"
            if kind == "stacks" and not row["declared_quantity_totals_exact_for_scope"]:
                status += "; quantities unknown"
            labels.append(f"{kind}: {row['observed_records']} declared rows ({status})")
        cards.append(Card(location_label+" evidence",clean("; ".join(labels),160),
                          Pose.THINKING if all(x["record_count_consistent"] for x in scopes.values()) and scopes["stacks"]["declared_quantity_totals_exact_for_scope"] else Pose.ALERT))
    cards.append(Card("Special effect evidence",
                      clean(f"{report['known_effect_rows']} declared effect rows; "
                            f"{report['unstructured_effect_rows']} unstructured; "
                            f"{len(report['effects_unknown_for_items'])} items with unknown effects. No effect activation verified.",160),
                      Pose.THINKING))
    if auxiliary_report is not None:
        cards.extend(auxiliary_inventory_cards(auxiliary_report))
    if consistent:
        cards.extend(capture_cards(snapshot,profile,budget,progress,comparison,display_document=display_document,forge_document=forge_document,skill_plan=skill_plan,gear_document=gear_document,effect_document=effect_document))
    elif display is not None:
        cards.extend(display_summary_cards(display))
    return tuple(cards)


class CaptureModel:
    """Explicit local files, read on startup and explicit reload only.

    Do not merge old and new captures, reuse a stale revision or fall back
    to fictional advice when an input is invalid. Reopen for a new identity.
    """
    banner="ONIBI  /  LOCAL CAPTURE - NOT LIVE"
    next_label="Next card"
    def __init__(self,path:Path,profile_path:Path|None=None,loadout_path:Path|None=None,progress_path:Path|None=None,comparison=None,*,bundle=False,display_path:Path|None=None,forge_path:Path|None=None,skill_path:Path|None=None,gear_path:Path|None=None,effect_path:Path|None=None,auxiliary_path:Path|None=None):
        self.path=path
        self.profile_path=profile_path
        self.loadout_path=loadout_path
        self.progress_path=progress_path
        self.comparison=comparison
        self.bundle=bundle
        self.display_path=display_path
        self.forge_path=forge_path
        self.skill_path=skill_path
        self.gear_path=gear_path
        self.effect_path=effect_path
        self.auxiliary_path=auxiliary_path
        self._accepted=None
        self.cards=()
        self.index=0
        self.reload()

    @property
    def card(self):
        return self.cards[self.index]

    def advance(self):
        self.index=(self.index+1)%len(self.cards)
        return self.card

    def reload(self):
        self.index=0
        try:
            report=None
            document=None
            if self.auxiliary_path is not None and not self.bundle:
                raise InventoryError("Auxiliary inventory requires a capture bundle")
            if self.bundle:
                if self.effect_path is not None:
                    raise InventoryError("Capture bundle already contains effect observations")
                document=read_json_document(self.path)
                report=audit_capture(document)
                snapshot=parse_manual_object(document["inventory"])
            else:
                snapshot=read_manual_file(self.path)
            profile=read_profile_file(self.profile_path) if self.profile_path is not None else None
            budget=read_loadout_file(self.loadout_path) if self.loadout_path is not None else None
            progress=read_progress_file(self.progress_path) if self.progress_path is not None else None
            display_document=read_json_document(self.display_path) if self.display_path is not None else _NO_DISPLAY
            options={"display_document":display_document} if self.display_path is not None else {}
            auxiliary_document=read_json_document(self.auxiliary_path) if self.auxiliary_path is not None else None
            if self.auxiliary_path is not None:
                from auxiliary_inventory import audit as audit_auxiliary
                options["auxiliary_report"]=audit_auxiliary(document,auxiliary_document)
            forge_document=read_json_document(self.forge_path) if self.forge_path is not None else _NO_FORGE
            if self.forge_path is not None:
                options["forge_document"]=forge_document
            skill_plan=read_skill_file(self.skill_path) if self.skill_path is not None else None
            options["skill_plan"]=skill_plan
            gear_document=read_json_document(self.gear_path) if self.gear_path is not None else _NO_GEAR
            if self.gear_path is not None:
                options["gear_document"]=gear_document
            effect_document=read_json_document(self.effect_path) if self.effect_path is not None else _NO_EFFECT
            if self.effect_path is not None:
                if self.comparison is None:
                    raise InventoryError("Effect observations require an explicit comparison")
                options["effect_document"]=effect_document
            elif document is not None and self.comparison is not None:
                options["effect_document"]=document["effects"]
            digest=hashlib.sha256(json.dumps([obj.to_dict() if obj is not None else None
                                             for obj in (snapshot,profile,budget,progress,skill_plan)]+[_capture_fingerprint(document) if document is not None else None, display_document if self.display_path is not None else None, forge_document if self.forge_path is not None else None, gear_document if self.gear_path is not None else None,effect_document if self.effect_path is not None else None,auxiliary_document],sort_keys=True).encode("ascii")).digest()
            if self._accepted is not None:
                old,digest_old=self._accepted
                if snapshot.before.identity!=old.identity:
                    raise InventoryError("Capture identity changed")
                if snapshot.before.revision<old.revision:
                    raise InventoryError("Stale capture")
                if snapshot.before.revision==old.revision and digest!=digest_old:
                    raise InventoryError("Capture changed without a new revision")
            self.cards=(capture_bundle_cards(snapshot,report,profile,budget,progress,self.comparison,**options) if report is not None
                        else capture_cards(snapshot,profile,budget,progress,self.comparison,**options))
            self._accepted=(snapshot.before,digest)
        except (InventoryError,OSError):
            # Do not expose local path, document contents, private IDs, or
            # old card content in errors. Keep revision gate metadata only.
            self.cards=(Card("Capture withheld","File invalid, stale or mismatched. Reload a valid newer capture, or reopen for a different character.",Pose.ALERT),)
        return self.card
