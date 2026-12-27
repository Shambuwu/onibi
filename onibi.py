"""Onibi 0.1.38: offline build-advisor scaffold, not a game decoder."""
from __future__ import annotations

import argparse
import ctypes as C
import hashlib
from ctypes import wintypes as W
import json
import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath
from typing import Iterator

from inventory import InventoryError, synthetic_demo
from gear_compare import compare_swap,compare_demo
from inventory import Slot
from gear_rules import analyze_gear, gear_demo, Group, GroupKind, declared_set_context
from weight_preview import parse_weight_preview
from gear_planner import plan_set, planner_demo
from multi_planner import plan_multi, multi_demo, parse_goal
from character_profile import profile_template, read_profile_file, synthetic_profile_demo
from manual_inventory import manual_template, read_manual_file
from core_planner import core_demo, read_core_file
from core_fusion import fusion_demo, read_fusion_file
from build_brief import build_brief, brief_demo
from loadout_budget import loadout_demo, manual_template as loadout_template, read_loadout_file
from temper_preview import temper_demo, manual_template as temper_template, read_temper_file
from remodel_preview import remodel_demo, manual_template as remodel_template, read_remodel_file
from forge_recipe import forge_demo, manual_template as forge_template, read_forge_file
from soul_batch import batch_demo, read_batch_file
from soul_planner import planner_demo as soul_plan_demo, read_planner_file
from soul_match import soul_demo, manual_template as soul_template, read_soul_file
from skill_plan import skill_demo, manual_template as skill_template, read_skill_file
from progression import progression_demo, manual_template as progress_template, read_progress_file

VERSION = "0.1.86"
GAME = "nioh2.exe"
MAX_READ = 4096
MAX_EXE_BYTES = 512 * 1024 * 1024
PROCESS_VM_READ = 0x0010
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_QUERY_INFORMATION = 0x0400
ACCESS = PROCESS_VM_READ | PROCESS_QUERY_LIMITED_INFORMATION
TH32CS_SNAPPROCESS = 0x00000002
ERROR_NO_MORE_FILES = 18
FIXTURE = b"ONIBI-fixture-v1\x00\x19\x00\x00\x00"

class ProbeError(RuntimeError):
    pass


def require_windows() -> None:
    if sys.platform != "win32" or C.sizeof(C.c_void_p) != 8:
        raise ProbeError("64-bit Windows with 64-bit Python is required")


def select_game(processes: list[tuple[int, str]]) -> int:
    matches = sorted({pid for pid, name in processes if name.casefold() == GAME and pid > 0})
    if not matches:
        raise ProbeError("Nioh 2 is not running")
    if len(matches) != 1:
        raise ProbeError("Multiple Nioh 2 processes found; close extra instances")
    return matches[0]


def check_read(address: int, length: int) -> None:
    if type(address) != int or type(length) != int:
        raise ProbeError("Invalid address or read length")
    limit = (1 << (C.sizeof(C.c_void_p) * 8)) - 1
    if address <= 0 or not 1 <= length <= MAX_READ or address > limit - (length - 1):
        raise ProbeError("Read outside allowed bounds")


class PROCESSENTRY32W(C.Structure):
    _fields_ = [("dwSize", W.DWORD), ("cntUsage", W.DWORD), ("th32ProcessID", W.DWORD),
                ("th32DefaultHeapID", C.c_size_t), ("th32ModuleID", W.DWORD),
                ("cntThreads", W.DWORD), ("th32ParentProcessID", W.DWORD),
                ("pcPriClassBase", W.LONG), ("dwFlags", W.DWORD), ("szExeFile", W.WCHAR * 260)]


class MEMORY_BASIC_INFORMATION64(C.Structure):
    _fields_ = [("base", C.c_uint64), ("allocation_base", C.c_uint64),
                ("allocation_protect", C.c_uint32), ("alignment1", C.c_uint32),
                ("region_size", C.c_uint64), ("state", C.c_uint32),
                ("protect", C.c_uint32), ("kind", C.c_uint32), ("alignment2", C.c_uint32)]


class WinReadOnly:
    def __init__(self) -> None:
        require_windows()
        self.k = C.WinDLL("kernel32", use_last_error=True)
        self._bind("CreateToolhelp32Snapshot", [W.DWORD, W.DWORD], W.HANDLE)
        self._bind("Process32FirstW", [W.HANDLE, C.POINTER(PROCESSENTRY32W)], W.BOOL)
        self._bind("Process32NextW", [W.HANDLE, C.POINTER(PROCESSENTRY32W)], W.BOOL)
        self._bind("OpenProcess", [W.DWORD, W.BOOL, W.DWORD], W.HANDLE)
        self._bind("CloseHandle", [W.HANDLE], W.BOOL)
        self._bind("QueryFullProcessImageNameW", [W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD)], W.BOOL)
        self._bind("VirtualQueryEx", [W.HANDLE, C.c_void_p, C.POINTER(MEMORY_BASIC_INFORMATION64), C.c_size_t], C.c_size_t)
        self._bind("ReadProcessMemory", [W.HANDLE, C.c_void_p, C.c_void_p, C.c_size_t, C.POINTER(C.c_size_t)], W.BOOL)

    def _bind(self, name, args, result):
        f = getattr(self.k, name)
        f.argtypes, f.restype = args, result

    @staticmethod
    def error(operation):
        return ProbeError(f"{operation} failed (Windows error {C.get_last_error()}); stopping without escalating privileges")

    def processes(self) -> list[tuple[int, str]]:
        handle = self.k.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if handle in (None, C.c_void_p(-1).value):
            raise self.error("Process snapshot")
        try:
            entry = PROCESSENTRY32W()
            entry.dwSize = C.sizeof(entry)
            result = []
            ok = self.k.Process32FirstW(handle, C.byref(entry))
            while ok:
                result.append((int(entry.th32ProcessID), entry.szExeFile))
                ok = self.k.Process32NextW(handle, C.byref(entry))
            if C.get_last_error() != ERROR_NO_MORE_FILES:
                raise self.error("Process enumeration")
            return result
        finally:
            self.k.CloseHandle(handle)

    @contextmanager
    def open(self, pid, *, query_regions=False) -> Iterator[int]:
        mask = (PROCESS_VM_READ | PROCESS_QUERY_INFORMATION) if query_regions else ACCESS
        handle = self.k.OpenProcess(mask, False, pid)
        if not handle:
            raise self.error("OpenProcess")
        try:
            yield handle
        finally:
            self.k.CloseHandle(handle)

    def image_path(self, handle) -> str:
        size = W.DWORD(32768)
        buf = C.create_unicode_buffer(size.value)
        if not self.k.QueryFullProcessImageNameW(handle, 0, buf, C.byref(size)):
            raise self.error("Executable identity query")
        return buf.value

    def image_name(self, handle) -> str:
        return PureWindowsPath(self.image_path(handle)).name

    def region_at(self, handle, address):
        from anchor_observe import Region
        info=MEMORY_BASIC_INFORMATION64()
        size=self.k.VirtualQueryEx(handle,C.c_void_p(address),C.byref(info),C.sizeof(info))
        if not size:
            raise self.error("VirtualQueryEx")
        if size!=C.sizeof(info) or not info.region_size or not info.base<=address<info.base+info.region_size:
            raise ProbeError("Invalid queried region; stopping")
        return Region(info.base,info.region_size,info.state,info.protect,info.kind)

    def regions(self, handle):
        from anchor_observe import Region, MAX_REGION_QUERIES
        address=0
        for _ in range(MAX_REGION_QUERIES):
            info=MEMORY_BASIC_INFORMATION64()
            size=self.k.VirtualQueryEx(handle,C.c_void_p(address),C.byref(info),C.sizeof(info))
            if not size:
                if C.get_last_error()==87:  # ERROR_INVALID_PARAMETER: end of accessible address space
                    return
                raise self.error("VirtualQueryEx")
            if size!=C.sizeof(info) or not info.region_size or info.base<address:
                raise ProbeError("Invalid queried region; stopping")
            yield Region(info.base,info.region_size,info.state,info.protect,info.kind)
            address=info.base+info.region_size
            if address>=2**64:
                return
        raise ProbeError("Region query budget exhausted")

    def read_exact(self, handle, address: int, length: int) -> bytes:
        check_read(address, length)
        buf = C.create_string_buffer(length)
        actual = C.c_size_t()
        if not self.k.ReadProcessMemory(handle, C.c_void_p(address), buf, length, C.byref(actual)):
            raise self.error("ReadProcessMemory")
        if actual.value != length:
            raise ProbeError("Partial read; discarding observation")
        return buf.raw


def fingerprint_file(path: Path) -> dict:
    """Return local build identity without copying executable bytes or path."""
    if path.name.casefold() != GAME:
        raise ProbeError("Fingerprint target is not Nioh 2")
    def identity(info):
        return (info.st_size, info.st_mtime_ns, info.st_ino, info.st_dev)
    sha = hashlib.sha256()
    read = 0
    with path.open("rb") as f:
        start = os.fstat(f.fileno())
        if not 0 < start.st_size <= MAX_EXE_BYTES:
            raise ProbeError("Executable size outside fingerprint budget")
        while chunk := f.read(1024 * 1024):
            read += len(chunk)
            if read > start.st_size:
                raise ProbeError("Executable changed during fingerprint")
            sha.update(chunk)
        end = os.fstat(f.fileno())
        if read != start.st_size or identity(start) != identity(end) or identity(end) != identity(path.stat()):
            raise ProbeError("Executable changed during fingerprint")
    return {"executable_size": read, "executable_sha256": sha.hexdigest()}


def probe_game(backend, fingerprint=False) -> dict:
    """Open exact game identity only. No addresses are known or read yet."""
    pid = select_game(backend.processes())
    with backend.open(pid) as handle:
        if backend.image_name(handle).casefold() != GAME:
            raise ProbeError("Target changed; stopping")
        result = {"status": "access-ready", "game": GAME, "inventory": "unverified", "read_bytes": 0}
        if fingerprint:
            image_path = backend.image_path(handle)
            result["build"] = fingerprint_file(Path(image_path))
            if backend.image_path(handle) != image_path or backend.image_name(handle).casefold() != GAME:
                raise ProbeError("Target changed during fingerprint")
        return result


def fixture_process() -> None:
    buf = C.create_string_buffer(FIXTURE)
    print(json.dumps({"address": C.addressof(buf), "length": len(FIXTURE)}), flush=True)
    sys.stdin.readline()


def self_test(backend) -> dict:
    command = [sys.executable, "_fixture"] if getattr(sys, "frozen", False) else [sys.executable, os.path.abspath(__file__), "_fixture"]
    child = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        raw = child.stdout.readline()
        if not raw:
            raise ProbeError("Fixture process failed")
        fixture = json.loads(raw)
        with backend.open(child.pid) as handle:
            result = backend.read_exact(handle, fixture["address"], fixture["length"])
            if result != FIXTURE:
                raise ProbeError("Synthetic cross-process bytes did not match")
        return {"status": "pass", "read_bytes": len(FIXTURE), "fixture": "synthetic-child-process"}
    finally:
        if child.stdin:
            child.stdin.close()
        try:
            child.wait(timeout=3)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
        if child.stdout:
            child.stdout.close()


def anchor_fixture_process() -> None:
    import struct
    buf = C.create_string_buffer(512)
    data=b"Example Fists"+b"\x00"*(64-len(b"Example Fists"))+struct.pack("<5I",123,234,345,456,567)
    C.memmove(buf,data,len(data))
    print(json.dumps({"address":C.addressof(buf),"length":512}),flush=True)
    sys.stdin.readline()


