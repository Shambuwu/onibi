"""Non-promoting audit of explicit local item catalogue and observed codes.

No bundled game data, network fetch, save decryption, inventory mutation or
automatic byte-order inference. A catalogue ID identifies a possible item
model, never the owned instance. Names/types are external metadata only.
"""
from collections import Counter
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
from pathlib import Path
import json
import re
from inventory import (CaptureStamp,InventoryError,Kind,MAX_ITEMS,Snapshot,Source,Observation,
                       _id,_check_obs,_text,synthetic_demo)
from manual_inventory import _object,_observation,_enum,parse_json_bytes,read_json_document,read_json_file_bytes

MAX_CATALOGUE_ENTRIES=20000
MAX_LOOKUPS=64
CODE_SCHEMA_VERSION=1

class CodeOrder(StrEnum):
    CATALOGUE="catalogue"
    REVERSED="reversed"
    UNKNOWN="unknown"

def canonical(code):
    if not isinstance(code,str) or not re.fullmatch(r"[a-fA-F0-9]{4}",code):
        raise InventoryError("Catalogue codes must have exactly four hex digits")
    return code.upper()

def reverse(code):
    return code[2:]+code[:2]

TYPE_HINTS={
    "Armor - Head Armor":(Kind.HEAD,),
    "Armor - Torso Armor":(Kind.TORSO,),
    "Armor - Arm Guards":(Kind.ARMS,),
    "Armor - Leg Guards":(Kind.LEGS,),
    "Armor - Foot Guards":(Kind.FEET,),
    "Accessory":(Kind.ACCESSORY,),
    "Weapon":(Kind.MELEE,Kind.RANGED), # catalogue type not subtype
    "Usable Items":(),"Key Items":(),"Soul Core":(),"Tea Set":(),
    "Smithing Materials":(),"Projectiles":(),"Scrolls":(),"Stone":(),
}

@dataclass(frozen=True)
class Entry:
    code:str
    name:str
    category:str
    def to_dict(self):
        hint=TYPE_HINTS.get(self.category)
        return {"catalogue_code":self.code,"name":self.name,"category":self.category,
                "equipment_kind_hints":None if hint is None else [x.value for x in hint],
                "metadata_source":"explicit local catalogue","live_verified":False}

@dataclass(frozen=True)
class Catalogue:
    entries:tuple[Entry,...]
    ambiguous_codes:tuple[str,...]
    digest:str
    total:int
    malformed_code_count:int
    invalid_entry_count:int
    @property
    def index(self):return {e.code:e for e in self.entries}
    def report(self):
        entries=self.index
        reverse_pairs=sum(1 for c in entries if c!=reverse(c) and reverse(c) in entries)//2
        return {"sha256":self.digest,"input_entry_count":self.total,"valid_entry_count":len(entries),
                "malformed_code_count":self.malformed_code_count,"invalid_entry_count":self.invalid_entry_count,
                "ambiguous_code_count":len(self.ambiguous_codes),"reverse_collision_pairs":reverse_pairs,
                "metadata_source":"explicit local catalogue, provenance not independently verified",
                "bundled_dataset":False,"live_verified":False}
    def lookup(self,code,order=CodeOrder.UNKNOWN,index=None,ambiguous_set=None):
        code=canonical(code)
        if not isinstance(order,CodeOrder):raise InventoryError("Invalid catalogue code order")
        index=self.index if index is None else index
        ambiguous_set=set(self.ambiguous_codes) if ambiguous_set is None else ambiguous_set
        values=[]
        if order in (CodeOrder.CATALOGUE,CodeOrder.UNKNOWN):values.append((CodeOrder.CATALOGUE,code))
        if order in (CodeOrder.REVERSED,CodeOrder.UNKNOWN):values.append((CodeOrder.REVERSED,reverse(code)))
        candidates=[];ambiguous=False;seen=set()
        for orientation,key in values:
            if key in seen:continue
            seen.add(key)
            if key in ambiguous_set:
                ambiguous=True;continue
            e=index.get(key)
            if e is not None:
                candidates.append({"orientation":orientation.value,**e.to_dict()})
        status="ambiguous-catalogue-code" if ambiguous else "unresolved" if not candidates else "ambiguous-code-order" if len(candidates)>1 else "single-hypothesis"
        return {"observed_code":code,"declared_order":order.value,"status":status,"candidates":candidates,
                "resolved_live_identity":False}

