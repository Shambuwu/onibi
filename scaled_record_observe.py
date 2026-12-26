"""One bounded read-only test of a specific historical equipment record hypothesis.

Known public catalogue IDs, user-visible level and familiarity, exact raw
control and hypothesized hundredths range. No arbitrary address or unknown
record data is returned; even matches require a real independent change.
"""
from bisect import bisect_right
from collections import Counter
import struct
import time
from anchor_observe import AnchorError,Region
from full_observe import checked_map,eligible
from full_reference_observe import scan_pass,MAX_BYTES,MAX_SECONDS
from record_observe import RecordSample,SERIALIZED_LEVEL,SERIALIZED_FAMILIARITY,SERIALIZED_STRIDE,RADIUS,MAX_RETAINED,PROFILE_LIMIT,SOURCE
from familiarity_observe import SOURCE as SCALE_SOURCE

CATALOG_SOURCE="https://github.com/alfizari/Nioh-2-Save-Editor/blob/main/items.json"
ENCODINGS=("raw","hundredths")
ORIENTATIONS=("catalogue","reversed")
OVERLAP=RADIUS+4

def encodings(raw,display):
    found=[]
    if raw==display:found.append("raw")
    if display*100<=raw<=display*100+99:found.append("hundredths")
    return found

def matched_sample(a,b,ra,rb):
    if (not isinstance(ra,RecordSample) or not isinstance(rb,RecordSample)
        or a.name==b.name or ra.code in (rb.code,rb.code[::-1])
        or not 1<=ra.familiarity<=999 or not 1<=rb.familiarity<=999
        or a.values[:2]!=(ra.level,ra.familiarity) or b.values[:2]!=(rb.level,rb.familiarity)):
        raise AnchorError("Two distinct matching observed item samples and provisional catalogue IDs required")

# No absolute addresses or region identifiers are returned. This characterizes
# known, rechecked headers only, not the contents of neighbouring memory.
MAX_TOPOLOGY_DISTANCE=1024*1024
MAX_TOPOLOGY_ROWS=32

def topology(verified):
    groups=[]
    for orient in ORIENTATIONS:
        for enc in ENCODINGS:
            by_item=[]
            for rows in verified:
                by_item.append({(a,r) for a,r,o,e in rows if o==orient and e==enc})
            ra={r for a,r in by_item[0]};rb={r for a,r in by_item[1]}
            counts_a=Counter(r for a,r in by_item[0]);counts_b=Counter(r for a,r in by_item[1])
            shapes=Counter((counts_a[r],counts_b[r]) for r in ra|rb)
            pairs=Counter();same=far=overlap=0
            for a,ar in by_item[0]:
                for b,br in by_item[1]:
                    if ar!=br:continue
                    same+=1;distance=abs(a-b)
                    if distance<16:overlap+=1
                    elif distance>MAX_TOPOLOGY_DISTANCE:far+=1
                    else:pairs[distance]+=1
            pair_rows=sorted(pairs.items(),key=lambda x:(-x[1],x[0]))
            shape_rows=sorted(shapes.items())
            groups.append({"id_order":orient,"encoding":enc,
                "A_candidates":len(by_item[0]),"B_candidates":len(by_item[1]),
                "regions_A_only":len(ra-rb),"regions_B_only":len(rb-ra),"regions_both":len(ra&rb),
                "region_shape_count":len(shapes),"region_shapes":[{"A":a,"B":b,"regions":n} for (a,b),n in shape_rows[:MAX_TOPOLOGY_ROWS]],"region_shapes_truncated":len(shapes)>MAX_TOPOLOGY_ROWS,
                "same_region_pairs":same,"different_region_pairs":len(by_item[0])*len(by_item[1])-same,
                "overlapping_header_pairs":overlap,"out_of_distance_budget_pairs":far,
                "relative_distance_count":len(pairs),"relative_distance_rows":[{"distance_bytes":d,"pairs":n} for d,n in pair_rows[:MAX_TOPOLOGY_ROWS]],"relative_distance_rows_truncated":len(pairs)>MAX_TOPOLOGY_ROWS})
    return {"scope":"Observed known header co-location only; no stride, ownership, active slot, or inventory inference.","maximum_reported_distance_bytes":MAX_TOPOLOGY_DISTANCE,"maximum_reported_rows":MAX_TOPOLOGY_ROWS,"groups":groups}

