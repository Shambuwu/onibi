"""Exact observed-name localization shape check; not an inventory decoder.

The candidate shape is documented by a public archive-format parser, not a
verified Nioh live structure. Only exact known names, length and NUL gate
internal ephemeral key reference observations; never export the keys or pages.
"""
from collections import Counter
from dataclasses import dataclass
import struct
import time

from anchor_observe import AnchorError,Region
from full_observe import eligible
from full_reference_observe import scan_pass,MAX_BYTES,MAX_SECONDS
from differential_observe import FIELD_NAMES
from reference_observe import RADIUS,PROFILE_LIMIT,REFERENCE_LIMIT

SOURCE="https://github.com/mnbskysb/RDBExplorer-nioh2/blob/main/RDBExplorer/Core/Formats/LangFile/LangFileParser.cs"
ALT_SOURCE="https://github.com/mnbskysb/RDBExplorer-nioh2/blob/main/RDBExplorer/Core/Formats/LangFile/NewLangFileParser.cs"
HIT_LIMIT=16
INTERRUPTED=("read-failed","partial-read","region-query-failed")

@dataclass(frozen=True)
class Header:
    item:int
    address:int # Internal only, start of the proposed header
    key:bytes   # Internal only, exact four bytes from a confirmed header candidate
    expected:bytes

@dataclass(frozen=True,order=True)
class PairProfile:
    width:int
    level:int
    familiarity:int
    extras:tuple