def parse_catalogue_bytes(data):
    return _parse_catalogue(data,parse_json_bytes(data))

def _parse_catalogue(data,raw):
    if type(raw) is not dict or len(raw)>MAX_CATALOGUE_ENTRIES:
        raise InventoryError("Expected bounded catalogue object keyed by four-hex codes")
    entries={};duplicate=set();seen=set();malformed=invalid=0
    for code,value in raw.items():
        try:c=canonical(code)
        except InventoryError:
            malformed+=1;continue # no padding/truncation/decimal guessing
        if c in seen:
            duplicate.add(c);entries.pop(c,None);continue
        seen.add(c)
        try:
            d=_object(value,("name","type"))
            for k in ("name","type"):
                _text(d[k])
                if not all(x.isprintable() for x in d[k]) or not d[k].strip():raise InventoryError("Invalid catalogue text")
        except InventoryError:
            invalid+=1;continue
        entries[c]=Entry(c,d["name"],d["type"])
    return Catalogue(tuple(entries[k] for k in sorted(entries)),tuple(sorted(duplicate)),
                     sha256(data).hexdigest(),len(raw),malformed,invalid)

def inspect_names(path, names, category=None):
    """Exact, ordered queries. Never infer byte order or select an instance."""
    if not 1 <= len(names) <= MAX_LOOKUPS:
        raise InventoryError("Expected 1 to 64 item names")
    for value in [*names, *([] if category is None else [category])]:
        _text(value)
        if not value.strip() or not value.isprintable():
            raise InventoryError("Invalid search text")
    data = read_json_file_bytes(Path(path))
    raw = parse_json_bytes(data)
    catalogue = _parse_catalogue(data, raw)
    index = catalogue.index
    ambiguous = set(catalogue.ambiguous_codes)
    rejected = Counter()
    invalid = set()
    # Retain evidence from rows the forward index quarantines, including
    # both spellings of a colliding key. Never emit their codes as matches.
    for key, row in raw.items():
        try:
            code = canonical(key)
        except InventoryError:
            code = None
        if code in index:
            continue
        if code is not None:
            invalid.add(code)
        if isinstance(row, dict) and isinstance(row.get("name"), str):
            rejected[row["name"]] += 1

    results = []
    for name in names:
        matches = [e for e in catalogue.entries if e.name == name and
                   (category is None or e.category == category)]
        candidates = []
        for entry in matches:
            other = reverse(entry.code)
            if other == entry.code:
                collision = "same-code"
            elif other in ambiguous:
                collision = "ambiguous-key"
            elif other in invalid:
                collision = "invalid-entry"
            elif other in index:
                collision = "other-entry"
            else:
                collision = "none"
            candidates.append({**entry.to_dict(), "reversed_code": other,
                               "reverse_status": collision})
        status = "unavailable"
        if candidates:
            status = "single-hypothesis"
            if len(candidates) > 1 or rejected[name]:
                status = "ambiguous-name"
            elif candidates[0]["reverse_status"] not in ("none", "same-code"):
                status = "ambiguous-code-order"
        results.append({"name": name, "category_filter": category, "status": status,
                        "quarantined_same_name_all_categories": rejected[name],
                        "candidate_count": len(candidates), "candidates": candidates[:MAX_LOOKUPS],
                        "truncated": len(candidates) > MAX_LOOKUPS,
                        "resolved_live_identity": False, "ownership_verified": False})
    return {"catalogue": catalogue.report(), "name_lookups": results}

def read_catalogue(path):
    return parse_catalogue_bytes(read_json_file_bytes(Path(path)))

@dataclass(frozen=True)
class CodeObservation:
    code:str
    order:CodeOrder
    def __post_init__(self):
        if canonical(self.code)!=self.code or not isinstance(self.order,CodeOrder):
            raise InventoryError("Invalid stored catalogue observation")

