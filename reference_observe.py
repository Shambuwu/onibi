"""One-shot exact name/reference corroboration for user-observed game items.

All pointer candidates are transient and internal. Only aggregate counts and
cross-item relative layout hypotheses are returned, never virtual addresses,
raw pages, new values, or a claim of owned inventory.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
import struct
import time
from pathlib import Path
import re

from anchor_observe import AnchorError, Region, CHUNK
from differential_observe import Sample, FIELD_NAMES

MAX_BYTES=640*1024*1024  # per pass; not a dump, not a whole address-space scan
MAX_SECONDS=10.0        # per pass cooperative deadline
NAME_LIMIT=16           # per item/encoding
REFERENCE_LIMIT=4096    # per item/encoding
PROFILE_LIMIT=256
RADIUS=96

@dataclass(frozen=True)
class NameHit:
    item:int
    encoding:str
    address:int
    text:bytes

@dataclass(frozen=True)
class Profile:
    width:int
    level:int
    familiarity:int
    extras:tuple[tuple[str,int],...]

def _positions(data,needle,start=0,end=None):
    if end is None:end=len(data)
    pos=data.find(needle,start,end)
    while pos>=0:
        yield pos
        pos=data.find(needle,pos+1,end)

def _pages(backend,handle,budget,seconds,now):
    if type(budget) is not int or not 1<=budget<=MAX_BYTES or not 0<seconds<=MAX_SECONDS:
        raise AnchorError("Invalid reference observation budget")
    start=now();read=0;last=0;regions=0;stop="address-space-end"
    for r in backend.regions(handle):
        regions+=1
        if not isinstance(r,Region) or r.base<last or r.size<=0 or r.base+r.size>2**64:
            raise AnchorError("Invalid region map")
        last=r.base+r.size
        if now()-start>=seconds:
            stop="time-budget";break
        if not r.eligible:
            continue
        off=0
        while off<r.size and read<budget:
            if now()-start>=seconds:
                stop="time-budget";break
            n=min(CHUNK,r.size-off,budget-read)
            page=backend.read_exact(handle,r.base+off,n)
            if len(page)!=n:
                raise AnchorError("Partial reference read; discarded")
            read+=n
            yield r.base+off,page
            off+=n
        if stop=="time-budget":break
        if read>=budget:
            stop="byte-budget";break
    return {"read_bytes":read,"regions_checked":regions,"stop":stop,"duration_ms":round((now()-start)*1000)}

def _consume(generator,handle):
    # Retrieve explicit generator final bookkeeping without materializing pages.
    while True:
        try: page=next(generator)
        except StopIteration as e:return e.value
        handle(*page)

class ReferenceEvidence:
    def __init__(self,a:Sample,b:Sample):
        if a.name==b.name:
            raise AnchorError("Distinct displayed item names required")
        self.samples=(a,b)
        self.needles={(i,enc):s.name.encode(enc) for i,s in enumerate(self.samples) for enc in ("utf-8","utf-16-le")}
        self.name_counts=Counter()
        self.names=[]
        self.hits_per_key=Counter()
        self.refs=Counter()
        self.refs_reviewed=Counter()
        self.uncertain=Counter()
        self.profiles=[Counter(),Counter()]
        self.direct_pairs=Counter()
        self.stale=0

    def _near(self,base,data,at,item,*,reference=False):
        if not 0<=at<len(data):return
        vals=dict(zip(FIELD_NAMES,self.samples[item].values))
        for width,fmt in ((2,"<H"),(4,"<I")):
            positions={}
            for key,v in vals.items():
                lo=max(0,at-RADIUS);hi=min(len(data),at+RADIUS+width)
                # Keep only unambiguous exact aligned local matches. Do not
                # interpret the pointer's own bytes as scalar metadata.
                hits=[p-at for p in _positions(data,struct.pack(fmt,v),lo,hi)
                      if (base+p)%width==0 and (not reference or p+width<=at or p>=at+8)]
                if len(hits)==1:
                    positions[key]=hits[0]
            if "level" not in positions or "familiarity" not in positions:
                continue
            if not reference:
                self.direct_pairs[(item,width)]+=1
                continue
            extras=tuple(sorted((k,v) for k,v in positions.items() if k not in ("level","familiarity")))
            sig=Profile(width,positions["level"],positions["familiarity"],extras)
            store=self.profiles[item]
            if len(store)<PROFILE_LIMIT or sig in store:
                store[sig]+=1
            else:
                self.uncertain[item]+=1

    def name_page(self,base,data,*,first=None,last=None):
        first=base if first is None else first
        last=base+len(data) if last is None else last
        for (i,enc),needle in self.needles.items():
            for at in _positions(data,needle):
                if not first<=base+at<last or (enc=="utf-16-le" and (base+at)%2):continue
                key=(i,enc)
                self.name_counts[key]+=1
                if self.hits_per_key[key]<NAME_LIMIT:
                    self.names.append(NameHit(i,enc,base+at,needle))
                    self.hits_per_key[key]+=1
                    self._near(base,data,at,i)

    def verify_names(self,backend,handle,*,is_eligible=lambda r:r.eligible):
        confirmed=[]
        for hit in self.names:
            r=backend.region_at(handle,hit.address)
            if not isinstance(r,Region) or not is_eligible(r) or not r.base<=hit.address or hit.address+len(hit.text)>r.base+r.size:
                self.stale+=1;continue
            data=backend.read_exact(handle,hit.address,len(hit.text))
            if len(data)!=len(hit.text):
                raise AnchorError("Partial name verification; discarded")
            if data!=hit.text:
                self.stale+=1;continue
            confirmed.append(hit)
        self.names=confirmed

    def reference_page(self,base,data,*,first=None,last=None):
        first=base if first is None else first
        last=base+len(data) if last is None else last
        # Searching literal pointers to the exact string starts is not a
        # pointer-chain or structure reconstruction. Do not dereference
        # unknown addresses and filter naturally aligned 64-bit candidates.
        for hit in self.names:
            key=(hit.item,hit.encoding)
            needle=struct.pack("<Q",hit.address)
            for at in _positions(data,needle):
                if not first<=base+at<last or (base+at)%8:continue
                self.refs[key]+=1
                if self.refs_reviewed[key]<REFERENCE_LIMIT:
                    self.refs_reviewed[key]+=1
                    self._near(base,data,at,hit.item,reference=True)

    def report(self):
        def common():
            groups=[defaultdict(Counter),defaultdict(Counter)]
            for i,store in enumerate(self.profiles):
                for sig,n in store.items():
                    groups[i][(sig.width,sig.level,sig.familiarity)][sig.extras]+=n
            rows=[]
            for key in groups[0].keys()&groups[1].keys():
                a,b=groups[0][key],groups[1][key]
                # Additional fields only if cross-item offsets also agree;
                # no assumption that a derived number lives in item data.
                extras=set(x for v in a for x in v)&set(x for v in b for x in v)
                strong=bool(extras)
                rows.append({"width_bits":key[0]*8,"level_relative_to_name_reference":key[1],
                             "familiarity_relative_to_name_reference":key[2],
                             "common_extra_relative":[{"field":k,"relative":v} for k,v in sorted(extras)],
                             "item_A_matches":sum(a.values()),"item_B_matches":sum(b.values()),
                             "has_additional_shared_anchor":strong})
            rows.sort(key=lambda r:(not r["has_additional_shared_anchor"],-min(r["item_A_matches"],r["item_B_matches"]),
                                    r["width_bits"],r["level_relative_to_name_reference"],r["familiarity_relative_to_name_reference"]))
            return rows[:16],len(rows)
        shared,total=common()
        items=[]
        for i in range(2):
            by_encoding=[]
            for enc in ("utf-8","utf-16-le"):
                key=(i,enc)
                by_encoding.append({"encoding":enc,"name_matches":self.name_counts[key],
                                    "retained_verified_names":sum(h.item==i and h.encoding==enc for h in self.names),
                                    "exact_pointer_matches":self.refs[key],"pointer_windows_reviewed":self.refs_reviewed[key]})
            items.append({"item":"A" if i==0 else "B","encodings":by_encoding,
                          "direct_name_near_pair_u16":self.direct_pairs[(i,2)],
                          "direct_name_near_pair_u32":self.direct_pairs[(i,4)],
                          "pointer_pair_profile_count":len(self.profiles[i]),
                          "profile_limit_skips":self.uncertain[i]})
        return {"items":items,"stale_name_candidates":self.stale,"shared_pair_profile_count":total,"shared_pair_profiles":shared,
                "inventory":"unverified","live_layout_verified":False,
                "scope":"Exact visible name strings and aligned references; shared relative hypotheses are not verified layout or item ownership."}

def run_reference(backend,handle,a,b,*,budget=MAX_BYTES,seconds=MAX_SECONDS,now=time.monotonic):
    evidence=ReferenceEvidence(a,b)
    first=_consume(_pages(backend,handle,budget,seconds,now),evidence.name_page)
    evidence.verify_names(backend,handle)
    # No point scanning pointers if no name anchor survived validation.
    second=(_consume(_pages(backend,handle,budget,seconds,now),evidence.reference_page)
            if evidence.names else {"read_bytes":0,"regions_checked":0,"stop":"no-verified-name-candidates","duration_ms":0})
    # A name buffer can change while the second pass runs. Reject rather
    # than claiming a stable result when a retained string disappeared.
    count=len(evidence.names)
    evidence.verify_names(backend,handle)
    if len(evidence.names)!=count:
        raise AnchorError("Name references changed during observation; discarded")
    return {"status":"reference-observation","name_pass":first,"reference_pass":second,**evidence.report()}

def observe_game_reference(backend,a,b,expected_sha256,expected_size,*,select_game,fingerprint_file):
    if not isinstance(expected_sha256,str) or not re.fullmatch(r"[a-f0-9]{64}",expected_sha256) or type(expected_size) is not int or expected_size<=0:
        raise AnchorError("Exact expected disk fingerprint and size required")
    pid=select_game(backend.processes())
    with backend.open(pid,query_regions=True) as handle:
        path=backend.image_path(handle)
        actual=fingerprint_file(Path(path))
        if actual!={"executable_sha256":expected_sha256,"executable_size":expected_size} or backend.image_path(handle)!=path:
            raise AnchorError("Game build identity does not match; no game memory read")
        result=run_reference(backend,handle,a,b)
        if backend.image_path(handle)!=path or fingerprint_file(Path(path))!=actual:
            raise AnchorError("Game build changed; observation rejected")
        return {"game":"nioh2.exe","build":actual,**result}
