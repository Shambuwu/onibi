"""Compare an explicitly observed shrine Soul Fusion preview; never perform fusion."""
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from inventory import (InventoryError, Observation, Coverage, _id, _text, _effects, _check_obs)
from loadout_budget import LoadoutBudget, _bounded_nonnegative, parse_manual_loadout
from core_planner import MAX_CORES, example_cores
from manual_inventory import _object, _observation, _effect_list, _enum, read_json_document
from temper_preview import _bool

SOURCE = "https://www.gamecity.ne.jp/nioh2/info_191031.html"
FIELDS = ("model_id","purified","locked","rank","level","rarity","effects")

@dataclass(frozen=True)
class FusionCore:
    instance_id: str
    model_id: Observation[str]
    purified: Observation[bool]
    locked: Observation[bool]
    rank: Observation[int]
    level: Observation[int]
    rarity: Observation[str]
    effects: Observation[tuple[str,...]]

    def __post_init__(self):
        _id(self.instance_id)
        for key,check in zip(FIELDS,(_id,_bool,_bool,_bounded_nonnegative,_bounded_nonnegative,_text,_effects)):
            _check_obs(getattr(self,key),check)

    def to_dict(self):
        return {"instance_id":self.instance_id,**{k:getattr(self,k).to_dict() for k in FIELDS}}


@dataclass(frozen=True)
class FusionQuote:
    base_id: str
    donor_id: str
    menu_visible: Observation[bool]
    compatible: Observation[bool]
    selection_confirmed: Observation[bool]
    donor_consumed: Observation[bool]
    projected: FusionCore

    def __post_init__(self):
        _id(self.base_id); _id(self.donor_id)
        if self.base_id==self.donor_id:
            raise InventoryError("Fusion requires distinct owned cores")
        for field in ("menu_visible","compatible","selection_confirmed","donor_consumed"):
            _check_obs(getattr(self,field),_bool)
        if not isinstance(self.projected,FusionCore) or self.projected.instance_id!=self.base_id:
            raise InventoryError("Projected core must refer to the selected base")