def anchor_self_test(backend):
    from anchor_observe import Anchors, Matcher
    command=[sys.executable,"_anchor_fixture"] if getattr(sys,"frozen",False) else [sys.executable,os.path.abspath(__file__),"_anchor_fixture"]
    child=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
    try:
        line=child.stdout.readline()
        if not line:
            raise ProbeError("Anchor fixture failed")
        fixture=json.loads(line)
        with backend.open(child.pid,query_regions=True) as handle:
            addr=fixture["address"]
            # Query region containing our fixture directly, no game scan.
            info=MEMORY_BASIC_INFORMATION64()
            size=backend.k.VirtualQueryEx(handle,C.c_void_p(addr),C.byref(info),C.sizeof(info))
            if size!=C.sizeof(info) or not info.base<=addr<info.base+info.region_size:
                raise ProbeError("Fixture region query failed")
            data=backend.read_exact(handle,addr,fixture["length"])
            matcher=Matcher(Anchors("Example Fists",123,234,345,456,567))
            matcher.observe_page(data)
            report=matcher.report()
            if report["counts"]["u32_five_value_windows"]!=1 or report["counts"]["name_utf8"]!=1:
                raise ProbeError("Fixture observation mismatch")
            return {"status":"pass","fixture":"synthetic-anchor-child","read_bytes":512,"live_layout_verified":False,**report}
    finally:
        if child.stdin:
            child.stdin.close()
        try:
            child.wait(timeout=3)
        except subprocess.TimeoutExpired:
            child.kill();child.wait()
        if child.stdout:
            child.stdout.close()


def differential_fixture_process():
    import struct
    buf=C.create_string_buffer(512)
    def set_fixture(m):
        name=b"Example Fists" if m=="A" else b"Example Sword"
        vals=(123,234,345,456,567,678) if m=="A" else (124,235,346,457,568,679)
        data=name+b"\x00"*(64-len(name))+struct.pack("<6I",*vals)
        C.memset(buf,0,512)
        C.memmove(buf,data,len(data))
    set_fixture("A")
    print(json.dumps({"address":C.addressof(buf),"length":512}),flush=True)
    for line in sys.stdin:
        v=line.strip()
        if v not in ("A","B"):
            return
        set_fixture(v)
        print("ready",flush=True)


def differential_self_test(backend):
    from differential_observe import Sample,Candidates,phase
    command=[sys.executable,"_diff_fixture"] if getattr(sys,"frozen",False) else [sys.executable,os.path.abspath(__file__),"_diff_fixture"]
    child=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
    try:
        line=child.stdout.readline()
        if not line:
            raise ProbeError("Differential fixture failed")
        fixture=json.loads(line)
        with backend.open(child.pid,query_regions=True) as handle:
            addr=fixture["address"]
            cand=Candidates(Sample("Example Fists",(123,234,345,456,567,678)),Sample("Example Sword",(124,235,346,457,568,679)))
            cand.add_page(addr,backend.read_exact(handle,addr,fixture["length"]))
            child.stdin.write("B\n");child.stdin.flush()
            if child.stdout.readline().strip()!="ready":
                raise ProbeError("Differential fixture B failed")
            changed,b=phase(backend,handle,cand,cand.positions,which="second")
            child.stdin.write("A\n");child.stdin.flush()
            if child.stdout.readline().strip()!="ready":
                raise ProbeError("Differential fixture A failed")
            returned,a=phase(backend,handle,cand,changed,which="first")
            r=cand.report(changed,returned)
            if len(r["confirmed_dynamic_fields"])!=7 or r["pages_with_multiple_dynamic_fields"]<1:
                raise ProbeError("Differential fixture mismatch")
            return {"status":"pass","fixture":"synthetic-differential-child","phase_B":b,"phase_A2":a,**r}
    finally:
        if child.stdin:
            child.stdin.close()
        try:
            child.wait(timeout=3)
        except subprocess.TimeoutExpired:
            child.kill();child.wait()
        if child.stdout:
            child.stdout.close()


def reference_fixture_process():
    import struct
    buf=C.create_string_buffer(8192)
    base=(C.addressof(buf)+4095)&~4095
    data=bytearray(4096)
    for name_at,ref_at,name,values in ((128,1024,"Example Fists",(123,234,345,456,567,678)),(512,2048,"Example Sword",(124,235,346,457,568,679))):
        text=name.encode("utf-16-le")
        data[name_at:name_at+len(text)]=text
        data[ref_at:ref_at+8]=struct.pack("<Q",base+name_at)
        data[ref_at+16:ref_at+40]=struct.pack("<6I",*values)
    C.memmove(base,bytes(data),len(data))
    print(json.dumps({"address":base,"length":len(data)}),flush=True)
    sys.stdin.readline()


