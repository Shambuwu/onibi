"""Read-only known-model equipment preview pinned to experimentally observed
136-byte cohort hypothesis. No levels/familiarity are supplied by the user.
Declared role mapping is not actively verified slot ownership.
"""
from bisect import bisect_right
from collections import defaultdict
from anchor_observe import AnchorError
from full_observe import checked_map, eligible
from full_reference_observe import scan_pass, MAX_BYTES, MAX_SECONDS
import re,time

ROLES=('melee_1','melee_2','ranged_1','ranged_2','head','torso','arms','waist','legs','accessory_1','accessory_2')
WEAPONS=frozenset(ROLES[:4]);REQUIRED=frozenset(r for r in ROLES if r!='head')
STRIDE=136
MAX_HEADERS=256
MAX_WEAPON_COHORTS=16
MAX_SPAN_STEPS=32
MAX_LEVEL=300
MAX_FAMILIARITY=99999

class AmbiguousCohort(AnchorError):pass


def parse_models(raw):
    if not isinstance(raw,(list,tuple)) or len(raw) not in (10,11):raise AnchorError('Require ten distinct declared equipment models, optionally head')
    models={};seen=set()
    for value in raw:
        if not isinstance(value,str) or len(value.split('|'))!=2:raise AnchorError('Declare role|catalogue-code')
        role,code=value.split('|')
        if role not in ROLES or role in models or not re.fullmatch(r'[0-9A-Fa-f]{4}',code):raise AnchorError('Invalid or duplicate equipment declaration')
        code=bytes.fromhex(code)
        if code in seen or code[::-1] in seen:raise AnchorError('Duplicate or byte-order-ambiguous model')
        models[role]=code;seen.add(code)
    if not REQUIRED.issubset(models):raise AnchorError('Missing required equipment declarations')
    return {r:models[r] for r in ROLES if r in models}

def parse_swap(raw, models):
    """One explicit, distinct alternative, never a discovered arbitrary model."""
    if raw is None:return None
    if not isinstance(raw,str) or len(raw.split('|'))!=2:raise AnchorError('Declare one role|alternate-code')
    role,code=raw.split('|')
    if role not in models or not re.fullmatch(r'[0-9A-Fa-f]{4}',code):raise AnchorError('Invalid alternate declaration')
    code=bytes.fromhex(code)
    if code in models.values() or code[::-1] in models.values():raise AnchorError('Alternative must be distinct and unambiguous')
    return role,code


