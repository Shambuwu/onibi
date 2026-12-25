"""Read-only comparison of explicitly supplied blacksmith Tempering options."""
from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path

from inventory import (CaptureStamp, InventoryError, Observation, Snapshot, Source,
                       _check_obs, _id, _text, _nonnegative, synthetic_demo)
from manual_inventory import _object, _enum, _observation, read_json_document

SCHEMA_VERSION = 1
MAX_LINES = 128
MAX_NUMBER = 10**12  # Defensive parser limit, not a game cap.
EVIDENCE = {"rule": "observed-menu-preview-only",
            "source": "https://gamefaqs.gamespot.com/ps4/241160-nioh-2/faqs/78230/blacksmith",
            "verified_game_build": None}


def _amount(value):
    _nonnegative(value)
    if value > MAX_NUMBER:
        raise InventoryError("Resource value outside input budget")


def _bool(value):
    if type(value) is not bool:
        raise InventoryError("Expected explicit boolean observation")


class ResourceKind(StrEnum):
    CURRENCY = "currency"
    MATERIAL = "material"


class EffectKind(StrEnum):
    NORMAL = "normal"
    FIXED = "fixed"
    INHERITABLE = "inheritable"


@dataclass(frozen=True)
class Resource:
    kind: ResourceKind
    resource_id: str
    amount: Observation[int]

    def __post_init__(self):
        if not isinstance(self.kind, ResourceKind):
            raise InventoryError("Invalid resource kind")
        _id(self.resource_id)
        _check_obs(self.amount, _amount)

    @property
    def key(self):
        return self.kind, self.resource_id

    def to_dict(self):
        return {"kind": self.kind.value, "id": self.resource_id, "amount": self.amount.to_dict()}


def _resources(values):
    if not isinstance(values, tuple) or len(values) > MAX_LINES:
        raise InventoryError("Invalid resource list")
    seen = set()
    for r in values:
        if not isinstance(r, Resource) or r.key in seen:
            raise InventoryError("Invalid or duplicate resource")
        seen.add(r.key)


@dataclass(frozen=True)
class TemperOffer:
    offer_id: str
    effect: Observation[str]
    shown: Observation[bool]
    conflict_free: Observation[bool]
    costs: Observation[tuple[Resource, ...]]

    def __post_init__(self):
        _id(self.offer_id)
        _check_obs(self.effect, _text)
        _check_obs(self.shown, _bool)
        _check_obs(self.conflict_free, _bool)
        _check_obs(self.costs, _resources)

    def to_dict(self):
        return {"offer_id": self.offer_id, "effect": self.effect.to_dict(),
                "shown": self.shown.to_dict(), "conflict_free": self.conflict_free.to_dict(),
                "costs": {"state":self.costs.state.value,
                          "value":[r.to_dict() for r in self.costs.value] if self.costs.known else None}}

    def affordability(self, balances: dict):
        return resource_affordability(self.costs, balances)


def resource_affordability(costs: Observation[tuple[Resource, ...]], balances: dict):
    rows = []
    if not costs.known:
        return "unknown", rows
    for cost in costs.value:
        balance = balances.get(cost.key, Observation.missing())
        required = cost.amount.value if cost.amount.known else None
        available = balance.value if balance.known else None
        if required == 0:
            state, deficit = "enough", 0
        elif required is None or available is None:
            state, deficit = "unknown", None
        elif available < required:
            state, deficit = "insufficient", required - available
        else:
            state, deficit = "enough", 0
        rows.append({"kind":cost.kind.value,"id":cost.resource_id,"required":required,
                     "available":available,"status":state,"deficit":deficit})
    flags = {r["status"] for r in rows}
    return ("insufficient" if "insufficient" in flags else
            "unknown" if "unknown" in flags else "affordable"), rows


