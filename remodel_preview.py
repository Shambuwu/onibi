"""Declared Remodel menu comparison; no scaling formula or game side effects."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path

from inventory import (Attribute, CaptureStamp, InventoryError, Item, Kind, Observation, Slot, Snapshot,
                       Source, StatRequirement, _check_obs, _id, _text, synthetic_demo)
from manual_inventory import _object, _enum, _observation, _item, read_json_document
from character_profile import CharacterProfile, declared_effect_check
from temper_preview import Resource, ResourceKind, _bool, _amount, _resources, _parse_resources, resource_affordability

SCHEMA_VERSION=1
SOURCE="https://gamefaqs.gamespot.com/ps4/241160-nioh-2/faqs/78230/blacksmith"

class RemodelKind(StrEnum):
    WEAPON="weapon"
    ARMOR="armor"

def _mode(v):
    if not isinstance(v,RemodelKind):
        raise InventoryError("Invalid Remodel category")

def _attribute(v):
    if v is not None and not isinstance(v,Attribute):
        raise InventoryError("Invalid Transform attribute")

def _scaling(v):
    if not isinstance(v,tuple) or len(v)>len(Attribute):
        raise InventoryError("Invalid scaling list")
    seen=set()
    for pair in v:
        if not isinstance(pair,tuple) or len(pair)!=2:
            raise InventoryError("Invalid displayed scaling entry")
        attr,grade=pair
        if not isinstance(attr,Attribute) or attr in seen:
            raise InventoryError("Invalid or duplicate scaling attribute")
        seen.add(attr)
        _check_obs(grade,_text)

@dataclass(frozen=True)
class Display:
    # Exact observed grades, never mapped to assumed numeric coefficients.
    scaling: Observation[tuple[tuple[Attribute,Observation[str]],...]]
    transform: Observation[Attribute]
    attack: Observation[int]
    defense: Observation[int]

    def __post_init__(self):
        _check_obs(self.scaling,_scaling)
        _check_obs(self.transform,_attribute)
        _check_obs(self.attack,_amount)
        _check_obs(self.defense,_amount)

    def to_dict(self):
        return {"scaling":{"state":self.scaling.state.value,
                           "value":{a.value:o.to_dict() for a,o in self.scaling.value} if self.scaling.known else None},
                "transform":self.transform.to_dict(),"attack":self.attack.to_dict(),"defense":self.defense.to_dict()}

def parse_display(value):
    d=_object(value,("scaling","transform","attack","defense"))
    def parse_scaling(raw):
        if type(raw) is not dict or len(raw)>len(Attribute):
            raise InventoryError("Invalid displayed scaling")
        return tuple(sorted(((_enum(Attribute,a,"attribute"),_observation(o)) for a,o in raw.items()),key=lambda x:x[0].value))
    return Display(_observation(d["scaling"],parse_scaling),_observation(d["transform"],lambda v:_enum(Attribute,v,"transform") if v is not None else None),
                   _observation(d["attack"]),_observation(d["defense"]))

def _display(v):
    if not isinstance(v,Display):
        raise InventoryError("Invalid display observation")

def _projected(v):
    if not isinstance(v,Item):
        raise InventoryError("Invalid projected Item")

def _numeric_delta(before,after,comparable=True):
    return {"before":before.to_dict(),"after":after.to_dict(),
            "delta":after.value-before.value if comparable and before.known and after.known else None}

def _resource_obs(o):
    return {"state":o.state.value,"value":[r.to_dict() for r in o.value] if o.known else None}

def _scaling_changes(before,after):
    if not before.known or not after.known:
        return None
    b,a=dict(before.value),dict(after.value)
    rows=[]
    for attr in sorted(set(b)|set(a),key=lambda x:x.value):
        # A complete observed scaling list can establish absence of a scaling
        # attribute, versus missing data for a present grade.
        x=b.get(attr,Observation.observed(None))
        y=a.get(attr,Observation.observed(None))
        rows.append({"attribute":attr.value,"before":x.to_dict(),"after":y.to_dict(),
                     "status":"unknown" if not x.known or not y.known else "unchanged" if x.value==y.value else "changed"})
    return rows

@dataclass(frozen=True)
class RemodelPreview:
    stamp:CaptureStamp
    target_id:str
    option_id:str
    mode:Observation[RemodelKind]
    menu_shown:Observation[bool]
    selection_confirmed:Observation[bool]
    equal_stat_context:Observation[bool]
    before:Observation[Display]
    after:Observation[Display]
    projected:Observation[Item]
    balances:tuple[Resource,...]
    costs:Observation[tuple[Resource,...]]

    def __post_init__(self):
        if not isinstance(self.stamp,CaptureStamp):
            raise InventoryError("Invalid Remodel capture identity")
        _id(self.target_id);_id(self.option_id)
        _check_obs(self.mode,_mode)
        for o in (self.menu_shown,self.selection_confirmed,self.equal_stat_context):
            _check_obs(o,_bool)
        _check_obs(self.before,_display);_check_obs(self.after,_display)
        _check_obs(self.projected,_projected)
        if self.projected.known and self.projected.value.instance_id!=self.target_id:
            raise InventoryError("Projected display must refer to the selected owned item")
        _resources(self.balances)
        _check_obs(self.costs,_resources)

    def to_dict(self):
        def display(o):
            return {"state":o.state.value,"value":o.value.to_dict() if o.known else None}
        return {"remodel_schema_version":SCHEMA_VERSION,"source":self.stamp.source.value,
                "session":self.stamp.session,"character":self.stamp.character,"revision":self.stamp.revision,
                "build_sha256":self.stamp.build_sha256,"target_id":self.target_id,"option_id":self.option_id,
                "mode":self.mode.to_dict(),"menu_shown":self.menu_shown.to_dict(),
                "selection_confirmed":self.selection_confirmed.to_dict(),"equal_stat_context":self.equal_stat_context.to_dict(),
                "before":display(self.before),"after":display(self.after),"projected":display(self.projected),
                "balances":[r.to_dict() for r in self.balances],"costs":_resource_obs(self.costs)}

    def evaluate(self,snapshot:Snapshot,profile:CharacterProfile|None=None):
        if not isinstance(snapshot,Snapshot) or self.stamp!=snapshot.before or self.stamp!=snapshot.after:
            raise InventoryError("Remodel identity or revision does not match inventory")
        if profile is not None:
            if not isinstance(profile,CharacterProfile):
                raise InventoryError("Invalid character profile")
            profile.assert_bound_to(snapshot)
        result={"source":self.stamp.source.value,"target_id":self.target_id,"option_id":self.option_id,
                "mode":self.mode.to_dict(),"status":"withheld","reason":None,"profile_status":"matched" if profile else "not-supplied",
                "comparable_display_stats":False,"affordability":"unknown","costs":[],"scaling":None,
                "transform":None,"attack":None,"defense":None,"weight_milli":None,"requirements":None,
                "effects":None,"review_flags":[],"recommendation":None,"full_legality":"unknown","verified_game_build":None,
                "evidence":SOURCE,"scope":"Declared preview only. Not a scaling formula, damage forecast, or guarantee of effect activation."}
        if not snapshot.ready_for_comparison:
            result["reason"]="inventory_not_complete";return result
        target=next((i for i in snapshot.items if i.instance_id==self.target_id),None)
        if target is None:
            result["reason"]="instance_not_owned";return result
        if not target.kind.known or not self.mode.known:
            result["reason"]="item-kind-or-mode-unknown";return result
        kind=target.kind.value
        correct=(kind in (Kind.MELEE,Kind.RANGED) if self.mode.value is RemodelKind.WEAPON else
                 kind in (Kind.HEAD,Kind.TORSO,Kind.ARMS,Kind.LEGS,Kind.FEET))
        if not correct:
            result["reason"]="item-category-mismatch";return result
        if not target.locked.known or target.locked.value:
            result["reason"]="unknown-lock" if not target.locked.known else "locked-target";return result
        if not self.menu_shown.known or not self.menu_shown.value or not self.selection_confirmed.known or not self.selection_confirmed.value:
            result["reason"]="menu-or-selection-unconfirmed";return result
        if self.projected.known and self.projected.value.kind.known and self.projected.value.kind.value!=kind:
            result["reason"]="projected-kind-conflict";return result
        result["affordability"],result["costs"]=resource_affordability(self.costs,{r.key:r.amount for r in self.balances})
        result["status"]="declared-preview"
        flags=[]
        comparable=bool(profile is not None and self.equal_stat_context.known and self.equal_stat_context.value and
                        self.projected.known and self.projected.value.kind.known)
        result["comparable_display_stats"]=comparable
        if self.before.known and self.after.known:
            b,a=self.before.value,self.after.value
            if self.mode.value is RemodelKind.WEAPON:
                result["scaling"]=_scaling_changes(b.scaling,a.scaling)
                result["transform"]={"before":b.transform.to_dict(),"after":a.transform.to_dict(),
                                     "status":"unknown" if not b.transform.known or not a.transform.known else "unchanged" if b.transform.value==a.transform.value else "changed"}
                result["attack"]=_numeric_delta(b.attack,a.attack,comparable)
                if result["transform"]["status"]=="changed":
                    flags.append("transform-display-changed")
                if result["scaling"] is None or any(r["status"]=="unknown" for r in result["scaling"]):
                    flags.append("scaling-incomplete")
            else:
                result["defense"]=_numeric_delta(b.defense,a.defense,comparable)
            if not comparable:
                flags.append("stat-context-unconfirmed")
        else:
            flags.append("display-observations-incomplete")
        if self.projected.known:
            after=self.projected.value
            result["weight_milli"]=_numeric_delta(target.weight_milli,after.weight_milli)
            if target.effects.known and after.effects.known:
                prev,post=Counter(target.effects.value),Counter(after.effects.value)
                removed=list((prev-post).elements());added=list((post-prev).elements())
                result["effects"]={"removed":removed,"added":added}
                if removed or added:
                    flags.append("effect-text-changed")
            else:
                flags.append("effect-text-unknown")
            if profile:
                result["requirements"]={"before":declared_effect_check(target,profile),
                                        "after":declared_effect_check(after,profile)}
                if result["requirements"]["after"]["status"]=="below-minimum":
                    flags.append("projected-effect-requirement-unmet")
            else:
                result["requirements"]={"before":target.to_dict()["effect_requirements"],
                                        "after":after.to_dict()["effect_requirements"],"status":"profile-not-supplied"}
            # No assumed preservation of other base fields.
            for field in ("name","kind","level","plus_value","rarity","familiarity","intrinsic_set_id","assigned_grace_id","locked"):
                b,a=getattr(target,field),getattr(after,field)
                if not b.known or not a.known:
                    flags.append("unknown-"+field)
                elif b.value!=a.value:
                    flags.append("changed-"+field)
        else:
            flags.append("projected-item-unknown")
            result["status"]="partial-preview"
        result["review_flags"]=flags
        return result

def manual_template(snapshot:Snapshot,target_id:str,option_id:str):
    if snapshot.before.source!=Source.MANUAL:
        raise InventoryError("Remodel template requires manual inventory")
    M=Observation.missing
    return RemodelPreview(snapshot.before,target_id,option_id,M(),M(),M(),M(),M(),M(),M(),(),M())

def parse_manual_remodel(value):
    d=_object(value,("remodel_schema_version","source","session","character","revision","build_sha256","target_id","option_id",
                     "mode","menu_shown","selection_confirmed","equal_stat_context","before","after","projected","balances","costs"))
    if type(d["remodel_schema_version"]) is not int or d["remodel_schema_version"]!=SCHEMA_VERSION or d["source"]!=Source.MANUAL.value:
        raise InventoryError("Remodel import requires supported manual schema")
    stamp=CaptureStamp(Source.MANUAL,d["session"],d["character"],d["revision"],d["build_sha256"])
    return RemodelPreview(stamp,d["target_id"],d["option_id"],_observation(d["mode"],lambda v:_enum(RemodelKind,v,"category")),
                          _observation(d["menu_shown"]),_observation(d["selection_confirmed"]),_observation(d["equal_stat_context"]),
                          _observation(d["before"],parse_display),_observation(d["after"],parse_display),
                          _observation(d["projected"],_item),_parse_resources(d["balances"]),_observation(d["costs"],_parse_resources))

def read_remodel_file(path:Path):
    return parse_manual_remodel(read_json_document(path))

def example_remodel(mode=RemodelKind.WEAPON):
    O=Observation.observed; M=Observation.missing
    snap=synthetic_demo()
    base=replace(snap.items[0],locked=O(False),rarity=O("Example rarity"),familiarity=O(100),
                 plus_value=O(1),assigned_grace_id=O(None),weight_milli=O(3000),effect_requirements=O(()))
    profile=CharacterProfile(snap.before,tuple((a,O(10) if a is Attribute.SKILL else M()) for a in Attribute))
    if mode is RemodelKind.ARMOR:
        base=replace(base,instance_id="fixture-armor",kind=O(Kind.TORSO),name=O("Example armor"),
                     effect_requirements=O((StatRequirement(Attribute.SKILL,8),)))
        snap=replace(snap,items=(base,),equipped=tuple((slot,O(base.instance_id if slot is Slot.TORSO else None)) for slot in Slot))
        projected=replace(base,weight_milli=O(5000),effect_requirements=O((StatRequirement(Attribute.SKILL,12),)))
        before,after=Display(M(),M(),M(),O(100)),Display(M(),M(),M(),O(120))
    else:
        snap=replace(snap,items=(base,))
        projected=base
        before=Display(O(((Attribute.HEART,O("B")), (Attribute.SKILL,O("C")))),O(None),O(100),M())
        after=Display(O(((Attribute.HEART,O("C")), (Attribute.SKILL,O("A")))),O(None),O(108),M())
    gold=lambda n:Resource(ResourceKind.CURRENCY,"gold",O(n))
    preview=RemodelPreview(snap.before,base.instance_id,"example-option",O(mode),O(True),O(True),O(True),
                           O(before),O(after),O(projected),(gold(900),),O((gold(500),)))
    return snap,profile,preview

def remodel_demo():
    snap,profile,weapon=example_remodel()
    a,ap,armor=example_remodel(RemodelKind.ARMOR)
    return {"weapon":weapon.evaluate(snap,profile),"armor":armor.evaluate(a,ap)}