class ScaledEvidence:
    def __init__(self,a,b,plan,*,profiles=True):
        self.samples=(a,b);self.collect_profiles=profiles
        self.plan=tuple(plan);self.bases=[r.base for r in self.plan]
        self.counts=Counter()
        self.profiles=[Counter(),Counter()]
        self.exact=[[],[]]
        self.skips=[0,0];self.profile_skips=[0,0]

    def initial_region(self,address,width):
        i=bisect_right(self.bases,address)-1
        if i<0:return None
        r=self.plan[i]
        return r if r.base<=address and address+width<=r.base+r.size else None

    def add_profile(self,i,sig):
        store=self.profiles[i]
        if len(store)<PROFILE_LIMIT or sig in store:store[sig]+=1
        else:self.profile_skips[i]+=1

    def collect(self,base,data,*,first,last):
        for i,sample in enumerate(self.samples):
            level=struct.pack("<H",sample.level)
            variants=[("catalogue",sample.code)]
            if sample.code!=sample.code[::-1]:variants.append(("reversed",sample.code[::-1]))
            for orient,needle in variants:
                at=data.find(needle,max(0,first-base))
                while at>=0 and base+at<last:
                    key=(i,orient)
                    self.counts[key+("id",)]+=1
                    if at+16<=len(data) and data[at+SERIALIZED_LEVEL:at+SERIALIZED_LEVEL+2]==level:
                        self.counts[key+("level-at-header",)]+=1
                        raw=int.from_bytes(data[at+SERIALIZED_FAMILIARITY:at+SERIALIZED_FAMILIARITY+4],"little")
                        for encoding in encodings(raw,sample.familiarity):
                            self.counts[key+(encoding,)]+=1
                            r=self.initial_region(base+at,16)
                            # Raw field value retained only in process-local
                            # candidate evidence for exact stability recheck.
                            if r is not None and len(self.exact[i])<MAX_RETAINED:
                                self.exact[i].append((base+at,r,orient,encoding,raw))
                            else:self.skips[i]+=1
                    if not self.collect_profiles:
                        at=data.find(needle,at+1);continue
                    # Context: unambiguous exact level and 32-bit familiarity
                    # near catalogue ID, without assuming serialized offsets.
                    lo=max(0,at-RADIUS);hi=min(len(data),at+RADIUS+4)
                    positions=[]
                    p=data.find(level,lo,hi)
                    while p>=0:
                        if (p-at)%2==0 and (p+2<=at or p>=at+2):
                            positions.append(p)
                            if len(positions)>1:break
                        p=data.find(level,p+1,hi)
                    if len(positions)==1:
                        lp=positions[0];hits={k:[] for k in ENCODINGS}
                        for p in range(lo+(at-lo)%2,hi-3,2):
                            if not(p+4<=at or p>=at+2) or not(p+4<=lp or p>=lp+2):continue
                            value=int.from_bytes(data[p:p+4],"little")
                            for encoding in encodings(value,sample.familiarity):
                                hits[encoding].append(p-at)
                        for encoding,found in hits.items():
                            if len(found)==1:self.add_profile(i,(orient,encoding,lp-at,found[0]))
                    at=data.find(needle,at+1)

    def verify(self,backend,handle):
        verified=[[],[]];stale=[0,0]
        for i,sample in enumerate(self.samples):
            for address,r,orientation,encoding,old in self.exact[i]:
                actual=backend.region_at(handle,r.base)
                if actual!=r or not eligible(actual) or address+16>r.base+r.size:
                    stale[i]+=1;continue
                data=backend.read_exact(handle,address,16)
                if not isinstance(data,bytes) or len(data)!=16:
                    raise AnchorError("Partial scaled record recheck")
                needle=sample.code if orientation=="catalogue" else sample.code[::-1]
                raw=int.from_bytes(data[12:16],"little")
                if data[:2]!=needle or int.from_bytes(data[6:8],"little")!=sample.level or raw!=old or encoding not in encodings(raw,sample.familiarity):
                    stale[i]+=1;continue
                verified[i].append((address,r,orientation,encoding))
        # Do not keep a candidate whose original mapping changed while other
        # exact headers were being checked. Report the discarded count.
        region_stable={r:backend.region_at(handle,r.base)==r for r in {x[1] for v in verified for x in v}}
        for i,v in enumerate(verified):
            kept=[x for x in v if region_stable[x[1]]]
            stale[i]+=len(v)-len(kept);verified[i]=kept
        pairs=[]
        for orientation in ORIENTATIONS:
            for enc in ENCODINGS:
                n=sum(1 for a,ar,ao,ae in verified[0] for b,br,bo,be in verified[1]
                      if ar==br and ao==bo==orientation and ae==be==enc and 0<abs(a-b)<=700*SERIALIZED_STRIDE and abs(a-b)%SERIALIZED_STRIDE==0)
                pairs.append({"id_order":orientation,"encoding":enc,"pairs":n})
        return {"rechecked":[{enc:sum(1 for x in v if x[3]==enc) for enc in ENCODINGS} for v in verified],
                "stale_headers":stale,"same_region_serialized_stride_pairs":pairs,"topology":topology(verified)}

    def report(self):
        items=[]
        for i in range(2):
            rows=[]
            for orient in ORIENTATIONS:
                rows.append({"id_order":orient,"id_hits":self.counts[(i,orient,"id")],
                             "level_at_header":self.counts[(i,orient,"level-at-header")],
                             "raw_headers":self.counts[(i,orient,"raw")],
                             "hundredths_headers":self.counts[(i,orient,"hundredths")]})
            items.append({"item":"A" if i==0 else "B","observations":rows,"retained_headers":len(self.exact[i]),
                          "header_limit_skips":self.skips[i],"profile_limit_skips":self.profile_skips[i]})
        shared=[]
        for key in set(self.profiles[0])&set(self.profiles[1]):
            orient,encoding,level,fam=key
            shared.append({"id_order":orient,"encoding":encoding,"level_relative":level,"familiarity_relative":fam,
                           "A":self.profiles[0][key],"B":self.profiles[1][key]})
        shared.sort(key=lambda r:(-min(r["A"],r["B"]),r["id_order"],r["encoding"],r["level_relative"],r["familiarity_relative"]))
        return {"items":items,"shared_profile_count":len(shared),"shared_profiles":shared[:16],
                "sources":{"serialized":SOURCE,"catalogue":CATALOG_SOURCE,"scale_hypothesis":SCALE_SOURCE},
                "scope":"Two exact known catalogue/level hypotheses, raw vs historical scale-100 range. No proof of a live inventory record, address or owned instance.",
                "inventory":"unverified","live_layout_verified":False}

