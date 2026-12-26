"""User-started Onibi data export session, not a command runner.

A fixed reference observation is selected at launch. A small request file can
ask to repeat *that observation* only. No path, command, argument, executable,
address, network destination, or operation can be supplied in the request.
"""
from pathlib import Path
import json
import os
import secrets
import stat
import time

MAX_SESSION_SECONDS=900
MAX_RUNS=3
MIN_INTERVAL_SECONDS=120
MAX_MEASURE_SECONDS=165
MAX_REQUEST_BYTES=512
MAX_RESULT_BYTES=256*1024
REPARSE=0x400

class SessionError(ValueError):
    pass

def _linked(st):
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st,"st_file_attributes",0)&REPARSE)

def _directory(path):
    if not path.is_absolute() or ".." in path.parts:
        raise SessionError("Session directory must be absolute")
    for p in (*reversed(path.parents),path):
        st=p.lstat()
        if _linked(st) or not stat.S_ISDIR(st.st_mode):
            raise SessionError("Session directory must not contain links or reparse points")
    return path.lstat()

def _key(st):
    return st.st_dev,st.st_ino

class SessionFiles:
    def __init__(self,path):
        self.path=Path(path)
        if not self.path.is_absolute() or self.path.name in ("",".","..") or ".." in self.path.parts:
            raise SessionError("Choose a fresh absolute session folder")
        _directory(self.path.parent)
        # Exclusive new directory, never overwrite/truncate earlier diagnostics.
        self.path.mkdir()
        self.identity=_key(_directory(self.path))
        self.token=secrets.token_hex(16)
    def check(self):
        if _key(_directory(self.path))!=self.identity:
            raise SessionError("Session folder identity changed")
    def publish(self,name,value):
        self.check()
        if name not in ("session.json","closed.json",*(f"result-{n}.json" for n in range(1,MAX_RUNS+1))):
            raise SessionError("Invalid fixed output name")
        data=(json.dumps(value,separators=(",",":"),ensure_ascii=True)+"\n").encode("utf-8")
        if len(data)>MAX_RESULT_BYTES:
            raise SessionError("Aggregate report exceeds output budget")
        # No overwrite; readers wait for a complete JSON document.
        with (self.path/name).open("xb") as f:
            f.write(data);f.flush()
        self.check()
    def request(self,n):
        self.check()
        if type(n) is not int or not 2<=n<=MAX_RUNS:
            raise SessionError("Invalid fixed request sequence")
        p=self.path/f"request-{n}.json"
        try: before=p.lstat()
        except FileNotFoundError:return False
        if _linked(before) or not stat.S_ISREG(before.st_mode) or not 0<before.st_size<=MAX_REQUEST_BYTES:
            raise SessionError("Invalid request file")
        flags=os.O_RDONLY|getattr(os,"O_NOFOLLOW",0)|getattr(os,"O_BINARY",0)
        fd=os.open(p,flags)
        with os.fdopen(fd,"rb") as f:
            found=os.fstat(f.fileno())
            if _linked(found) or not stat.S_ISREG(found.st_mode) or _key(found)!=_key(before) or found.st_size!=before.st_size:
                raise SessionError("Request changed before reading")
            data=f.read(MAX_REQUEST_BYTES+1)
            after=os.fstat(f.fileno())
            if len(data)!=before.st_size or after.st_mtime_ns!=before.st_mtime_ns or after.st_size!=before.st_size:
                raise SessionError("Request changed while reading")
        if _key(p.lstat())!=_key(before):
            raise SessionError("Request identity changed")
        self.check()
        def pairs(xs):
            d={}
            for key,v in xs:
                if key in d: raise SessionError("Duplicate request field")
                d[key]=v
            return d
        try:
            q=json.loads(data.decode("utf-8"),object_pairs_hook=pairs)
        except (UnicodeError,json.JSONDecodeError):
            raise SessionError("Malformed request")
        if not isinstance(q,dict) or set(q)!={"session","operation","sequence"} or q["session"]!=self.token or q["operation"]!="refresh" or type(q["sequence"]) is not int or q["sequence"]!=n:
            raise SessionError("Request must be the fixed session refresh")
        return True

MEASUREMENTS={"exact-name-reference":"full-reference-observation","locale-key-header":"locale-key-observation","scaled-record-header":"scaled-record-observation","record-topology-header":"record-topology-observation","record-lattice-header":"record-lattice-observation","record-neighbors-header":"record-neighbor-observation","record-inventory-header":"record-inventory-observation","equipment-preview-header":"equipment-preview-observation"}