def parse_code_observations(value,snapshot):
    d=_object(value,("code_schema_version","source","session","character","revision","build_sha256","codes"))
    if type(d["code_schema_version"]) is not int or d["code_schema_version"]!=CODE_SCHEMA_VERSION or d["source"]!="manual":
        raise InventoryError("Explicit manual code observation schema required")
    stamp=CaptureStamp(Source.MANUAL,d["session"],d["character"],d["revision"],d["build_sha256"])
    if stamp!=snapshot.before or stamp!=snapshot.after:
        raise InventoryError("Code observation identity or revision does not match inventory")
    items={i.instance_id for i in snapshot.items}
    if type(d["codes"]) is not dict or len(d["codes"])>MAX_ITEMS:
        raise InventoryError("Invalid code observation map")
    def observed(v):
        v=_object(v,("code","order"))
        return CodeObservation(canonical(v["code"]),_enum(CodeOrder,v["order"],"catalogue code order"))
    out={}
    for instance,value in d["codes"].items():
        _id(instance)
        if instance not in items:raise InventoryError("Code observations must refer to owned instances")
        out[instance]=_observation(value,observed)
    return out

def code_template(snapshot):
    if snapshot.before.source!=Source.MANUAL:raise InventoryError("Explicit manual capture required")
    s=snapshot.before
    return {"code_schema_version":CODE_SCHEMA_VERSION,"source":"manual","session":s.session,
            "character":s.character,"revision":s.revision,"build_sha256":s.build_sha256,
            "codes":{i.instance_id:Observation.missing().to_dict() for i in snapshot.items}}

def audit(snapshot,catalogue,codes):
    if not isinstance(snapshot,Snapshot) or not isinstance(catalogue,Catalogue):
        raise InventoryError("Expected explicit snapshot and catalogue")
    observed=parse_code_observations(codes,snapshot)
    index=catalogue.index;ambiguous_set=set(catalogue.ambiguous_codes)
    rows=[];counts=Counter()
    for item in snapshot.items:
        o=observed.get(item.instance_id,Observation.missing())
        row={"instance_id":item.instance_id,"code_state":o.state.value,
             "name_observed":item.name.known,"kind_observed":item.kind.known,
             "status":"code-unknown","catalogue_candidates":[],"matching_name_count":0,"live_verified":False}
        if o.known:
            result=catalogue.lookup(o.value.code,o.value.order,index,ambiguous_set)
            row["lookup_status"]=result["status"]
            row["catalogue_candidates"]=result["candidates"]
            compatible=[]
            name_matches=0
            for c in result["candidates"]:
                same_name=item.name.known and c["name"]==item.name.value
                if same_name:name_matches+=1
                hint=c["equipment_kind_hints"]
                # If category unknown, do not count as a contradiction; still
                # no typed match. Weapon category never proves exact subtype.
                kind_conflict=item.kind.known and hint is not None and item.kind.value not in hint
                if same_name and not kind_conflict:compatible.append(c)
            row["matching_name_count"]=name_matches
            if result["status"].startswith("ambiguous"):
                row["status"]="ambiguous-lookup"
            elif not result["candidates"]:row["status"]="code-unresolved"
            elif not item.name.known:row["status"]="name-unknown"
            elif len(compatible)==1:
                row["status"]="catalogue-name-consistent"
            else:row["status"]="catalogue-conflict"
        counts[row["status"]]+=1;rows.append(row)
    return {"status":"manual-catalogue-audit","catalogue":catalogue.report(),"coverage":snapshot.coverage.value,
            "counts":dict(sorted(counts.items())),"items":rows,"inventory_modified":False,"live_verified":False,
            "scope":"Exact metadata comparison only, not a decoder, identity assignment, capture completion or effect activation. No fields are promoted."}

def demo():
    from dataclasses import replace
    s=synthetic_demo();st=replace(s.before,source=Source.MANUAL);s=replace(s,before=st,after=st)
    item=s.items[0]
    c=parse_catalogue_bytes(json.dumps({"A1B2":{"name":item.name.value,"type":"Weapon"},
                                      "B2A1":{"name":"Other synthetic model","type":"Weapon"},
                                      "123":{"name":"Malformed fictional entry","type":"Weapon"}}).encode())
    codes=code_template(s)
    codes["codes"][item.instance_id]={"state":"observed","value":{"code":"A1B2","order":"unknown"}}
    return audit(s,c,codes)
