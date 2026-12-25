import json
import struct
import unittest
from contextlib import contextmanager
from pathlib import Path
from anchor_observe import AnchorError,Region
from full_reference_observe import run_full_reference,bind_game_full_reference
from differential_observe import Sample

A=Sample("Example Alpha Fists",(123,234,345,456,567,678))
B=Sample("Example Bravo Sword",(124,235,346,457,568,679))
BASE=8192

class Backend:
    def __init__(self):
        # A crosses a page boundary. B is in separately mapped data.
        self.map=[Region(BASE,8192,0x1000,0x04,0x20000),
                  Region(BASE+8192,4096,0x1000,0x02,0x40000),
                  Region(BASE+12288,4096,0x1000,0x08,0x1000000),
                  Region(BASE+16384,4096,0x1000,0x20,0x1000000)]
        data=bytearray(16384)
        for name_at,ref_at,sample in ((4092,1024,A),(9000,13000,B)):
            name=sample.name.encode("utf-16-le");data[name_at:name_at+len(name)]=name
            data[ref_at:ref_at+8]=struct.pack("<Q",BASE+name_at)
            data[ref_at+16:ref_at+40]=struct.pack("<6I",*sample.values)
        self.data=bytes(data);self.reads=[];self.opened=0
    def regions(self,h):return iter(self.map)
    def region_at(self,h,addr):return next(r for r in self.map if r.base<=addr<r.base+r.size)
    def read_exact(self,h,addr,n):
        self.reads.append((addr,n))
        return self.data[addr-BASE:addr-BASE+n]
    def processes(self):return [(7,"nioh2.exe")]
    @contextmanager
    def open(self,pid,query_regions):
        self.opened+=1;yield "pinned"
    def image_path(self,h):return "/fixture/nioh2.exe"

def run(b,**kw):return run_full_reference(b,None,A,B,now=lambda:0,**kw)

class FullReferenceTests(unittest.TestCase):
    def test_exact_cross_chunk_and_mapped_data(self):
        b=Backend();r=run(b)
        for phase in ("name_pass","reference_pass"):
            p=r[phase];self.assertTrue(p["coverage_complete"]);self.assertEqual(p["read_bytes"],16384)
        self.assertEqual([x["encodings"][1]["name_matches"] for x in r["items"]],[1,1])
        self.assertEqual([x["encodings"][1]["exact_pointer_matches"] for x in r["items"]],[1,1])
        self.assertTrue(any(x["has_additional_shared_anchor"] for x in r["shared_pair_profiles"]))
        self.assertFalse(r["live_layout_verified"])
        self.assertNotIn(A.name,json.dumps(r));self.assertNotIn("absolute_address",json.dumps(r))
        self.assertTrue(all(addr+n<=BASE+16384 for addr,n in b.reads))

    def test_budget_partial_does_not_infer_missing_names(self):
        r=run(Backend(),budget=4096)
        self.assertEqual(r["name_pass"]["stop"],"byte-budget")
        self.assertFalse(r["name_pass"]["coverage_complete"])
        self.assertIsNone(r["reference_pass"])

    def test_read_failure_stops(self):
        b=Backend();old=b.read_exact
        def fail(h,addr,n):
            if addr>=BASE+8192:raise OSError("denied")
            return old(h,addr,n)
        b.read_exact=fail;r=run(b)
        self.assertEqual(r["name_pass"]["stop"],"read-failed")
        self.assertIsNone(r["reference_pass"])
        self.assertEqual([x["encodings"][1]["retained_verified_names"] for x in r["items"]],[0,0])

    def test_changed_map_never_retries(self):
        b=Backend();old=b.region_at
        b.region_at=lambda h,a:Region(BASE,4096,0x1000,0x04,0x20000) if a==BASE else old(h,a)
        r=run(b)
        self.assertEqual(r["name_pass"]["skipped_changed_regions"],1)
        self.assertFalse(r["name_pass"]["coverage_complete"])
        self.assertIsNone(r["reference_pass"])
        self.assertTrue(all(a>=BASE+8192 for a,n in b.reads))

    def test_pinned_process_handle(self):
        b=Backend();fingerprint=lambda p:{"executable_sha256":"a"*64,"executable_size":1}
        with bind_game_full_reference(b,A,B,"a"*64,1,select_game=lambda p:7,fingerprint_file=fingerprint) as measure:
            self.assertEqual(measure()["status"],"full-reference-observation")
            self.assertEqual(measure()["status"],"full-reference-observation")
            b.image_path=lambda h:"/fixture/changed.exe"
            with self.assertRaises(AnchorError):measure()
        self.assertEqual(b.opened,1)
