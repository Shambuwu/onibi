"""Bounded exact-name and literal reference observation.

No arbitrary-address request, pointer chasing, raw dump or inferred inventory.
"""
from pathlib import Path
from contextlib import contextmanager
import re
import time
from anchor_observe import AnchorError,CHUNK,Region
from full_observe import checked_map,eligible
from reference_observe import ReferenceEvidence,RADIUS

MAX_BYTES=4*1024**3  # per pass, fits the observed 3.1 GB map
MAX_SECONDS=80.0      # per pass, cooperative

def scan_pass(backend,handle,collector,overlap,*,budget=MAX_BYTES,seconds=MAX_SECONDS,now=time.monotonic,progress=None,plan=None):
    if type(budget) is not int or not 1<=budget<=MAX_BYTES or not 0<seconds<=MAX_SECONDS:
        raise AnchorError("Invalid reference pass bounds")
    start=now()
    # A caller retaining region-bound candidates must share its exact original
    # validated immutable plan; never enumerate a second acquisition map.
    if plan is None:plan=tuple(r for r in checked_map(backend,handle) if eligible(r))
    elif not isinstance(plan,tuple):raise AnchorError("Acquisition plan must be immutable")
    total=sum(r.size for r in plan);read=complete=changed=0;stop="address-space-end"
    next_update=start+5
    for r in plan:
        if now()-start>=seconds: stop="time-budget";break
        if read>=budget: stop="byte-budget";break
        try: current=backend.region_at(handle,r.base)
        except (RuntimeError,OSError): stop="region-query-failed";break
        if current!=r:
            changed+=1;continue
        off=0;tail=b"";next_anchor=r.base
        while off<r.size:
            if now()-start>=seconds: stop="time-budget";break
            if read>=budget: stop="byte-budget";break
            n=min(CHUNK,r.size-off,budget-read)
            try: data=backend.read_exact(handle,r.base+off,n)
            except (RuntimeError,OSError): stop="read-failed";break
            if not isinstance(data,bytes) or len(data)!=n: stop="partial-read";break
            combined=tail+data;origin=r.base+off-len(tail);end=r.base+off+n
            cutoff=max(next_anchor,end-overlap)
            collector(origin,combined,first=next_anchor,last=cutoff)
            next_anchor=cutoff;tail=combined[-2*overlap:]
            off+=n;read+=n
            if progress is not None and now()>=next_update:
                progress(read,total);next_update=now()+5
        if tail: collector(r.base+off-len(tail),tail,first=next_anchor,last=r.base+off)
        if off==r.size: complete+=1
        if stop!="address-space-end":break
    if not plan:stop="no-eligible-regions"
    elif changed and stop=="address-space-end": stop="region-map-changed"
    complete_coverage=bool(plan) and complete==len(plan) and read==total and stop=="address-space-end"
    stable=None;map_recheck="not-attempted";added=removed=None
    if complete_coverage:
        try:
            final_plan=tuple(r for r in checked_map(backend,handle) if eligible(r))
            stable=plan==final_plan
            added=len(set(final_plan)-set(plan));removed=len(set(plan)-set(final_plan))
            map_recheck="unchanged" if stable else "changed"
        except (RuntimeError,OSError):
            stable=False;map_recheck="query-failed"
    return {"read_bytes":read,"eligible_bytes":total,"eligible_regions":len(plan),
            "regions_completed":complete,"skipped_changed_regions":changed,
            "coverage_complete":complete_coverage,"eligible_map_stable":stable,"eligible_map_recheck":map_recheck,"final_map_added_or_changed_regions":added,
            "final_map_removed_or_changed_regions":removed,
            "duration_ms":round((now()-start)*1000),"stop":stop}

def run_full_reference(backend,handle,a,b,*,budget=MAX_BYTES,seconds=MAX_SECONDS,now=time.monotonic,progress=None):
    e=ReferenceEvidence(a,b)
    overlap=max(RADIUS+8,*(len(n)+RADIUS for n in e.needles.values()))
    first=scan_pass(backend,handle,e.name_page,overlap,budget=budget,seconds=seconds,now=now,
                    progress=(lambda read,total:progress("names",read,total)) if progress else None)
    if first["stop"] in ("read-failed","partial-read","region-query-failed"):
        e.names=[]
        return {"status":"full-reference-observation","name_pass":first,"reference_pass":None,**e.report(),
                "scope":"Access interrupted before reference pass; candidates are not verified."}
    e.verify_names(backend,handle,is_eligible=eligible)
    # Require both exact names retained, not an arbitrary catalogue of pointers.
    second=None
    if {h.item for h in e.names}=={0,1}:
        second=scan_pass(backend,handle,e.reference_page,overlap,budget=budget,seconds=seconds,now=now,
                         progress=(lambda read,total:progress("references",read,total)) if progress else None)
        if second["stop"] in ("read-failed","partial-read","region-query-failed"):
            e.names=[]
            e.profiles[0].clear();e.profiles[1].clear()
        else:
            before=len(e.names)
            e.verify_names(backend,handle,is_eligible=eligible)
            if before!=len(e.names):
                raise AnchorError("Name references changed during observation; discarded")
    return {"status":"full-reference-observation","name_pass":first,"reference_pass":second,**e.report(),
            "scope":"Bounded ordinary committed data passes, exact known names and literal references only; coverage and stability reported separately; not verified inventory."}

