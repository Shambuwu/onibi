"""One user-driven offline familiarity observation, not an inventory reader.

Test exact displayed scalar representations and a historical save-format
hundredths hypothesis. Keep only bounded ephemeral candidate positions;
never export addresses, raw values, bytes, or pointers. The user must change
the SAME equipped weapon's actual familiarity and close the item menu.
"""
from array import array
from bisect import bisect_right
from collections import Counter
from pathlib import Path
import re
import struct
import time

from anchor_observe import AnchorError,CHUNK,Region
from full_observe import checked_map,eligible
from full_reference_observe import scan_pass,MAX_BYTES,MAX_SECONDS
from diagnostic_session import SessionFiles

MAX_CANDIDATES=400_000 # per encoding; no silent truncation
ENCODINGS=("u16","u32","u32-hundredths")
MAX_PHASE_SECONDS=60
PROMPT_SECONDS=150
SOURCE="https://github.com/sterben-Dev10/SaveWizard-Resources/blob/main/SaveWizard-Codes/Noah%202%20Codes%20%5BSaveWizard%5D.txt"

def valid_display(n):
    if type(n) is not int or not 1<=n<=999:
        raise AnchorError("Use displayed familiarity from 1 to 999")
    return n

def matches(data,at,encoding,value):
    width=2 if encoding=="u16" else 4
    if at<0 or at+width>len(data):return False
    raw=int.from_bytes(data[at:at+width],"little")
    return value*100<=raw<value*100+100 if encoding=="u32-hundredths" else raw==value

class CandidateScan:
    def __init__(self,value,limit=MAX_CANDIDATES):
        self.value=valid_display(value)
        if type(limit) is not int or not 1<=limit<=MAX_CANDIDATES:
            raise AnchorError("Invalid candidate budget")
        self.limit=limit
        self.positions={k:array("Q") for k in ENCODINGS}
        self.hits=Counter();self.capped=set()
    def collect(self,base,data,*,first,last):
        v=self.value
        for key in ENCODINGS:
            if key in self.capped:continue
            width=2 if key=="u16" else 4
            if key=="u32-hundredths":
                # Only one/two possible high 24-bit values for 100 integers.
                needles=[(n.to_bytes(3,"little"),1) for n in range((v*100)>>8,((v*100+99)>>8)+1)]
            else:needles=[(v.to_bytes(width,"little"),0)]
            found=[]
            for needle,shift in needles:
                p=data.find(needle,max(0,first-base+shift))
                while p>=0 and base+p-shift<last:
                    at=p-shift;address=base+at
                    if address>=first and address%width==0 and matches(data,at,key,v):
                        self.hits[key]+=1;found.append(address)
                        if len(self.positions[key])+len(found)>self.limit:
                            self.capped.add(key);break
                    p=data.find(needle,p+1)
                if key in self.capped:break
            if key in self.capped:
                # A cap cannot be treated as a representative complete set.
                self.positions[key]=array("Q")
            else:self.positions[key].extend(sorted(found))

def map_region(plan,bases,address,width):
    i=bisect_right(bases,address)-1
    if i<0:return None
    r=plan[i]
    return r if r.base<=address and address+width<=r.base+r.size else None

