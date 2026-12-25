"""Plan one Guardian Spirit's declared Soul Core attunements, not combat effects."""
from dataclasses import dataclass
from pathlib import Path
from inventory import (InventoryError, Observation, Coverage, _id, _text, _effects,
                       _check_obs, synthetic_demo)
from loadout_budget import (Pool, LoadoutBudget, LoadoutPool, Allocation,
                            _bounded_nonnegative, parse_manual_loadout)
from manual_inventory import _object, _enum, _observation, read_json_document
from temper_preview import _bool

SOURCE="https://www.gamecity.ne.jp/manual/t2wNiSht/steam/usa/4000.html"
MAX_CORES=256
MAX_NODES=50000

@dataclass(frozen=True)
class Core:
    instance_id: str
    model_id: Observation[str]
    purified: Observation[bool]
    eligible: Observation[bool]  # specific to selected spirit/menu
    cost_milli: Observation[int]  # attunement, never Anima ability cost
    effects: Observation[tuple[str,...]]

    def __post_init__(self):
        _id(self.instance_id)
        _check_obs(self.model_id,_id)
        _check_obs(self.purified,_bool)
        _check_obs(self.eligible,_bool)
        _check_obs(self.cost_milli,_bounded_nonnegative)
        _check_obs(self.effects,_effects)

    def to_dict(self):
        return {"instance_id":self.instance_id,**{k:getattr(self,k).to_dict()
                 for k in ("model_id","purified","eligible","cost_milli","effects")}}

@dataclass(frozen=True)
class CoreGoal:
    kind: str
    value: str

    def __post_init__(self):
        if self.kind=="model":
            _id(self.value)
        elif self.kind=="effect-text":
            _text(self.value)
        else:
            raise InventoryError("Unknown Soul Core goal")

    def met(self, core):
        if self.kind=="model":
            return core.model_id.known and core.model_id.value==self.value
        return core.effects.known and self.value in core.effects.value

    def to_dict(self):
        return {"kind":self.kind,"value":self.value}


def plan_cores(snapshot,budget,target,slot_limit,coverage,cores,goals,*,node_budget=MAX_NODES):
    """Known eligible declared candidates only. Other spirit remains untouched."""
    if not isinstance(budget,LoadoutBudget):
        raise InventoryError("Invalid attunement budget")
    budget.assert_bound_to(snapshot)
    if not isinstance(target,Pool) or not target.guardian:
        raise InventoryError("Select exactly one Guardian Spirit")
    if type(slot_limit) is not int or not 1<=slot_limit<=3:
        raise InventoryError("Declare observed 1–3 slot planning limit")
    if not isinstance(coverage,Coverage):
        raise InventoryError("Invalid Soul Core coverage")
    if not isinstance(cores,tuple) or len(cores)>MAX_CORES or any(not isinstance(c,Core) for c in cores):
        raise InventoryError("Invalid Soul Core collection")
    by_id={c.instance_id:c for c in cores}
    if len(by_id)!=len(cores):
        raise InventoryError("Duplicate Soul Core instance")
    if not isinstance(goals,tuple) or not 1<=len(goals)<=12 or any(not isinstance(g,CoreGoal) for g in goals):
        raise InventoryError("Declare 1–12 ordered Soul Core goals")
    if len(set(goals))!=len(goals):
        raise InventoryError("Duplicate Soul Core goal")
    if type(node_budget) is not int or not 1<=node_budget<=MAX_NODES:
        raise InventoryError("Invalid Soul Core search budget")
    pools={p.pool:p for p in budget.pools}
    p=pools[target]; other=pools[Pool.SECONDARY if target==Pool.PRIMARY else Pool.PRIMARY]
    result={"status":"withheld","reason":None,"target":target.value,"spirit_id":p.spirit_id.to_dict(),
            "capacity_milli":p.capacity_milli.value if p.capacity_milli.known else None,
            "slot_limit":slot_limit,"current":None,"candidate":None,"current_cost_milli":None,
            "proposed_cost_milli":None,"changed_placements":None,"protected_other":[],
            "goals":[],"excluded":[],"search_complete":False,"nodes_visited":0,
            "all_goals_estimated_met":False,"full_legality":"unknown","performed":False,
            "evidence":SOURCE,
            "scope":"Distinct-model combinations of supplied eligible purified cores; presence of goal text only; not active effects, rank, Anima or damage."}
    def withheld(reason):
        result["reason"]=reason
        return result
    if coverage!=Coverage.COMPLETE or p.coverage!=Coverage.COMPLETE:
        return withheld("core-or-target-coverage-incomplete")
    if not p.spirit_id.known or p.spirit_id.value is None or not p.capacity_milli.known:
        return withheld("target-spirit-or-capacity-unknown")
    if not other.spirit_id.known or (other.spirit_id.value is not None and other.coverage!=Coverage.COMPLETE):
        return withheld("other-spirit-allocation-unknown")
    if other.spirit_id.value==p.spirit_id.value:
        return withheld("spirit-identity-conflict")
    current=tuple(a.line_id for a in p.allocations)
    protected={a.line_id for a in other.allocations}
    result["protected_other"]=sorted(protected)
    if set(current)&protected or any(i not in by_id for i in (*current,*protected)):
        return withheld("assignment-conflict-or-unowned")
    if len(current)>slot_limit or any(not a.count.known or a.count.value!=1 for a in (*p.allocations,*other.allocations)):
        return withheld("assignment-count-unknown-or-conflicting")
    options=[]
    for c in cores:
        reason=None
        if c.instance_id in protected: reason="other-spirit-protected"
        elif not c.model_id.known: reason="model-unknown"
        elif not c.purified.known or not c.purified.value: reason="purification-not-confirmed"
        elif not c.eligible.known or not c.eligible.value: reason="eligibility-not-confirmed"
        elif not c.cost_milli.known: reason="attunement-cost-unknown"
        elif c.cost_milli.value>p.capacity_milli.value: reason="over-capacity"
        if reason is None: options.append(c)
        else: result["excluded"].append({"instance_id":c.instance_id,"reason":reason})
    selectable={c.instance_id:c for c in options}
    if any(i not in selectable for i in current):
        return withheld("current-core-not-confirmed")
    # Independent existing allocation lines must corroborate candidate costs.
    if any(not a.cost_milli.known or a.cost_milli.value!=selectable[a.line_id].cost_milli.value for a in p.allocations):
        return withheld("current-attunement-cost-conflict")
    present=tuple(selectable[i] for i in current)
    if len({c.model_id.value for c in present})!=len(present):
        return withheld("current-model-duplicates-outside-planner-constraint")
    capacity=p.capacity_milli.value
    current_cost=sum(c.cost_milli.value for c in present)
    if current_cost>capacity:
        return withheld("current-over-capacity")
    old=set(current)
    def score(selection,cost):
        ids={c.instance_id for c in selection}
        progress=tuple(any(g.met(c) for c in selection) for g in goals)
        changes=max(len(old-ids),len(ids-old))
        return progress,-changes,-cost
    # Candidate ordering helps find goal-rich combinations early, exact
    # enumeration of increasing indices avoids permutations.
    options.sort(key=lambda c:(tuple(not g.met(c) for g in goals),c.instance_id not in old,c.cost_milli.value,c.instance_id))
    best=present
    best_score=score(best,current_cost)
    best_cost=current_cost
    nodes=0
    truncated=False
    def dfs(start,selected,models,cost):
        nonlocal best,best_score,best_cost,nodes,truncated
        if nodes>=node_budget:
            truncated=True
            return
        nodes+=1
        value=score(selected,cost)
        if value>best_score:
            best,best_score,best_cost=selected,value,cost
        if len(selected)==slot_limit:
            return
        # A current goal-complete setup with zero changes cannot be beaten.
        if all(best_score[0]) and best_score[1]==0:
            return
        for i in range(start,len(options)):
            c=options[i]; model=c.model_id.value
            new_cost=cost+c.cost_milli.value
            if model in models or new_cost>capacity:
                continue
            dfs(i+1,selected+(c,),models|{model},new_cost)
            if truncated:
                return
    dfs(0,(),set(),0)
    candidate=tuple(c.instance_id for c in best)
    result.update(status="best-tested" if truncated else "declared-plan",current=list(current),
                  candidate=list(candidate),current_cost_milli=current_cost,proposed_cost_milli=best_cost,
                  changed_placements=-best_score[1],nodes_visited=nodes,search_complete=not truncated,
                  all_goals_estimated_met=all(best_score[0]),
                  goals=[{"goal":g.to_dict(),"current_estimated_met":any(g.met(c) for c in present),
                          "proposed_estimated_met":met} for g,met in zip(goals,best_score[0])])
    return result


