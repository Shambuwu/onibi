"""Bounded known-model candidate field experiment, not an inventory reader.

Only an unambiguous full four-anchor cohort enables nearby header checks.
External results contain only explicitly declared catalogue codes and plausible
candidate scalar values, never unknown data, absolute addresses or ownership.
"""
from collections import Counter, defaultdict
import re
from anchor_observe import AnchorError
from lattice_observe import STRIDES, MAX_COHORT_SPAN

RADIUS_STEPS=12
MAX_CODES=16
MAX_LEVEL_CANDIDATE=300 # conservative diagnostic plausibility bound, NOT game cap
MAX_FAMILIARITY_RAW=99999


def validate_codes(samples,codes):
    if len(samples)!=4 or not isinstance(codes,(list,tuple)) or not 1<=len(codes)<=MAX_CODES:
        raise AnchorError('Require four record anchors and one to sixteen known additional catalogue codes')
    seen={s.code for s in samples};result=[]
    for code in codes:
        if not isinstance(code,str) or not re.fullmatch(r'[0-9a-fA-F]{4}',code):raise AnchorError('Expected exact four-hex catalogue code')
        value=bytes.fromhex(code)
        if value in seen or value[::-1] in seen:raise AnchorError('Duplicate or byte-order-ambiguous declared code')
        seen.add(value);result.append(value)
    return tuple(result)


def full_groups(verified,stride):
    groups=defaultdict(list)
    for i,rows in enumerate(verified):
        for addr,region in rows:groups[(region,addr%stride)].append((i,addr))
    return [(region,members) for (region,_),members in groups.items() if {i for i,a in members}==set(range(4))]


def probe_neighbors(backend,h,e,verified,codes,*,blocked=None):
    allowed=set(validate_codes(e.samples,codes));result=[]
    for stride in STRIDES:
        row={'spacing_hypothesis_bytes':stride,'status':'withheld','candidate_fields':[],'positions_checked':0,'positions_outside_region':0}
        result.append(row)
        if any(e.caps):row['reason']='anchor-cap-hit';continue
        if blocked:
            row['reason'] = blocked
            continue
        groups=full_groups(verified,stride);row['full_cohorts']=len(groups)
        if len(groups)!=1:row['reason']='no-unique-full-cohort';continue
        r,members=groups[0]
        if len(members)!=4:row['reason']='ambiguous-anchor-multiplicity';continue
        if max(a for _,a in members)-min(a for _,a in members)>MAX_COHORT_SPAN:row['reason']='oversized-cohort';continue
        def stable():
            if backend.region_at(h,r.base)!=r:return False
            for i,a in members:
                sample=e.samples[i];original=e.candidates[i][a][1]
                data=backend.read_exact(h,a,16)
                if not isinstance(data,bytes) or len(data)!=16 or data[:2]!=sample.code or int.from_bytes(data[6:8],'little')!=sample.level or int.from_bytes(data[12:16],'little')!=original:return False
            return backend.region_at(h,r.base)==r
        try:
            if not stable():row['reason']='original-anchors-or-map-changed';continue
            anchors={a for _,a in members}
            positions={a+j*stride for a in anchors for j in range(-RADIUS_STEPS,RADIUS_STEPS+1)}-anchors
            if len(positions)>4*(2*RADIUS_STEPS+1):raise AnchorError('Candidate position cap exceeded')
            candidates={};unrecognized=0;bad_level=0
            for a in sorted(positions):
                if a<r.base or a+16>r.base+r.size:row['positions_outside_region']+=1;continue
                if backend.region_at(h,r.base)!=r:raise AnchorError('Original mapping changed')
                data=backend.read_exact(h,a,16)
                if not isinstance(data,bytes) or len(data)!=16:raise AnchorError('Partial candidate header read')
                row['positions_checked']+=1
                code=data[:2]
                if code not in allowed:unrecognized+=1;continue
                level=int.from_bytes(data[6:8],'little');raw=int.from_bytes(data[12:16],'little')
                if not 1<=level<=MAX_LEVEL_CANDIDATE:bad_level+=1;continue
                candidates[a]=(code,level,raw)
            if not stable():row['reason']='original-anchors-or-map-changed';continue
            fields=Counter();stale=0
            for a,(code,level,raw) in candidates.items():
                if backend.region_at(h,r.base)!=r:raise AnchorError('Original mapping changed')
                data=backend.read_exact(h,a,16)
                if not isinstance(data,bytes) or len(data)!=16:raise AnchorError('Partial candidate header recheck')
                if data[:2]!=code or int.from_bytes(data[6:8],'little')!=level or int.from_bytes(data[12:16],'little')!=raw:stale+=1;continue
                fields[(code.hex().upper(),level,raw//100 if raw<=MAX_FAMILIARITY_RAW else None)]+=1
            if not stable():row['reason']='original-anchors-or-map-changed';continue
            row.update(status='candidate-fields-observed',unrecognized_position_count=unrecognized,implausible_level_count=bad_level,stale_candidate_count=stale,
                candidate_fields=[{'declared_catalogue_code':code,'level_candidate':level,'hundredths_familiarity_candidate':fam,'matching_locations':n} for (code,level,fam),n in sorted(fields.items(),key=lambda x:(x[0][0],x[0][1],-1 if x[0][2] is None else x[0][2]))])
        except (RuntimeError,OSError):
            row['reason']='mapping-or-read-failed'
    return {'scope':'Only explicit known model codes in bounded same-region windows around exact four-anchor cohorts. Candidate field values and matching locations are not proof of actual owned or equipped items. Unrecognized positions are not decoded.',
        'radius_steps':RADIUS_STEPS,'level_plausibility_max':MAX_LEVEL_CANDIDATE,'declared_codes':[v.hex().upper() for v in sorted(allowed)],'groups':result}