@dataclass(frozen=True)
class TemperPreview:
    stamp: CaptureStamp
    target_id: str
    effect_index: int
    current_effect: Observation[str]
    effect_kind: Observation[EffectKind]
    replaceable: Observation[bool]
    balances: tuple[Resource, ...]
    offers: tuple[TemperOffer, ...]

    def __post_init__(self):
        if not isinstance(self.stamp,CaptureStamp):
            raise InventoryError("Invalid Tempering capture identity")
        _id(self.target_id)
        _nonnegative(self.effect_index)
        if self.effect_index >= 128:
            raise InventoryError("Effect index outside input budget")
        _check_obs(self.current_effect, _text)
        def effect_kind_check(x):
            if not isinstance(x, EffectKind):
                raise InventoryError("Invalid effect kind")
        _check_obs(self.effect_kind,effect_kind_check)
        _check_obs(self.replaceable,_bool)
        _resources(self.balances)
        if not isinstance(self.offers,tuple) or len(self.offers)>MAX_LINES:
            raise InventoryError("Invalid Tempering offer list")
        seen=set()
        for o in self.offers:
            if not isinstance(o,TemperOffer) or o.offer_id in seen:
                raise InventoryError("Invalid or duplicate Tempering offer")
            seen.add(o.offer_id)

    def to_dict(self):
        return {"temper_schema_version":SCHEMA_VERSION,"source":self.stamp.source.value,
                "session":self.stamp.session,"character":self.stamp.character,"revision":self.stamp.revision,
                "build_sha256":self.stamp.build_sha256,"target_id":self.target_id,"effect_index":self.effect_index,
                "current_effect":self.current_effect.to_dict(),"effect_kind":self.effect_kind.to_dict(),
                "replaceable":self.replaceable.to_dict(),"balances":[r.to_dict() for r in self.balances],
                "offers":[o.to_dict() for o in self.offers]}

    def evaluate(self,snapshot: Snapshot):
        if not isinstance(snapshot,Snapshot) or self.stamp!=snapshot.before or self.stamp!=snapshot.after:
            raise InventoryError("Tempering identity or revision does not match inventory")
        result={"source":self.stamp.source.value,"target_id":self.target_id,"effect_index":self.effect_index,
                "status":"withheld","reason":None,"current_effect":None,"offers":[],"recommendation":None,
                "full_legality":"unknown","evidence":EVIDENCE.copy()}
        if not snapshot.ready_for_comparison:
            result["reason"]="inventory_not_complete"
            return result
        target=next((x for x in snapshot.items if x.instance_id==self.target_id),None)
        if target is None:
            result["reason"]="instance_not_owned"
            return result
        if not target.effects.known or not self.current_effect.known:
            result["reason"]="effect_unobserved"
            return result
        if self.effect_index>=len(target.effects.value) or target.effects.value[self.effect_index]!=self.current_effect.value:
            result["reason"]="effect_changed_or_mismatch"
            return result
        result["current_effect"]=self.current_effect.value
        # A lock or unknown lock protects the item from change suggestions, even
        # when actual game UI might allow tempering a locked item.
        if not target.locked.known:
            protected="unknown-lock"
        elif target.locked.value:
            protected="locked-target"
        elif self.effect_kind.known and self.effect_kind.value != EffectKind.NORMAL:
            protected="protected-effect-kind"
        elif self.replaceable.known and not self.replaceable.value:
            protected="not-replaceable"
        elif not self.effect_kind.known or not self.replaceable.known:
            protected="unknown-effect-eligibility"
        else:
            protected=None
        balances={r.key:r.amount for r in self.balances}
        for offer in self.offers:
            affordable,costs=offer.affordability(balances)
            if protected:
                status,reason="withheld",protected
            elif (offer.shown.known and not offer.shown.value) or (offer.conflict_free.known and not offer.conflict_free.value):
                status,reason="not-confirmed","not-offered-or-conflicting"
            elif not offer.shown.known or not offer.conflict_free.known or not offer.effect.known:
                status,reason="unknown","offer-unverified"
            else:
                status,reason="observed-preview",None
            result["offers"].append({"offer_id":offer.offer_id,"effect":offer.effect.value if offer.effect.known else None,
                                    "eligibility":status,"reason":reason,"affordability":affordable,"costs":costs})
        result["status"]="protected-preview" if protected else "preview"
        result["reason"]=protected
        return result


def manual_template(snapshot: Snapshot,target_id: str,effect_index: int):
    if snapshot.before.source!=Source.MANUAL:
        raise InventoryError("Manual Tempering template requires manual inventory")
    target=next((x for x in snapshot.items if x.instance_id==target_id),None)
    current=Observation.missing()
    if target and target.effects.known and type(effect_index) is int and 0<=effect_index<len(target.effects.value):
        current=Observation.observed(target.effects.value[effect_index])
    return TemperPreview(snapshot.before,target_id,effect_index,current,Observation.missing(),Observation.missing(),(),())


def _parse_resources(values):
    if type(values) is not list or len(values)>MAX_LINES:
        raise InventoryError("Invalid resource list")
    items=[]
    for raw in values:
        r=_object(raw,("kind","id","amount"))
        items.append(Resource(_enum(ResourceKind,r["kind"],"resource kind"),r["id"],_observation(r["amount"])))
    return tuple(items)


def parse_manual_preview(value):
    d=_object(value,("temper_schema_version","source","session","character","revision","build_sha256",
                     "target_id","effect_index","current_effect","effect_kind","replaceable","balances","offers"))
    if type(d["temper_schema_version"]) is not int or d["temper_schema_version"]!=SCHEMA_VERSION:
        raise InventoryError("Unsupported Tempering schema")
    if d["source"]!=Source.MANUAL.value:
        raise InventoryError("Tempering import accepts only manual observations")
    stamp=CaptureStamp(Source.MANUAL,d["session"],d["character"],d["revision"],d["build_sha256"])
    if type(d["offers"]) is not list or len(d["offers"])>MAX_LINES:
        raise InventoryError("Invalid offer list")
    offers=[]
    for raw in d["offers"]:
        o=_object(raw,("offer_id","effect","shown","conflict_free","costs"))
        offers.append(TemperOffer(o["offer_id"],_observation(o["effect"]),_observation(o["shown"]),
                                 _observation(o["conflict_free"]),_observation(o["costs"],_parse_resources)))
    return TemperPreview(stamp,d["target_id"],d["effect_index"],_observation(d["current_effect"]),
                         _observation(d["effect_kind"],lambda x:_enum(EffectKind,x,"effect kind")),
                         _observation(d["replaceable"]),_parse_resources(d["balances"]),tuple(offers))


def read_temper_file(path: Path):
    return parse_manual_preview(read_json_document(path))


def temper_demo():
    known=Observation.observed
    missing=Observation.missing
    snapshot=synthetic_demo()
    item=replace(snapshot.items[0],locked=known(False),effects=known(("Example old effect",)))
    snapshot=replace(snapshot,items=(item,))
    def gold(n):
        return Resource(ResourceKind.CURRENCY,"gold",known(n))
    def material(n):
        return Resource(ResourceKind.MATERIAL,"example-umbracite",known(n))
    balances=(gold(1000),material(1))
    offers=(
        TemperOffer("example-a",known("Example effect A"),known(True),known(True),known((gold(500),material(1)))),
        TemperOffer("example-b",known("Example effect B"),known(True),known(True),known((gold(1500),material(2)))),
        TemperOffer("example-c",known("Example effect C"),known(True),missing(),Observation.missing()),
    )
    return TemperPreview(snapshot.before,item.instance_id,0,known("Example old effect"),
                         known(EffectKind.NORMAL),known(True),balances,offers).evaluate(snapshot)
