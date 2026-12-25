"""Declared blacksmith Soul Match preview, not a game formula or executor."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path

from inventory import (CaptureStamp, InventoryError, Item, Observation, Snapshot, Source,
                       _check_obs, _id, synthetic_demo)
from manual_inventory import _object, _observation, _item, read_json_document
from inheritance import TransferIntent, TransferKind, evaluate_transfer, parse_intent
from temper_preview import Resource, ResourceKind, _bool, _resources, _parse_resources, resource_affordability

SCHEMA_VERSION = 1
SOURCE = "https://gamefaqs.gamespot.com/ps4/241160-nioh-2/faqs/78230/blacksmith"
COMPARE_FIELDS = ("kind","name","level","plus_value","rarity","familiarity",
                  "intrinsic_set_id","assigned_grace_id","weight_milli","effect_requirements","locked")

def _projected_item(value):
    if not isinstance(value,Item):
        raise InventoryError("Invalid projected base display")

def _as_map(obs):
    return obs.to_dict()

def _field_value(item,field):
    # Item's serialization handles nested typed requirements and enum values.
    return item.to_dict()[field]

def _field_equal(a, b, field):
    if field=="effect_requirements":
        return {r.attribute:r.minimum for r in a.value}=={r.attribute:r.minimum for r in b.value}
    return a.value==b.value

@dataclass(frozen=True)
class SoulMatch:
    stamp: CaptureStamp
    base_id: str
    material_id: str
    menu_shown: Observation[bool]
    # Explicit same selected base and material in the actual preview; the
    # caller may not infer this simply from matching names.
    selection_confirmed: Observation[bool]
    # What the menu says would happen, never a post-operation observation.
    material_consumed: Observation[bool]
    projected: Observation[Item]
    balances: tuple[Resource,...]
    costs: Observation[tuple[Resource,...]]
    inheritance: Observation[TransferIntent] = Observation.missing()

    def __post_init__(self):
        if not isinstance(self.stamp,CaptureStamp):
            raise InventoryError("Invalid Soul Match capture identity")
        _id(self.base_id)
        _id(self.material_id)
        if self.base_id==self.material_id:
            raise InventoryError("Base and material must be distinct owned instances")
        for value in (self.menu_shown,self.selection_confirmed,self.material_consumed):
            _check_obs(value,_bool)
        _check_obs(self.projected,_projected_item)
        if self.projected.known and self.projected.value.instance_id!=self.base_id:
            raise InventoryError("Projected display must refer to the selected base, not donor or new instance")
        _resources(self.balances)
        _check_obs(self.costs,_resources)
        def validate_transfer(v):
            if not isinstance(v,TransferIntent):
                raise InventoryError("Invalid inheritance observation")
        _check_obs(self.inheritance,validate_transfer)

    def to_dict(self):
        return {"soul_schema_version":SCHEMA_VERSION,"source":self.stamp.source.value,
                "session":self.stamp.session,"character":self.stamp.character,"revision":self.stamp.revision,
                "build_sha256":self.stamp.build_sha256,"base_id":self.base_id,"material_id":self.material_id,
                "menu_shown":self.menu_shown.to_dict(),"selection_confirmed":self.selection_confirmed.to_dict(),
                "material_consumed":self.material_consumed.to_dict(),
                "projected":{"state":self.projected.state.value,
                             "value":self.projected.value.to_dict() if self.projected.known else None},
                "balances":[r.to_dict() for r in self.balances],
                "costs":{"state":self.costs.state.value,
                         "value":[r.to_dict() for r in self.costs.value] if self.costs.known else None},
                "inheritance":{"state":self.inheritance.state.value,
                               "value":self.inheritance.value.to_dict() if self.inheritance.known else None}}

    def evaluate(self,snapshot:Snapshot):
        if not isinstance(snapshot,Snapshot) or self.stamp!=snapshot.before or self.stamp!=snapshot.after:
            raise InventoryError("Soul Match identity or revision does not match inventory")
        result={"inheritance":evaluate_transfer(self.inheritance,None,None,None,soul_status="withheld",material_consumed=self.material_consumed),
                "source":self.stamp.source.value,"base_id":self.base_id,"material_id":self.material_id,
                "status":"withheld","reason":None,"material_consumed":self.material_consumed.to_dict(),
                "material_effects":None,"material_equipped":None,"affordability":"unknown","costs":[],
                "fields":[],"effects":None,"preservation":"unknown","review_flags":[],
                "recommendation":None,"full_legality":"unknown","verified_game_build":None,
                "evidence":SOURCE,
                "caution":"Material may be permanently consumed. Check the actual menu and alternate loadouts; no operation was performed."}
        if not snapshot.ready_for_comparison:
            result["reason"]="inventory_not_complete"
            return result
        owned={i.instance_id:i for i in snapshot.items}
        base,material=owned.get(self.base_id),owned.get(self.material_id)
        if base is None or material is None:
            result["reason"]="instance_not_owned"
            return result
        result["material_effects"]=material.effects.to_dict()
        result["material_equipped"]=any(o.value==self.material_id for _,o in snapshot.equipped)
        # Input identity and menu selection must be confirmed before treating
        # any returned cost or result as belonging to these two items.
        if not base.kind.known or not material.kind.known:
            result["reason"]="item_kind_unknown"
            return result
        if result["material_equipped"]:
            result["reason"]="equipped-material"
            return result
        for label,item in (("material",material),("base",base)):
            if not item.locked.known or item.locked.value:
                result["reason"]=("unknown-lock-" if not item.locked.known else "locked-")+label
                return result
        if not self.menu_shown.known or self.menu_shown.value is False or not self.selection_confirmed.known or self.selection_confirmed.value is False:
            result["reason"]="menu-or-selection-unconfirmed"
            return result
        # Affordability can be known independently from result preservation.
        result["affordability"],result["costs"]=resource_affordability(self.costs,{r.key:r.amount for r in self.balances})
        if not self.projected.known:
            result.update(status="partial-preview",reason="projected-result-unknown")
            return result
        after=self.projected.value
        if after.kind.known and after.kind.value!=base.kind.value:
            result["reason"]="projected-kind-conflict"
            result.update(affordability="unknown",costs=[])
            return result
        result["status"]="declared-preview"
        flags=[]
        missing=[]
        for field in COMPARE_FIELDS:
            old,new=getattr(base,field),getattr(after,field)
            if not old.known or not new.known:
                missing.append(field)
                state="unknown"
            elif _field_equal(old,new,field):
                state="unchanged"
            else:
                state="changed"
                # Numeric level/+value changes are described independently
                # from gear-preservation risk; no inferred upgrade formula.
                if field in ("level","plus_value"):
                    if new.value<old.value:
                        flags.append(field+"-decreased")
                else:
                    flags.append(field+"-changed")
            result["fields"].append({"field":field,"before":_field_value(base,field),
                                      "after":_field_value(after,field),"status":state})
        if base.effects.known and after.effects.known:
            before_count,after_count=Counter(base.effects.value),Counter(after.effects.value)
            removed=list((before_count-after_count).elements())
            added=list((after_count-before_count).elements())
            result["effects"]={"status":"changed" if removed or added else "same-declared-text-multiset",
                               "removed":removed,"added":added}
            if removed:
                flags.append("existing-effect-text-removed")
        else:
            missing.append("effects")
            result["effects"]={"status":"unknown","removed":None,"added":None}
        if not self.material_consumed.known:
            missing.append("material_consumption")
        elif not self.material_consumed.value:
            # Contradicts the typical destructive operation; do not promote
            # this declaration to a claim that the material is safe.
            flags.append("material-consumption-not-confirmed")
        if not material.effects.known:
            missing.append("material_effects")
        # A known result can be shown, but never asserted safe or recommended.
        result["review_flags"]=flags+["unknown-"+f for f in missing]
        result["preservation"]=("review-changes" if flags else "unknown" if missing
                                else "no-declared-base-loss")
        transfer=evaluate_transfer(self.inheritance,base,material,after,
                                   soul_status=result["status"],material_consumed=self.material_consumed)
        result["inheritance"]=transfer
        if self.inheritance.state.value!="missing" and transfer["status"]!="declared-result-matches":
            result["review_flags"].append("inheritance-"+transfer["status"])
            # Preserve a known loss (review-changes), otherwise make uncertain
            # transfer evidence explicit rather than implying no base loss.
            if result["preservation"]!="review-changes":
                result["preservation"]="unknown" if transfer["status"] in ("unknown","withheld","no-visible-change") else "review-changes"
        return result

def manual_template(snapshot:Snapshot,base_id:str,material_id:str):
    if snapshot.before.source!=Source.MANUAL:
        raise InventoryError("Soul Match template requires manual inventory")
    M=Observation.missing
    return SoulMatch(snapshot.before,base_id,material_id,M(),M(),M(),M(),(),M())

def parse_manual_soul(value):
    d=_object(value,("soul_schema_version","source","session","character","revision","build_sha256",
                     "base_id","material_id","menu_shown","selection_confirmed","material_consumed","projected","balances","costs"),("inheritance",))
    if type(d["soul_schema_version"]) is not int or d["soul_schema_version"]!=SCHEMA_VERSION or d["source"]!=Source.MANUAL.value:
        raise InventoryError("Soul Match import requires supported manual schema")
    stamp=CaptureStamp(Source.MANUAL,d["session"],d["character"],d["revision"],d["build_sha256"])
    return SoulMatch(stamp,d["base_id"],d["material_id"],_observation(d["menu_shown"]),
                     _observation(d["selection_confirmed"]),_observation(d["material_consumed"]),
                     _observation(d["projected"],_item),_parse_resources(d["balances"]),
                     _observation(d["costs"],_parse_resources),
                     _observation(d["inheritance"],parse_intent) if "inheritance" in d else Observation.missing())

def read_soul_file(path:Path):
    return parse_manual_soul(read_json_document(path))

def example_soul():
    O=Observation.observed
    snap=synthetic_demo()
    base=replace(snap.items[0],locked=O(False),rarity=O("Example rarity"),familiarity=O(100),
                 plus_value=O(1),assigned_grace_id=O(None),weight_milli=O(5000),effect_requirements=O(()),
                 effects=O(("Example useful effect","Example retained effect","Example useful effect")))
    donor=replace(base,instance_id="fixture-material",name=O("Example material"),effects=O(("Example donor effect",)))
    snap=replace(snap,items=(base,donor))
    projected=replace(base,level=O(15),plus_value=O(2),effects=O(("Example useful effect","Example retained effect","Example donor effect")))
    gold=lambda n:Resource(ResourceKind.CURRENCY,"gold",O(n))
    preview=SoulMatch(snap.before,base.instance_id,donor.instance_id,O(True),O(True),O(True),
                      O(projected),(gold(900),),O((gold(1200),)))
    return snap,preview

def soul_demo():
    snap,preview=example_soul()
    intent=TransferIntent(Observation.observed(TransferKind.WHITE),Observation.observed(0),
                          Observation.observed("Example donor effect"),Observation.observed(True),Observation.observed(True),
                          Observation.observed(2),Observation.observed("Example useful effect"),
                          Observation.observed(2),Observation.observed("Example donor effect"))
    return replace(preview,inheritance=Observation.observed(intent)).evaluate(snap)
