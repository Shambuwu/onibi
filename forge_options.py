"""Compare alternative declared material quotes for one Forge recipe.

Alternatives are never executed together, and no rarity chances are guessed.
"""
from pathlib import Path
from itertools import combinations
from inventory import InventoryError, Snapshot
from forge_recipe import ForgePreview, parse_manual_forge
from manual_inventory import _object, read_json_document

MAX_VARIANTS=16


def _resource_map(values):
    return {r.key:r.amount for r in values}


def _same_reserves(a,b):
    return a.state == b.state and (not a.known or _resource_map(a.value)==_resource_map(b.value))


def _known_cost(preview,result):
    if (result["status"]!="declared-preview" or result["availability"]!="reported-unlocked"
            or not preview.costs.known or not all(r.amount.known for r in preview.costs.value)
            or not (preview.count==1 or (preview.repeat_quote.known and preview.repeat_quote.value))):
        return None
    return {r.key:r.amount.value*preview.count for r in preview.costs.value}


def _rarities(a,b):
    if not (a.output.known and b.output.known):
        return None
    x,y=a.output.value.possible_rarities,b.output.value.possible_rarities
    return set(x.value)==set(y.value) if x.known and y.known else None


def compare_options(snapshot,previews):
    if not isinstance(snapshot,Snapshot) or not isinstance(previews,tuple) or not 2<=len(previews)<=MAX_VARIANTS:
        raise InventoryError("Forge option comparison requires 2–16 previews")
    if any(not isinstance(p,ForgePreview) for p in previews):
        raise InventoryError("Invalid Forge preview")
    first=previews[0]
    seen=set()
    results=[]
    for p in previews:
        if p.recipe_id!=first.recipe_id or p.count!=first.count or p.variant_id in seen:
            raise InventoryError("One recipe, equal attempt counts and distinct variants required")
        if _resource_map(p.balances)!=_resource_map(first.balances) or not _same_reserves(p.reserves,first.reserves):
            raise InventoryError("Forge option balances and reserves must describe the same budget")
        seen.add(p.variant_id)
        results.append(p.evaluate(snapshot))
    pairs=[]
    for i,j in combinations(range(len(previews)),2):
        a,b=previews[i],previews[j]
        x,y=_known_cost(a,results[i]),_known_cost(b,results[j])
        row={"left_variant":a.variant_id,"right_variant":b.variant_id,
             "same_displayed_rarity_labels":_rarities(a,b) if results[i]["status"]==results[j]["status"]=="declared-preview" else None,
             "status":"cost-comparison-withheld","resources":[]}
        pairs.append(row)
        if x is None or y is None:
            continue
        signs=set()
        for key in sorted(x.keys()|y.keys(),key=lambda k:(k[0].value,k[1])):
            left,right=x.get(key,0),y.get(key,0)
            diff=right-left
            signs.add((diff>0)-(diff<0))
            row["resources"].append({"kind":key[0].value,"id":key[1],
                                     "left_cost":left,"right_cost":right,"right_minus_left":diff})
        row["status"]=("mixed-resource-tradeoff" if {-1,1}<=signs else
                       "left-less-cost-in-declared-resources" if 1 in signs else
                       "right-less-cost-in-declared-resources" if -1 in signs else "equal-declared-cost")
    return {"status":"declared-forge-alternatives","recipe_id":first.recipe_id,"attempt_count":first.count,
            "alternatives":results,"pairwise_costs":pairs,"recommendation":None,
            "roll_probability":None,"expected_attempts":None,"performed":False,
            "scope":"Alternative quotes, not a simultaneous batch. Exact declared costs only, "
                    "without resource conversion, outcome equivalence, probability or optimal variant inference."}


def evaluate_options_document(document,snapshot):
    d=_object(document,("forge_options_schema_version","previews"))
    if type(d["forge_options_schema_version"]) is not int or d["forge_options_schema_version"]!=1:
        raise InventoryError("Unsupported Forge options schema")
    if type(d["previews"]) is not list or not 2<=len(d["previews"])<=MAX_VARIANTS:
        raise InventoryError("Forge option comparison requires 2–16 previews")
    return compare_options(snapshot,tuple(parse_manual_forge(p) for p in d["previews"]))


def read_options_file(path:Path,snapshot):
    return evaluate_options_document(read_json_document(path),snapshot)