def run_scaled_record(backend,handle,a,b,record_a,record_b,*,budget=MAX_BYTES,seconds=MAX_SECONDS,now=time.monotonic,progress=None):
    matched_sample(a,b,record_a,record_b)
    return _run_records(backend,handle,record_a,record_b,budget=budget,seconds=seconds,now=now,progress=progress,profiles=True)

def validate_topology_samples(a,b):
    if not isinstance(a,RecordSample) or not isinstance(b,RecordSample) or a.code in (b.code,b.code[::-1]) or not 1<=a.familiarity<=999 or not 1<=b.familiarity<=999:
        raise AnchorError("Two distinct provisional catalogue IDs, level and displayed familiarity required")

def run_record_topology(backend,handle,a,b,*,budget=MAX_BYTES,seconds=MAX_SECONDS,now=time.monotonic,progress=None):
    validate_topology_samples(a,b)
    return _run_records(backend,handle,a,b,budget=budget,seconds=seconds,now=now,progress=progress,profiles=False)

def _run_records(backend,handle,record_a,record_b,*,budget,seconds,now,progress,profiles):
    plan=tuple(r for r in checked_map(backend,handle) if eligible(r))
    e=ScaledEvidence(record_a,record_b,plan,profiles=profiles)
    scan=scan_pass(backend,handle,e.collect,OVERLAP if profiles else 16,plan=plan,budget=budget,seconds=seconds,now=now,progress=progress)
    check=None
    if scan["stop"] not in ("read-failed","partial-read","region-query-failed"):
        try:check=e.verify(backend,handle)
        except (RuntimeError,OSError):pass
    if check is not None:
        check["topology"]["coverage"]={"scan_complete":scan["coverage_complete"],"eligible_map_stable":scan["eligible_map_stable"],"header_limit_skips":list(e.skips),"stale_headers":list(check["stale_headers"])}
    return {"status":"scaled-record-observation" if profiles else "record-topology-observation","scan":scan,"record_recheck":check,**e.report(),"declared_samples":[{"catalogue_code":x.catalog_code.upper(),"level":x.level,"familiarity":x.familiarity} for x in (record_a,record_b)]}
