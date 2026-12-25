"""Bounded read-only observation of user-supplied game UI anchors; not a decoder.

No raw bytes, process addresses, paths, or unknown strings leave this module.
A candidate co-occurrence can be static UI/cache/unrelated data. No inventory
ownership or field-layout claim is ever made.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import re
import struct
import time

MAX_BYTES=64*1024*1024
MAX_REGION_QUERIES=50000
MAX_SECONDS=6.0
CHUNK=4096
MAX_SEGMENT=63
RADIUS=96

class AnchorError(RuntimeError):
    pass

@dataclass(frozen=True)
class Anchors:
    name:str
    level:int
    familiarity:int
    base_attack:int
    break_value:int
    block:int

    def __post_init__(self):
        if not isinstance(self.name,str) or not 4<=len(self.name)<=96 or any(not c.isprintable() for c in self.name):
            raise AnchorError("Use the exact displayed item name (4–96 printable characters)")
        for n in self.values.values():
            if type(n) is not int or not 0<=n<=65535:
                raise AnchorError("Anchor numbers must be displayed integers between 0 and 65535")
        if len(set(self.values.values()))!=len(self.values):
            raise AnchorError("Use distinct observed anchor numbers for this diagnostic")

    @property
    def values(self):
        return {"level":self.level,"familiarity":self.familiarity,"base_attack":self.base_attack,
                "break":self.break_value,"block":self.block}

@dataclass(frozen=True)
class Region:
    base:int
    size:int
    state:int
    protect:int
    kind:int

    @property
    def eligible(self):
        # MEM_COMMIT, MEM_PRIVATE, PAGE_READONLY or PAGE_READWRITE.
        # Exclude executable, guard, inaccessible, mapped/image memory and
        # any other flags. Do not modify protection or lock/suspend pages.
        return self.state==0x1000 and self.kind==0x20000 and self.protect in (0x02,0x04)

def _all_at(data:bytes,needle:bytes,start=0,end=None):
    if end is None:
        end=len(data)
    pos=data.find(needle,start,end)
    while pos>=0:
        yield pos
        pos=data.find(needle,pos+1,end)

class Matcher:
    def __init__(self,anchors:Anchors):
        self.anchors=anchors
        self.names=(anchors.name.encode("utf-8"),anchors.name.encode("utf-16-le"))
        self.packed={width:{key:struct.pack("<H" if width==2 else "<I",value)
                            for key,value in anchors.values.items()} for width in (2,4)}
        self.counts=Counter()
        self.patterns={2:Counter(),4:Counter()}

    def observe_page(self,data:bytes):
        if not isinstance(data,bytes) or not 1<=len(data)<=CHUNK:
            raise AnchorError("Invalid bounded observation page")
        self.counts["name_utf8"]+=sum(1 for _ in _all_at(data,self.names[0]))
        self.counts["name_utf16le"]+=sum(1 for _ in _all_at(data,self.names[1]))
        # Search around the observed displayed Base Attack; offsets relative
        # to it are hypothesis-only, not virtual addresses. Require natural
        # alignment within the page; no cross-page inference.
        for width,packed in self.packed.items():
            for at in _all_at(data,packed["base_attack"]):
                if at%width:
                    continue
                start=max(0,at-RADIUS);end=min(len(data),at+RADIUS+width)
                options={}
                for key in ("level","familiarity","break","block"):
                    options[key]=[p-at for p in _all_at(data,packed[key],start,end) if p%width==0]
                if not options["level"] or not options["familiarity"]:
                    continue
                self.counts[f"u{width*8}_three_value_windows"]+=1
                if not options["break"] or not options["block"]:
                    continue
                self.counts[f"u{width*8}_five_value_windows"]+=1
                if all(len(x)==1 for x in options.values()):
                    signature=tuple(options[k][0] for k in ("level","familiarity","break","block"))
                    # Bounded collection; still count all windows.
                    if len(self.patterns[width])<128 or signature in self.patterns[width]:
                        self.patterns[width][signature]+=1

    def report(self):
        keys=("name_utf8","name_utf16le","u16_three_value_windows","u16_five_value_windows",
              "u32_three_value_windows","u32_five_value_windows")
        patterns={}
        for width,counts in self.patterns.items():
            patterns[f"u{width*8}"]=[{"relative_to_base_attack":{"level":v[0],"familiarity":v[1],"break":v[2],"block":v[3]},
                                      "matches":n} for v,n in counts.most_common(8)]
        return {"counts":{k:self.counts[k] for k in keys},"relative_patterns":patterns,
                "scope":"page-local exact strings and aligned integer co-occurrence; hypotheses only"}

def scan_regions(backend,handle,anchors:Anchors,segment:int,*,budget=MAX_BYTES,seconds=MAX_SECONDS,now=time.monotonic):
    if type(segment) is not int or not 0<=segment<=MAX_SEGMENT:
        raise AnchorError("Segment outside bounded range")
    if type(budget) is not int or not 1<=budget<=MAX_BYTES or not 0<seconds<=MAX_SECONDS:
        raise AnchorError("Observation budget invalid")
    start=now()
    skip=segment*budget
    matcher=Matcher(anchors)
    read=0; attempted=0; checked=0; eligible=0
    stop="address-space-end"
    last_end=0
    try:
        # Backend yields VirtualQueryEx results with its own maximum query bound.
        for region in backend.regions(handle):
            if now()-start>=seconds:
                stop="time-budget";break
            checked+=1
            if checked>MAX_REGION_QUERIES:
                stop="region-budget";break
            if not isinstance(region,Region) or region.base<last_end or region.size<=0 or region.base+region.size>2**64:
                raise AnchorError("Invalid or changed region map")
            last_end=region.base+region.size
            if not region.eligible:
                continue
            eligible+=1
            if skip>=region.size:
                skip-=region.size;continue
            base=region.base+skip;skip=0
            remaining=region.base+region.size-base
            while remaining and attempted<budget:
                if now()-start>=seconds:
                    stop="time-budget";break
                n=min(CHUNK,remaining,budget-attempted)
                attempted+=n
                # A failed/partial read is a hard stop, not permission to
                # bypass, retry with stronger access, or read different pages.
                data=backend.read_exact(handle,base,n)
                if len(data)!=n:
                    raise AnchorError("Partial observation; discarded")
                read+=n
                matcher.observe_page(data)
                base+=n;remaining-=n
            if stop=="time-budget":
                break
            if attempted>=budget:
                stop="byte-budget";break
    except AnchorError:
        raise
    return {"read_bytes":read,"attempted_bytes":attempted,"regions_checked":checked,"eligible_regions":eligible,
            "segment":segment,"stop":stop,"duration_ms":round((now()-start)*1000),
            "inventory":"unverified","live_layout_verified":False,**matcher.report()}

def observe_game(backend,anchors,expected_sha256,expected_size,segment,*,select_game,fingerprint_file):
    from pathlib import Path
    if not isinstance(expected_sha256,str) or not re.fullmatch(r"[a-f0-9]{64}",expected_sha256) or type(expected_size) is not int or expected_size<=0:
        raise AnchorError("Exact expected disk fingerprint and size required")
    pid=select_game(backend.processes())
    # No process handle with write/operation/administrative rights.
    with backend.open(pid,query_regions=True) as handle:
        path=backend.image_path(handle)
        actual=fingerprint_file(Path(path))
        if actual!={"executable_sha256":expected_sha256,"executable_size":expected_size} or backend.image_path(handle)!=path:
            raise AnchorError("Game build identity does not match; no game memory read")
        result=scan_regions(backend,handle,anchors,segment)
        if backend.image_path(handle)!=path or fingerprint_file(Path(path))!=actual:
            raise AnchorError("Game build changed; observation rejected")
        return {"status":"anchor-observation","game":"nioh2.exe","build":actual,**result}