def _interrupted(result):
    if result.get("status") not in MEASUREMENTS.values():
        return True
    for part in ("name_pass","reference_pass","scan"):
        p=result.get(part)
        if isinstance(p,dict) and p.get("stop") in ("read-failed","partial-read","region-query-failed"):
            return True
    return False

def run_session(directory,measure,version,*,measurement="exact-name-reference",now=time.monotonic,sleep=time.sleep,report=print):
    """Fixed callable compiled into Onibi; request cannot alter it."""
    if measurement not in MEASUREMENTS: raise SessionError("Unknown fixed measurement")
    f=SessionFiles(directory);begin=now();deadline=begin+MAX_SESSION_SECONDS
    f.publish("session.json",{"version":version,"session":f.token,"operation":"refresh",
                              "measurement":measurement,"max_runs":MAX_RUNS,
                              "session_seconds":MAX_SESSION_SECONDS,"initial_automatic":True,
                              "minimum_seconds_between_starts":MIN_INTERVAL_SECONDS,"offline_user_confirmed":True,
                              "inventory":"unverified"})
    report(f"Onibi diagnosis session: {f.path} | fixed read-only {measurement} observation | Ctrl+C to stop.")
    reason="completed";n=1;complete=0;last=begin-MIN_INTERVAL_SECONDS
    try:
        while n<=MAX_RUNS:
            t=now()
            if t+MAX_MEASURE_SECONDS>deadline:
                reason="session-expired";break
            if n>1 and (t-last<MIN_INTERVAL_SECONDS or not f.request(n)):
                sleep(1);continue
            f.check()
            last=t
            report(f"Measurement {n}/{MAX_RUNS} started.")
            result=measure()
            # This data is produced by compiled bounded Onibi observation,
            # never by the request file. Enforce the expected aggregate shape.
            if not isinstance(result,dict) or result.get("status")!=MEASUREMENTS[measurement] or result.get("live_layout_verified") is not False or result.get("inventory")!="unverified":
                raise SessionError("Unexpected measurement result")
            f.publish(f"result-{n}.json",{"version":version,"session":f.token,"sequence":n,**result})
            complete+=1
            if _interrupted(result):
                reason="observation-interrupted";break
            report(f"Measurement {n} saved.")
            n+=1
    except KeyboardInterrupt:
        reason="user-stopped"
    except (RuntimeError,ValueError,OSError) as exc:
        # Do not expose private paths, request text, or OS details.
        reason="withheld-invalid-request-or-access"
        report("Diagnosis stopped: invalid request or unavailable game/local access.")
    finally:
        try: f.publish("closed.json",{"version":version,"session":f.token,"status":reason,"measurements":complete})
        except (SessionError,OSError):pass
    report(f"Onibi diagnostic session ended: {reason}.")
    return {"status":reason,"measurements":complete}


def session_self_test(version):
    """Exercise the actual local file protocol with fictional aggregate results."""
    from tempfile import TemporaryDirectory
    with TemporaryDirectory() as tmp:
        target=Path(tmp)/"fictional-session";clock=[0.0];calls=[]
        def now():return clock[0]
        def sleep(seconds):
            clock[0]+=seconds
            if clock[0]==120:
                info=json.loads((target/"session.json").read_text(encoding="utf-8"))
                (target/"request-2.json").write_text(json.dumps({"session":info["session"],"operation":"refresh","sequence":2}),encoding="utf-8")
            if clock[0]==240:
                # Any extra field/operation is rejected before a third measurement.
                info=json.loads((target/"session.json").read_text(encoding="utf-8"))
                (target/"request-3.json").write_text(json.dumps({"session":info["session"],"operation":"refresh","sequence":3,"unexpected":"rejected"}),encoding="utf-8")
        def measure():
            calls.append(clock[0])
            return {"status":"full-reference-observation","inventory":"unverified","live_layout_verified":False,
                    "name_pass":{"stop":"address-space-end","read_bytes":21},"reference_pass":None}
        result=run_session(target,measure,version,now=now,sleep=sleep,report=lambda _:None)
        summary=json.loads((target/"closed.json").read_text(encoding="utf-8"))
        if calls!=[0,120] or result!={"status":"withheld-invalid-request-or-access","measurements":2} or summary["measurements"]!=2 or (target/"result-3.json").exists():
            raise SessionError("Diagnostic session fixture failed")
        for i in (1,2):
            item=json.loads((target/f"result-{i}.json").read_text(encoding="utf-8"))
            if item["sequence"]!=i or item["name_pass"]["read_bytes"]!=21 or item["live_layout_verified"] is not False:
                raise SessionError("Diagnostic report fixture failed")
        return {"status":"pass","fixture":"synthetic-session-files","measurements":2,"malformed_request_rejected":True,"live_verified":False}