class Evidence:
    def __init__(self,models,plan):
        self.models=models;self.plan=tuple(plan);self.bases=[r.base for r in plan];self.rows={r:{} for r in models if r in WEAPONS};self.caps=set();self.hits={r:0 for r in self.rows}
    def region(self,address):
        i=bisect_right(self.bases,address)-1
        if i<0:return None
        r=self.plan[i];return r if r.base<=address and address+16<=r.base+r.size else None
    def collect(self,base,data,*,first,last):
        for role in self.rows:
            code=self.models[role]
            if role in self.caps:continue
            p=data.find(code,max(0,first-base))
            while p>=0 and base+p<last:
                if p+16<=len(data):
                    level=int.from_bytes(data[p+6:p+8],'little');raw=int.from_bytes(data[p+12:p+16],'little')
                    if 1<=level<=MAX_LEVEL and (role not in WEAPONS or raw<=MAX_FAMILIARITY):
                        self.hits[role]+=1;address=base+p;r=self.region(address)
                        if r is not None:
                            if len(self.rows[role])>=MAX_HEADERS:
                                self.rows[role].clear();self.caps.add(role);break
                            self.rows[role][address]=(r,level,raw if role in WEAPONS else None)
                p=data.find(code,p+1)
    def cohorts(self):
        groups=defaultdict(lambda:defaultdict(list))
        for role,rows in self.rows.items():
            for addr,(r,level,raw) in rows.items():groups[(r,addr%STRIDE)][role].append(addr)
        candidates=[]
        for (r,_),group in groups.items():
            if set(group)!=WEAPONS:continue
            for a in group['melee_1']:
                # Small bounded window; do not identify an entire region as inventory.
                selected={role:[p for p in members if abs(p-a)<=MAX_SPAN_STEPS*STRIDE] for role,members in group.items()}
                if any(len(valid)!=1 for valid in selected.values()):continue
                row={role:vals[0] for role,vals in selected.items()}
                if max(row.values())-min(row.values())>MAX_SPAN_STEPS*STRIDE:continue
                if abs(row['melee_1']-row['melee_2'])!=STRIDE or abs(row['ranged_1']-row['ranged_2'])!=STRIDE:continue
                candidates.append((r,row))
        return candidates
    def complete(self,backend,h,r,weapon_row):
        """Probe exactly one bounded same-region 136 grid around the first weapon."""
        if backend.region_at(h,r.base)!=r:raise AnchorError("Candidate map changed")
        remaining={code:role for role,code in self.models.items() if role not in WEAPONS};extra=defaultdict(list)
        origin=weapon_row['melee_1']
        for step in range(-MAX_SPAN_STEPS,MAX_SPAN_STEPS+1):
            a=origin+step*STRIDE
            if a in weapon_row.values() or self.region(a)!=r:continue
            if backend.region_at(h,r.base)!=r:raise AnchorError("Candidate map changed")
            data=backend.read_exact(h,a,16)
            if not isinstance(data,bytes) or len(data)!=16:raise AnchorError("Partial header read")
            role=remaining.get(data[:2]);level=int.from_bytes(data[6:8],'little')
            if role is not None and 1<=level<=MAX_LEVEL:extra[role].append((a,level))
        if set(extra)!=set(remaining.values()):return None
        if any(len(rows)!=1 for rows in extra.values()):raise AmbiguousCohort("Duplicated plausible extra models")
        result={role:(a,*self.rows[role][a][1:]) for role,a in weapon_row.items()}
        for role,rows in extra.items():a,level=rows[0];result[role]=(a,level,None)
        points=[a for a,l,raw in result.values()]
        if max(points)-min(points)>MAX_SPAN_STEPS*STRIDE:return None
        if backend.region_at(h,r.base)!=r:raise AnchorError("Candidate map changed")
        return result
    def verify(self,backend,h,r,row):
        if backend.region_at(h,r.base)!=r:return None
        out=[]
        for role,code in self.models.items():
            a,level,raw=row[role]
            if self.region(a)!=r:return None
            data=backend.read_exact(h,a,16)
            if not isinstance(data,bytes) or len(data)!=16 or data[:2]!=code or int.from_bytes(data[6:8],'little')!=level:return None
            if role in WEAPONS and int.from_bytes(data[12:16],'little')!=raw:return None
            out.append({'declared_role':role,'declared_catalogue_code':code.hex().upper(),'level_candidate':level,'weapon_familiarity_candidate':raw//100 if role in WEAPONS else None})
        if backend.region_at(h,r.base)!=r:return None
        return out

def run_equipment_preview(backend,h,raw_models,*,budget=MAX_BYTES,seconds=MAX_SECONDS,now=time.monotonic,progress=None,retain=None):
    models=parse_models(raw_models);plan=tuple(r for r in checked_map(backend,h) if eligible(r));e=Evidence(models,plan)
    scan=scan_pass(backend,h,e.collect,16,plan=plan,budget=budget,seconds=seconds,now=now,progress=progress)
    result={'status':'equipment-preview-observation','inventory':'unverified','live_layout_verified':False,
        'scope':'Explicit previously known models only. Declared roles, observed candidate fields; no verified equipped slot identity, owned inventory, effects or array root.',
        'scan':scan,'spacing_hypothesis_bytes':STRIDE,'max_span_steps':MAX_SPAN_STEPS,
        'declared_models':[{'role':r,'code':code.hex().upper()} for r,code in models.items()],
        'omitted_roles':[r for r in ROLES if r not in models],
        'weapon_candidate_counts':[{'role':r,'header_hits_lower':e.hits[r],'cap_hit':r in e.caps,
                                    'retained_candidates':len(e.rows[r]),
                                    'unaccounted_hits':None if r in e.caps else e.hits[r]-len(e.rows[r])} for r in e.rows],
        'preview_status':'withheld','candidate_fields':[],'global_uniqueness_verified':False}
    if scan['stop'] in ('read-failed','partial-read','region-query-failed'):
        result['reason']='scan-interrupted';return result
    if e.caps:result['reason']='candidate-cap-hit';return result
    if any(e.hits[r]!=len(e.rows[r]) for r in e.rows):
        result['reason']='candidate-accounting-mismatch';return result
    # A scan finishing after some mapped regions changed can still support a
    # local candidate, but cannot establish global uniqueness. Other incomplete
    # stops (budget, read errors) remain withheld. Do not retry unknown regions.
    partial=not scan['coverage_complete']
    if partial and (scan['stop']!='region-map-changed' or scan['read_bytes']*100<scan['eligible_bytes']*95 or not scan['regions_completed']):
        result['reason']='scan-incomplete';return result
    result['candidate_search_scope']='partial-region-map-changed' if partial else 'complete-observed-map'
    result['coverage_caveat']='Only rechecked local cohort evidence; no global uniqueness or inventory completeness established.'
    groups=e.cohorts();result['weapon_candidate_cohorts']=len(groups)
    if len(groups)>MAX_WEAPON_COHORTS:result['reason']='weapon-cohort-cap-hit';return result
    complete=[]
    try:
        for r,weapon_row in groups:
            row=e.complete(backend,h,r,weapon_row)
            if row is not None:complete.append((r,row))
    except AmbiguousCohort:result['reason']='ambiguous-extra-model-candidates';return result
    except (RuntimeError,OSError):result['reason']='mapping-or-read-failed';return result
    result['complete_candidate_cohorts']=len(complete)
    if len(complete)!=1:result['reason']='no-unique-complete-cohort';return result
    r,row=complete[0]
    try:
        first=e.verify(backend,h,r,row);second=e.verify(backend,h,r,row) if first is not None else None
    except (RuntimeError,OSError):first=second=None
    if first is None or second is None or first!=second:result['reason']='candidate-map-or-fields-changed';return result
    result['preview_status']='candidate-fields-observed-partial-scan' if partial else 'candidate-fields-observed';result['candidate_fields']=second
    if retain is not None:retain(r,row)
    return result


class EquipmentPreviewSession:
    """One discovery, then same-handle local rechecks only. Never rediscover on
    a failed refresh or keep candidate addresses beyond this process session.
    """
    MAX_REFRESHES=2 # fixed diagnostic session allows at most three measurements
    def __init__(self,backend,handle,raw_models,swap=None,effect_anchors=None):
        self.backend=backend;self.handle=handle;self.raw_models=tuple(raw_models);self.models=parse_models(self.raw_models)
        self.swap=parse_swap(swap,self.models)
        from effect_observe import parse_effect_anchors
        self.effect_anchors=parse_effect_anchors(effect_anchors,self.models)
        if self.swap and self.effect_anchors:raise AnchorError("Effect observation cannot be combined with swap")
        self._effects_enabled=False
        self._pinned=None;self._first=None;self._refreshes=0;self._baseline=None
    def _retain(self,r,row):
        self._pinned=(r,{role:a for role,(a,level,raw) in row.items()})
        self._baseline={role:(level,raw) for role,(a,level,raw) in row.items()}
    def _plan(self):
        role,alternate=self.swap
        return {'role':role,'original_code':self.models[role].hex().upper(),'alternate_code':alternate.hex().upper()}
    def measure(self,*,progress=None,now=time.monotonic):
        if self._first is None:
            self._first=run_equipment_preview(self.backend,self.handle,self.raw_models,progress=progress,now=now,retain=self._retain)
            self._first['measurement_kind']='bounded-discovery'
            if self.swap:
                self._first.update(transition_plan=self._plan(),transition_phase='baseline')
                scan=self._first['scan']
                if not scan['coverage_complete'] or not scan['eligible_map_stable']:
                    self._pinned=None;self._first.update(preview_status='withheld',candidate_fields=[],reason='transition-requires-stable-complete-baseline')
            if self.effect_anchors:
                from effect_observe import withheld,probe,local_positive
                scan=self._first['scan']
                self._effects_enabled=bool(self._pinned and scan['coverage_complete'] and scan['eligible_map_stable'])
                if self._effects_enabled:
                    r,row=self._pinned
                    expected={k:(self.models[k],*self._baseline[k]) for k in row}
                    self._first['effect_observation']=probe(self.backend,self.handle,r,row,expected,self.effect_anchors)
                    if self._first['effect_observation']['status']=='withheld':self._effects_enabled=False
                else:
                    self._first['effect_observation']=withheld(self.effect_anchors,'stable-complete-pinned-cohort-required')
                    # Complete acquisition with a successful but changed final
                    # map can still support one strictly local positive check.
                    # A newly eligible or changed final region may conceal competitors.
                    # Allow only removal of already scanned regions; no ordinary refresh.
                    if (self._pinned and scan['coverage_complete']
                            and scan['eligible_map_stable'] is False
                            and scan['eligible_map_recheck']=='changed'
                            and scan['final_map_added_or_changed_regions']==0
                            and scan['stop']=='address-space-end'
                            and self._first['complete_candidate_cohorts']==1):
                        r,row=self._pinned
                        expected={k:(self.models[k],*self._baseline[k]) for k in row}
                        self._first['local_effect_observation']=local_positive(
                            self.backend,self.handle,r,row,expected,self.effect_anchors)
            return self._first
        self._refreshes+=1
        result={k:v for k,v in self._first.items() if k not in ('scan','preview_status','candidate_fields','reason','measurement_kind','effect_observation','local_effect_observation')}
        result.update(measurement_kind='pinned-cohort-refresh',discovery_scan=self._first['scan'],scan=None,refresh_read_bytes=0,preview_status='withheld',candidate_fields=[],global_uniqueness_verified=False)
        result['coverage_caveat']='Retained model cohort from initial discovery only; no new search, global uniqueness, equipped slot or inventory completeness established.'
        expected=dict(self.models)
        if self.swap:
            role,alternate=self.swap
            if self._refreshes==1:expected[role]=alternate
            result.update(transition_phase='alternate' if self._refreshes==1 else 'restored',
                          declared_models=[{'role':k,'code':v.hex().upper()} for k,v in expected.items()])
        if self.effect_anchors:
            from effect_observe import withheld
            result['effect_observation']=withheld(self.effect_anchors,'no-verified-current-effect-observation')
        if self._pinned is None or self._refreshes>self.MAX_REFRESHES:
            self._pinned=None;result['reason']='no-valid-pinned-cohort';return result
        r,row=self._pinned;backend=self.backend;h=self.handle
        def read_fields():
            if backend.region_at(h,r.base)!=r:raise AnchorError('Pinned region changed')
            values=[]
            for role,code in expected.items():
                a=row[role]
                if not r.base<=a or a+16>r.base+r.size:raise AnchorError('Pinned header out of bounds')
                data=backend.read_exact(h,a,16)
                if not isinstance(data,bytes) or len(data)!=16:raise AnchorError('Partial pinned header read')
                result['refresh_read_bytes']+=16
                level=int.from_bytes(data[6:8],'little');raw=int.from_bytes(data[12:16],'little') if role in WEAPONS else None
                if data[:2]!=code or not 1<=level<=MAX_LEVEL or (raw is not None and raw>MAX_FAMILIARITY):raise AnchorError('Pinned model or field changed incompatibly')
                values.append((role,code,level,raw))
            if backend.region_at(h,r.base)!=r:raise AnchorError('Pinned region changed')
            return values
        try:
            a=read_fields();b=read_fields()
            if a!=b:raise AnchorError('Pinned fields changed during recheck')
            if self.swap:
                target,_=self.swap
                for role,code,level,raw in b:
                    if (role!=target or self._refreshes==2) and (level,raw)!=self._baseline[role]:
                        raise AnchorError('Unchanged or restored fields differ from baseline')
        except (RuntimeError,OSError):
            self._pinned=None;result['reason']='pinned-map-model-or-fields-changed';return result
        result['preview_status']='candidate-fields-observed-pinned-refresh'
        result['candidate_fields']=[{'declared_role':role,'declared_catalogue_code':code.hex().upper(),'level_candidate':level,'weapon_familiarity_candidate':raw//100 if raw is not None else None} for role,code,level,raw in b]
        if self.effect_anchors and self._effects_enabled:
            from effect_observe import probe
            data={role:(code,level,raw) for role,code,level,raw in b}
            result['effect_observation']=probe(backend,h,r,row,data,self.effect_anchors)
            if result['effect_observation']['status']=='withheld':self._effects_enabled=False
        return result
