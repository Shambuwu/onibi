"""One-shot A -> B -> A validation of supplied visible UI values.

All addresses are transient, process-local candidates. Only counts are returned.
This does not identify an owned item or prove an inventory schema.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import random
import struct
import time

from anchor_observe import AnchorError, Region, CHUNK

BASELINE_LIMIT=9*64*1024*1024
BASELINE_SECONDS=12
PHASE_SECONDS=6
SAMPLES_PER_PATTERN=1024
PAGE_MATCH_LIMIT=128
MAX_PATTERNS=14
MAX_PHASE_READ=MAX_PATTERNS*SAMPLES_PER_PATTERN*192
FIELD_NAMES=("level","familiarity","attack","base_attack","break","block")
PROMPT_SECONDS=90

@dataclass(frozen=True)
class Sample:
    name:str
    values:tuple[int,...]

    def __post_init__(self):
        if not isinstance(self.name,str) or not 4<=len(self.name)<=96 or any(not c.isprintable() for c in self.name):
            raise AnchorError("Use exact displayed item name (4–96 printable characters)")
        if not isinstance(self.values,tuple) or len(self.values)!=len(FIELD_NAMES) or any(type(v) is not int or not 0<=v<=65535 for v in self.values):
            raise AnchorError("Use six displayed integers between 0 and 65535")
        if len(set(self.values))!=len(self.values):
            raise AnchorError("Use distinct observed numbers within each sample")

def parse_sample(raw:str):
    if not isinstance(raw,str):
        raise AnchorError("Expected name|level|familiarity|attack|base_attack|break|block")
    parts=raw.split("|")
    if len(parts)!=7:
        raise AnchorError("Expected name plus six observed display values")
    try:
        return Sample(parts[0],tuple(int(n) for n in parts[1:]))
    except ValueError:
        raise AnchorError("Expected integer display values") from None

@dataclass(frozen=True)
class Pattern:
    key:str
    field:str
    first:bytes
    second:bytes
    alignment:int

def patterns(a:Sample,b:Sample):
    out=[]
    if a.name!=b.name:
        for enc,alignment in (("utf-8",1),("utf-16-le",2)):
            x,y=a.name.encode(enc),b.name.encode(enc)
            if max(len(x),len(y))<=192 and not x.startswith(y) and not y.startswith(x):
                out.append(Pattern("name_"+enc,"name",x,y,alignment))
    for field,x,y in zip(FIELD_NAMES,a.values,b.values):
        if x==y:
            continue
        for width,fmt in ((2,"<H"),(4,"<I")):
            out.append(Pattern(f"{field}_u{width*8}",field,struct.pack(fmt,x),struct.pack(fmt,y),width))
    if not out:
        raise AnchorError("Samples need differing displayed values")
    return tuple(out)

class Candidates:
    def __init__(self,a,b,*,sample_limit=SAMPLES_PER_PATTERN):
        if type(sample_limit) is not int or not 1<=sample_limit<=SAMPLES_PER_PATTERN:
            raise AnchorError("Invalid candidate budget")
        self.patterns=patterns(a,b)
        self.counts={p.key:0 for p in self.patterns}
        self.truncated_pages={p.key:0 for p in self.patterns}
        self.positions={p.key:[] for p in self.patterns}
        self.limit=sample_limit
        self.rng=random.Random(137)

    def add_page(self,base,data):
        if type(base) is not int or base<=0 or type(data) is not bytes or not 1<=len(data)<=CHUNK:
            raise AnchorError("Invalid bounded observation page")
        for p in self.patterns:
            end=len(data)-max(len(p.first),len(p.second))
            pos=data.find(p.first)
            accepted=0
            while 0<=pos<=end:
                if (base+pos)%p.alignment==0:
                    if accepted>=PAGE_MATCH_LIMIT:
                        self.truncated_pages[p.key]+=1
                        break
                    accepted+=1
                    self.counts[p.key]+=1
                    saved=self.positions[p.key]
                    if len(saved)<self.limit:
                        saved.append(base+pos)
                    else:
                        # Bounded deterministic reservoir across the observed
                        # range, not just first pages containing common values.
                        j=self.rng.randrange(self.counts[p.key])
                        if j<self.limit:
                            saved[j]=base+pos
                pos=data.find(p.first,pos+1)

    def report(self,changed,returned):
        rows=[]
        page_fields=defaultdict(set)
        for p in self.patterns:
            positions=returned.get(p.key,())
            for addr in positions:
                page_fields[addr//CHUNK].add(p.field)
            rows.append({"field":p.field,"encoding":p.key.split("_")[-1],
                         "baseline_matches_lower":self.counts[p.key],"sampled":len(self.positions[p.key]),
                         "page_match_cap_hits":self.truncated_pages[p.key],"changed_to_B":len(changed.get(p.key,())),
                         "returned_to_A":len(positions)})
        return {"fields":rows,"confirmed_dynamic_fields":sorted({p.field for p in self.patterns if returned.get(p.key)}),
                "pages_with_multiple_dynamic_fields":sum(len(v)>1 for v in page_fields.values()),
                "inventory":"unverified","live_layout_verified":False,
                "scope":"Exact visible A/B/A transitions at ephemeral candidate locations; dynamic UI evidence only."}

def baseline(backend,handle,candidates,*,max_bytes=BASELINE_LIMIT,seconds=BASELINE_SECONDS,now=time.monotonic):
    if type(max_bytes) is not int or not 1<=max_bytes<=BASELINE_LIMIT or not 0<seconds<=BASELINE_SECONDS:
        raise AnchorError("Invalid baseline budget")
    start=now();read=0;last=0;checked=0;stop="address-space-end"
    for r in backend.regions(handle):
        checked+=1
        if not isinstance(r,Region) or r.base<last or r.size<=0 or r.base+r.size>2**64:
            raise AnchorError("Invalid or changed region map")
        last=r.base+r.size
        if now()-start>=seconds:
            stop="time-budget";break
        if not r.eligible:
            continue
        offset=0
        while offset<r.size and read<max_bytes:
            if now()-start>=seconds:
                stop="time-budget";break
            n=min(CHUNK,r.size-offset,max_bytes-read)
            data=backend.read_exact(handle,r.base+offset,n)
            if len(data)!=n:
                raise AnchorError("Partial baseline observation; discarded")
            candidates.add_page(r.base+offset,data)
            read+=n;offset+=n
        if stop=="time-budget":
            break
        if read>=max_bytes:
            stop="byte-budget";break
    return {"read_bytes":read,"regions_checked":checked,"stop":stop,"duration_ms":round((now()-start)*1000)}

def phase(backend,handle,candidates,positions,*,which,seconds=PHASE_SECONDS,now=time.monotonic):
    if which not in ("first","second") or not 0<seconds<=PHASE_SECONDS:
        raise AnchorError("Invalid phase")
    start=now();read=0;checked=0;skipped=0;stop="complete";matched=defaultdict(list)
    by_key={p.key:p for p in candidates.patterns}
    ordered=sorted((addr,key) for key,addrs in positions.items() for addr in addrs)
    if len(ordered)>MAX_PATTERNS*SAMPLES_PER_PATTERN:
        raise AnchorError("Invalid candidate count")
    cached=None
    for addr,key in ordered:
        if now()-start>=seconds:
            stop="time-budget";break
        p=by_key[key];expected=getattr(p,which)
        if cached is None or not cached.base<=addr or addr+len(expected)>cached.base+cached.size:
            cached=backend.region_at(handle,addr)
        # Mapping can change after the baseline. Do not query/read disallowed
        # regions; never make a failed read succeed by altering rights.
        if not isinstance(cached,Region) or not cached.eligible or not cached.base<=addr or addr+len(expected)>cached.base+cached.size:
            skipped+=1;continue
        if read+len(expected)>MAX_PHASE_READ:
            stop="byte-budget";break
        data=backend.read_exact(handle,addr,len(expected))
        if len(data)!=len(expected):
            raise AnchorError("Partial differential observation; discarded")
        read+=len(data);checked+=1
        if data==expected:
            matched[key].append(addr)
    return dict(matched),{"read_bytes":read,"positions_checked":checked,"mapping_skips":skipped,
                          "stop":stop,"duration_ms":round((now()-start)*1000)}

def wait_console(message):
    # Only the console's own keyboard input; no game input or global hook.
    # Bounded cooperative deadline even if person walks away.
    import msvcrt
    import sys
    print(message,file=sys.stderr,flush=True)
    end=time.monotonic()+PROMPT_SECONDS
    while time.monotonic()<end:
        if msvcrt.kbhit():
            key=msvcrt.getwch()
            if key=="\r":
                return
            if key in ("\x03","\x1b"):
                raise AnchorError("Observation cancelled")
        time.sleep(0.05)
    raise AnchorError("Selection confirmation timed out")

def run_differential(backend,handle,a,b,confirm=wait_console):
    candidates=Candidates(a,b)
    # First selection must already be visible. No data from unconfirmed
    # alternate selection is labelled as an observed transition.
    first=baseline(backend,handle,candidates)
    confirm("Select the SECOND item in your offline game, return here, and press Enter (Esc cancels).")
    changed,bphase=phase(backend,handle,candidates,candidates.positions,which="second")
    confirm("Select the FIRST item again, return here, and press Enter (Esc cancels).")
    returned,aphase=phase(backend,handle,candidates,changed,which="first")
    return {"status":"differential-observation","baseline":first,"phase_B":bphase,"phase_A2":aphase,
            **candidates.report(changed,returned)}

def observe_game_differential(backend,a,b,expected_sha256,expected_size,*,select_game,fingerprint_file):
    import re
    from pathlib import Path
    if not isinstance(expected_sha256,str) or not re.fullmatch(r"[a-f0-9]{64}",expected_sha256) or type(expected_size) is not int or expected_size<=0:
        raise AnchorError("Exact expected disk fingerprint and size required")
    pid=select_game(backend.processes())
    with backend.open(pid,query_regions=True) as handle:
        path=backend.image_path(handle)
        actual=fingerprint_file(Path(path))
        if actual!={"executable_sha256":expected_sha256,"executable_size":expected_size} or backend.image_path(handle)!=path:
            raise AnchorError("Game build identity does not match; no game memory read")
        result=run_differential(backend,handle,a,b)
        if backend.image_path(handle)!=path or fingerprint_file(Path(path))!=actual:
            raise AnchorError("Game build changed; observation rejected")
        return {"game":"nioh2.exe","build":actual,**result}
