"""Audit explicitly provided effect metadata and same-revision item effect rows.

The external catalogue is not bundled and is not a game decoder. No inferred
byte order, cap units, roll magnitudes, or gear ownership.
"""
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re
from inventory import CaptureStamp, InventoryError, Source, _id, _text
from inventory_catalogue import canonical, reverse, CodeOrder, MAX_CATALOGUE_ENTRIES
from manual_inventory import _object, _enum, _observation, parse_json_bytes, read_json_file_bytes
from display_value import describe_display_value

SCHEMA_VERSION=2
MAX_ROWS=20000


def text(value):
    _text(value)
    if not value.strip() or not all(c.isprintable() for c in value):raise InventoryError("Invalid effect text")
    return value


@dataclass(frozen=True)
class EffectEntry:
    code:str
    name:str
    cap_text:str
    rarity_text:str

    def metadata(self):
        return {"catalogue_code":self.code,"name":self.name,
                "catalogue_cap_text":self.cap_text,"catalogue_rarity_text":self.rarity_text,
                "cap_units_verified":False,"live_verified":False}


class EffectCatalogue:
    def __init__(self,raw,digest):
        if type(raw) is not list or len(raw)>MAX_CATALOGUE_ENTRIES:raise InventoryError("Expected bounded effect catalogue array")
        self.digest=digest;self.total=len(raw);self.entries={};self.ambiguous=set();seen=set()
        self.malformed=0;self.invalid=0
        for row in raw:
            if type(row) is not dict:
                self.invalid+=1;continue
            try:code=canonical(row.get("id"))
            except InventoryError:
                self.malformed+=1;continue
            if code in seen:
                self.ambiguous.add(code);self.entries.pop(code,None);continue
            seen.add(code)
            try:
                row=_object(row,("id","Effect","CAP","rarity"))
                name,cap,rarity=(text(row[k]) for k in ("Effect","CAP","rarity"))
            except InventoryError:
                self.invalid+=1;continue
            self.entries[code]=EffectEntry(code,name,cap,rarity)
        self.name_counts=Counter(e.name for e in self.entries.values())

    def report(self):
        pairs=sum(c<reverse(c) and reverse(c) in self.entries for c in self.entries)
        return {"sha256":self.digest,"input_entry_count":self.total,"valid_entry_count":len(self.entries),
                "malformed_code_count":self.malformed,"invalid_entry_count":self.invalid,
                "ambiguous_code_count":len(self.ambiguous),"reverse_collision_pairs":pairs,
                "duplicate_name_groups":sum(n>1 for n in self.name_counts.values()),
                "decimal_cap_text_count":sum(bool(re.fullmatch(r"[+-]?\d+(?:\.\d+)?",e.cap_text)) for e in self.entries.values()),
                "bundled_dataset":False,"cap_units_verified":False,"live_verified":False}

    def lookup(self,code,order):
        code=canonical(code)
        if not isinstance(order,CodeOrder):raise InventoryError("Invalid code orientation")
        keys=([code] if order==CodeOrder.CATALOGUE else [reverse(code)] if order==CodeOrder.REVERSED else [code,reverse(code)])
        keys=list(dict.fromkeys(keys))
        candidates=[self.entries[k].metadata() for k in keys if k in self.entries]
        status=("ambiguous-catalogue-code" if any(k in self.ambiguous for k in keys)
                else "ambiguous-code-order" if len(candidates)>1 else "single-hypothesis" if candidates else "unresolved")
        return {"observed_code":code,"declared_order":order.value,"status":status,"candidates":candidates,"live_verified":False}


def parse_catalogue_bytes(data):
    return EffectCatalogue(parse_json_bytes(data),sha256(data).hexdigest())


def read_catalogue(path):
    return parse_catalogue_bytes(read_json_file_bytes(Path(path)))


def template(snapshot):
    s=snapshot.before
    if s.source!=Source.MANUAL or s!=snapshot.after:raise InventoryError("Explicit immutable manual capture required")
    if sum(len(i.effects.value) for i in snapshot.items if i.effects.known)>MAX_ROWS:raise InventoryError("Effect template budget exceeded")
    # Row anchors are capture-local, not live slots. No row invented for unknown effects.
    return {"effect_schema_version":SCHEMA_VERSION,"source":"manual","session":s.session,
            "character":s.character,"revision":s.revision,"build_sha256":s.build_sha256,
            "rows":{i.instance_id:[{"index":n,"display_text":line,"observation":{"state":"missing","value":None}}
                                  for n,line in enumerate(i.effects.value)]
                    for i in snapshot.items if i.effects.known}}


