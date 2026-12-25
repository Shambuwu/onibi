"""Read-only comparison of supplied catalogue identifiers and visible item values.

The packed header hypothesis is factual serialized-save research, not a known
live memory schema. No save-file parsing, decryption, mutation, or offsets
adopted automatically; only counts and shared relative hypotheses are returned.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
import re
import struct
import time
from anchor_observe import AnchorError, Region, CHUNK

SOURCE="https://github.com/alfizari/Nioh-2-Save-Editor/blob/main/main.py#L2692-L2722"
# Public serialized record research: level word 6 bytes from ID, familiarity
# uint32 12 bytes from ID; record pitch 0x90. No claim these are RAM offsets.
SERIALIZED_LEVEL=6
SERIALIZED_FAMILIARITY=12
SERIALIZED_STRIDE=144
MAX_BYTES=1024*1024*1024
MAX_SECONDS=12
MAX_RETAINED=128
RADIUS=48
OVERLAP=RADIUS+4
PROFILE_LIMIT=256

@dataclass(frozen=True)
class RecordSample:
    catalog_code:str  # author catalogue text is the byte order shown
    level:int
    familiarity:int

    def __post_init__(self):
        if not isinstance(self.catalog_code,str) or not re.fullmatch(r"[a-fA-F0-9]{4}",self.catalog_code):
            raise AnchorError("Expected four hex digits from a provisional item catalogue")
        if type(self.level) is not int or type(self.familiarity) is not int or not 1<=self.level<=65535 or not 0<=self.familiarity<=0xffffffff:
            raise AnchorError("Expected observed integer level and familiarity")
        if self.level==self.familiarity:
            raise AnchorError("Use distinct observed level and familiarity")

    @property
    def code(self):
        return bytes.fromhex(self.catalog_code)

def parse_record(raw):
    if not isinstance(raw,str) or len(raw.split("|"))!=3:
        raise AnchorError("Expected catalogue hex|level|familiarity")
    code,level,fam=raw.split("|")
    try:
        return RecordSample(code,int(level),int(fam))
    except ValueError:
        raise AnchorError("Expected integer level/familiarity") from None

class Evidence:
    def __init__(self,a,b):
        if a.code==b.code or a.code==b.code[::-1]:
            raise AnchorError("Two distinct provisional catalogue IDs required")
        self.samples=(a,b)
        self.counts=Counter()
        self.profiles=[Counter(),Counter()]
        self.exact=[[],[]]
        self.profile_limit_skips=[0,0]

    def page(self,base,data,*,first=None,last=None,region=None):
        first=base if first is None else first
        last=base+len(data) if last is None else last
        for i,sample in enumerate(self.samples):
            level=struct.pack("<H",sample.level)
            fam=struct.pack("<I",sample.familiarity)
            fam16=struct.pack("<H",sample.familiarity) if sample.familiarity<=65535 else None
            variants=(("catalogue",sample.code),)
            if sample.code!=sample.code[::-1]:
                variants+=(("reversed",sample.code[::-1]),)
            for orientation,needle in variants:
                at=data.find(needle,max(0,first-base))
                while at>=0 and base+at<last:
                    key=(i,orientation)
                    self.counts[key+("id",)]+=1
                    if at+16<=len(data):
                        if data[at+SERIALIZED_LEVEL:at+SERIALIZED_LEVEL+2]==level and data[at+SERIALIZED_FAMILIARITY:at+SERIALIZED_FAMILIARITY+4]==fam:
                            self.counts[key+("packed",)]+=1
                            if orientation=="catalogue" and len(self.exact[i])<MAX_RETAINED:
                                self.exact[i].append((base+at,region))
                    # Only corroborate unambiguous exact stable level and
                    # familiarity values; do not infer other nearby fields.
                    lo=max(0,at-RADIUS);hi=min(len(data),at+RADIUS+4)
                    positions=[]
                    pos=data.find(level,lo,hi)
                    while pos>=0:
                        if (pos-at)%2==0 and (pos+2<=at or pos>=at+2):
                            positions.append(pos-at)
                        pos=data.find(level,pos+1,hi)
                    if len(positions)==1:
                        for width,value in ((4,fam),(2,fam16)):
                            if value is None:continue
                            f=[]
                            pos=data.find(value,lo,hi)
                            while pos>=0:
                                if (pos-at)%2==0 and (pos+width<=at or pos>=at+2) and (pos-at+width<=positions[0] or pos-at>=positions[0]+2):
                                    f.append(pos-at)
                                pos=data.find(value,pos+1,hi)
                            if len(f)==1:
                                sig=(orientation,positions[0],f[0],width*8)
                                store=self.profiles[i]
                                if len(store)<PROFILE_LIMIT or sig in store:
                                    store[sig]+=1
                                else:
                                    self.profile_limit_skips[i]+=1
                    at=data.find(needle,at+1)

    def verify_exact(self,backend,handle,*,is_eligible=lambda r:r.eligible):
        # Re-read only exact three-value 16-byte candidates, same eligible
        # region and expected bytes. No addresses are retained or returned.
        verified=[[],[]]
        stale=[0,0]
        for i,s in enumerate(self.samples):
            for address,initial_region in self.exact[i]:
                # VirtualQueryEx may describe only the suffix starting at the
                # queried page. Re-query the initial scan region base to keep
                # same-region stride evidence independent of page boundaries.
                r=backend.region_at(handle,initial_region.base if initial_region is not None else address)
                if initial_region is not None and r!=initial_region:
                    stale[i]+=1;continue
                if not isinstance(r,Region) or not is_eligible(r) or not r.base<=address or address+16>r.base+r.size:
                    stale[i]+=1;continue
                data=backend.read_exact(handle,address,16)
                if len(data)!=16:
                    raise AnchorError("Partial record recheck; discarded")
                if data[:2]==s.code and data[6:8]==struct.pack("<H",s.level) and data[12:16]==struct.pack("<I",s.familiarity):
                    verified[i].append((address,r.base,r.size))
                else:stale[i]+=1
        pairs=sum(1 for a,abase,asize in verified[0] for b,bbase,bsize in verified[1]
                  if abase==bbase and asize==bsize and 0<abs(a-b)<=700*SERIALIZED_STRIDE and abs(a-b)%SERIALIZED_STRIDE==0)
        return {"rechecked_catalogue_headers":[len(v) for v in verified],"stale_headers":stale,
                "same_region_serialized_stride_pairs":pairs}

    def report(self):
        items=[]
        for i in range(2):
            items.append({"item":"A" if i==0 else "B","catalogue_id_matches":self.counts[(i,"catalogue","id")],
                          "reversed_id_matches":self.counts[(i,"reversed","id")],
                          "catalogue_packed_header_matches":self.counts[(i,"catalogue","packed")],
                          "reversed_packed_header_matches":self.counts[(i,"reversed","packed")],
                          "relative_pair_profiles":len(self.profiles[i]),"profile_limit_skips":self.profile_limit_skips[i]})
        shared=[]
        for sig in set(self.profiles[0])&set(self.profiles[1]):
            orient,level,fam,width=sig
            shared.append({"id_order":orient,"level_relative":level,"familiarity_relative":fam,"familiarity_width_bits":width,
                           "A":self.profiles[0][sig],"B":self.profiles[1][sig]})
        shared.sort(key=lambda r:(-min(r["A"],r["B"]),r["id_order"],r["level_relative"],r["familiarity_relative"],r["familiarity_width_bits"]))
        return {"items":items,"shared_profile_count":len(shared),"shared_profiles":shared[:16],
                "source":SOURCE,"inventory":"unverified","live_layout_verified":False,
                "scope":"Two exact catalogue hypotheses and observed stable values; serialized header/stride corroboration only, not live layout or equipped ownership."}

def run_record(backend,handle,a,b,*,budget=MAX_BYTES,seconds=MAX_SECONDS,now=time.monotonic):
    if type(budget) is not int or not 1<=budget<=MAX_BYTES or not 0<seconds<=MAX_SECONDS:
        raise AnchorError("Invalid record observation budget")
    evidence=Evidence(a,b)
    start=now();read=0;last=0;regions=0;stop="address-space-end"
    for r in backend.regions(handle):
        regions+=1
        if not isinstance(r,Region) or r.base<last or r.size<=0 or r.base+r.size>2**64:
            raise AnchorError("Invalid region map")
        last=r.base+r.size
        if now()-start>=seconds:
            stop="time-budget";break
        if not r.eligible:continue
        off=0
        tail=b""
        next_anchor=r.base
        while off<r.size and read<budget:
            if now()-start>=seconds:
                stop="time-budget";break
            n=min(CHUNK,r.size-off,budget-read)
            data=backend.read_exact(handle,r.base+off,n)
            if len(data)!=n:
                raise AnchorError("Partial record read; discarded")
            combined=tail+data
            origin=r.base+off-len(tail)
            end=r.base+off+n
            # Delay boundary anchors until their right-hand context arrives.
            # Retain exactly enough left context and process each ID start
            # once; do not carry across even adjacent allocation regions.
            cutoff=max(next_anchor,end-OVERLAP)
            evidence.page(origin,combined,first=next_anchor,last=cutoff,region=r)
            next_anchor=cutoff
            tail=combined[-2*OVERLAP:]
            read+=n;off+=n
        if tail:
            evidence.page(r.base+off-len(tail),tail,first=next_anchor,last=r.base+off,region=r)
        if stop=="time-budget":break
        if read>=budget:
            stop="byte-budget";break
    check=evidence.verify_exact(backend,handle)
    return {"status":"record-observation","scan":{"read_bytes":read,"regions_checked":regions,"stop":stop,
             "duration_ms":round((now()-start)*1000)},**check,**evidence.report()}

def observe_game_record(backend,a,b,expected_sha256,expected_size,*,select_game,fingerprint_file):
    if not isinstance(expected_sha256,str) or not re.fullmatch(r"[a-f0-9]{64}",expected_sha256) or type(expected_size) is not int or expected_size<=0:
        raise AnchorError("Exact expected disk fingerprint and size required")
    pid=select_game(backend.processes())
    with backend.open(pid,query_regions=True) as handle:
        path=backend.image_path(handle)
        actual=fingerprint_file(Path(path))
        if actual!={"executable_sha256":expected_sha256,"executable_size":expected_size} or backend.image_path(handle)!=path:
            raise AnchorError("Game build identity does not match; no game memory read")
        result=run_record(backend,handle,a,b)
        if backend.image_path(handle)!=path or fingerprint_file(Path(path))!=actual:
            raise AnchorError("Game build changed; observation rejected")
        return {"game":"nioh2.exe","build":actual,**result}