def read_core_file(path:Path,snapshot):
    d=_object(read_json_document(path),("core_schema_version","loadout","target","slot_limit","coverage","cores","goals"))
    if type(d["core_schema_version"]) is not int or d["core_schema_version"]!=1:
        raise InventoryError("Unsupported core planner schema")
    if not isinstance(d["cores"],list) or len(d["cores"])>MAX_CORES or not isinstance(d["goals"],list) or not 1<=len(d["goals"])<=12:
        raise InventoryError("Invalid core or goal collection")
    def effect_list(v):
        if not isinstance(v,list):
            raise InventoryError("Expected effect text array")
        return tuple(v)
    cores=[]
    for c in d["cores"]:
        c=_object(c,("instance_id","model_id","purified","eligible","cost_milli","effects"))
        cores.append(Core(c["instance_id"],*(_observation(c[k]) for k in ("model_id","purified","eligible","cost_milli")),
                          _observation(c["effects"],effect_list)))
    goals=tuple(CoreGoal(**_object(g,("kind","value"))) for g in d["goals"])
    return plan_cores(snapshot,parse_manual_loadout(d["loadout"]),_enum(Pool,d["target"],"target"),
                      d["slot_limit"],_enum(Coverage,d["coverage"],"coverage"),tuple(cores),goals)


def example_cores():
    O=Observation.observed
    M=Observation.missing
    snap=synthetic_demo()
    def core(id,model,cost,effects):
        return Core(id,O(model),O(True),O(True),O(cost),O(effects))
    cores=(core("old","example-old",7000,("Example effect",)),
           core("strong","example-strong",9000,("Example ki effect",)),
           core("cheap","example-strong",6000,("Example ki effect",)),
           core("support","example-support",4000,("Example anima effect",)),
           core("reserved","example-rare",1000,("Example ki effect","Example anima effect")))
    budget=LoadoutBudget(snap.before,(
        LoadoutPool(Pool.NINJUTSU,M(),Coverage.UNAVAILABLE,()),
        LoadoutPool(Pool.ONMYO,M(),Coverage.UNAVAILABLE,()),
        LoadoutPool(Pool.PRIMARY,O(10000),Coverage.COMPLETE,(Allocation("old",O(7000),O(1)),),O("example-primary")),
        LoadoutPool(Pool.SECONDARY,O(10000),Coverage.COMPLETE,(Allocation("reserved",O(1000),O(1)),),O("example-secondary"))))
    goals=(CoreGoal("effect-text","Example ki effect"),CoreGoal("effect-text","Example anima effect"))
    return snap,budget,Pool.PRIMARY,2,Coverage.COMPLETE,cores,goals


def core_demo():
    return plan_cores(*example_cores())