def locale_fixture_process():
    import struct
    buf=C.create_string_buffer(8192)
    base=(C.addressof(buf)+4095)&~4095
    data=bytearray(4096)
    for name_at,ref_at,name,values,key in ((128,1024,"Example Fists",(123,234,345,456,567,678),0x76543210),
                                           (512,2048,"Example Sword",(124,235,346,457,568,679),0x76543212)):
        value=name.encode("utf-16-le")
        data[name_at-8:name_at]=struct.pack("<II",key,len(value)//2+1)
        data[name_at:name_at+len(value)]=value
        data[ref_at:ref_at+4]=struct.pack("<I",key)
        data[ref_at+16:ref_at+40]=struct.pack("<6I",*values)
    C.memmove(base,bytes(data),len(data))
    print(json.dumps({"address":base,"length":len(data)}),flush=True)
    sys.stdin.readline()


def reference_self_test(backend,full=False,locale=False,scaled=False):
    from reference_observe import ReferenceEvidence
    from differential_observe import Sample
    fixture_command="_scaled_record_fixture" if scaled else "_locale_fixture" if locale else "_reference_fixture"
    command=[sys.executable,fixture_command] if getattr(sys,"frozen",False) else [sys.executable,os.path.abspath(__file__),fixture_command]
    child=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
    try:
        line=child.stdout.readline()
        if not line:
            raise ProbeError("Reference fixture failed")
        fixture=json.loads(line)
        with backend.open(child.pid,query_regions=True) as handle:
            addr=fixture["address"]
            a=Sample("Example Fists",(123,234,345,456,567,678))
            b=Sample("Example Sword",(124,235,346,457,568,679))
            if full or locale or scaled:
                from anchor_observe import Region
                from full_observe import eligible
                from full_reference_observe import run_full_reference
                length=fixture["length"]; original=backend.region_at(handle,addr)
                if not eligible(original) or addr+length>original.base+original.size:
                    raise ProbeError("Unexpected reference fixture allocation")
                region=Region(addr,length,original.state,original.protect,original.kind)
                class FixtureBackend:
                    def regions(self,h):yield region
                    def region_at(self,h,p):
                        if not addr<=p<addr+length or backend.region_at(h,addr)!=original:
                            raise ProbeError("Reference fixture mapping changed")
                        return region
                    def read_exact(self,h,p,n):
                        if not addr<=p or p+n>addr+length:
                            raise ProbeError("Outside reference fixture")
                        return backend.read_exact(h,p,n)
                if scaled:
                    from scaled_record_observe import run_scaled_record,run_record_topology
                    from record_observe import RecordSample
                    result=run_scaled_record(FixtureBackend(),handle,a,b,RecordSample("A1B2",123,234),RecordSample("C3D4",124,235))
                    check=result["record_recheck"]
                    if not result["scan"]["coverage_complete"] or not check or [v["hundredths"] for v in check["rechecked"]]!=[1,1] or not any(p["pairs"]==1 and p["encoding"]=="hundredths" for p in check["same_region_serialized_stride_pairs"]):
                        raise ProbeError("Scaled record fixture mismatch")
                    top=run_record_topology(FixtureBackend(),handle,RecordSample("A1B2",123,234),RecordSample("C3D4",124,235))
                    group=next(g for g in top["record_recheck"]["topology"]["groups"] if g["id_order"]=="catalogue" and g["encoding"]=="hundredths")
                    if group["regions_both"]!=1 or group["relative_distance_rows"]!=[{"distance_bytes":144,"pairs":1}] or top["shared_profile_count"]!=0:
                        raise ProbeError("Record topology fixture mismatch")
                    # Exercise the actual on-disk diagnostic mode gate with the
                    # actual synthetic topology observation; no game access.
                    from tempfile import TemporaryDirectory
                    from diagnostic_session import run_session
                    with TemporaryDirectory() as temp:
                        target=Path(temp)/"topology-session"
                        def stop(_):raise KeyboardInterrupt
                        closure=run_session(target,lambda:top,VERSION,measurement="record-topology-header",now=lambda:0,sleep=stop,report=lambda _:None)
                        manifest=json.loads((target/"session.json").read_text(encoding="utf-8"));aggregate=json.loads((target/"result-1.json").read_text(encoding="utf-8"))
                        if closure!={"status":"user-stopped","measurements":1} or manifest["measurement"]!="record-topology-header" or aggregate["status"]!="record-topology-observation" or aggregate["session"]!=manifest["session"] or aggregate["sequence"]!=1:
                            raise ProbeError("Topology session protocol mismatch")
                    from lattice_observe import run_record_lattice
                    lattice=run_record_lattice(FixtureBackend(),handle,(RecordSample("A1B2",123,234),RecordSample("C3D4",124,235),RecordSample("E5F6",125,236),RecordSample("1020",126,237)))
                    if [x["all_anchor_cohorts"] for x in lattice["lattice_groups"]]!=[0,1] or any(x["rechecked"]!=1 for x in lattice["candidate_counts"]):
                        raise ProbeError("Lattice synthetic fixture mismatch")
                    with TemporaryDirectory() as temp:
                        target=Path(temp)/"lattice-session"
                        closure=run_session(target,lambda:lattice,VERSION,measurement="record-lattice-header",now=lambda:0,sleep=stop,report=lambda _:None)
                        manifest=json.loads((target/"session.json").read_text(encoding="utf-8"));aggregate=json.loads((target/"result-1.json").read_text(encoding="utf-8"))
                        if closure!={"status":"user-stopped","measurements":1} or manifest["measurement"]!="record-lattice-header" or aggregate["status"]!="record-lattice-observation" or aggregate["session"]!=manifest["session"] or aggregate["sequence"]!=1:raise ProbeError("Lattice session protocol mismatch")
                    neighbors=run_record_lattice(FixtureBackend(),handle,(RecordSample("A1B2",123,234),RecordSample("C3D4",124,235),RecordSample("E5F6",125,236),RecordSample("1020",126,237)),neighbor_codes=["AABB"])
                    group=neighbors["neighbors"]["groups"][1]
                    if group["status"]!="candidate-fields-observed" or group["candidate_fields"]!=[{"declared_catalogue_code":"AABB","level_candidate":77,"hundredths_familiarity_candidate":12,"matching_locations":1}]:raise ProbeError("Neighbor fixture mismatch")
                    with TemporaryDirectory() as temp:
                        target=Path(temp)/"neighbor-session"
                        closure=run_session(target,lambda:neighbors,VERSION,measurement="record-neighbors-header",now=lambda:0,sleep=stop,report=lambda _:None)
                        manifest=json.loads((target/"session.json").read_text(encoding="utf-8"));aggregate=json.loads((target/"result-1.json").read_text(encoding="utf-8"))
                        if closure!={"status":"user-stopped","measurements":1} or manifest["measurement"]!="record-neighbors-header" or aggregate["status"]!="record-neighbor-observation" or aggregate["session"]!=manifest["session"] or aggregate["sequence"]!=1:raise ProbeError("Neighbor session protocol mismatch")
                    from equipment_observe import EquipmentPreviewSession,ROLES
                    models=[f"{r}|A0{i+1:02X}" for i,r in enumerate(r for r in ROLES if r!="head")]
                    equipment_session=EquipmentPreviewSession(FixtureBackend(),handle,models)
                    equipment=equipment_session.measure()
                    if equipment["preview_status"]!="candidate-fields-observed" or [x["level_candidate"] for x in equipment["candidate_fields"]]!=list(range(51,61)) or equipment["omitted_roles"]!=["head"]:raise ProbeError("Equipment preview fixture mismatch")
                    refreshed=equipment_session.measure()
                    if refreshed["preview_status"]!="candidate-fields-observed-pinned-refresh" or refreshed["refresh_read_bytes"]!=320 or refreshed["candidate_fields"]!=equipment["candidate_fields"] or refreshed["scan"] is not None:raise ProbeError("Pinned equipment refresh fixture mismatch")
                    with TemporaryDirectory() as temp:
                        target=Path(temp)/"equipment-session"
                        closure=run_session(target,lambda:equipment,VERSION,measurement="equipment-preview-header",now=lambda:0,sleep=stop,report=lambda _:None)
                        manifest=json.loads((target/"session.json").read_text(encoding="utf-8"));aggregate=json.loads((target/"result-1.json").read_text(encoding="utf-8"))
                        if closure!={"status":"user-stopped","measurements":1} or manifest["measurement"]!="equipment-preview-header" or aggregate["status"]!="equipment-preview-observation" or aggregate["session"]!=manifest["session"] or aggregate["sequence"]!=1:raise ProbeError("Equipment preview session protocol mismatch")
                    return {**result,"status":"pass","fixture":"synthetic-scaled-record-child","topology_fixture":top,"topology_session_protocol_verified":True,"lattice_fixture":lattice,"lattice_session_protocol_verified":True,"neighbor_fixture":neighbors,"neighbor_session_protocol_verified":True,"equipment_fixture":equipment,"equipment_session_protocol_verified":True,"equipment_refresh_fixture":refreshed}
                if locale:
                    from locale_key_observe import run_locale_key
                    result=run_locale_key(FixtureBackend(),handle,a,b)
                    if result["key_gate"]!="two-exact-shapes-rechecked" or not result["name_pass"]["coverage_complete"] or not result["reference_pass"] or not result["reference_pass"]["coverage_complete"] or not any(p["common_extra_relative"] for p in result["shared_key_pair_profiles"]):
                        raise ProbeError("Locale key fixture mismatch")
                    return {**result,"status":"pass","fixture":"synthetic-locale-key-child"}
                result=run_full_reference(FixtureBackend(),handle,a,b)
                if not result["name_pass"]["coverage_complete"] or not result["reference_pass"] or not result["reference_pass"]["coverage_complete"] or not any(p["has_additional_shared_anchor"] for p in result["shared_pair_profiles"]):
                    raise ProbeError("Full reference fixture mismatch")
                return {**result,"status":"pass","fixture":"synthetic-full-reference-child"}
            ev=ReferenceEvidence(a,b)
            # The known private synthetic fixture only, not a real game scan.
            page=backend.read_exact(handle,addr,fixture["length"])
            ev.name_page(addr,page)
            ev.verify_names(backend,handle)
            ev.reference_page(addr,page)
            out=ev.report()
            if out["shared_pair_profile_count"]<1 or not any(p["has_additional_shared_anchor"] for p in out["shared_pair_profiles"]):
                raise ProbeError("Reference fixture mismatch")
            return {"status":"pass","fixture":"synthetic-reference-child","read_bytes":fixture["length"],**out}
    finally:
        if child.stdin:
            child.stdin.close()
        try:
            child.wait(timeout=3)
        except subprocess.TimeoutExpired:
            child.kill();child.wait()
        if child.stdout:
            child.stdout.close()


def scaled_record_fixture_process():
    import struct
    buf=C.create_string_buffer(12288)
    address=(C.addressof(buf)+4095)&~4095
    data=bytearray(8192)
    for at,code,level,raw in ((4090,"A1B2",123,23499),(4234,"C3D4",124,23537),(4378,"E5F6",125,23617),(4522,"1020",126,23755),(4666,"AABB",77,1234)):
        data[at:at+2]=bytes.fromhex(code)
        data[at+6:at+8]=struct.pack("<H",level)
        data[at+12:at+16]=struct.pack("<I",raw)
    for i in range(10):
        at=5200+i*136;data[at:at+2]=bytes.fromhex(f"A0{i+1:02X}");struct.pack_into("<H",data,at+6,51+i);struct.pack_into("<I",data,at+12,1200+i*100)
    C.memmove(address,bytes(data),len(data))
    print(json.dumps({"address":address,"length":len(data)}),flush=True)
    sys.stdin.readline()

def record_fixture_process():
    import struct
    buf=C.create_string_buffer(8192)
    address=(C.addressof(buf)+4095)&~4095
    data=bytearray(4096)
    for at,code,level,fam in ((128,"A1B2",123,234),(272,"C3D4",124,235)):
        data[at:at+2]=bytes.fromhex(code)
        data[at+6:at+8]=struct.pack("<H",level)
        data[at+12:at+16]=struct.pack("<I",fam)
    C.memmove(address,bytes(data),len(data))
    print(json.dumps({"address":address,"length":len(data)}),flush=True)
    sys.stdin.readline()


def record_self_test(backend):
    from record_observe import Evidence,RecordSample
    command=[sys.executable,"_record_fixture"] if getattr(sys,"frozen",False) else [sys.executable,os.path.abspath(__file__),"_record_fixture"]
    child=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
    try:
        line=child.stdout.readline()
        if not line:
            raise ProbeError("Record fixture failed")
        fixture=json.loads(line)
        with backend.open(child.pid,query_regions=True) as handle:
            addr=fixture["address"]
            ev=Evidence(RecordSample("A1B2",123,234),RecordSample("C3D4",124,235))
            region=backend.region_at(handle,addr)
            if not region.eligible or addr+fixture["length"]>region.base+region.size:
                raise ProbeError("Unexpected record fixture allocation")
            ev.page(addr,backend.read_exact(handle,addr,fixture["length"]),region=region)
            check=ev.verify_exact(backend,handle)
            out=ev.report()
            if check["rechecked_catalogue_headers"]!=[1,1] or check["same_region_serialized_stride_pairs"]!=1:
                raise ProbeError("Record fixture mismatch")
            return {"status":"pass","fixture":"synthetic-record-child","read_bytes":fixture["length"],**check,**out}
    finally:
        if child.stdin:
            child.stdin.close()
        try:
            child.wait(timeout=3)
        except subprocess.TimeoutExpired:
            child.kill();child.wait()
        if child.stdout:
            child.stdout.close()



def full_fixture_process():
    import struct
    buf=C.create_string_buffer(12288)
    address=(C.addressof(buf)+4095)&~4095
    data=bytearray(8192)
    for at, code, vals, name_at, name in ((4090, "A1B2", (123,234,345,456,567,678), 1024, "Synthetic Alpha"), (4234, "C3D4", (124,235,346,457,568,679), 6000, "Synthetic Bravo")):
        data[at:at+2]=bytes.fromhex(code)
        data[at+6:at+8]=struct.pack("<H",vals[0])
        data[at+12:at+16]=struct.pack("<I",vals[1])
        for off,val in zip((18,20,22,24),vals[2:]):
            data[at+off:at+off+2]=struct.pack("<H",val)
        encoded=name.encode("utf-16-le")
        data[name_at:name_at+len(encoded)]=encoded
    C.memmove(address,bytes(data),len(data))
    print(json.dumps({"address":address,"length":len(data)}),flush=True)
    sys.stdin.readline()


def full_self_test(backend):
    from anchor_observe import Region, AnchorError
    from differential_observe import Sample
    from record_observe import RecordSample
    from full_observe import run_full, eligible
    command=[sys.executable,"_full_fixture"] if getattr(sys,"frozen",False) else [sys.executable,os.path.abspath(__file__),"_full_fixture"]
    child=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
    try:
        line=child.stdout.readline()
        if not line:
            raise ProbeError("Full fixture failed")
        fixture=json.loads(line)
        with backend.open(child.pid,query_regions=True) as handle:
            addr,length=fixture["address"],fixture["length"]
            original=backend.region_at(handle,addr)
            if not eligible(original) or addr+length>original.base+original.size:
                raise ProbeError("Unexpected fixture allocation")
            region=Region(addr,length,original.state,original.protect,original.kind)
            class FixtureBackend:
                # Restrict the real child process read to its known fixture only.
                def regions(self,h):
                    yield region
                def region_at(self,h,a):
                    if not addr<=a<addr+length or backend.region_at(h,addr)!=original:
                        raise ProbeError("Fixture mapping changed")
                    return region
                def read_exact(self,h,a,n):
                    if not addr<=a or a+n>addr+length:
                        raise ProbeError("Outside fixture")
                    return backend.read_exact(h,a,n)
            result=run_full(FixtureBackend(),handle,Sample("Synthetic Alpha",(123,234,345,456,567,678)),Sample("Synthetic Bravo",(124,235,346,457,568,679)),RecordSample("A1B2",123,234),RecordSample("C3D4",124,235))
            if not result["scan"]["coverage_complete"] or result["scan"]["read_bytes"]!=length or result["record_recheck"]["same_region_serialized_stride_pairs"]!=1 or result["shared_six_value_profile_count"]<1 or any(w["counts"]["name_utf-16-le"]!=1 for w in result["visible_anchors"]):
                raise ProbeError("Full fixture mismatch")
            return {**result,"status":"pass","fixture":"synthetic-full-child"}
    finally:
        if child.stdin:
            child.stdin.close()
        try:
            child.wait(timeout=3)
        except subprocess.TimeoutExpired:
            child.kill();child.wait()
        if child.stdout:
            child.stdout.close()


def familiarity_fixture_process():
    import struct
    buf=C.create_string_buffer(8192)
    base=(C.addressof(buf)+4095)&~4095
    def fill(value,frac):
        data=bytearray(4096)
        for offset,fmt,raw in ((128,"<H",value),(512,"<I",value),(1024,"<I",value*100+frac),(1536,"<I",123)):
            struct.pack_into(fmt,data,offset,raw)
        data[1012:1014]=bytes.fromhex("A1B2")
        struct.pack_into("<H",data,1018,84)
        C.memmove(base,bytes(data),len(data))
    fill(123,17)
    print(json.dumps({"address":base,"length":4096}),flush=True)
    for value,frac in ((135,99),(149,2)):
        if sys.stdin.readline().strip()!="NEXT":return
        fill(value,frac);print("READY",flush=True)
    sys.stdin.readline()

def familiarity_self_test(backend):
    from familiarity_observe import run_familiarity
    from record_observe import RecordSample
    from anchor_observe import Region
    from full_observe import eligible
    command=[sys.executable,"_familiarity_fixture"] if getattr(sys,"frozen",False) else [sys.executable,os.path.abspath(__file__),"_familiarity_fixture"]
    child=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
    try:
        fixture=json.loads(child.stdout.readline())
        addr,length=fixture["address"],fixture["length"]
        with backend.open(child.pid,query_regions=True) as handle:
            original=backend.region_at(handle,addr)
            if not eligible(original) or addr+length>original.base+original.size:
                raise ProbeError("Unexpected familiarity fixture allocation")
            region=Region(addr,length,original.state,original.protect,original.kind)
            class FixtureBackend:
                def regions(self,h):yield region
                def region_at(self,h,p):
                    if not addr<=p<addr+length or backend.region_at(h,addr)!=original:
                        raise ProbeError("Fixture mapping changed")
                    return region
                def read_exact(self,h,p,n):
                    if not addr<=p or p+n>addr+length:raise ProbeError("Outside familiarity fixture")
                    return backend.read_exact(h,p,n)
            def confirm(previous,phase):
                child.stdin.write("NEXT\n");child.stdin.flush()
                if child.stdout.readline().strip()!="READY":raise ProbeError("Fixture transition failed")
                return (135,149)[phase-1]
            r=run_familiarity(FixtureBackend(),handle,123,confirm,record=RecordSample("A1B2",84,123))
            if not r["baseline"]["coverage_complete"] or len(r["phases"])!=2:
                raise ProbeError("Familiarity phase incomplete")
            rows={x["encoding"]:x["retained"] for x in r["phases"][-1]["candidates"]}
            if rows!={"u16":2,"u32":2,"u32-hundredths":1} or r["record_binding"]["phases"][-1]["retained"]!={"catalogue":1,"reversed":0}:
                raise ProbeError("Familiarity fixture transition mismatch")
            return {**r,"status":"pass","fixture":"synthetic-familiarity-child"}
    finally:
        if child.stdin:child.stdin.close()
        try:child.wait(timeout=3)
        except subprocess.TimeoutExpired:child.kill();child.wait()
        if child.stdout:child.stdout.close()

def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=["probe", "self-test", "inventory-demo", "inventory-template", "inventory-import", "inventory-diff", "inventory-diff-demo", "inventory-stock-template", "inventory-stock-audit", "inventory-stock-diff", "inventory-stock-demo", "sdk-bag-audit", "sdk-bag-demo", "sdk-bag-diff", "sdk-bag-reference-audit", "inventory-aux-template", "inventory-aux-audit", "inventory-capture-template", "inventory-capture-audit", "item-display-template", "item-display-audit", "inventory-capture-links-template", "inventory-capture-diff", "role-mapping-template", "role-mapping-audit", "catalogue-inspect", "catalogue-audit", "catalogue-code-template", "catalogue-demo", "effect-catalogue-inspect", "effect-catalogue-audit", "effect-code-template", "gear-demo", "gear-context-template", "gear-check", "gear-compare-demo", "gear-compare", "character-template", "character-demo", "planner-demo", "gear-plan", "planner-multi-demo", "gear-plan-multi", "core-plan-demo", "core-plan-check", "core-fusion-demo", "core-fusion-check", "build-brief-demo", "build-brief-check", "loadout-demo", "loadout-template", "loadout-check", "temper-demo", "temper-template", "temper-check", "progress-demo", "progress-template", "progress-check", "skill-demo", "skill-template", "skill-check", "soul-plan-demo", "soul-plan-check", "soul-batch-demo", "soul-batch-check", "soul-demo", "soul-template", "soul-check", "forge-demo", "forge-template", "forge-check", "forge-options-check", "remodel-demo", "remodel-template", "remodel-check", "anchor-observe", "anchor-self-test", "diff-observe", "diff-self-test", "_diff_fixture", "reference-observe", "full-reference-observe", "locale-key-observe", "scaled-record-self-test", "_scaled_record_fixture", "diagnostic-session", "equipment-view", "equipment-view-self-test", "familiarity-session", "familiarity-self-test", "_familiarity_fixture", "diagnostic-session-self-test", "reference-self-test", "full-reference-self-test", "locale-key-self-test", "_locale_fixture", "_reference_fixture", "record-observe", "record-self-test", "_record_fixture", "full-observe", "full-self-test", "_full_fixture", "companion-capture", "companion-capture-self-test", "companion-preview", "companion-self-test", "_anchor_fixture", "_fixture"])
    p.add_argument("input_file", nargs="?", help="Explicit local inventory JSON file for manual input commands")
    p.add_argument("--stock-evidence",help="Explicit local same-revision stock evidence JSON")
    p.add_argument("--auxiliary-evidence", help="Explicit auxiliary inventory sidecar for inventory-aux-audit or companion-capture --capture-bundle")
    p.add_argument("--sdk-reference",help="Explicit same-revision local bag reference JSON (sdk-bag-reference-audit only)")
    p.add_argument("--after-inventory",help="Newer explicit local inventory or capture JSON for comparison")
    p.add_argument("--capture-bundle", action="store_true", help="Explicit integrated manual capture bundle for companion-capture")
    p.add_argument("--role-map",help="Explicit local confirmed role declaration JSON")
    p.add_argument("--preview-language",help="Independently declared preview language tag")
    p.add_argument("--capture-language",help="Independently declared capture language tag")
    p.add_argument("--gear-context",help="Explicit exact-revision gear context file for gear-check, gear-compare or companion-capture")
    p.add_argument("--item-display",help="Explicit same-revision item display observation JSON")
    p.add_argument("--after-item-display",help="Explicit newer capture display sidecar for inventory-capture-diff")
    p.add_argument("--capture-links",help="Explicit local confirmed one-to-one links JSON for inventory-capture-diff")
    p.add_argument("--catalogue",help="Explicit local item catalogue JSON keyed by catalogue codes")
    p.add_argument("--catalogue-code",action="append",help="Exact four-hex code for catalogue-inspect, up to 64")
    p.add_argument("--catalogue-name", action="append", help="Exact local item name, repeat up to 64 times")
    p.add_argument("--catalogue-category", help="Exact item type for all --catalogue-name queries")
    p.add_argument("--catalogue-order",choices=["catalogue","reversed","unknown"],help="Explicit byte order, default unknown")
    p.add_argument("--effect-observations",help="Explicit same-revision manual effect row observations JSON")
    p.add_argument("--code-observations",help="Explicit same-revision manual code observation JSON")
    p.add_argument("--measurement", choices=["reference","locale-key","scaled-record","record-topology","record-lattice","record-neighbors","record-inventory","equipment-preview"], help="Fixed user-selected diagnostic-session measurement")
    p.add_argument("--session-dir", help="Absolute local diagnostic session directory; fresh for a measurement, existing for a view")
    p.add_argument("--equipment-label",action="append",help="Optional code|display label, equipment-view only")
    p.add_argument("--record-a", help="First catalogue hex|level|familiarity hypothesis")
    p.add_argument("--record-b", help="Second catalogue hex|level|familiarity hypothesis")
    p.add_argument("--equipment-model",action="append",help="Declared equipment role|exact four-hex code, no level or familiarity")
    p.add_argument("--effect-anchor",action="append",help="Explicit role|visible-label|exact effect code[,code]; fixed historical word hypothesis")
    p.add_argument("--equipment-swap",help="Optional one known role|alternate-code for baseline, alternate, restored transition experiment")
    p.add_argument("--neighbor-code",action="append",help="Known additional four-hex game model code, record-neighbors only; max 16")
    p.add_argument("--record-c",help="Third lattice anchor, catalogue hex|level|familiarity")
    p.add_argument("--record-d",help="Optional fourth lattice anchor, catalogue hex|level|familiarity")
    p.add_argument("--diff-a", help="First sample name|level|familiarity|attack|base attack|break|block")
    p.add_argument("--diff-b", help="Second sample with same fields")
    p.add_argument("--offline", action="store_true", help="Confirm your game is offline singleplayer for anchor-observe")
    p.add_argument("--expected-build")
    p.add_argument("--expected-size", type=int)
    p.add_argument("--anchor-name")
    p.add_argument("--anchor-level", type=int)
    p.add_argument("--anchor-familiarity", type=int)
    p.add_argument("--anchor-base-attack", type=int)
    p.add_argument("--anchor-break", type=int)
    p.add_argument("--anchor-block", type=int)
    p.add_argument("--segment", type=int)
    p.add_argument("--remodel", help="Explicit local Remodel JSON file (remodel-check only)")
    p.add_argument("--option", help="Declared Remodel option ID (remodel-template only)")
    p.add_argument("--forge", help="Explicit local Forge recipe JSON file (forge-check only)")
    p.add_argument("--forge-options", help="Explicit alternative Forge quote JSON file (forge-options-check or companion-capture)")
    p.add_argument("--recipe", help="Declared recipe ID (forge-template only)")
    p.add_argument("--variant", help="Declared material variant ID (forge-template only)")
    p.add_argument("--soul-plan", help="Declared Soul Match candidate planner JSON file")
    p.add_argument("--batch", help="Explicit local Soul Match batch JSON file (soul-batch-check only)")
    p.add_argument("--soul", help="Explicit local Soul Match JSON file (soul-check only)")
    p.add_argument("--base", help="Owned base ID (soul-template only)")
    p.add_argument("--material", help="Owned material ID (soul-template only)")
    p.add_argument("--skills", help="Explicit local skill JSON file (skill-check or companion-capture)")
    p.add_argument("--progress", help="Explicit local progression JSON file (progress-check, build-brief-check or companion-capture)")
    p.add_argument("--temper", help="Explicit local Tempering JSON file (temper-check only)")
    p.add_argument("--target", help="Owned item instance ID (temper-template only)")
    p.add_argument("--effect-index", type=int, help="Zero-based effect index (temper-template only)")
    p.add_argument("--fusion", help="Declared Soul Fusion preview JSON file")
    p.add_argument("--cores", help="Declared one-spirit Soul Core planner JSON file")
    p.add_argument("--loadout", help="Explicit local loadout JSON file (loadout-check, build-brief-check or companion-capture)")
    p.add_argument("--profile", help="Explicit local character profile JSON file (gear-check or gear-plan)")
    p.add_argument("--compare-slot",choices=[s.value for s in Slot],help="Target equipment slot for hypothetical swap")
    p.add_argument("--candidate-id",help="Owned candidate instance ID for hypothetical swap")
    p.add_argument("--set-kind", choices=[k.value for k in GroupKind])
    p.add_argument("--set-id")
    p.add_argument("--pieces", type=int)
    p.add_argument("--weight-preview",help="Declared total_low|total_high|capacity_low|capacity_high|true/false/unknown (all weights milli), gear-check or gear-compare")
    p.add_argument("--after-weight-preview",help="Explicit hypothetical after context, gear-compare only")
    p.add_argument("--set-tier",action="append",help="Declared kind|id|required threshold, repeat for gear-check or gear-compare")
    p.add_argument("--set-reducer",action="append",help="Explicit instance_id|true or false; gear-check, gear-compare or gear-plan")
    p.add_argument("--goal", action="append", help="Ordered group kind|id|required pieces, repeat for gear-plan-multi")
    p.add_argument("--fingerprint", action="store_true", help="For probe only: SHA-256 executable identity, no file content or path output")
    args = p.parse_args(argv)
    role_command=args.command in ("role-mapping-template","role-mapping-audit")
    if role_command != (args.preview_language is not None and args.capture_language is not None) or (
            not role_command and (args.preview_language is not None or args.capture_language is not None)):
        p.error("Both language declarations are required for role-mapping commands only")
    if (args.command=="role-mapping-audit") != (args.role_map is not None):
        p.error("--role-map required for role-mapping-audit only")
    if args.capture_bundle and args.command not in ("companion-capture","companion-capture-self-test"):
        p.error("--capture-bundle requires companion-capture or its self-test")
    if args.command=="inventory-aux-audit" and args.auxiliary_evidence is None:
        p.error("--auxiliary-evidence required for inventory-aux-audit")
    if args.auxiliary_evidence is not None and not (args.command=="inventory-aux-audit" or (args.command=="companion-capture" and args.capture_bundle)):
        p.error("--auxiliary-evidence requires inventory-aux-audit or companion-capture --capture-bundle")
    if (args.command=="sdk-bag-reference-audit") != (args.sdk_reference is not None):
        p.error("--sdk-reference is required for sdk-bag-reference-audit only")
    if (args.command=="inventory-stock-audit") != (args.stock_evidence is not None):
        p.error("--stock-evidence is required for inventory-stock-audit only")
    if (args.command in ("inventory-diff","inventory-capture-links-template","inventory-capture-diff","sdk-bag-diff","inventory-stock-diff")) != (args.after_inventory is not None):
        p.error("--after-inventory is required for inventory comparisons only")
    if (args.command=="item-display-audit" and args.item_display is None) or (
            args.item_display is not None and args.command not in ("item-display-audit", "gear-compare", "companion-capture", "inventory-capture-diff")):
        p.error("--item-display is required for item-display-audit, optional for gear-compare, companion-capture or inventory-capture-diff")
    if (args.after_item_display is not None and args.command != "inventory-capture-diff") or (args.command == "inventory-capture-diff" and (args.item_display is None) != (args.after_item_display is None)):
        p.error("inventory-capture-diff requires both display sidecar options or neither")
    if (args.command=="inventory-capture-diff") != (args.capture_links is not None):
        p.error("--capture-links is required for inventory-capture-diff only")
    if args.catalogue_name is not None or args.catalogue_category is not None:
        if (args.command != "catalogue-inspect" or not args.catalogue_name or
                len(args.catalogue_name) > 64 or args.catalogue_code is not None or
                args.catalogue_order is not None):
            p.error("Use --catalogue-name with catalogue-inspect only, without code or order (max 64)")
    cat_args=(args.catalogue,args.catalogue_code,args.catalogue_order,args.code_observations)
    if args.command=="effect-catalogue-audit" and args.effect_observations is None:
        p.error("--effect-observations required for effect-catalogue-audit")
    if args.effect_observations is not None and args.command not in ("effect-catalogue-audit","gear-compare","companion-capture"):
        p.error("--effect-observations requires effect-catalogue-audit, gear-compare or companion-capture")
    if args.command in ("catalogue-inspect","effect-catalogue-inspect"):
        if args.catalogue is None or args.code_observations is not None or len(args.catalogue_code or [])>64:
            p.error("catalogue-inspect requires --catalogue and optional exact lookup codes (max 64)")
    elif args.command=="effect-catalogue-audit":
        if args.catalogue is None or any(v is not None for v in (args.code_observations,args.catalogue_code,args.catalogue_order)):p.error("effect-catalogue-audit requires --catalogue and --effect-observations only")
    elif args.command=="catalogue-audit":
        if args.catalogue is None or args.code_observations is None or args.catalogue_code is not None or args.catalogue_order is not None:
            p.error("catalogue-audit requires --catalogue and --code-observations")
    elif any(v is not None for v in cat_args):
        p.error("Catalogue options require catalogue-inspect or catalogue-audit")
    if args.command=="gear-compare" or args.compare_slot is not None or args.candidate_id is not None:
        if args.command not in ("gear-compare","companion-capture","gear-context-template") or args.compare_slot is None or args.candidate_id is None:
            p.error("gear-compare requires --compare-slot and --candidate-id; optional pair for companion-capture or gear-context-template")
    comparison=(Slot(args.compare_slot),args.candidate_id) if args.compare_slot is not None else None
    if args.command=="companion-capture" and args.effect_observations is not None and (comparison is None or args.capture_bundle):
        p.error("Explicit effect observations require a comparison and cannot replace capture-bundle evidence")
    if (args.record_c is not None or args.record_d is not None) and args.measurement not in ("record-lattice","record-neighbors","record-inventory"):
        p.error("Third/fourth record only permitted for lattice or neighbor measurement")
    if args.measurement in ("record-lattice","record-neighbors","record-inventory") and args.record_c is None:p.error("Record-lattice requires three or four known records")
    if (args.measurement=="equipment-preview")!=(args.equipment_model is not None):p.error("--equipment-model required only for equipment-preview")
    if args.effect_anchor is not None and (args.measurement!="equipment-preview" or args.equipment_swap is not None):p.error("--effect-anchor requires equipment-preview without swap")
    if args.equipment_swap is not None and args.measurement!="equipment-preview":p.error("--equipment-swap only for equipment-preview")
    if (args.measurement=="record-neighbors")!=(args.neighbor_code is not None):p.error("--neighbor-code required only for record-neighbors")
    if args.measurement in ("record-neighbors","record-inventory") and args.record_d is None:p.error("Neighbor measurement requires four exact anchors")
    if args.measurement is not None and args.command!="diagnostic-session":
        p.error("--measurement requires diagnostic-session")
    if args.equipment_label is not None and args.command!="equipment-view":p.error("--equipment-label only for equipment-view")
    if (args.command in ("diagnostic-session","familiarity-session","equipment-view","role-mapping-template","role-mapping-audit")) != (args.session_dir is not None):
        p.error("--session-dir is required for a diagnostic-session or familiarity-session")
    if (args.command=="gear-plan-multi") != (args.goal is not None):
        p.error("Repeat --goal for gear-plan-multi only")
    if args.gear_context is not None:
        if args.command not in ("gear-check","gear-compare","companion-capture"):
            p.error("--gear-context requires gear-check, gear-compare or companion-capture")
        if any(x is not None for x in (args.set_tier,args.set_reducer,args.weight_preview,args.after_weight_preview)):
            p.error("Use a gear context file or one-shot gear flags, not both")
    if args.set_tier is not None and args.command not in ("gear-check","gear-compare"):
        p.error("--set-tier requires gear-check or gear-compare")
    if args.set_reducer is not None and args.command not in ("gear-check","gear-compare","gear-plan","gear-plan-multi"):
        p.error("--set-reducer requires gear-check, gear-compare, gear-plan or gear-plan-multi")
    if args.command=="gear-compare" and args.set_reducer is not None and args.set_tier is None:
        p.error("--set-reducer requires at least one --set-tier for gear-compare")
    if args.weight_preview is not None and args.command not in ("gear-check","gear-compare"):
        p.error("--weight-preview requires gear-check or gear-compare")
    if args.after_weight_preview is not None and args.command!="gear-compare":
        p.error("--after-weight-preview requires gear-compare")
    if args.command=="gear-compare" and (args.weight_preview is None)!=(args.after_weight_preview is None):
        p.error("gear-compare requires both explicit weight contexts or neither")
    anchor_args=(args.expected_build,args.expected_size,args.anchor_name,args.anchor_level,args.anchor_familiarity,
                 args.anchor_base_attack,args.anchor_break,args.anchor_block)
    if args.command=="_full_fixture":
        full_fixture_process()
        return 0
    if args.command=="_familiarity_fixture":
        familiarity_fixture_process()
        return 0
    if args.command=="familiarity-self-test":
        try:
            print(json.dumps({"version":VERSION,**familiarity_self_test(WinReadOnly())}))
            return 0
        except (RuntimeError,ValueError,OSError,ProbeError):
            print(json.dumps({"version":VERSION,"status":"unavailable","reason":"Familiarity fixture failed"}))
            return 2
    if args.command=="familiarity-session":
        if not args.offline or any(v is None for v in (args.expected_build,args.expected_size,args.anchor_familiarity)):
            p.error("Familiarity session requires exact offline game build/size and displayed initial familiarity")
        if any(v is not None for v in (args.anchor_name,args.anchor_level,args.anchor_base_attack,args.anchor_break,args.anchor_block,args.segment,args.diff_a,args.diff_b,args.record_b,args.input_file)):
            p.error("Unrelated observation options")
        from familiarity_observe import observe_game_session
        from record_observe import parse_record
        try:
            record=parse_record(args.record_a) if args.record_a is not None else None
            if record is not None and record.familiarity!=args.anchor_familiarity:raise ValueError("Mismatched initial familiarity")
            result=observe_game_session(WinReadOnly(),args.anchor_familiarity,args.expected_build,args.expected_size,Path(args.session_dir),VERSION,
                select_game=select_game,fingerprint_file=fingerprint_file,record=record)
            return 0 if result=="completed" else 2
        except (RuntimeError,ValueError,OSError,ProbeError,KeyboardInterrupt):
            print(json.dumps({"version":VERSION,"status":"unavailable","reason":"Invalid scope or local game access unavailable","inventory":"unverified"}))
            return 2
    if args.command in ("equipment-view","equipment-view-self-test"):
        if args.offline or args.input_file is not None or any(v is not None for v in (*anchor_args,args.diff_a,args.diff_b,args.record_a,args.record_b,args.segment)):
            p.error("Equipment view uses only a local session report; no game options")
        from equipment_view import EquipmentView,launch_view,view_self_test
        try:
            result=view_self_test(VERSION) if args.command=="equipment-view-self-test" else launch_view(EquipmentView(Path(args.session_dir),args.equipment_label))
            print(json.dumps({"version":VERSION,**result}));return 0
        except (RuntimeError,ValueError,OSError):
            print(json.dumps({"version":VERSION,"status":"unavailable","reason":"Equipment view or local report unavailable","live_verified":False}));return 2
    if args.command=="diagnostic-session-self-test":
        from diagnostic_session import session_self_test,SessionError
        try:
            print(json.dumps({"version":VERSION,**session_self_test(VERSION)}))
            return 0
        except (SessionError,OSError,ValueError):
            print(json.dumps({"version":VERSION,"status":"unavailable","reason":"Diagnostic session fixture failed"}))
            return 2
    if args.command=="diagnostic-session" and args.measurement=="equipment-preview":
        if not args.offline or args.expected_build is None or args.expected_size is None or any(v is not None for v in (args.diff_a,args.diff_b,args.record_a,args.record_b,args.segment,args.input_file,*anchor_args[2:])):
            p.error("Equipment preview requires offline exact build/size and explicit model roles only")
        from full_reference_observe import bind_game_full_reference
        from diagnostic_session import run_session,SessionError
        from anchor_observe import AnchorError
        try:
            with bind_game_full_reference(WinReadOnly(),None,None,args.expected_build,args.expected_size,select_game=select_game,fingerprint_file=fingerprint_file,preset="equipment-preview",equipment_models=args.equipment_model,equipment_swap=args.equipment_swap,effect_anchors=args.effect_anchor,progress=lambda phase,n,total:print(f"{phase}: {n/1024**3:.2f} / {total/1024**3:.2f} GiB",file=sys.stderr,flush=True)) as measure:
                result=run_session(Path(args.session_dir),measure,VERSION,measurement="equipment-preview-header",report=lambda msg:print(msg,flush=True))
                return 0 if result["status"] in ("completed","session-expired","user-stopped") else 2
        except (SessionError,AnchorError,ProbeError,ValueError,OSError,KeyboardInterrupt):
            print(json.dumps({"version":VERSION,"status":"unavailable","reason":"Invalid scope or local game access unavailable","inventory":"unverified"}));return 2
    if args.command in ("diagnostic-session","full-reference-observe","locale-key-observe"):
        neighbors=args.measurement=="record-neighbors"
        lattice=args.measurement in ("record-lattice","record-neighbors","record-inventory")
        topology=args.measurement in ("record-topology","record-lattice","record-neighbors","record-inventory")
        inv_evidence=args.measurement=="record-inventory"
        if not args.offline or any(v is None for v in (args.expected_build,args.expected_size)):
            p.error("Exact offline game build/size required")
        if topology:
            if args.diff_a is not None or args.diff_b is not None:p.error("Topology accepts only record-a and record-b")
        elif args.diff_a is None or args.diff_b is None:p.error("Both visible samples required")
        scaled=args.measurement=="scaled-record" or topology
        if scaled and (args.record_a is None or args.record_b is None):
            p.error("Scaled-record measurement requires the two catalogue hypotheses")
        if not scaled and (args.record_a is not None or args.record_b is not None):
            p.error("Catalogue hypotheses require scaled-record measurement")
        if any(v is not None for v in anchor_args[2:]) or args.segment is not None or args.input_file is not None:
            p.error("Unrelated observation options")
        from full_reference_observe import bind_game_full_reference
        from diagnostic_session import run_session,SessionError
        from differential_observe import parse_sample
        from anchor_observe import AnchorError
        try:
            a,b=(None,None) if topology else (parse_sample(args.diff_a),parse_sample(args.diff_b))
            preset="record-inventory" if inv_evidence else "record-neighbors" if neighbors else "record-lattice" if lattice else "record-topology" if topology else "scaled-record" if scaled else "locale-key" if args.command=="locale-key-observe" or args.measurement=="locale-key" else "reference"
            from record_observe import parse_record
            ra,rb=(parse_record(args.record_a),parse_record(args.record_b)) if scaled else (None,None)
            rc=parse_record(args.record_c) if lattice else None
            rd=parse_record(args.record_d) if lattice and args.record_d is not None else None
            with bind_game_full_reference(WinReadOnly(),a,b,args.expected_build,args.expected_size,
                select_game=select_game,fingerprint_file=fingerprint_file,preset=preset,record_a=ra,record_b=rb,record_c=rc,record_d=rd,neighbor_codes=args.neighbor_code,
                progress=lambda phase,n,total: print(f"{phase}: {n/1024**3:.2f} / {total/1024**3:.2f} GiB",file=sys.stderr,flush=True)) as measure:
                if args.command=="diagnostic-session":
                    result=run_session(Path(args.session_dir),measure,VERSION,measurement="record-inventory-header" if inv_evidence else "record-neighbors-header" if neighbors else "record-lattice-header" if lattice else "record-topology-header" if topology else "scaled-record-header" if scaled else "locale-key-header" if preset=="locale-key" else "exact-name-reference",report=lambda msg:print(msg,flush=True))
                    return 0 if result["status"] in ("completed","session-expired","user-stopped") else 2
                print(json.dumps({"version":VERSION,**measure()}))
                return 0
        except KeyboardInterrupt:
            print(json.dumps({"version":VERSION,"status":"cancelled","inventory":"unverified"}))
            return 2
        except (SessionError,AnchorError,ProbeError,ValueError,OSError):
            print(json.dumps({"version":VERSION,"status":"unavailable","reason":"Invalid scope or local game access unavailable","inventory":"unverified"}))
            return 2
    if args.command=="full-self-test":
        from anchor_observe import AnchorError
        try:
            result=full_self_test(WinReadOnly())
            print(json.dumps({"version":VERSION,**result}))
            return 0
        except (AnchorError,ProbeError,ValueError,OSError) as exc:
            print(json.dumps({"version":VERSION,"status":"unavailable","reason":str(exc)}))
            return 2
    if args.command=="full-observe":
        if not args.offline or any(v is None for v in (args.expected_build,args.expected_size,args.record_a,args.record_b,args.diff_a,args.diff_b)):
            p.error("full-observe requires --offline, fingerprint and size, both --record and both --diff samples")
        if any(v is not None for v in anchor_args[2:]) or args.segment is not None:
            p.error("Unrelated anchor options")
        from full_observe import observe_game_full
        from differential_observe import parse_sample
        from record_observe import parse_record
        from anchor_observe import AnchorError
        try:
            result=observe_game_full(WinReadOnly(),parse_sample(args.diff_a),parse_sample(args.diff_b),parse_record(args.record_a),parse_record(args.record_b),args.expected_build,args.expected_size,select_game=select_game,fingerprint_file=fingerprint_file,progress=lambda n,total:print(f"Scanning game data: {n/1024**3:.2f} / {total/1024**3:.2f} GiB",file=sys.stderr,flush=True))
            print(json.dumps({"version":VERSION,**result}))
            return 0
        except KeyboardInterrupt:
            print(json.dumps({"version":VERSION,"status":"cancelled","inventory":"unverified"}))
            return 2
        except (AnchorError,ProbeError,ValueError,OSError) as exc:
            print(json.dumps({"version":VERSION,"status":"unavailable","reason":str(exc) if not isinstance(exc,OSError) else "Local access error","inventory":"unverified"}))
            return 2
    if args.command=="record-observe":
        if not args.offline or args.expected_build is None or args.expected_size is None or args.record_a is None or args.record_b is None:
            p.error("record-observe requires --offline, fingerprint and size, --record-a and --record-b")
        if any(v is not None for v in anchor_args[2:]) or args.segment is not None or args.diff_a is not None or args.diff_b is not None:
            p.error("Unrelated sample options")
        from record_observe import parse_record,observe_game_record
        from anchor_observe import AnchorError
        try:
            a,b=parse_record(args.record_a),parse_record(args.record_b)
            result=observe_game_record(WinReadOnly(),a,b,args.expected_build,args.expected_size,
                                       select_game=select_game,fingerprint_file=fingerprint_file)
            print(json.dumps({"version":VERSION,**result}))
            return 0
        except (AnchorError,ProbeError,ValueError,OSError) as exc:
            print(json.dumps({"version":VERSION,"status":"unavailable","reason":str(exc) if not isinstance(exc,OSError) else "Local access error","inventory":"unverified"}))
            return 2
    elif args.record_a is not None or args.record_b is not None:
        p.error("Catalogue hypotheses require record-observe")
    if args.command=="_record_fixture":
        record_fixture_process()
        return 0
    if args.command=="record-self-test":
        try:
            result=record_self_test(WinReadOnly())
            print(json.dumps({"version":VERSION,**result}))
            return 0
        except (ProbeError,ValueError,OSError) as exc:
            print(json.dumps({"version":VERSION,"status":"unavailable","reason":str(exc)}))
            return 2
    if args.command in ("diff-observe","reference-observe"):
        if not args.offline or args.expected_build is None or args.expected_size is None or args.diff_a is None or args.diff_b is None:
            p.error("Observation requires --offline, fingerprint and size, --diff-a and --diff-b")
        if any(v is not None for v in anchor_args[2:]) or args.segment is not None:
            p.error("Anchor single-item options require anchor-observe")
        from differential_observe import parse_sample,observe_game_differential
        from anchor_observe import AnchorError
        try:
            a,b=parse_sample(args.diff_a),parse_sample(args.diff_b)
            if args.command=="reference-observe":
                from reference_observe import observe_game_reference
                result=observe_game_reference(WinReadOnly(),a,b,args.expected_build,args.expected_size,select_game=select_game,fingerprint_file=fingerprint_file)
            else:
                result=observe_game_differential(WinReadOnly(),a,b,args.expected_build,args.expected_size,
                                                 select_game=select_game,fingerprint_file=fingerprint_file)
            print(json.dumps({"version":VERSION,**result}))
            return 0
        except (AnchorError,ProbeError,ValueError,OSError) as exc:
            print(json.dumps({"version":VERSION,"status":"unavailable","reason":str(exc) if not isinstance(exc,OSError) else "Local access error","inventory":"unverified"}))
            return 2
        except KeyboardInterrupt:
            print(json.dumps({"version":VERSION,"status":"cancelled","inventory":"unverified"}))
            return 2
    elif args.diff_a is not None or args.diff_b is not None:
        p.error("Samples require diff-observe or reference-observe")
    if args.command=="_scaled_record_fixture":
        scaled_record_fixture_process()
        return 0
    if args.command=="_locale_fixture":
        locale_fixture_process()
        return 0
    if args.command=="_reference_fixture":
        reference_fixture_process()
        return 0
    if args.command in ("reference-self-test","full-reference-self-test","locale-key-self-test","scaled-record-self-test"):
        try:
            result=reference_self_test(WinReadOnly(),full=args.command=="full-reference-self-test",locale=args.command=="locale-key-self-test",scaled=args.command=="scaled-record-self-test")
            print(json.dumps({"version":VERSION,**result}))
            return 0
        except (ProbeError,ValueError,OSError) as exc:
            print(json.dumps({"version":VERSION,"status":"unavailable","reason":str(exc)}))
            return 2
    if args.command=="_diff_fixture":
        differential_fixture_process()
        return 0
    if args.command=="diff-self-test":
        try:
            result=differential_self_test(WinReadOnly())
            print(json.dumps({"version":VERSION,**result}))
            return 0
        except (ProbeError,ValueError,OSError) as exc:
            print(json.dumps({"version":VERSION,"status":"unavailable","reason":str(exc)}))
            return 2
    if args.command=="anchor-observe":
        if not args.offline or any(v is None for v in anchor_args):
            p.error("anchor-observe requires --offline, exact fingerprint/size and all six displayed anchors")
    elif args.offline or any(v is not None for v in anchor_args) or args.segment is not None:
        p.error("Anchor options require anchor-observe")
    if args.command=="_anchor_fixture":
        anchor_fixture_process()
        return 0
    if args.command in ("anchor-observe","anchor-self-test"):
        from anchor_observe import Anchors, AnchorError, observe_game
        try:
            if args.command=="anchor-self-test":
                result=anchor_self_test(WinReadOnly())
            else:
                anchors=Anchors(args.anchor_name,args.anchor_level,args.anchor_familiarity,args.anchor_base_attack,args.anchor_break,args.anchor_block)
                result=observe_game(WinReadOnly(),anchors,args.expected_build,args.expected_size,args.segment or 0,
                                    select_game=select_game,fingerprint_file=fingerprint_file)
            print(json.dumps({"version":VERSION,**result}))
            return 0
        except (AnchorError,ProbeError,ValueError,OSError) as exc:
            print(json.dumps({"version":VERSION,"status":"unavailable","reason":str(exc) if not isinstance(exc,OSError) else "Local access error","inventory":"unverified"}))
            return 2
    if args.fingerprint and args.command != "probe":
        p.error("--fingerprint requires probe")
    if args.profile is not None and args.command not in ("gear-check", "gear-compare", "gear-plan", "gear-plan-multi", "remodel-check", "companion-capture", "build-brief-check"):
        p.error("--profile requires gear-check, gear-plan, gear-plan-multi, remodel-check or companion-capture")
    if (args.command == "core-fusion-check") != (args.fusion is not None):
        p.error("--fusion is required for core-fusion-check only")
    if (args.command == "core-plan-check") != (args.cores is not None):
        p.error("--cores is required for core-plan-check only")
    if (args.command == "loadout-check" and args.loadout is None) or (args.loadout is not None and args.command not in ("loadout-check","build-brief-check","companion-capture")):
        p.error("--loadout requires loadout-check, build-brief-check or companion-capture; required for loadout-check")
    if (args.command == "temper-check") != (args.temper is not None):
        p.error("--temper is required for temper-check only")
    if args.command == "temper-template":
        if args.target is None or args.effect_index is None:
            p.error("temper-template requires --target and --effect-index")
    elif args.command == "remodel-template":
        if args.target is None or args.option is None or args.effect_index is not None:
            p.error("remodel-template requires --target and --option")
    elif args.target is not None or args.effect_index is not None:
        p.error("Target and effect index require temper-template or remodel-template")
    if args.option is not None and args.command!="remodel-template":
        p.error("--option requires remodel-template")
    if (args.command == "remodel-check") != (args.remodel is not None):
        p.error("--remodel is required for remodel-check only")
    if (args.command == "forge-check") != (args.forge is not None):
        p.error("--forge is required for forge-check only")
    if (args.command == "forge-options-check" and args.forge_options is None) or (args.forge_options is not None and args.command not in ("forge-options-check","companion-capture")):
        p.error("--forge-options is required for forge-options-check, optional for companion-capture")
    if args.command == "forge-template":
        if args.recipe is None or args.variant is None:
            p.error("forge-template requires --recipe and --variant")
    elif args.recipe is not None or args.variant is not None:
        p.error("--recipe and --variant require forge-template")
    if (args.command == "soul-plan-check") != (args.soul_plan is not None):
        p.error("--soul-plan is required for soul-plan-check only")
    if (args.command == "soul-batch-check") != (args.batch is not None):
        p.error("--batch is required for soul-batch-check only")
    if (args.command == "soul-check") != (args.soul is not None):
        p.error("--soul is required for soul-check only")
    if args.command == "soul-template":
        if args.base is None or args.material is None:
            p.error("soul-template requires --base and --material")
    elif args.base is not None or args.material is not None:
        p.error("--base and --material require soul-template")
    if (args.command == "skill-check" and args.skills is None) or (args.skills is not None and args.command not in ("skill-check","companion-capture")):
        p.error("--skills is required for skill-check, optional for companion-capture")
    if (args.command == "progress-check" and args.progress is None) or (args.progress is not None and args.command not in ("progress-check","build-brief-check","companion-capture")):
        p.error("--progress requires progress-check, build-brief-check or companion-capture; required for progress-check")
    target_args = (args.set_kind, args.set_id, args.pieces)
    if args.command == "gear-plan":
        if any(value is None for value in target_args):
            p.error("gear-plan requires --set-kind, --set-id and --pieces")
    elif any(value is not None for value in target_args):
        p.error("Set goal options require gear-plan")
    if (args.command in ("sdk-bag-audit", "sdk-bag-diff", "sdk-bag-reference-audit", "role-mapping-template", "role-mapping-audit", "inventory-aux-template", "inventory-aux-audit", "inventory-capture-template", "inventory-capture-audit", "item-display-template", "item-display-audit", "inventory-capture-links-template", "inventory-capture-diff", "inventory-import", "inventory-diff", "inventory-stock-template", "inventory-stock-audit", "inventory-stock-diff", "catalogue-audit", "catalogue-code-template", "effect-catalogue-audit", "effect-code-template", "gear-context-template", "gear-check", "gear-compare", "character-template", "gear-plan", "gear-plan-multi", "core-plan-check", "core-fusion-check", "build-brief-check", "loadout-template", "loadout-check", "temper-template", "temper-check", "progress-template", "progress-check", "skill-template", "skill-check", "soul-plan-check", "soul-batch-check", "soul-template", "soul-check", "forge-template", "forge-check", "forge-options-check", "remodel-template", "remodel-check", "companion-capture")) != (args.input_file is not None):
        p.error("Manual input commands require one local inventory file; other commands accept none")
    if args.command in ("companion-preview", "companion-self-test", "companion-capture","companion-capture-self-test"):
        from companion_window import launch_companion, CompanionError, self_test_capture
        from companion_data import CaptureModel
        try:
            if args.command=="companion-capture-self-test":
                result=self_test_capture(bundle=args.capture_bundle)
            elif args.command=="companion-capture":
                model=CaptureModel(Path(args.input_file),Path(args.profile) if args.profile else None,
                                   Path(args.loadout) if args.loadout else None,Path(args.progress) if args.progress else None,comparison,bundle=args.capture_bundle,display_path=Path(args.item_display) if args.item_display is not None else None,forge_path=Path(args.forge_options) if args.forge_options is not None else None,skill_path=Path(args.skills) if args.skills is not None else None,gear_path=Path(args.gear_context) if args.gear_context is not None else None,effect_path=Path(args.effect_observations) if args.effect_observations is not None else None,auxiliary_path=Path(args.auxiliary_evidence) if args.auxiliary_evidence is not None else None)
                result=launch_companion(model=model)
            else:
                result = launch_companion(self_test=args.command == "companion-self-test")
            print(json.dumps({"version": VERSION, **result}))
            return 0
        except CompanionError as exc:
            print(json.dumps({"version": VERSION, "status": "unavailable", "reason": str(exc)}))
            return 2
    if args.command in ("sdk-bag-audit", "sdk-bag-demo", "sdk-bag-diff", "sdk-bag-reference-audit"):
        from sdk_bag import audit, demo_document, compare as compare_sdk_bag, compare_reference
        from manual_inventory import read_json_document
        try:
            if args.command == "sdk-bag-demo":
                print(json.dumps({"version": VERSION, "status": "synthetic-sdk-bag-demo",
                                  "read_bytes": 0, "live_verified": False,
                                  "fixture_document": demo_document(), "audit": audit(demo_document())}))
            elif args.command == "sdk-bag-reference-audit":
                result = compare_reference(read_json_document(Path(args.input_file)),
                                           read_json_document(Path(args.sdk_reference)))
                print(json.dumps({"version": VERSION, "status": "declared-sdk-bag-reference-audit",
                                  "read_bytes": 0, "live_verified": False, "reference": result}))
            elif args.command == "sdk-bag-diff":
                result = compare_sdk_bag(read_json_document(Path(args.input_file)),
                                         read_json_document(Path(args.after_inventory)))
                print(json.dumps({"version": VERSION, "status": "declared-sdk-bag-diff",
                                  "read_bytes": 0, "live_verified": False, "delta": result}))
            else:
                print(json.dumps({"version": VERSION, "status": "declared-sdk-bag-audit",
                                  "read_bytes": 0, "live_verified": False,
                                  "audit": audit(read_json_document(Path(args.input_file)))}))
            return 0
        except InventoryError as exc:
            print(json.dumps({"version": VERSION, "status": "unavailable", "reason": str(exc),
                              "live_verified": False}))
            return 2
    if args.command == "inventory-stock-diff":
        from stock_delta import compare
        from manual_inventory import read_json_document
        try:
            result = compare(read_json_document(Path(args.input_file)),
                             read_json_document(Path(args.after_inventory)))
            print(json.dumps({"version": VERSION, "status": "manual-stock-diff",
                              "read_bytes": 0, "live_verified": False, "delta": result}))
            return 0
        except InventoryError as exc:
            print(json.dumps({"version": VERSION, "status": "unavailable",
                              "reason": str(exc), "live_verified": False}))
            return 2
    if args.command == "inventory-stock-demo":
        from inventory_stock import demo
        print(json.dumps({"version":VERSION,"status":"synthetic-stock-demo","read_bytes":0,"live_verified":False,"audit":demo()}))
        return 0
    if args.command == "inventory-diff-demo":
        from inventory_delta import demo
        print(json.dumps({"version":VERSION,"status":"synthetic-inventory-delta-demo","read_bytes":0,"live_verified":False,"delta":demo()}))
        return 0
    if args.command == "inventory-template":
        print(json.dumps(manual_template().to_dict(), indent=2))
        return 0
    if args.command == "remodel-demo":
        print(json.dumps({"version": VERSION, "status": "synthetic-remodel-demo", "live_verified": False, "read_bytes": 0, "remodel": remodel_demo()}))
        return 0
    if args.command == "forge-demo":
        print(json.dumps({"version": VERSION, "status": "synthetic-forge-demo", "live_verified": False, "read_bytes": 0, "forge": forge_demo()}))
        return 0
    if args.command == "soul-plan-demo":
        print(json.dumps({"version":VERSION,"status":"synthetic-soul-plan-demo","live_verified":False,"read_bytes":0,"plan":soul_plan_demo()}))
        return 0
    if args.command == "soul-batch-demo":
        print(json.dumps({"version":VERSION,"status":"synthetic-soul-batch-demo","live_verified":False,"read_bytes":0,"batch":batch_demo()}))
        return 0
    if args.command == "soul-demo":
        print(json.dumps({"version": VERSION, "status": "synthetic-soul-demo", "live_verified": False, "read_bytes": 0, "soul": soul_demo()}))
        return 0
    if args.command == "skill-demo":
        print(json.dumps({"version": VERSION, "status": "synthetic-skill-demo", "live_verified": False, "read_bytes": 0, "skills": skill_demo()}))
        return 0
    if args.command == "progress-demo":
        print(json.dumps({"version": VERSION, "status": "synthetic-progress-demo",
                          "live_verified": False, "read_bytes": 0, "progress": progression_demo()}))
        return 0
    if args.command == "temper-demo":
        print(json.dumps({"version": VERSION, "status": "synthetic-temper-demo",
                          "live_verified": False, "read_bytes": 0, "temper": temper_demo()}))
        return 0
    if args.command == "build-brief-demo":
        print(json.dumps({"version":VERSION,"status":"synthetic-build-brief-demo","live_verified":False,"read_bytes":0,"brief":brief_demo()}))
        return 0
    if args.command == "core-fusion-demo":
        print(json.dumps({"version":VERSION,"status":"synthetic-core-fusion-demo","live_verified":False,"read_bytes":0,"fusion":fusion_demo()}))
        return 0
    if args.command == "core-plan-demo":
        print(json.dumps({"version":VERSION,"status":"synthetic-core-plan-demo","live_verified":False,"read_bytes":0,"plan":core_demo()}))
        return 0
    if args.command == "loadout-demo":
        print(json.dumps({"version": VERSION, "status": "synthetic-loadout-demo",
                          "live_verified": False, "read_bytes": 0, "loadout": loadout_demo()}))
        return 0
    if args.command == "planner-multi-demo":
        print(json.dumps({"version":VERSION,"status":"synthetic-multi-planner-demo","live_verified":False,"read_bytes":0,"plan":multi_demo()}))
        return 0
    if args.command == "planner-demo":
        print(json.dumps({"version": VERSION, "status": "synthetic-planner-demo",
                          "live_verified": False, "read_bytes": 0, "plan": planner_demo()}))
        return 0
    if args.command=="effect-catalogue-inspect":
        from effect_catalogue import read_catalogue
        from inventory_catalogue import CodeOrder
        try:
            c=read_catalogue(Path(args.catalogue));order=CodeOrder(args.catalogue_order or "unknown")
            print(json.dumps({"version":VERSION,"status":"local-effect-catalogue-inspect","live_verified":False,"read_bytes":0,
                              "catalogue":c.report(),"lookups":[c.lookup(code,order) for code in args.catalogue_code or []]}))
            return 0
        except InventoryError:
            print(json.dumps({"version":VERSION,"status":"invalid-effect-catalogue-input","live_verified":False}));return 2
    if args.command in ("catalogue-demo","catalogue-inspect"):
        from inventory_catalogue import demo,read_catalogue,CodeOrder,inspect_names
        try:
            if args.command=="catalogue-demo":
                print(json.dumps({"version":VERSION,"status":"synthetic-catalogue-demo","read_bytes":0,"live_verified":False,"audit":demo()}))
            elif args.catalogue_name:
                print(json.dumps({"version": VERSION, "status": "local-catalogue-inspect",
                                  "live_verified": False, "read_bytes": 0,
                                  **inspect_names(args.catalogue, args.catalogue_name, args.catalogue_category)}))
            else:
                c=read_catalogue(Path(args.catalogue))
                order=CodeOrder(args.catalogue_order or "unknown")
                print(json.dumps({"version":VERSION,"status":"local-catalogue-inspect","live_verified":False,"read_bytes":0,
                                  "catalogue":c.report(),"lookups":[c.lookup(code,order) for code in args.catalogue_code or []]}))
            return 0
        except InventoryError:
            print(json.dumps({"version":VERSION,"status":"invalid-catalogue-input","live_verified":False,"reason":"Invalid explicit catalogue input"}))
            return 2
    if args.command=="gear-compare-demo":
        print(json.dumps({"version":VERSION,"status":"synthetic-gear-compare-demo","live_verified":False,"read_bytes":0,"comparison":compare_demo()}))
        return 0
    if args.command == "gear-demo":
        print(json.dumps({"version": VERSION, "status": "synthetic-gear-demo",
                          "live_verified": False, "read_bytes": 0, "gear": gear_demo()}))
        return 0
    if args.command == "character-demo":
        snapshot, profile = synthetic_profile_demo()
        print(json.dumps({"version": VERSION, "status": "synthetic-character-demo",
                          "live_verified": False, "read_bytes": 0,
                          "profile": profile.to_dict(), "gear": analyze_gear(snapshot, profile=profile)}))
        return 0
    if role_command:
        from role_mapping import context_from_files, template, audit_bytes
        from manual_inventory import read_json_file_bytes
        try:
            context=context_from_files(Path(args.session_dir),Path(args.input_file),
                                       preview_language=args.preview_language,capture_language=args.capture_language)
            if args.command=="role-mapping-template":
                print(json.dumps(template(**context),indent=2))
            else:
                print(json.dumps({"version":VERSION,**audit_bytes(read_json_file_bytes(Path(args.role_map)),**context),"read_bytes":0}))
            return 0
        except (InventoryError,OSError):
            print(json.dumps({"version":VERSION,"status":"invalid-role-mapping","reason":"Invalid or changed explicit local role evidence"}))
            return 2
    if args.command in ("item-display-template", "item-display-audit"):
        from item_display_stats import template, audit
        from manual_inventory import read_json_document
        try:
            snapshot = read_manual_file(Path(args.input_file))
            if args.command == "item-display-template":
                print(json.dumps(template(snapshot), indent=2))
            else:
                print(json.dumps({"version": VERSION, "read_bytes": 0,
                                  **audit(snapshot, read_json_document(Path(args.item_display)))}))
            return 0
        except InventoryError as e:
            print(json.dumps({"version": VERSION, "status": "invalid-manual-input", "reason": str(e)}))
            return 2
    if args.command in ("inventory-aux-template", "inventory-aux-audit"):
        from auxiliary_inventory import template, audit
        from manual_inventory import read_json_document
        try:
            capture = read_json_document(Path(args.input_file))
            if args.command == "inventory-aux-template":
                result = {"status": "manual-auxiliary-inventory-template", "template": template(capture)}
            else:
                result = {"status": "manual-auxiliary-inventory-audit",
                          "audit": audit(capture, read_json_document(Path(args.auxiliary_evidence)))}
            print(json.dumps({"version": VERSION, "read_bytes": 0, "live_verified": False, **result}))
            return 0
        except InventoryError as exc:
            print(json.dumps({"version": VERSION, "status": "unavailable", "reason": str(exc),
                              "live_verified": False}))
            return 2
    if args.command in ("inventory-capture-template", "inventory-capture-audit", "inventory-capture-links-template", "inventory-capture-diff"):
        from inventory_capture import template, audit, links_template, compare
        from manual_inventory import read_json_document
        try:
            if args.command == "inventory-capture-template":
                print(json.dumps(template(read_manual_file(Path(args.input_file))),indent=2))
            elif args.command=="inventory-capture-audit":
                print(json.dumps({"version":VERSION,"status":"manual-capture-audit","read_bytes":0,
                                  "live_verified":False,"audit":audit(read_json_document(Path(args.input_file)))}))
            else:
                before=read_json_document(Path(args.input_file));after=read_json_document(Path(args.after_inventory))
                if args.command=="inventory-capture-links-template":
                    print(json.dumps(links_template(before,after),indent=2))
                else:
                    display_args = {"before_display":read_json_document(Path(args.item_display)),
                                    "after_display":read_json_document(Path(args.after_item_display))} if args.item_display is not None else {}
                    print(json.dumps({"version":VERSION,"status":"manual-capture-comparison","read_bytes":0,
                                      "live_verified":False,"comparison":compare(before,after,read_json_document(Path(args.capture_links)),**display_args)}))
            return 0
        except InventoryError as e:
            print(json.dumps({"version":VERSION,"status":"invalid-manual-input","reason":str(e)}))
            return 2
    if args.command in ("inventory-import", "inventory-diff", "inventory-stock-template", "inventory-stock-audit", "catalogue-audit", "catalogue-code-template", "effect-catalogue-audit", "effect-code-template", "gear-context-template", "gear-check", "gear-compare", "character-template", "gear-plan", "gear-plan-multi", "core-plan-check", "core-fusion-check", "build-brief-check", "loadout-template", "loadout-check", "temper-template", "temper-check", "progress-template", "progress-check", "skill-template", "skill-check", "soul-plan-check", "soul-batch-check", "soul-template", "soul-check", "forge-template", "forge-check", "forge-options-check", "remodel-template", "remodel-check"):
        try:
            snapshot = read_manual_file(Path(args.input_file))
            if args.command in ("inventory-stock-template","inventory-stock-audit"):
                from inventory_stock import template,audit
                from manual_inventory import read_json_document
                if args.command=="inventory-stock-template":
                    print(json.dumps(template(snapshot),indent=2))
                else:
                    result=audit(snapshot,read_json_document(Path(args.stock_evidence)))
                    print(json.dumps({"version":VERSION,"status":"manual-stock-evidence","read_bytes":0,"live_verified":False,"audit":result}))
                return 0
            if args.command == "inventory-diff":
                from inventory_delta import compare
                delta=compare(snapshot,read_manual_file(Path(args.after_inventory)))
                print(json.dumps({"version":VERSION,"status":"manual-inventory-delta","read_bytes":0,"live_verified":False,"delta":delta}))
                return 0
            if args.command == "remodel-template":
                print(json.dumps(remodel_template(snapshot,args.target,args.option).to_dict(),indent=2))
                return 0
            if args.command == "remodel-check":
                profile=read_profile_file(Path(args.profile)) if args.profile is not None else None
                result=read_remodel_file(Path(args.remodel)).evaluate(snapshot,profile)
                print(json.dumps({"version":VERSION,"status":"manual-remodel-check","live_verified":False,"read_bytes":0,"remodel":result}))
                return 0
            if args.command == "forge-template":
                print(json.dumps(forge_template(snapshot,args.recipe,args.variant).to_dict(),indent=2))
                return 0
            if args.command == "forge-options-check":
                from forge_options import read_options_file
                result=read_options_file(Path(args.forge_options),snapshot)
                print(json.dumps({"version":VERSION,"status":"manual-forge-options-check","live_verified":False,"read_bytes":0,"forge":result}))
                return 0
            if args.command == "forge-check":
                result=read_forge_file(Path(args.forge)).evaluate(snapshot)
                print(json.dumps({"version":VERSION,"status":"manual-forge-check","live_verified":False,"read_bytes":0,"forge":result}))
                return 0
            if args.command == "soul-plan-check":
                result=read_planner_file(Path(args.soul_plan),snapshot)
                print(json.dumps({"version":VERSION,"status":"manual-soul-plan-check","live_verified":False,"read_bytes":0,"plan":result}))
                return 0
            if args.command == "soul-batch-check":
                result=read_batch_file(Path(args.batch),snapshot)
                print(json.dumps({"version":VERSION,"status":"manual-soul-batch-check","live_verified":False,"read_bytes":0,"batch":result}))
                return 0
            if args.command == "soul-template":
                print(json.dumps(soul_template(snapshot,args.base,args.material).to_dict(),indent=2))
                return 0
            if args.command == "soul-check":
                result=read_soul_file(Path(args.soul)).evaluate(snapshot)
                print(json.dumps({"version":VERSION,"status":"manual-soul-check","live_verified":False,"read_bytes":0,"soul":result}))
                return 0
            if args.command == "skill-template":
                print(json.dumps(skill_template(snapshot).to_dict(),indent=2))
                return 0
            if args.command == "skill-check":
                result=read_skill_file(Path(args.skills)).evaluate(snapshot)
                print(json.dumps({"version":VERSION,"status":"manual-skill-check","live_verified":False,"read_bytes":0,"skills":result}))
                return 0
            if args.command == "progress-template":
                print(json.dumps(progress_template(snapshot).to_dict(),indent=2))
                return 0
            if args.command == "progress-check":
                result=read_progress_file(Path(args.progress)).evaluate(snapshot)
                print(json.dumps({"version":VERSION,"status":"manual-progress-check","live_verified":False,"read_bytes":0,"progress":result}))
                return 0
            if args.command == "temper-template":
                print(json.dumps(temper_template(snapshot,args.target,args.effect_index).to_dict(),indent=2))
                return 0
            if args.command == "temper-check":
                result=read_temper_file(Path(args.temper)).evaluate(snapshot)
                print(json.dumps({"version":VERSION,"status":"manual-temper-check","live_verified":False,"read_bytes":0,"temper":result}))
                return 0
            if args.command == "build-brief-check":
                profile=read_profile_file(Path(args.profile)) if args.profile else None
                budget=read_loadout_file(Path(args.loadout)) if args.loadout else None
                progress=read_progress_file(Path(args.progress)) if args.progress else None
                print(json.dumps({"version":VERSION,"status":"manual-build-brief-check","live_verified":False,"read_bytes":0,"brief":build_brief(snapshot,profile,budget,progress)}))
                return 0
            if args.command == "core-fusion-check":
                result=read_fusion_file(Path(args.fusion),snapshot)
                print(json.dumps({"version":VERSION,"status":"manual-core-fusion-check","live_verified":False,"read_bytes":0,"fusion":result}))
                return 0
            if args.command == "core-plan-check":
                result=read_core_file(Path(args.cores),snapshot)
                print(json.dumps({"version":VERSION,"status":"manual-core-plan-check","live_verified":False,"read_bytes":0,"plan":result}))
                return 0
            if args.command == "loadout-template":
                print(json.dumps(loadout_template(snapshot).to_dict(), indent=2))
                return 0
            if args.command == "loadout-check":
                result = read_loadout_file(Path(args.loadout)).evaluate(snapshot)
                print(json.dumps({"version": VERSION, "status": "manual-loadout-check",
                                  "live_verified": False, "read_bytes": 0, "loadout": result}))
                return 0
            if args.command == "character-template":
                print(json.dumps(profile_template(snapshot).to_dict(), indent=2))
                return 0
            if args.command == "gear-plan-multi":
                profile=read_profile_file(Path(args.profile)) if args.profile is not None else None
                _,confirmations=declared_set_context(snapshot,raw_reducers=args.set_reducer or ())
                plan=plan_multi(snapshot,tuple(parse_goal(g) for g in args.goal),confirmations=confirmations,profile=profile)
                print(json.dumps({"version":VERSION,"status":"manual-multi-gear-plan","live_verified":False,"read_bytes":0,"plan":plan}))
                return 0
            if args.command == "gear-plan":
                profile = read_profile_file(Path(args.profile)) if args.profile is not None else None
                _,confirmations=declared_set_context(snapshot,raw_reducers=args.set_reducer or ())
                plan = plan_set(snapshot, Group(GroupKind(args.set_kind), args.set_id), args.pieces, confirmations=confirmations, profile=profile)
                print(json.dumps({"version": VERSION, "status": "manual-gear-plan",
                                  "live_verified": False, "read_bytes": 0, "plan": plan}))
                return 0
            if args.command=="gear-context-template":
                from gear_context import template
                print(json.dumps(template(snapshot,comparison),indent=2))
                return 0
            if args.command=="gear-compare":
                from manual_inventory import read_json_document
                profile=read_profile_file(Path(args.profile)) if args.profile else None
                display_args = {"display_document":read_json_document(Path(args.item_display))} if args.item_display is not None else {}
                tiers,confirmations=declared_set_context(snapshot,args.set_tier or (),args.set_reducer or ())
                weight_previews=(parse_weight_preview(args.weight_preview),parse_weight_preview(args.after_weight_preview)) if args.weight_preview is not None else None
                if args.gear_context is not None:
                    from gear_context import parse_context
                    context=parse_context(snapshot,read_json_document(Path(args.gear_context)),comparison)
                    tiers,confirmations=context.tiers,context.confirmations
                    weight_previews=(context.before,context.after) if context.after is not None else None
                if args.effect_observations is not None:
                    display_args["effect_document"]=read_json_document(Path(args.effect_observations))
                review=compare_swap(snapshot,*comparison,profile=profile,tiers=tiers,confirmations=confirmations,weight_previews=weight_previews,**display_args)
                print(json.dumps({"version":VERSION,"status":"manual-gear-compare","live_verified":False,"read_bytes":0,"comparison":review}))
                return 0
            if args.command in ("effect-catalogue-audit","effect-code-template"):
                from effect_catalogue import template,read_catalogue,audit
                from manual_inventory import read_json_document
                if args.command=="effect-code-template":print(json.dumps(template(snapshot),indent=2))
                else:print(json.dumps({"version":VERSION,"status":"manual-effect-catalogue-audit","live_verified":False,"read_bytes":0,
                                 "audit":audit(snapshot,read_catalogue(Path(args.catalogue)),read_json_document(Path(args.effect_observations)))}))
                return 0
            if args.command in ("catalogue-audit","catalogue-code-template"):
                from inventory_catalogue import code_template,read_catalogue,audit
                from manual_inventory import read_json_document
                if args.command=="catalogue-code-template":
                    print(json.dumps(code_template(snapshot),indent=2))
                else:
                    review=audit(snapshot,read_catalogue(Path(args.catalogue)),read_json_document(Path(args.code_observations)))
                    print(json.dumps({"version":VERSION,"status":"manual-catalogue-audit","live_verified":False,"read_bytes":0,"audit":review}))
                return 0
            if args.command == "gear-check":
                profile = read_profile_file(Path(args.profile)) if args.profile is not None else None
                tiers,confirmations=declared_set_context(snapshot,args.set_tier or (),args.set_reducer or ())
                weight=parse_weight_preview(args.weight_preview) if args.weight_preview is not None else None
                if args.gear_context is not None:
                    from gear_context import parse_context
                    from manual_inventory import read_json_document
                    context=parse_context(snapshot,read_json_document(Path(args.gear_context)))
                    tiers,confirmations=context.tiers,context.confirmations
                    weight=context.before
                gear=analyze_gear(snapshot, profile=profile, tiers=tiers, confirmations=confirmations)
                if weight is not None:
                    gear["weight_review"]=weight.evaluate() if gear["slot_check"]=="slot-compatible" else {"status":"withheld","reason":gear["issue"]}
                print(json.dumps({"version": VERSION, "status": "manual-gear-check",
                                  "live_verified": False, "read_bytes": 0,
                                  "gear": gear}))
                return 0
            print(json.dumps({"version": VERSION, "status": "manual-import",
                              "live_verified": False, "read_bytes": 0,
                              "inventory": snapshot.to_dict()}))
            return 0
        except InventoryError as e:
            print(json.dumps({"version": VERSION, "status": "invalid-manual-input", "reason": str(e)}))
            return 2
    if args.command == "inventory-demo":
        print(json.dumps({"version": VERSION, "status": "synthetic-demo", "read_bytes": 0,
                          "inventory": synthetic_demo().to_dict()}))
        return 0
    if args.command == "_fixture":
        fixture_process()
        return 0
    try:
        backend = WinReadOnly()
        result = probe_game(backend, args.fingerprint) if args.command == "probe" else self_test(backend)
        print(json.dumps({"version": VERSION, **result}))
        return 0
    except OSError as e:
        print(json.dumps({"version": VERSION, "status": "unavailable", "reason": f"Local system or file access error ({e.errno})"}))
        return 2
    except (ProbeError, ValueError) as e:
        print(json.dumps({"version": VERSION, "status": "unavailable", "reason": str(e)}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
