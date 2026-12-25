"""Bounded selection of independent declared Soul Match previews."""
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path
from inventory import InventoryError, Observation, Snapshot, _id, _text, _nonnegative
from manual_inventory import _object, _observation, read_json_document
from soul_batch import check_batch, example_batch
from soul_match import SoulMatch, parse_manual_soul
from temper_preview import _resources, _parse_resources, _check_obs, _bool

MAX_GOALS = 12
MAX_CANDIDATES = 32
MAX_NODES = 20000


@dataclass(frozen=True)
class UpgradeGoal:
    base_id: str
    minimum_level: int | None
    minimum_plus: int | None
    required_effects: tuple[str, ...] = ()

    def __post_init__(self):
        _id(self.base_id)
        for n in (self.minimum_level, self.minimum_plus):
            if n is not None:
                _nonnegative(n)
        if not isinstance(self.required_effects, tuple) or len(self.required_effects)>32:
            raise InventoryError("Invalid required effects")
        for effect in self.required_effects:
            _text(effect)
        if self.minimum_level is None and self.minimum_plus is None and not self.required_effects:
            raise InventoryError("Goal needs a level, plus or required effect")

    def met(self, item):
        checks=[]
        for field, minimum in ((item.level,self.minimum_level),(item.plus_value,self.minimum_plus)):
            if minimum is not None:
                checks.append(field.value>=minimum if field.known else None)
        if self.required_effects:
            checks.append(not (Counter(self.required_effects)-Counter(item.effects.value)) if item.effects.known else None)
        return False if False in checks else None if None in checks else True

    def to_dict(self):
        return {"base_id":self.base_id,"minimum_level":self.minimum_level,
                "minimum_plus":self.minimum_plus,"required_effects":list(self.required_effects)}


def select_upgrades(snapshot, goals, candidates, balances, reserves, stable_quotes, *, node_budget=MAX_NODES):
    """Priority-ordered goal satisfaction, not DPS, exact prices or crafting.

    A goal contributes one only if the existing item or its exact declared
    projected preview meets all goal fields. Unknowns are not guessed.
    Candidate order breaks equally scoring outcomes. No implicit exchange
    rate or summed heterogeneous resources is used as a tie-break.
    """
    if not isinstance(snapshot,Snapshot):
        raise InventoryError("Invalid upgrade snapshot")
    if not isinstance(goals,tuple) or not 1<=len(goals)<=MAX_GOALS or any(not isinstance(g,UpgradeGoal) for g in goals):
        raise InventoryError("Declare 1–12 ordered upgrade goals")
    protected={g.base_id for g in goals}
    if len(protected)!=len(goals):
        raise InventoryError("Duplicate goal base")
    if not isinstance(candidates,tuple) or len(candidates)>MAX_CANDIDATES or any(not isinstance(c,SoulMatch) for c in candidates):
        raise InventoryError("Declare at most 32 Soul Match candidates")
    if type(node_budget) is not int or not 1<=node_budget<=MAX_NODES:
        raise InventoryError("Invalid planner node budget")
    _resources(balances)
    _check_obs(reserves,_resources)
    _check_obs(stable_quotes,_bool)
    # Reject stale candidates even if no selection is needed.
    for c in candidates:
        if c.stamp!=snapshot.before or c.stamp!=snapshot.after:
            raise InventoryError("Stale Soul Match candidate")
    owned={i.instance_id:i for i in snapshot.items}
    ready=snapshot.ready_for_comparison
    initial=tuple(g.met(owned[g.base_id]) if ready and g.base_id in owned else None for g in goals)
    info=[{"goal":g.to_dict(),"current_goal_met":v,"selected_candidate_index":None,"estimated_met":v is True} for g,v in zip(goals,initial)]
    report={"status":"withheld","reason":None,"goals":info,"selected_indices":[],
            "candidates":[],"search_complete":False,"nodes_visited":0,"all_goals_estimated_met":False,
            "batch":None,"scope":"declared previews only; ordered goal priority, first candidate breaks ties",
            "quote_scope":"declared-stable-quotes" if stable_quotes.known and stable_quotes.value else "at-most-one-action",
            "full_legality":"unknown","performed":False,
            "caution":"Recheck current menu prices and item effects before each upgrade. Donors may be permanently consumed."}
    if not ready:
        report["reason"]="inventory-not-complete"
        return report
    if not reserves.known:
        report["reason"]="reserve-not-observed"
        return report
    by_id={g.base_id:i for i,g in enumerate(goals)}
    capacity={r.key:r.amount.value for r in balances if r.amount.known}
    for r in reserves.value:
        # Even with no extra action, do not claim a positive budget under
        # an unknown or insufficient declared reserve.
        if not r.amount.known or (r.amount.value>0 and (r.key not in capacity or capacity[r.key]<r.amount.value)):
            report["reason"]="reserve-not-confirmed-affordable"
            return report
        if r.key in capacity:
            capacity[r.key]-=r.amount.value
    options=[[] for _ in goals]
    for index,c in enumerate(candidates):
        reason=None
        i=by_id.get(c.base_id)
        if i is None:
            reason="not-a-declared-target"
        elif initial[i] is True:
            reason="goal-already-met"
        elif initial[i] is None:
            reason="current-goal-unverified"
        elif c.material_id in protected:
            reason="donor-is-protected-goal"
        elif not c.projected.known or goals[i].met(c.projected.value) is not True:
            reason="projected-goal-not-confirmed"
        else:
            checked=check_batch(snapshot,(c,),balances,reserves,stable_quotes)
            if checked["status"]!="declared-budget-fits":
                reason="individual-"+checked["status"]
            else:
                cost={r.key:r.amount.value for r in c.costs.value if r.amount.value>0}
                options[i].append((index,c.material_id,cost))
        report["candidates"].append({"index":index,"base_id":c.base_id,"material_id":c.material_id,
                                     "status":"eligible-declared" if reason is None else "excluded","reason":reason})
    # Initial goal state stays present in every candidate plan. The
    # search never consumes a declared target, even one not chosen.
    base_score=tuple(x is True for x in initial)
    best_score=base_score
    best=()
    nodes=0
    truncated=False
    limit=len(goals) if stable_quotes.known and stable_quotes.value else 1

    def dfs(i, score, chosen, donors, spent):
        nonlocal best_score,best,nodes,truncated
        if nodes>=node_budget:
            truncated=True
            return
        nodes+=1
        provisional=score+base_score[i:]
        if provisional>best_score:
            best_score,best=provisional,chosen
        if all(best_score) or i==len(goals):
            return
        # Upper bound assumes every remaining goal succeeds.
        if score+(True,)*(len(goals)-i)<=best_score:
            return
        if not base_score[i] and len(chosen)<limit:
            for index,donor,cost in options[i]:
                if donor in donors or any(spent.get(k,0)+v>capacity.get(k,0) for k,v in cost.items()):
                    continue
                new=dict(spent)
                for k,v in cost.items():
                    new[k]=new.get(k,0)+v
                dfs(i+1,score+(True,),chosen+(index,),donors|{donor},new)
                if truncated or all(best_score):
                    return
        dfs(i+1,score+(base_score[i],),chosen,donors,spent)

    dfs(0,(),(),set(),{})
    if best:
        batch=check_batch(snapshot,tuple(candidates[j] for j in best),balances,reserves,stable_quotes)
        if batch["status"]!="declared-budget-fits":
            raise InventoryError("Planner and batch validator disagree")
        report["batch"]=batch
    selected={candidates[j].base_id:j for j in best}
    for i,entry in enumerate(info):
        entry["selected_candidate_index"]=selected.get(goals[i].base_id)
        entry["estimated_met"]=best_score[i]
    report.update(status="best-tested" if truncated else "declared-plan",
                  selected_indices=list(best),search_complete=not truncated,
                  nodes_visited=nodes,all_goals_estimated_met=all(best_score))
    return report


