"""Non-mutating comparison of one owned candidate against one equipped slot.

Only declared observations are compared; no score, DPS, set tier activation,
weight threshold, effect activation, or automatic gear swap is inferred. Optional declared thresholds enable provisional tier comparisons.
"""
from collections import Counter
from dataclasses import replace
from inventory import InventoryError,Observation,Slot,Snapshot,Kind,StatRequirement,Attribute
from gear_rules import check_configuration,group_counts,Group,GroupKind,CheckState,compare_declared_tiers
from character_profile import CharacterProfile,item_effect_check,synthetic_profile_demo

def _membership(item):
    if item is None:return True,None
    named,grace=item.intrinsic_set_id,item.assigned_grace_id
    if not named.known or not grace.known or (named.value is not None and grace.value is not None):
        return False,None
    return True,(Group(GroupKind.NAMED_SET,named.value) if named.value is not None else
                 Group(GroupKind.GRACE,grace.value) if grace.value is not None else None)

def _item_summary(item):
    if item is None:return None
    return {"instance_id":item.instance_id, **{k:getattr(item,k).to_dict() for k in ("name","kind","rarity","locked")}}

def _numeric(old,new):
    rows=[]
    for field in ("level","plus_value","familiarity","weight_milli"):
        before=getattr(old,field) if old else None;after=getattr(new,field)
        rows.append({"field":field,"before":before.to_dict() if before else None,"after":after.to_dict(),
                     "delta":after.value-before.value if before and before.known and after.known else None})
    return rows

_NO_DISPLAY = object()
_NO_EFFECT = object()


def _swap_effect_display(audit, old, candidate):
    """Compare literal row labels for two distinct declared item instances.

    Not an identity/semantic match, base-roll comparison, or rating. Reuse
    the existing structured display pairing rules (including duplicates).
    """
    from effect_display_delta import index_effects, compare_effects
    if old is None:
        return {"status":"no-current-item","rows":[],"reason":"empty-slot",
                "comparison_target_verified":False,"live_verified":False}
    rows, unknown = index_effects(audit)
    left, right = rows.get(old.instance_id, []), rows.get(candidate.instance_id, [])
    report = compare_effects(left, right, unknown_left=old.instance_id in unknown,
                             unknown_right=candidate.instance_id in unknown)
    # Keep all literal lines accessible, including unmatched/duplicate rows.
    a = {r["effect_index"]: r["display_text"] for r in left}
    b = {r["effect_index"]: r["display_text"] for r in right}
    for row in report["rows"]:
        row["before_display_texts"] = [a[i] for i in row["before_indices"]]
        row["candidate_display_texts"] = [b[i] for i in row["after_indices"]]
    fam_a, fam_b = old.familiarity, candidate.familiarity
    raw_fam = ("unknown" if not (fam_a.known and fam_b.known) else
               "equal-raw-values" if fam_a.value == fam_b.value else "different-raw-values")
    report.update(current_id=old.instance_id,candidate_id=candidate.instance_id,
                  comparison_target_verified=False,base_roll_comparable=False,
                  familiarity={"before":fam_a.to_dict(),"candidate":fam_b.to_dict(),
                               "status":raw_fam,"maximum_or_progress_verified":False},
                  recommendation=None,
                  scope="Literal display labels of distinct declared items. No game effect identity, "
                        "activation, upgrade, score or familiarity-normalized roll is inferred.")
    return report

