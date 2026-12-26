"""Bounded multi-anchor evidence for two candidate record spacings.

Only three or four explicitly known catalogue/level/familiarity triples are
searched. Neither memory addresses nor unrecognized data leave the process.
An aligned cohort is not proof of an array, record length or owned inventory.
"""
from bisect import bisect_right
from collections import Counter, defaultdict
from itertools import combinations
from anchor_observe import AnchorError
from full_observe import checked_map, eligible
from full_reference_observe import scan_pass, MAX_BYTES, MAX_SECONDS
from record_observe import RecordSample
import time

STRIDES=(136,144)
MAX_HEADERS=128
MAX_COHORT_SPAN=1024*1024
MAX_SHAPES=32
LABELS='ABCD'

def validate_samples(samples):
    if not isinstance(samples,(tuple,list)) or not 3<=len(samples)<=4:
        raise AnchorError('Require three or four independent known record anchors')
    codes=set()
    for s in samples:
        if not isinstance(s,RecordSample) or not 1<=s.familiarity<=999 or s.code in codes or s.code[::-1] in codes:
            raise AnchorError('Require distinct known catalogue codes and displayed familiarity')
        codes.add(s.code)


def validate_inventory_samples(samples):
    """Two known equipped controls plus two independently visible unequipped
    weapon examples. Distinct exact tuples are required; identical duplicates
    cannot be distinguished by this header experiment.
    """
    if not isinstance(samples,(tuple,list)) or len(samples)!=4:
        raise AnchorError('Require two equipped controls and two unequipped inventory samples')
    signatures=set();codes=set()
    for i,s in enumerate(samples):
        if not isinstance(s,RecordSample) or not 1<=s.level<=300 or not (1 if i<2 else 0)<=s.familiarity<=999:
            raise AnchorError('Invalid visible weapon sample')
        key=(s.code,s.level,s.familiarity)
        if key in signatures:raise AnchorError('Identical header samples cannot distinguish item instances')
        if s.code!=s.code[::-1] and s.code[::-1] in codes:
            raise AnchorError('Ambiguous catalogue orientation')
        signatures.add(key);codes.add(s.code)
    if samples[0].code==samples[1].code:raise AnchorError('Equipped controls require distinct codes')


def summarize_lattice(verified,n):
    """Use same original mapped region and residue; neither is exported."""
    result=[]
    for stride in STRIDES:
        groups=defaultdict(list)
        for i,rows in enumerate(verified):
            for addr,region in rows:
                groups[(region,addr%stride)].append((i,addr))
        shapes=Counter();adj=Counter();oversized=ambiguous=single=multi=full=unique_full=0
        max_distinct=0
        for members in groups.values():
            counts=Counter(i for i,_ in members)
            if max(a for _,a in members)-min(a for _,a in members)>MAX_COHORT_SPAN:
                oversized+=1;continue
            if len(counts)<2:
                single+=1;continue
            multi+=1;max_distinct=max(max_distinct,len(counts))
            if len(counts)==n:
                full+=1
                if all(k==1 for k in counts.values()):unique_full+=1
            if any(k>1 for k in counts.values()):ambiguous+=1
            shape=tuple(counts[i] for i in range(n));shapes[shape]+=1
            for (i,a),(j,b) in combinations(members,2):
                if i!=j and abs(a-b)==stride:
                    adj[tuple(sorted((i,j)))]+=1
        sorted_shapes=sorted(shapes.items(),key=lambda x:(-sum(v>0 for v in x[0]),-x[1],x[0]))
        result.append({'spacing_hypothesis_bytes':stride,'multi_anchor_cohorts':multi,
            'all_anchor_cohorts':full,'single_candidate_per_anchor_full_cohorts':unique_full,'max_distinct_anchors':max_distinct,
            'ambiguous_multi_anchor_cohorts':ambiguous,'single_anchor_cohorts':single,
            'oversized_cohorts':oversized,'shape_count':len(shapes),'shape_rows_truncated':len(shapes)>MAX_SHAPES,
            'shape_rows':[{'candidate_counts':dict(zip(LABELS[:n],k)),'cohorts':v} for k,v in sorted_shapes[:MAX_SHAPES]],
            'adjacent_pairs':[{'anchors':LABELS[i]+LABELS[j],'pairs':v} for (i,j),v in sorted(adj.items())]})
    return result