def read_planner_file(path:Path,snapshot):
    d=_object(read_json_document(path),("planner_schema_version","goals","candidates","balances","reserves","stable_quotes"))
    if type(d["planner_schema_version"]) is not int or d["planner_schema_version"]!=1:
        raise InventoryError("Unsupported upgrade planner schema")
    if not isinstance(d["goals"],list) or not 1<=len(d["goals"])<=MAX_GOALS:
        raise InventoryError("Invalid goal list")
    goals=[]
    for g in d["goals"]:
        g=_object(g,("base_id","minimum_level","minimum_plus","required_effects"))
        if not isinstance(g["required_effects"],list):
            raise InventoryError("Invalid required effect list")
        goals.append(UpgradeGoal(g["base_id"],g["minimum_level"],g["minimum_plus"],tuple(g["required_effects"])))
    if not isinstance(d["candidates"],list) or len(d["candidates"])>MAX_CANDIDATES:
        raise InventoryError("Invalid candidate list")
    return select_upgrades(snapshot,tuple(goals),tuple(parse_manual_soul(c) for c in d["candidates"]),
                           _parse_resources(d["balances"]),_observation(d["reserves"],_parse_resources),
                           _observation(d["stable_quotes"]))


def example_plan():
    O=Observation.observed
    snap,actions,balances,reserves,stable=example_batch()
    first,second=actions
    # The first listed option is individually affordable, but too expensive
    # with the second goal. An alternative distinct donor frees the budget.
    donor=replace(snap.items[1],instance_id="less-costly-donor")
    snap=replace(snap,items=snap.items+(donor,))
    cheaper=replace(first,material_id=donor.instance_id,costs=O((replace(first.costs.value[0],amount=O(1000)),)))
    goals=(UpgradeGoal(first.base_id,15,2,("Example retained effect",)),
           UpgradeGoal(second.base_id,15,2,("Example retained effect",)))
    return snap,goals,(first,cheaper,second),balances,reserves,stable


def planner_demo():
    return select_upgrades(*example_plan())