def compare_swap(snapshot,slot,candidate_id,profile=None,*,display_document=_NO_DISPLAY,effect_document=_NO_EFFECT,tiers=(),confirmations=None,weight_previews=None):
    if not isinstance(snapshot,Snapshot) or not isinstance(slot,Slot) or not isinstance(candidate_id,str):
        raise InventoryError("Expected normalized snapshot, explicit slot and owned candidate ID")
    if profile is not None:
        if not isinstance(profile,CharacterProfile):raise InventoryError("Invalid character profile")
        profile.assert_bound_to(snapshot)
    out={"status":"withheld","issue":None,"slot":slot.value,"current":None,"candidate":None,
         "numeric_changes":[],"membership_changes":[],"effects":None,"requirements":None,"priorities":[],
         "recommendation":None,"performed":False,"full_legality":"unknown",
         "scope":"Hypothetical single-slot change of declared observations; no damage or actual set/effect activation inferred. Optional declared tiers and weight contexts are provisional."}
    if tiers:
        out["tier_review"]={"status":"withheld","rows":[]}
    if weight_previews is not None:
        from weight_preview import WeightPreview
        if not isinstance(weight_previews,tuple) or len(weight_previews)!=2 or not all(isinstance(v,WeightPreview) for v in weight_previews):
            raise InventoryError("Both declared weight contexts required")
        out["weight_review"]={"status":"withheld"}
    display_audit = None
    if display_document is not _NO_DISPLAY:
        from item_display_stats import audit
        display_audit = audit(snapshot, display_document)
        out["display_evidence"] = {"status":"withheld","reason":"swap-not-structurally-reviewed",
                                   "inventory_modified":False,"live_verified":False}
    effect_audit = None
    if effect_document is not _NO_EFFECT:
        from effect_catalogue import audit_display
        effect_audit = audit_display(snapshot,effect_document)
        out["effect_display_comparison"]={"status":"withheld","rows":[],
                                          "reason":"swap-not-structurally-reviewed","live_verified":False}
    def stop(issue):
        out["issue"]=issue
        if tiers:out["tier_review"]["reason"]=issue
        if weight_previews is not None:out["weight_review"]["reason"]=issue
        if effect_audit is not None:out["effect_display_comparison"]["reason"]=issue
        return out
    def add(kind,code,text,**data):
        out["priorities"].append({"kind":kind,"code":code,"text":text,**data})
    if not snapshot.ready_for_comparison:return stop("inventory_not_complete")
    equipped={s:o.value for s,o in snapshot.equipped}
    before=check_configuration(snapshot,equipped)
    if before.state!=CheckState.COMPATIBLE:return stop(before.issue)
    by_id={i.instance_id:i for i in snapshot.items}
    if candidate_id not in by_id:return stop("instance_not_owned")
    candidate=by_id[candidate_id]
    old=by_id.get(equipped[slot])
    if equipped[slot]==candidate_id:
        out["status"]="unchanged";out["current"]=_item_summary(old);out["candidate"]=_item_summary(candidate)
        if display_audit is not None:out["display_evidence"]["reason"]="same-item"
        if tiers:out["tier_review"]["reason"]="same-item"
        if weight_previews is not None:out["weight_review"]["reason"]="same-item"
        if effect_audit is not None:out["effect_display_comparison"]["reason"]="same-item"
        return out
    trial=dict(equipped);trial[slot]=candidate_id
    after=check_configuration(snapshot,trial)
    if after.state!=CheckState.COMPATIBLE:return stop(after.issue)
    out.update(status="declared-swap-review",current=_item_summary(old),candidate=_item_summary(candidate),
               numeric_changes=_numeric(old,candidate))
    if display_audit is not None:
        from item_display_stats import _describe_swap_display
        out["display_evidence"] = _describe_swap_display(display_audit, old.instance_id if old else None, candidate_id)
    if tiers:
        out["tier_review"]={"status":"declared-tier-comparison",
                            **compare_declared_tiers(before,after,tiers,{} if confirmations is None else confirmations)}
        for row in out["tier_review"]["rows"]:
            label=f"{row['kind']} {row['id']} at {row['required']} pieces"
            if row["transition"]=="estimated-loss":
                add("review","estimated-tier-loss",f"Estimated tier loss: {label}; verify the actual bonus.")
            elif row["transition"]=="estimated-gain":
                add("observe","estimated-tier-gain",f"Estimated tier gain: {label}; actual bonus unverified.")
            elif row["transition"]=="unknown":
                add("verify","tier-transition-unknown",f"Tier transition unconfirmed: {label}; verify membership/reducer evidence.")
    if weight_previews is not None:
        from weight_preview import compare_weight_previews
        out["weight_review"]=compare_weight_previews(*weight_previews)
        transition=out["weight_review"]["grade_transition"]
        if transition=="estimated-worse":
            add("review","estimated-agility-loss","Declared weight context indicates a worse provisional agility grade; verify the in-game preview.")
        elif transition=="estimated-better":
            add("observe","estimated-agility-gain","Declared weight context indicates a better provisional agility grade; actual grade unverified.")
        elif transition=="uncertain":
            add("verify","agility-transition-unknown","Weight/Ultimate Stamina evidence spans possible grades; confirm displayed agility.")
    # Other slots are identical in the hypothetical change. If swapped
    # memberships are both known, exact change is possible even with unknown
    # unrelated pieces; total counts remain lower/upper bounds.
    old_known,old_group=_membership(old);new_known,new_group=_membership(candidate)
    old_counts=group_counts(before);new_counts=group_counts(after)
    out["membership_complete_for_swap"]=old_known and new_known
    groups=sorted(set(dict(old_counts.known))|set(dict(new_counts.known)))
    if old_known and new_known:
        for group in groups:
            delta=int(new_group==group)-int(old_group==group)
            if delta==0:continue
            row={"kind":group.kind.value,"id":group.group_id,"physical_delta":delta,
                 "before_bounds":list(old_counts.bounds(group)),"after_bounds":list(new_counts.bounds(group))}
            out["membership_changes"].append(row)
            if delta<0:
                add("review","set-piece-loss",f"Lose one known {group.kind.value} piece ({group.group_id}); verify the actual tier before swapping.",group_kind=group.kind.value,group_id=group.group_id,physical_delta=delta)
    else:add("verify","membership-unknown","One swapped item has unknown or conflicting set / Grace membership.")
    if profile is not None:
        req=item_effect_check(snapshot,candidate,profile)
        previous=item_effect_check(snapshot,old,profile) if old else None
        out["requirements"]={"before":previous,"after":req}
        if req["status"]=="below-minimum":
            for row in req["requirements"]:
                if row["status"]=="below-minimum":
                    add("review","candidate-stat-deficit",f"Candidate needs declared {row['attribute']} {row['minimum']}; current stat is {row['points_short']} short.",attribute=row["attribute"],points_short=row["points_short"])
        if req["status"]=="unknown" or any(row["status"]=="unknown" for row in req["requirements"]):
            add("verify","candidate-requirements-unknown","Verify the candidate's declared effect requirements and current stats.")
    else:add("verify","profile-missing","Supply a matching character profile to check candidate effect requirements.")
    structured = None
    if effect_audit is not None:
        structured = _swap_effect_display(effect_audit,old,candidate)
        out["effect_display_comparison"] = structured
        if structured["status"] == "declared-effect-label-comparison":
            states = [row["status"] for row in structured["rows"]]
            if "label-not-listed-after" in states:
                add("review","effect-label-not-listed","One or more observed effect labels are not listed on the candidate. Verify the actual effect.",
                    count=states.count("label-not-listed-after"))
            if any(state in states for state in ("duplicate-label-ambiguous","conflicting-code-declarations","display-kind-changed")):
                add("verify","effect-label-ambiguous","Duplicate labels, code declarations or display formats prevent a reliable value pairing.")
            if any(row["display_difference"] is not None and row["display_difference"]["coefficient"] != 0
                   for row in structured["rows"]):
                add("observe","effect-display-values-differ","Matching literal labels have different displayed values. Direction alone does not establish a better effect.")
            if (candidate.kind.known and candidate.kind.value in (Kind.MELEE,Kind.RANGED)
                    and structured["familiarity"]["status"] != "equal-raw-values"):
                add("verify","effect-familiarity-context","Weapon familiarity differs or is unknown; displayed effects are not normalized base rolls.")
    # Exact effect texts are not parsed into mechanics or activation. Preserve
    # duplicate texts (multiple identical observations can be meaningful).
    if candidate.effects.known and (old is None or old.effects.known):
        a,b=Counter(old.effects.value if old else ()),Counter(candidate.effects.value)
        out["effects"]={"status":"observed-text-diff","removed":sorted((a-b).elements()),
                        "added":sorted((b-a).elements()),"unchanged":sorted((a&b).elements())}
        if a-b and (structured is None or structured["status"] != "declared-effect-label-comparison"):add("review","effect-text-loss","The swap removes observed effect text. Check the effect's role in your build.",count=sum((a-b).values()))
    else:
        out["effects"]={"status":"unknown","removed":None,"added":None,"unchanged":None}
        add("verify","effects-unknown","Confirm both items' complete effect text before judging synergy.")
    for row in out["membership_changes"]:
        if row["physical_delta"]>0:
            add("observe","set-piece-gain",f"Gain one known {row['kind']} piece ({row['id']}); actual tier not verified.",group_kind=row["kind"],group_id=row["id"],physical_delta=row["physical_delta"])
    if candidate.weight_milli.known and old and old.weight_milli.known and candidate.weight_milli.value!=old.weight_milli.value:
        # The total UI weight and capacity are separate, not inferred.
        add("observe","item-weight-change","Item weight changes; check displayed total weight and agility in game.")
    if any(row["delta"] is None for row in out["numeric_changes"]) and old is not None:
        add("verify","numeric-fields-unknown","One or more level, +value, familiarity or weight observations are missing.")
    # Keep known risks before evidence gaps and neutral observations.
    order={"review":0,"verify":1,"observe":2};out["priorities"].sort(key=lambda row:order[row["kind"]])
    return out

def compare_fixture():
    O=Observation.observed
    snap,profile=synthetic_profile_demo()
    old=replace(snap.items[0],name=O("Example old weapon"),intrinsic_set_id=O("example-set"),assigned_grace_id=O(None),
                effects=O(("Ki damage +5%","Ki damage +5%","Amrita earned +2%")),weight_milli=O(5000),plus_value=O(2))
    new=replace(old,instance_id="example-candidate",name=O("Example candidate weapon"),level=O(old.level.value+10),plus_value=O(3),
                intrinsic_set_id=O(None),assigned_grace_id=O("example-grace"),effects=O(("Ki damage +5%","Life +100")),
                weight_milli=O(6500),effect_requirements=O((StatRequirement(Attribute.SKILL,12),)))
    return replace(snap,items=(old,new)),profile,Slot.MELEE_1,new.instance_id

def compare_demo():
    snap,profile,slot,candidate=compare_fixture()
    return compare_swap(snap,slot,candidate,profile)