@contextmanager
def bind_game_full_reference(backend,a,b,expected_sha256,expected_size,*,select_game,fingerprint_file,progress=None,preset="reference",record_a=None,record_b=None,record_c=None,record_d=None,neighbor_codes=None,equipment_models=None,equipment_swap=None,effect_anchors=None):
    """Pin one read-only process handle for the user-started session."""
    if effect_anchors is not None and (preset!="equipment-preview" or equipment_swap is not None):raise AnchorError("Effect anchors require equipment preview without swap")
    if equipment_swap is not None and preset!="equipment-preview":raise AnchorError("Swap requires equipment preview")
    if preset=="reference":
        observe=run_full_reference
    elif preset=="locale-key":
        from locale_key_observe import run_locale_key
        observe=run_locale_key
    elif preset=="scaled-record":
        from scaled_record_observe import run_scaled_record,matched_sample
        matched_sample(a,b,record_a,record_b)
        def observe(backend,handle,a,b,progress=None):
            return run_scaled_record(backend,handle,a,b,record_a,record_b,
                                     progress=(lambda read,total:progress("scaled-record",read,total)) if progress else None)
    elif preset=="record-topology":
        from scaled_record_observe import run_record_topology,validate_topology_samples
        validate_topology_samples(record_a,record_b)
        if a is not None or b is not None:raise AnchorError("Topology takes only exact record anchors")
        def observe(backend,handle,a,b,progress=None):
            return run_record_topology(backend,handle,record_a,record_b,progress=(lambda read,total:progress("record-topology",read,total)) if progress else None)
    elif preset in ("record-lattice","record-neighbors","record-inventory"):
        from lattice_observe import run_record_lattice,validate_samples,validate_inventory_samples
        samples=(record_a,record_b,record_c) if record_d is None else (record_a,record_b,record_c,record_d)
        (validate_inventory_samples if preset=="record-inventory" else validate_samples)(samples)
        if preset=="record-neighbors":
            from neighbor_observe import validate_codes
            validate_codes(samples,neighbor_codes)
        elif neighbor_codes is not None:raise AnchorError("Neighbor codes require record-neighbors")
        if a is not None or b is not None:raise AnchorError("Lattice takes only exact known record anchors")
        def observe(backend,handle,a,b,progress=None):
            return run_record_lattice(backend,handle,samples,progress=(lambda read,total:progress(preset,read,total)) if progress else None,neighbor_codes=neighbor_codes,inventory_evidence=preset=="record-inventory")
    elif preset=="equipment-preview":
        from equipment_observe import EquipmentPreviewSession,parse_models,parse_swap
        models=parse_models(equipment_models);parse_swap(equipment_swap,models)
        from effect_observe import parse_effect_anchors
        parse_effect_anchors(effect_anchors,models)
        retained_session=None
        if a is not None or b is not None:raise AnchorError("Equipment preview takes only declared models")
        def observe(backend,handle,a,b,progress=None):
            nonlocal retained_session
            if retained_session is None:retained_session=EquipmentPreviewSession(backend,handle,equipment_models,swap=equipment_swap,effect_anchors=effect_anchors)
            return retained_session.measure(progress=(lambda read,total:progress("equipment-preview",read,total)) if progress else None)
    else: raise AnchorError("Unknown fixed measurement preset")
    if (preset not in ("record-topology","record-lattice","record-neighbors","record-inventory","equipment-preview") and a.name==b.name) or not isinstance(expected_sha256,str) or not re.fullmatch(r"[a-f0-9]{64}",expected_sha256) or type(expected_size) is not int or expected_size<=0:
        raise AnchorError("Two distinct anchors and exact expected disk fingerprint required")
    pid=select_game(backend.processes())
    with backend.open(pid,query_regions=True) as handle:
        path=backend.image_path(handle);actual=fingerprint_file(Path(path))
        if actual!={"executable_sha256":expected_sha256,"executable_size":expected_size} or backend.image_path(handle)!=path:
            raise AnchorError("Game build identity does not match; no game memory read")
        def measure():
            if backend.image_path(handle)!=path or fingerprint_file(Path(path))!=actual:
                raise AnchorError("Game build changed; observation rejected")
            result=observe(backend,handle,a,b,progress=progress)
            if backend.image_path(handle)!=path or fingerprint_file(Path(path))!=actual:
                raise AnchorError("Game build changed; observation rejected")
            return {"game":"nioh2.exe","build":actual,**result}
        yield measure

def observe_game_full_reference(backend,a,b,expected_sha256,expected_size,*,select_game,fingerprint_file,progress=None):
    with bind_game_full_reference(backend,a,b,expected_sha256,expected_size,
                                  select_game=select_game,fingerprint_file=fingerprint_file,progress=progress) as measure:
        return measure()