class LocaleEvidence:
    def __init__(self,a,b):
        if a.name==b.name:raise AnchorError("Two distinct visible names required")
        self.samples=(a,b)
        self.names=tuple(s.name.encode("utf-16-le") for s in self.samples)
        self.hits=Counter();self.truncated=Counter();self.lengths=Counter();self.nuls=Counter()
        self.shapes=Counter();self.candidates=[]
        self.confirmed=[];self.stale=0;self.refs=Counter();self.reviewed=Counter()
        self.profiles=[Counter(),Counter()];self.profile_skips=Counter();self.excluded_headers=Counter()
        self.key_gate="not-checked"
    def name_page(self,base,data,*,first,last):
        for i,name in enumerate(self.names):
            p=data.find(name,max(0,first-base))
            while p>=0 and base+p<last:
                if (base+p)%2==0:
                    self.hits[i]+=1
                    end=p+len(name)
                    if p<8 or end+2>len(data):
                        self.truncated[i]+=1
                    else:
                        length=int.from_bytes(data[p-4:p],"little")
                        length_ok=length==len(name)//2+1
                        nul_ok=data[end:end+2]==b"\x00\x00"
                        self.lengths[i]+=int(length_ok)
                        self.nuls[i]+=int(nul_ok)
                        key=data[p-8:p-4]
                        if length_ok and nul_ok and key!=b"\x00"*4:
                            self.shapes[i]+=1
                            # Do not keep arbitrarily many candidates even for repeated names.
                            if self.shapes[i]<=HIT_LIMIT:
                                self.candidates.append(Header(i,base+p-8,key,bytes(data[p-8:end+2])))
                p=data.find(name,p+1)
    def verify(self,backend,h,candidates):
        out=[]
        for c in candidates:
            r=backend.region_at(h,c.address)
            if not isinstance(r,Region) or not eligible(r) or not r.base<=c.address or c.address+len(c.expected)>r.base+r.size:
                self.stale+=1
                continue
            actual=backend.read_exact(h,c.address,len(c.expected))
            if not isinstance(actual,bytes) or len(actual)!=len(c.expected):
                raise AnchorError("Partial locale header verification; discarded")
            if actual!=c.expected:
                self.stale+=1
            else:
                out.append(c)
        return out
    def validate_headers(self,backend,h):
        # Multiple exact names or header-shaped hits are ambiguous. A second
        # pass must never pick a plausible candidate by convenience.
        if any(self.hits[i]!=1 or self.shapes[i]!=1 for i in range(2)):
            self.key_gate="shape-missing-or-ambiguous";return
        self.confirmed=self.verify(backend,h,self.candidates)
        if len(self.confirmed)!=2 or {c.item for c in self.confirmed}!={0,1}:
            self.key_gate="header-stale";return
        if self.confirmed[0].key==self.confirmed[1].key:
            self.key_gate="keys-not-distinct";return
        self.key_gate="two-exact-shapes-rechecked"
    def _near(self,base,data,p,item):
        fields=dict(zip(FIELD_NAMES,self.samples[item].values))
        for width,fmt in ((2,"<H"),(4,"<I")):
            positions={}
            for name,val in fields.items():
                needle=struct.pack(fmt,val)
                lo=max(0,p-RADIUS);hi=min(len(data),p+RADIUS+width)
                at=data.find(needle,lo,hi);hits=[]
                while at>=0:
                    if (base+at)%width==0 and (at+width<=p or at>=p+4):
                        hits.append(at-p)
                        if len(hits)>1:break
                    at=data.find(needle,at+1,hi)
                if len(hits)==1:positions[name]=hits[0]
            if "level" not in positions or "familiarity" not in positions:continue
            sig=PairProfile(width,positions["level"],positions["familiarity"],
                 tuple(sorted((k,v) for k,v in positions.items() if k not in ("level","familiarity"))))
            counter=self.profiles[item]
            if sig in counter or len(counter)<PROFILE_LIMIT:counter[sig]+=1
            else:self.profile_skips[item]+=1
    def key_page(self,base,data,*,first,last):
        for c in self.confirmed:
            p=data.find(c.key,max(0,first-base))
            while p>=0 and base+p<last:
                # The actual locale records are not references to an item.
                if (base+p)%4==0:
                    if any(x.address<=base+p<x.address+len(x.expected) for x in self.confirmed):
                        self.excluded_headers[c.item]+=1
                    else:
                        self.refs[c.item]+=1
                        if self.reviewed[c.item]<REFERENCE_LIMIT:
                            self.reviewed[c.item]+=1
                            self._near(base,data,p,c.item)
                p=data.find(c.key,p+1)
    def discard_key_evidence(self):
        self.confirmed=[]
        self.refs.clear();self.reviewed.clear();self.excluded_headers.clear();self.profile_skips.clear()
        for p in self.profiles:p.clear()
    def report(self):
        # Corroboration requires identical pair offsets in both items. Report
        # relative field offsets only; the candidate key values stay internal.
        groups=[{} for _ in range(2)]
        for i,counter in enumerate(self.profiles):
            for sig,n in counter.items():
                key=(sig.width,sig.level,sig.familiarity)
                g=groups[i].setdefault(key,Counter());g[sig.extras]+=n
        shared=[]
        for key in groups[0].keys()&groups[1].keys():
            a,b=(g[key] for g in groups)
            extras=set(x for v in a for x in v)&set(x for v in b for x in v)
            shared.append({"width_bits":key[0]*8,"level_relative_to_key_reference":key[1],
                           "familiarity_relative_to_key_reference":key[2],
                           "common_extra_relative":[{"field":k,"relative":v} for k,v in sorted(extras)],
                           "A":sum(a.values()),"B":sum(b.values())})
        shared.sort(key=lambda x:(not bool(x["common_extra_relative"]),-min(x["A"],x["B"]),x["width_bits"],
                                x["level_relative_to_key_reference"],x["familiarity_relative_to_key_reference"]))
        return {"items":[{"item":"AB"[i],"exact_utf16_names":self.hits[i],"header_window_incomplete":self.truncated[i],
                          "length_matches":self.lengths[i],"terminator_matches":self.nuls[i],"header_shape_matches":self.shapes[i],
                          "rechecked_headers":sum(c.item==i for c in self.confirmed),
                          "aligned_key_matches_excluding_locale_headers":self.refs[i],"own_locale_records_excluded":self.excluded_headers[i],
                          "key_windows_reviewed":self.reviewed[i],"key_windows_not_reviewed":max(0,self.refs[i]-self.reviewed[i]),
                          "pair_profile_count":len(self.profiles[i]),"profile_limit_skips":self.profile_skips[i]} for i in range(2)],
                "key_gate":self.key_gate,"stale_header_candidates":self.stale,
                "shared_key_pair_profile_count":len(shared),"shared_key_pair_profiles":shared[:16],
                "source":SOURCE,"alternative_source":ALT_SOURCE,"inventory":"unverified","live_layout_verified":False,
                "scope":"Two exact known UTF-16 names and documented hash/length/NUL header hypothesis; internal aligned 32-bit key references only after both distinct headers rechecked. Even positive shape is not verified ownership or RAM layout."}

def run_locale_key(backend,handle,a,b,*,budget=MAX_BYTES,seconds=MAX_SECONDS,now=time.monotonic,progress=None):
    e=LocaleEvidence(a,b)
    overlap=max(RADIUS+8,*(len(n)+10 for n in e.names))
    first=scan_pass(backend,handle,e.name_page,overlap,budget=budget,seconds=seconds,now=now,
                    progress=(lambda read,total:progress("locale names",read,total)) if progress else None)
    second=None
    if first["stop"] in INTERRUPTED:
        e.key_gate="name-access-interrupted"
    else:
        e.validate_headers(backend,handle)
        if e.key_gate=="two-exact-shapes-rechecked":
            second=scan_pass(backend,handle,e.key_page,overlap,budget=budget,seconds=seconds,now=now,
                             progress=(lambda read,total:progress("locale keys",read,total)) if progress else None)
            if second["stop"] in INTERRUPTED:
                e.discard_key_evidence();e.key_gate="key-access-interrupted"
            else:
                prior=e.confirmed
                e.confirmed=e.verify(backend,handle,prior)
                if len(e.confirmed)!=len(prior):
                    e.discard_key_evidence()
                    e.key_gate="headers-changed-during-key-pass"
    return {"status":"locale-key-observation","name_pass":first,"reference_pass":second,**e.report()}
