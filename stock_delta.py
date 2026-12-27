"""Compare declared stock scopes; never infer game ownership or transfers."""
from inventory_capture import _pair


def _sums(scope):
    return {row["model_id"]: row["observed_quantity_sum"] for row in scope["models"]}


def _change(before, after, key):
    a,b=before.get(key,0),after.get(key,0)
    return {"model_id":key,"before_declared_sum":a,"after_declared_sum":b,
            "declared_delta":b-a,"present_before":key in before,"present_after":key in after}


def compare(before, after):
    """Both bundles are re-audited and must be same identity, increasing revision.

    Each location is gated independently. A missing model has zero only within
    an exact declared scope. Opposite location deltas do not prove a transfer.
    """
    a,b,ra,rb=_pair(before,after)
    locations={}
    totals={}
    for loc in ("carried","storehouse"):
        left,right=(r["stock"]["locations"][loc] for r in (ra,rb))
        lg,rg=left["gear"],right["gear"]
        ls,rs=left["stacks"],right["stacks"]
        gear_exact=lg["record_count_consistent"] and rg["record_count_consistent"]
        stack_exact=ls["declared_quantity_totals_exact_for_scope"] and rs["declared_quantity_totals_exact_for_scope"]
        row={"before_gear_status":lg["status"],"after_gear_status":rg["status"],
             "before_stack_status":ls["status"],"after_stack_status":rs["status"],
             "gear_record_count_comparable":gear_exact,
             "stack_totals_comparable":stack_exact,
             "before_declared_gear_rows":lg["observed_records"],
             "after_declared_gear_rows":rg["observed_records"],
             "declared_gear_record_delta":rg["observed_records"]-lg["observed_records"] if gear_exact else None,
             "before_declared_stack_rows":ls["observed_records"],
             "after_declared_stack_rows":rs["observed_records"],
             "declared_stack_record_delta":rs["observed_records"]-ls["observed_records"]
             if ls["record_count_consistent"] and rs["record_count_consistent"] else None,
             "observed_id_union_count":None,"changed_model_count":None,"quantity_changes":[]}
        if stack_exact:
            old,new=_sums(ls),_sums(rs)
            ids=sorted(old.keys()|new.keys())
            changes=[_change(old,new,k) for k in ids if old.get(k,0)!=new.get(k,0) or (k in old)!=(k in new)]
            row.update(observed_id_union_count=len(ids),changed_model_count=len(changes),quantity_changes=changes)
            totals[loc]=(old,new)
        locations[loc]=row
    combined={"status":"withheld","observed_id_union_count":None,"changed_model_count":None,
              "quantity_distribution_changes":[]}
    if len(totals)==2:
        c0,c1=totals["carried"];s0,s1=totals["storehouse"]
        ids=sorted(c0.keys()|c1.keys()|s0.keys()|s1.keys())
        changes=[]
        for key in ids:
            carried,stored=_change(c0,c1,key),_change(s0,s1,key)
            cd,sd=carried["declared_delta"],stored["declared_delta"]
            if not (cd or sd or carried["present_before"]!=carried["present_after"]
                    or stored["present_before"]!=stored["present_after"]):
                continue
            changes.append({"model_id":key,"carried":carried,"storehouse":stored,
                            "before_declared_combined_sum":c0.get(key,0)+s0.get(key,0),
                            "after_declared_combined_sum":c1.get(key,0)+s1.get(key,0),
                            "declared_combined_delta":cd+sd,
                            "offsetting_location_deltas":cd!=0 and cd==-sd})
        combined={"status":"declared-scopes-comparable","observed_id_union_count":len(ids),
                  "changed_model_count":len(changes),"quantity_distribution_changes":changes}
    return {"status":"manual-stock-revision-comparison","session":a.before.session,
            "character":a.before.character,"build_sha256":a.before.build_sha256,
            "before_revision":a.before.revision,"after_revision":b.before.revision,
            "locations":locations,"combined_stack_totals":combined,
            "inventory_modified":False,"live_verified":False,"full_inventory_verified":False,
            "transfer_verified":False,
            "scope":"Two explicitly declared local capture bundles. Counts and quantities are distinct. "
                    "Zero applies only inside an exact declared scope; incomplete scopes withhold deltas. "
                    "Offsetting changes do not prove an actual transfer, item identity, acquisition, "
                    "disposal, ownership, crafting availability, or completeness in game."}