def audit(snapshot,catalogue,sidecar):
    if not isinstance(catalogue,EffectCatalogue):raise InventoryError("Explicit effect catalogue required")
    return _audit(snapshot,catalogue,sidecar)


def audit_display(snapshot,sidecar):
    """Validate visible row evidence without any external catalogue or lookup."""
    return _audit(snapshot,None,sidecar)


def _audit(snapshot,catalogue,sidecar):
    d=_object(sidecar,("effect_schema_version","source","session","character","revision","build_sha256","rows"))
    if type(d["effect_schema_version"]) is not int or d["effect_schema_version"] not in (1,SCHEMA_VERSION) or d["source"]!="manual":raise InventoryError("Invalid effect schema")
    stamp=CaptureStamp(Source.MANUAL,d["session"],d["character"],d["revision"],d["build_sha256"])
    if stamp!=snapshot.before or stamp!=snapshot.after:raise InventoryError("Effect observation does not match inventory revision")
    if type(d["rows"]) is not dict:raise InventoryError("Invalid effect rows")
    items={i.instance_id:i for i in snapshot.items};registered={};count=0
    def observed(value):
        v=_object(value,("name","display_value","code","order"))
        name=text(v["name"]);display=v["display_value"]
        if display is not None:text(display)
        if v["code"] is None or v["order"] is None:
            if d["effect_schema_version"]!=SCHEMA_VERSION or v["code"] is not None or v["order"] is not None:
                raise InventoryError("Display-only observation requires both code and order unknown")
            return name,display,None,None
        code=canonical(v["code"]);order=_enum(CodeOrder,v["order"],"effect code orientation")
        return name,display,code,order
    for instance,rows in d["rows"].items():
        _id(instance)
        if instance not in items or not items[instance].effects.known or type(rows) is not list or len(rows)>128:raise InventoryError("Effect rows require observed item effects")
        seen=set();visible=items[instance].effects.value
        for row in rows:
            row=_object(row,("index","display_text","observation"));n=row["index"]
            if type(n) is not int or not 0<=n<len(visible) or n in seen or row["display_text"]!=visible[n]:raise InventoryError("Effect row anchor changed or duplicated")
            seen.add(n);count+=1
            if count>MAX_ROWS:raise InventoryError("Effect observation budget exceeded")
            o=_observation(row["observation"],observed)
            if o.known:
                name,display,_,_=o.value
                if name+(" "+display if display is not None else "")!=visible[n]:raise InventoryError("Effect name and value do not reproduce the observed text")
            registered[(instance,n)]=o
    rows=[];counts=Counter();unknown_items=[]
    for item in snapshot.items:
        if not item.effects.known:
            unknown_items.append(item.instance_id);continue
        for n,line in enumerate(item.effects.value):
            if len(rows)>=MAX_ROWS:raise InventoryError("Effect output budget exceeded")
            o=registered.get((item.instance_id,n))
            row={"instance_id":item.instance_id,"effect_index":n,"display_text":line,"status":"code-unknown",
                 "live_verified":False,"value_verified":False,"cap_units_verified":False,
                 "display_observed":False,"structured_display_value":None}
            if o is not None:
                row["observation_state"]=o.state.value
            if o is not None and o.known:
                name,display,code,order=o.value
                row.update(declared_name=name,declared_display_value=display,display_observed=True,
                           structured_display_value=describe_display_value(display),
                           catalogue_name_group_size=catalogue.name_counts[name] if catalogue is not None else None)
                if code is not None and catalogue is None:
                    row.update(status="declared-code-no-catalogue",declared_code=code,declared_order=order.value)
                elif code is not None:
                    lookup=catalogue.lookup(code,order)
                    row.update(lookup=lookup,matching_name_count=sum(c["name"]==name for c in lookup["candidates"]))
                    if lookup["status"].startswith("ambiguous"):row["status"]="ambiguous-lookup"
                    elif not lookup["candidates"]:row["status"]="code-unresolved"
                    elif row["matching_name_count"]==1:row["status"]="catalogue-name-consistent"
                    else:row["status"]="catalogue-name-conflict"
            counts[row["status"]]+=1;rows.append(row)
    return {"status":"manual-effect-catalogue-audit" if catalogue is not None else "manual-effect-display-audit","catalogue":catalogue.report() if catalogue is not None else None,"coverage":snapshot.coverage.value,
            "row_counts":dict(sorted(counts.items())),"unknown_effect_items":unknown_items,"rows":rows,
            "inventory_modified":False,"live_verified":False,"scope":"Manual item and row-bound metadata comparison, lossless display text interpretation only; no cap/unit/internal value inference, live mapping, rating, ownership or effect activation."}
