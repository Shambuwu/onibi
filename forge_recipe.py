"""Declared Forge recipe quote and reserve arithmetic; no invented RNG or crafting."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from inventory import (CaptureStamp, InventoryError, Kind, Observation, Snapshot, Source,
                       _check_obs, _id, _text, _effects, _nonnegative, synthetic_demo)
from manual_inventory import _object, _enum, _observation, read_json_document
from temper_preview import Resource, ResourceKind, _bool, _resources, _parse_resources, resource_affordability

SCHEMA_VERSION=1
MAX_ATTEMPTS=1000  # Defensive planning bound, not a game rule.
SOURCE="https://gamefaqs.gamespot.com/ps4/241160-nioh-2/faqs/78230/blacksmith"

def _attempts(value):
    _nonnegative(value)
    if not 1<=value<=MAX_ATTEMPTS:
        raise InventoryError("Forge requested count outside planning bound")

def _kind(value):
    if not isinstance(value,Kind):
        raise InventoryError("Invalid declared item kind")

def _rarities(value):
    _effects(value)
    if not value or len(set(value))!=len(value):
        raise InventoryError("Invalid or duplicate possible rarity list")

def _text_tuple(value):
    if type(value) is not list:
        raise InventoryError("Expected text list")
    return tuple(value)

def _resource_obs(obs):
    return {"state":obs.state.value,"value":[r.to_dict() for r in obs.value] if obs.known else None}

@dataclass(frozen=True)
class RecipeOutput:
    name: Observation[str]
    kind: Observation[Kind]
    possible_rarities: Observation[tuple[str,...]]
    intrinsic_set_id: Observation[str]
    shown_fixed_effects: Observation[tuple[str,...]]

    def __post_init__(self):
        _check_obs(self.name,_text)
        _check_obs(self.kind,_kind)
        _check_obs(self.possible_rarities,_rarities)
        _check_obs(self.intrinsic_set_id,lambda v:_id(v) if v is not None else None)
        _check_obs(self.shown_fixed_effects,_effects)

    def to_dict(self):
        return {key:getattr(self,key).to_dict() for key in ("name","kind","possible_rarities","intrinsic_set_id","shown_fixed_effects")}

def parse_output(value):
    d=_object(value,("name","kind","possible_rarities","intrinsic_set_id","shown_fixed_effects"))
    return RecipeOutput(_observation(d["name"]),_observation(d["kind"],lambda v:_enum(Kind,v,"item kind")),
                        _observation(d["possible_rarities"],_text_tuple),_observation(d["intrinsic_set_id"]),
                        _observation(d["shown_fixed_effects"],_text_tuple))

def reserve_budget(costs:Observation[tuple[Resource,...]], balances:tuple[Resource,...],
                   reserves:Observation[tuple[Resource,...]], count:int, repeat_quote:Observation[bool]):
    """Compare exact or lower-bound resource needs without assuming future quote."""
    _check_obs(costs,_resources)
    _resources(balances)
    _check_obs(reserves,_resources)
    _attempts(count)
    _check_obs(repeat_quote,_bool)
    cost_map={r.key:r.amount for r in costs.value} if costs.known else {}
    reserve_map={r.key:r.amount for r in reserves.value} if reserves.known else {}
    balance_map={r.key:r.amount for r in balances}
    can_repeat=count==1 or (repeat_quote.known and repeat_quote.value is True)
    def amount(mapping,key,coverage):
        obs=mapping.get(key)
        if obs is None:
            return 0 if coverage else None
        return obs.value if obs.known else None
    rows=[]
    for key in sorted(cost_map.keys()|reserve_map.keys(),key=lambda k:(k[0].value,k[1])):
        first=amount(cost_map,key,costs.known)
        reserve=amount(reserve_map,key,reserves.known)
        obs=balance_map.get(key,Observation.missing())
        available=obs.value if obs.known else None
        total=(first*count if can_repeat and first is not None else None)
        # Without a repeat quote, the first observed cost is at most a lower
        # bound if the requested sequence begins with that exact attempt.
        lower=(total if total is not None else first if first is not None else 0)+(reserve or 0)
        exact=total+reserve if total is not None and reserve is not None else None
        if available is not None and lower>available:
            status="insufficient"
        elif exact is not None and (exact==0 or available is not None and available>=exact):
            status="enough"
        else:
            status="unknown"
        rows.append({"kind":key[0].value,"id":key[1],"per_attempt":first,"batch_cost":total,
                     "reserve":reserve,"required_lower":lower,"required_exact":exact,"available":available,
                     "minimum_deficit":max(0,lower-available) if available is not None else None,
                     "status":status})
    flags={r["status"] for r in rows}
    return {"status":"insufficient" if "insufficient" in flags else
            "affordable-with-declared-reserves" if costs.known and reserves.known and can_repeat and flags<={"enough"}
            else "unknown",
            "quote_scope":"single-attempt" if count==1 else "declared-repeat-quote" if can_repeat else "first-attempt-only",
            "rows":rows}

@dataclass(frozen=True)
class ForgePreview:
    stamp:CaptureStamp
    recipe_id:str
    variant_id:str
    unlocked:Observation[bool]
    menu_shown:Observation[bool]
    selection_confirmed:Observation[bool]
    output:Observation[RecipeOutput]
    count:int
    repeat_quote:Observation[bool]
    balances:tuple[Resource,...]
    costs:Observation[tuple[Resource,...]]
    reserves:Observation[tuple[Resource,...]]

    def __post_init__(self):
        if not isinstance(self.stamp,CaptureStamp):
            raise InventoryError("Invalid Forge capture identity")
        _id(self.recipe_id)
        _id(self.variant_id)
        for obs in (self.unlocked,self.menu_shown,self.selection_confirmed,self.repeat_quote):
            _check_obs(obs,_bool)
        def output_check(value):
            if not isinstance(value,RecipeOutput):
                raise InventoryError("Invalid recipe output observation")
        _check_obs(self.output,output_check)
        _attempts(self.count)
        _resources(self.balances)
        _check_obs(self.costs,_resources)
        _check_obs(self.reserves,_resources)

    def to_dict(self):
        return {"forge_schema_version":SCHEMA_VERSION,"source":self.stamp.source.value,
                "session":self.stamp.session,"character":self.stamp.character,"revision":self.stamp.revision,
                "build_sha256":self.stamp.build_sha256,"recipe_id":self.recipe_id,"variant_id":self.variant_id,
                "unlocked":self.unlocked.to_dict(),"menu_shown":self.menu_shown.to_dict(),
                "selection_confirmed":self.selection_confirmed.to_dict(),"count":self.count,
                "repeat_quote":self.repeat_quote.to_dict(),
                "output":{"state":self.output.state.value,"value":self.output.value.to_dict() if self.output.known else None},
                "balances":[r.to_dict() for r in self.balances],
                "costs":_resource_obs(self.costs),"reserves":_resource_obs(self.reserves)}

    def evaluate(self,snapshot:Snapshot):
        if not isinstance(snapshot,Snapshot) or self.stamp!=snapshot.before or self.stamp!=snapshot.after:
            raise InventoryError("Forge identity or revision does not match inventory")
        result={"source":self.stamp.source.value,"recipe_id":self.recipe_id,"variant_id":self.variant_id,
                "status":"withheld","reason":None,"availability":"unknown","output":None,"count":self.count,
                "single_attempt":{"status":"unknown","costs":[]},"batch":{"status":"unknown","quote_scope":"unknown","rows":[]},
                "roll_probability":None,"expected_attempts":None,"recommendation":None,"full_legality":"unknown",
                "verified_game_build":None,"evidence":SOURCE,
                "scope":"Declared preview and reserve arithmetic. No confirmed item roll, actual craft or guarantee of availability."}
        if not snapshot.ready_for_comparison:
            result["reason"]="inventory_not_complete"
            return result
        result["availability"]=("reported-unlocked" if self.unlocked.value else "reported-locked") if self.unlocked.known else "unknown"
        if not self.menu_shown.known or not self.menu_shown.value or not self.selection_confirmed.known or not self.selection_confirmed.value:
            result["reason"]="menu-or-selection-unconfirmed"
            return result
        # Display explicitly selected quote independently of access status.
        state,rows=resource_affordability(self.costs,{r.key:r.amount for r in self.balances})
        result["single_attempt"]={"status":state,"costs":rows}
        result["batch"]=reserve_budget(self.costs,self.balances,self.reserves,self.count,self.repeat_quote)
        result["output"]=self.output.value.to_dict() if self.output.known else None
        result["status"]="declared-preview"
        return result

def manual_template(snapshot:Snapshot,recipe_id:str,variant_id:str):
    if snapshot.before.source!=Source.MANUAL:
        raise InventoryError("Forge template requires manual inventory")
    M=Observation.missing
    return ForgePreview(snapshot.before,recipe_id,variant_id,M(),M(),M(),M(),1,M(),(),M(),M())

def parse_manual_forge(value):
    d=_object(value,("forge_schema_version","source","session","character","revision","build_sha256",
                     "recipe_id","variant_id","unlocked","menu_shown","selection_confirmed","output","count",
                     "repeat_quote","balances","costs","reserves"))
    if type(d["forge_schema_version"]) is not int or d["forge_schema_version"]!=SCHEMA_VERSION or d["source"]!=Source.MANUAL.value:
        raise InventoryError("Forge import requires supported manual schema")
    stamp=CaptureStamp(Source.MANUAL,d["session"],d["character"],d["revision"],d["build_sha256"])
    return ForgePreview(stamp,d["recipe_id"],d["variant_id"],_observation(d["unlocked"]),_observation(d["menu_shown"]),
                        _observation(d["selection_confirmed"]),_observation(d["output"],parse_output),d["count"],
                        _observation(d["repeat_quote"]),_parse_resources(d["balances"]),
                        _observation(d["costs"],_parse_resources),_observation(d["reserves"],_parse_resources))

def read_forge_file(path:Path):
    return parse_manual_forge(read_json_document(path))

def example_forge():
    O=Observation.observed
    snap=synthetic_demo()
    def gold(n):
        return Resource(ResourceKind.CURRENCY,"gold",O(n))
    def material(n):
        return Resource(ResourceKind.MATERIAL,"example-material",O(n))
    preview=ForgePreview(snap.before,"example-recipe","example-material-variant",O(True),O(True),O(True),
                        O(RecipeOutput(O("Example weapon"),O(Kind.MELEE),O(("Example rarity A","Example rarity B")),O(None),Observation.missing())),
                        3,O(True),(gold(2000),material(6)),O((gold(500),material(2))),O((gold(700),material(1))))
    return snap,preview

def forge_demo():
    snap,preview=example_forge()
    return preview.evaluate(snap)
