"""Combine independently observed checks into a prioritized, non-mutating build brief."""
from dataclasses import replace
from inventory import InventoryError, Observation, Coverage, Attribute
from gear_rules import analyze_gear, CheckState
from character_profile import CharacterProfile, synthetic_profile_demo
from loadout_budget import LoadoutBudget, LoadoutPool, Pool, Allocation
from progression import Progression, Stage


def build_brief(snapshot,profile=None,budget=None,progress=None):
    if profile is not None:
        if not isinstance(profile,CharacterProfile): raise InventoryError("Invalid character profile")
        profile.assert_bound_to(snapshot)
    if budget is not None:
        if not isinstance(budget,LoadoutBudget): raise InventoryError("Invalid capacity budget")
        budget.assert_bound_to(snapshot)
    if progress is not None:
        if not isinstance(progress,Progression): raise InventoryError("Invalid progression")
        stage=progress.evaluate(snapshot)
    else:
        stage=None
    gear=analyze_gear(snapshot,profile=profile)
    out={"status":"withheld","priorities":[],"attribute_minima":[],"capacity_review":[],
         "readiness":"unknown","scope":"Declared current configuration only; not DPS, complete game legality, or actual effect activation.",
         "performed":False,"progression_status":stage["status"] if stage else "missing"}
    rows=out["priorities"]
    def add(kind,code,text,**data):
        rows.append({"kind":kind,"code":code,"text":text,**data})
    if gear["slot_check"]!=CheckState.COMPATIBLE.value:
        add("verify","inventory","Verify complete, consistent equipped inventory before build recommendations.")
        return out
    out["status"]="declared-brief"
    # Same stat points satisfy multiple item minima together. Never add
    # per-item deficits, and do not infer a respec cost or target build.
    minima={}
    unknown=0
    when_profile=gear["effect_requirements"]
    if when_profile is not None:
        for item in when_profile:
            if item["status"]=="unknown" or any(q["status"]=="unknown" for q in item["requirements"]):
                unknown+=1
            for q in item["requirements"]:
                if q["status"]!="below-minimum": continue
                a=q["attribute"]
                entry=minima.setdefault(a,{"attribute":a,"current":q["observed"]["value"],"minimum":0,"points_short":0,"affected_items":0})
                entry["minimum"]=max(entry["minimum"],q["minimum"])
                entry["points_short"]=max(entry["points_short"],q["points_short"])
                entry["affected_items"]+=1
    out["attribute_minima"]=sorted(minima.values(),key=lambda x:(-x["affected_items"],-x["points_short"],x["attribute"]))
    # Numeric capacity violations are definite within the supplied declaration,
    # even if other allocations are unknown. Separate pools are not fungible.
    if budget is not None:
        pools=budget.evaluate(snapshot)["pools"]
        out["capacity_review"]=[{"pool":p["pool"],"status":p["status"],"minimum_excess_milli":p["minimum_excess_milli"],
                                 "remaining_milli":p["remaining_milli"],"single_line_relief":p["single_line_relief"]} for p in pools]
        for p in pools:
            if p["status"]=="over-budget":
                add("review","capacity-excess",f"Review {p['pool']} allocations; declared cost exceeds capacity.",
                    pool=p["pool"],minimum_excess_milli=p["minimum_excess_milli"])
    for a in out["attribute_minima"]:
        add("review","attribute-minimum",f"Review {a['attribute']} minimum {a['minimum']} or alternative equipment; current declared stat is {a['points_short']} short.",**a)
    # Unknown observations do not masquerade as pass or absence.
    if profile is None: add("verify","profile-missing","Check current attributes and item effect requirements.")
    elif unknown: add("verify","requirements-unknown","Confirm unread or incomplete item effect requirements.",affected_items=unknown)
    if gear["set_counts"]["unknown_pieces"]:
        add("verify","set-membership-unknown","Confirm incomplete set or Grace memberships.",pieces=gear["set_counts"]["unknown_pieces"])
    if budget is None: add("verify","capacity-missing","Check separate Ninjutsu, Onmyo and Guardian Spirit capacities.")
    else:
        # A known absent secondary spirit is not an unknown capacity, nor
        # an instruction to unlock/equip one.
        for p in budget.evaluate(snapshot)["pools"]:
            if p["status"] in ("unknown","unavailable") and not (p["spirit_id"]["state"]=="observed" and p["spirit_id"]["value"] is None):
                add("verify","capacity-unknown",f"Verify {p['pool']} capacity and allocation costs.",pool=p["pool"])
    if stage is None or stage["status"]!="declared-stage-guidance":
        add("verify","stage-unknown",stage["next_action"] if stage else "Confirm current progression stage.")
    else:
        for i,priority in enumerate(stage["priorities"]):
            add("stage","stage-priority",priority,stage=stage["current"]["value"],priority=i+1)
        add("stage","stage-next-action",stage["next_action"],stage=stage["current"]["value"])
    # No readiness score: these checks are only part of a real build.
    return out


def brief_fixture():
    O=Observation.observed; M=Observation.missing
    snap,profile=synthetic_profile_demo()
    budget=LoadoutBudget(snap.before,(
        LoadoutPool(Pool.NINJUTSU,O(10000),Coverage.COMPLETE,()),
        LoadoutPool(Pool.ONMYO,O(8000),Coverage.COMPLETE,(Allocation("example-talisman",O(3500),O(3)),)),
        LoadoutPool(Pool.PRIMARY,O(15000),Coverage.PARTIAL,(Allocation("example-core",M(),O(1)),),O("example-spirit")),
        LoadoutPool(Pool.SECONDARY,M(),Coverage.UNAVAILABLE,(),O(None))))
    flags=tuple((s,O(True) if s==Stage.WISE else M()) for s in Stage)
    stage=Progression(snap.before,O(Stage.WISE),flags,tuple((s,M()) for s in Stage))
    return snap,profile,budget,stage

def brief_demo():
    return build_brief(*brief_fixture())