class Evidence:
    def __init__(self,samples,plan,*,inventory_evidence=False):
        (validate_inventory_samples if inventory_evidence else validate_samples)(samples)
        self.samples=tuple(samples);self.plan=tuple(plan);self.bases=[r.base for r in plan]
        self.candidates=[{} for _ in samples];self.hits=[0]*len(samples);self.caps=[False]*len(samples)
    def region(self,address):
        i=bisect_right(self.bases,address)-1
        if i<0:return None
        r=self.plan[i]
        return r if r.base<=address and address+16<=r.base+r.size else None
    def collect(self,base,data,*,first,last):
        for i,s in enumerate(self.samples):
            if self.caps[i]:continue
            p=data.find(s.code,max(0,first-base))
            while p>=0 and base+p<last:
                if p+16<=len(data) and int.from_bytes(data[p+6:p+8],'little')==s.level:
                    value=int.from_bytes(data[p+12:p+16],'little')
                    if 100*s.familiarity<=value<100*s.familiarity+100:
                        self.hits[i]+=1;address=base+p;r=self.region(address)
                        if r is not None:
                            if len(self.candidates[i])>=MAX_HEADERS:
                                self.candidates[i].clear();self.caps[i]=True;break
                            self.candidates[i][address]=(r,value)
                p=data.find(s.code,p+1)
    def verify(self,backend,h):
        verified=[[] for _ in self.samples];stale=[0]*len(self.samples)
        for i,s in enumerate(self.samples):
            for a,(r,old) in self.candidates[i].items():
                if backend.region_at(h,r.base)!=r:stale[i]+=1;continue
                data=backend.read_exact(h,a,16)
                if not isinstance(data,bytes) or len(data)!=16:raise AnchorError('Partial record header recheck')
                if data[:2]!=s.code or int.from_bytes(data[6:8],'little')!=s.level or int.from_bytes(data[12:16],'little')!=old:
                    stale[i]+=1;continue
                verified[i].append((a,r))
        stable={r for r in {r for rows in verified for _,r in rows} if backend.region_at(h,r.base)==r}
        for i,rows in enumerate(verified):
            kept=[(a,r) for a,r in rows if r in stable];stale[i]+=len(rows)-len(kept);verified[i]=kept
        return verified,stale