def compare_fusion(snapshot,budget,coverage,cores,quote):
    if not isinstance(budget,LoadoutBudget) or not isinstance(quote,FusionQuote):
        raise InventoryError("Invalid fusion context")
    budget.assert_bound_to(snapshot)
    if not isinstance(coverage,Coverage) or not isinstance(cores,tuple) or len(cores)>MAX_CORES or any(not isinstance(c,FusionCore) for c in cores):
        raise InventoryError("Invalid core collection")
    by_id={c.instance_id:c for c in cores}
    if len(by_id)!=len(cores):
        raise InventoryError("Duplicate Soul Core instance")
    out={"status":"withheld","reasons":[],"base_id":quote.base_id,"donor_id":quote.donor_id,
         "protected_attuned":[],"same_model":None,"numeric_changes":{},"rarity_change":None,
         "effect_changes":None,"performed":False,"full_legality":"unknown","evidence":SOURCE,
         "scope":"Declared shrine menu projection only; not predicted rank formula, inheritance probability or actual action."}
    reasons=out["reasons"]
    if coverage!=Coverage.COMPLETE:
        reasons.append("core-coverage-incomplete")
    attuned=[]
    spirits=set()
    for p in budget.pools:
        if not p.pool.guardian:
            continue
        if not p.spirit_id.known or (p.spirit_id.value is not None and p.coverage!=Coverage.COMPLETE):
            reasons.append("attunement-unknown")
        if p.spirit_id.known and p.spirit_id.value is not None:
            if p.spirit_id.value in spirits: reasons.append("spirit-identity-conflict")
            spirits.add(p.spirit_id.value)
        for a in p.allocations:
            if not a.count.known or a.count.value!=1:
                reasons.append("attunement-count-unknown")
            attuned.append(a.line_id)
    if len(set(attuned))!=len(attuned) or any(i not in by_id for i in attuned):
        reasons.append("attunement-conflict-or-unowned")
    out["protected_attuned"]=sorted(set(attuned))
    base,donor=by_id.get(quote.base_id),by_id.get(quote.donor_id)
    if base is None or donor is None:
        reasons.append("selected-core-not-owned")
        return out
    for role,core in (("base",base),("donor",donor)):
        if core.instance_id in attuned: reasons.append(role+"-attuned-protected")
        if not core.locked.known or core.locked.value: reasons.append(role+"-lock-protected")
        if not core.purified.known or not core.purified.value: reasons.append(role+"-purification-not-confirmed")
        if not core.model_id.known: reasons.append(role+"-model-unknown")
    if base.model_id.known and donor.model_id.known:
        out["same_model"]=base.model_id.value==donor.model_id.value
    # Different models (e.g. special materials) require the same explicit menu
    # evidence as ordinary donors. No inferred compatibility from a model name.
    for field in ("menu_visible","compatible","selection_confirmed","donor_consumed"):
        obs=getattr(quote,field)
        if not obs.known or not obs.value: reasons.append(field.replace("_","-")+"-not-confirmed")
    projected=quote.projected
    if not projected.model_id.known or not base.model_id.known or projected.model_id.value!=base.model_id.value:
        reasons.append("projected-model-not-confirmed")
    if not projected.purified.known or not projected.purified.value:
        reasons.append("projected-purification-not-confirmed")
    for field in ("rank","level"):
        before,after=getattr(base,field),getattr(projected,field)
        if before.known and after.known:
            out["numeric_changes"][field]={"before":before.value,"after":after.value,"delta":after.value-before.value}
        else:
            out["numeric_changes"][field]=None
            reasons.append("projected-"+field+"-unknown")
    if base.rarity.known and projected.rarity.known:
        out["rarity_change"]={"before":base.rarity.value,"after":projected.rarity.value}
    else: reasons.append("projected-rarity-unknown")
    if base.effects.known and projected.effects.known:
        before,after=Counter(base.effects.value),Counter(projected.effects.value)
        out["effect_changes"]={"removed":list((before-after).elements()),"added":list((after-before).elements())}
    else: reasons.append("projected-effects-unknown")
    if not reasons:
        out["status"]="observed-preview"
    return out


def _core(value):
    d=_object(value,("instance_id",*FIELDS))
    return FusionCore(d["instance_id"],*(_observation(d[k],_effect_list if k=="effects" else lambda x:x) for k in FIELDS))


def read_fusion_file(path:Path,snapshot):
    d=_object(read_json_document(path),("fusion_schema_version","loadout","coverage","cores","quote"))
    if type(d["fusion_schema_version"]) is not int or d["fusion_schema_version"]!=1:
        raise InventoryError("Unsupported fusion schema")
    if not isinstance(d["cores"],list) or len(d["cores"])>MAX_CORES:
        raise InventoryError("Invalid Soul Core collection")
    q=_object(d["quote"],("base_id","donor_id","menu_visible","compatible","selection_confirmed","donor_consumed","projected"))
    quote=FusionQuote(q["base_id"],q["donor_id"],*(_observation(q[k]) for k in ("menu_visible","compatible","selection_confirmed","donor_consumed")),_core(q["projected"]))
    return compare_fusion(snapshot,parse_manual_loadout(d["loadout"]),_enum(Coverage,d["coverage"],"core coverage"),tuple(_core(c) for c in d["cores"]),quote)


def example_fusion():
    O=Observation.observed
    snap,budget,_,_,coverage,source,_=example_cores()
    cores=tuple(FusionCore(c.instance_id,c.model_id,c.purified,O(False),O(2),O(80),O("example-rare"),c.effects) for c in source)
    base=next(c for c in cores if c.instance_id=="strong")
    projected=FusionCore(base.instance_id,base.model_id,O(True),O(False),O(4),O(80),base.rarity,O(("Example ki effect","Example inherited effect")))
    return snap,budget,coverage,cores,FusionQuote("strong","cheap",O(True),O(True),O(True),O(True),projected)


def fusion_demo():
    return compare_fusion(*example_fusion())