def recheck(backend,handle,plan,positions,value,*,now=time.monotonic):
    valid_display(value);start=now();read=skipped=checked=0;stop="complete"
    matched={key:array("Q") for key in ENCODINGS}
    # Group candidates into page-sized bounded windows; no new candidate search.
    bases=[r.base for r in plan];groups={}
    for key,addrs in positions.items():
        width=2 if key=="u16" else 4
        for idx,addr in enumerate(addrs):
            if idx%4096==0 and now()-start>=MAX_PHASE_SECONDS:
                return matched,{"stop":"time-budget","read_bytes":0,"positions_checked":0,"mapping_skips":skipped,"unstable_survivor_regions":0,"duration_ms":round((now()-start)*1000)}
            if len(groups)>MAX_CANDIDATES*len(ENCODINGS):
                raise AnchorError("Candidate page budget exceeded")
            r=map_region(plan,bases,addr,width)
            if r is None:skipped+=1;continue
            start_page=r.base+((addr-r.base)//CHUNK)*CHUNK
            if addr+width>min(start_page+CHUNK,r.base+r.size):
                # Native aligned words cannot straddle a normal aligned page.
                skipped+=1;continue
            groups.setdefault((r,start_page),[]).append((addr,key,width))
    checked_regions={}
    for (r,base),entries in sorted(groups.items(),key=lambda x:x[0][1]):
        if now()-start>=MAX_PHASE_SECONDS:stop="time-budget";break
        try:
            if r not in checked_regions:checked_regions[r]=backend.region_at(handle,r.base)==r
        except (RuntimeError,OSError):stop="region-query-failed";break
        if not checked_regions[r]:skipped+=len(entries);continue
        n=min(CHUNK,r.base+r.size-base)
        if read+n>MAX_BYTES:stop="byte-budget";break
        try:data=backend.read_exact(handle,base,n)
        except (RuntimeError,OSError):stop="read-failed";break
        if not isinstance(data,bytes) or len(data)!=n:stop="partial-read";break
        read+=n
        for addr,key,width in entries:
            checked+=1
            if matches(data,addr-base,key,value):matched[key].append(addr)
    # Revalidate each region holding survivors, not any unrelated process.
    survivor_regions={map_region(plan,bases,a,2 if k=="u16" else 4) for k,arr in matched.items() for a in arr}
    try:stable={r for r in survivor_regions if r is not None and backend.region_at(handle,r.base)==r}
    except (RuntimeError,OSError):stable=set();stop="region-query-failed"
    for k,arr in matched.items():
        matched[k]=array("Q",(a for a in arr if map_region(plan,bases,a,2 if k=="u16" else 4) in stable))
    if stop in ("read-failed","partial-read","region-query-failed"):
        matched={k:array("Q") for k in ENCODINGS}
    return matched,{"stop":stop,"read_bytes":read,"positions_checked":checked,"mapping_skips":skipped,
                    "unstable_survivor_regions":len(survivor_regions-stable),"duration_ms":round((now()-start)*1000)}

def summarize(candidates,positions):
    return [{"encoding":k,"baseline_matches_lower":candidates.hits[k],"candidate_cap_hit":k in candidates.capped,
             "retained":len(positions[k])} for k in ENCODINGS]

def run_familiarity(backend,handle,initial,confirm,*,progress=None,now=time.monotonic,budget=MAX_BYTES,seconds=MAX_SECONDS,validate=lambda:None):
    c=CandidateScan(initial)
    plan=tuple(r for r in checked_map(backend,handle) if eligible(r))
    validate()
    scan=scan_pass(backend,handle,c.collect,4,budget=budget,seconds=seconds,now=now,progress=progress)
    validate()
    # Candidate positions must also belong to the initial mapped eligible region.
    bases=[r.base for r in plan]
    for k,arr in c.positions.items():c.positions[k]=array("Q",(a for a in arr if map_region(plan,bases,a,2 if k=="u16" else 4)))
    pos=c.positions
    out={"status":"familiarity-observation","inventory":"unverified","live_layout_verified":False,
         "baseline":scan,"baseline_candidates":summarize(c,pos),"phases":[],
         "source_hypothesis":SOURCE,"scope":"Observed value transitions only; historical scale-100 save hypothesis is not verified RAM or item ownership."}
    if scan["stop"] in ("read-failed","partial-read","region-query-failed") or not any(pos.values()):
        return out
    previous=initial
    for phase in (1,2):
        value=confirm(previous,phase)
        if value is None:break
        valid_display(value)
        if value<=previous:raise AnchorError("New observed familiarity must increase")
        validate()
        pos,stats=recheck(backend,handle,plan,pos,value,now=now)
        validate()
        out["phases"].append({"phase":phase,"observed_display":value,"stats":stats,"candidates":summarize(c,pos)})
        previous=value
        if stats["stop"]!="complete" or not any(pos.values()):break
    return out

def console_value(previous,phase):
    import msvcrt,sys
    if previous==999:return None
    print(f"Phase {phase}: use the SAME equipped weapon offline until familiarity increases. Read the new integer, close the equipment menu, return here, and type the new value then Enter. Esc stops.",file=sys.stderr,flush=True)
    end=time.monotonic()+PROMPT_SECONDS;digits=""
    while time.monotonic()<end:
        if not msvcrt.kbhit():time.sleep(.05);continue
        key=msvcrt.getwch()
        if key in ("\x03","\x1b"):return None
        if key=="\b": digits=digits[:-1];continue
        if key.isascii() and key.isdigit() and len(digits)<3:digits+=key;continue
        if key=="\r":
            if digits and previous<int(digits)<=999:return int(digits)
            print("Enter a displayed familiarity greater than the previous value, or Esc to stop.",file=sys.stderr,flush=True);digits=""
    return None

def observe_game_session(backend,initial,expected_sha256,expected_size,directory,version,*,select_game,fingerprint_file,confirm=console_value):
    valid_display(initial)
    if initial>=999 or not isinstance(expected_sha256,str) or not re.fullmatch(r"[a-f0-9]{64}",expected_sha256) or type(expected_size) is not int or expected_size<=0:
        raise AnchorError("Require exact build identity and non-max familiarity")
    pid=select_game(backend.processes())
    with backend.open(pid,query_regions=True) as handle:
        path=backend.image_path(handle);actual=fingerprint_file(Path(path))
        def validate():
            if backend.image_path(handle)!=path or fingerprint_file(Path(path))!=actual:raise AnchorError("Game changed")
        if actual!={"executable_sha256":expected_sha256,"executable_size":expected_size}:raise AnchorError("Game build mismatch")
        validate()
        f=SessionFiles(directory);f.publish("session.json",{"version":version,"session":f.token,"measurement":"familiarity-change","offline_user_confirmed":True,"inventory":"unverified","operation":"foreground-user-input-only"})
        reason="completed";count=0
        try:
            result=run_familiarity(backend,handle,initial,confirm,validate=validate,
                progress=lambda n,total:print(f"Baseline: {n/1024**3:.2f} / {total/1024**3:.2f} GiB",flush=True))
            f.publish("result-1.json",{"version":version,"session":f.token,"sequence":1,"game":"nioh2.exe","build":actual,**result})
            count=1
        except KeyboardInterrupt:reason="user-stopped"
        except (RuntimeError,ValueError,OSError):reason="withheld-invalid-input-or-access"
        finally:
            f.publish("closed.json",{"version":version,"session":f.token,"status":reason,"measurements":count})
        print(f"Familiarity observation ended: {reason}.",flush=True)
        return reason