def run_record_lattice(backend,handle,samples,*,budget=MAX_BYTES,seconds=MAX_SECONDS,now=time.monotonic,progress=None,neighbor_codes=None,inventory_evidence=False):
    (validate_inventory_samples if inventory_evidence else validate_samples)(samples)
    if inventory_evidence and neighbor_codes is not None:raise AnchorError("Inventory evidence does not probe neighbors")
    if neighbor_codes is not None:
        from neighbor_observe import validate_codes
        validate_codes(samples,neighbor_codes)
    plan=tuple(r for r in checked_map(backend,handle) if eligible(r));e=Evidence(samples,plan,inventory_evidence=inventory_evidence)
    scan=scan_pass(backend,handle,e.collect,16,plan=plan,budget=budget,seconds=seconds,now=now,progress=progress)
    verified=None;stale=None;recheck_changed=False
    accounting_mismatch=any(not cap and hits!=len(rows) for cap,hits,rows in zip(e.caps,e.hits,e.candidates))
    if not accounting_mismatch and scan['stop'] not in ('read-failed','partial-read','region-query-failed'):
        try:
            verified,stale=e.verify(backend,handle)
            if inventory_evidence:
                second,second_stale=e.verify(backend,handle)
                recheck_changed=(verified!=second or stale!=second_stale)
                verified,stale=second,second_stale
        except (RuntimeError,OSError):verified=stale=None
    out={'status':'record-neighbor-observation' if neighbor_codes is not None else 'record-lattice-observation','scan':scan,'inventory':'unverified','live_layout_verified':False,
        'scope':'Known catalogue-order hundredths headers only. Co-location and lattice alignment are hypotheses, not proof of consecutive records or ownership.',
        'declared_samples':[{'anchor':LABELS[i],'catalogue_code':s.catalog_code.upper(),'level':s.level,'familiarity':s.familiarity} for i,s in enumerate(samples)],
        'candidate_counts':[{'anchor':LABELS[i],'header_hits_lower':e.hits[i],'cap_hit':e.caps[i],'retained_candidates':len(e.candidates[i]),'unaccounted_hits':None if e.caps[i] else e.hits[i]-len(e.candidates[i]),'rechecked':len(verified[i]) if verified is not None else None,'stale':stale[i] if stale is not None else None} for i in range(len(samples))],
        'max_cohort_span_bytes':MAX_COHORT_SPAN,'lattice_groups':summarize_lattice(verified,len(samples)) if verified is not None else None}

    if accounting_mismatch:out['candidate_accounting']='withheld-unaccounted-hits'
    if inventory_evidence:
        out['status']='record-inventory-observation'
        out['scope']='Two declared equipped controls and two declared unequipped weapon samples. Exact distinct candidate tuples may co-locate, but copies, ownership, active slots, stride and inventory completeness remain unverified.'
        for i,sample in enumerate(out['declared_samples']):
            sample['declared_location']='equipped-control' if i<2 else 'unequipped-carried-example'
        # An incomplete scan, changed mappings, capped candidates or stale
        # exact anchor prevents interpreting a missing cohort.
        reasons=[]
        if not scan['coverage_complete'] or not scan['eligible_map_stable']:reasons.append('incomplete-or-unstable-map')
        if any(e.caps):reasons.append('candidate-cap-hit')
        if accounting_mismatch:reasons.append('candidate-accounting-mismatch')
        if verified is None and not accounting_mismatch:reasons.append('recheck-failed')
        elif stale is not None and any(stale):reasons.append('stale-candidates')
        if recheck_changed:reasons.append('candidate-recheck-changed')
        out['evidence_status']='withheld' if reasons else 'complete-observed-map'
        out['withheld_reasons']=reasons
        # Preserve positive local co-location separately from the withheld
        # whole-map comparison. A skipped unrelated region cannot erase a
        # doubly rechecked full cohort, but may hide competing candidates.
        # Never publish zero counts or uniqueness for a partial scan.
        out['partial_positive_cohorts']=None
        if (reasons==['incomplete-or-unstable-map']
                and scan['stop']=='region-map-changed'
                and scan['eligible_bytes']>0
                and 0<scan['read_bytes']<scan['eligible_bytes']
                and scan['read_bytes']*100>=scan['eligible_bytes']*95
                and scan['regions_completed']>0
                and scan['skipped_changed_regions']>0
                and scan['regions_completed']+scan['skipped_changed_regions']==scan['eligible_regions']
                and verified is not None
                and all(len(rows)>0 and len(rows)==hits for rows,hits in zip(verified,e.hits))):
            positive=[{'spacing_hypothesis_bytes':g['spacing_hypothesis_bytes'],
                       'observed_full_cohorts_lower_bound':g['all_anchor_cohorts']}
                      for g in out['lattice_groups'] if g['all_anchor_cohorts']>0]
            if positive:
                out['partial_positive_cohorts']={
                    'scope':'positive-local-co-location-only',
                    'global_uniqueness_verified':False,
                    'rows':positive}
        if reasons:out['lattice_groups']=None
    if neighbor_codes is not None:
        from neighbor_observe import probe_neighbors
        out['neighbors']=probe_neighbors(backend,handle,e,verified,neighbor_codes) if verified is not None else None
    return out
