import contextlib
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest
from anchor_observe import Anchors, AnchorError, Matcher, Region, observe_game, scan_regions
import onibi

A=Anchors("Example Fists",123,234,345,456,567)
def page():
    data=bytearray(4096)
    data[8:8+len(A.name)]=A.name.encode()
    b=A.name.encode("utf-16-le");data[32:32+len(b)]=b
    data[128:148]=struct.pack("<5I",123,234,345,456,567)
    return bytes(data)

class Backend:
    def __init__(self):
        self.reads=[]
        self.entries=[Region(4096,4096,0x1000,0x04,0x20000),Region(8192,4096,0x1000,0x104,0x20000),
                      Region(12288,4096,0x1000,0x20,0x20000),Region(16384,4096,0x1000,0x04,0x40000),
                      Region(20480,4096,0x1000,0x02,0x20000)]
    def regions(self,handle):
        yield from self.entries
    def read_exact(self,handle,address,n):
        self.reads.append((address,n))
        return page()[:n]

class AnchorTests(unittest.TestCase):
    def test_exact_display_cooccurrence_no_address_or_bytes(self):
        m=Matcher(A);m.observe_page(page());r=m.report()
        self.assertEqual(r["counts"]["name_utf8"],1)
        self.assertEqual(r["counts"]["name_utf16le"],1)
        self.assertEqual(r["counts"]["u32_five_value_windows"],1)
        self.assertEqual(r["relative_patterns"]["u32"][0]["relative_to_base_attack"],{"level":-8,"familiarity":-4,"break":4,"block":8})
        self.assertNotIn(A.name,json.dumps(r))
        self.assertNotIn("address",json.dumps(r))
    def test_guard_exec_mapped_excluded_and_segment_bound(self):
        b=Backend();r=scan_regions(b,0,A,1,budget=4096,now=lambda:0)
        self.assertEqual(b.reads,[(20480,4096)])
        self.assertEqual(r["read_bytes"],4096)
        self.assertEqual(r["stop"],"byte-budget")
        self.assertFalse(r["live_layout_verified"])
    def test_time_and_byte_budget(self):
        b=Backend();r=scan_regions(b,0,A,0,budget=512,now=lambda:0)
        self.assertEqual(b.reads,[(4096,512)])
        self.assertEqual(r["read_bytes"],512)
        b=Backend();clock=iter([0,7,7])
        r=scan_regions(b,0,A,0,now=lambda:next(clock))
        self.assertEqual(r["stop"],"time-budget")
        self.assertEqual(b.reads,[])
    def test_partial_and_region_validation(self):
        b=Backend();b.read_exact=lambda *args: b"bad"
        with self.assertRaises(AnchorError):scan_regions(b,0,A,0,budget=4096,now=lambda:0)
        b=Backend();b.entries=[Region(1,10,0x1000,4,0x20000),Region(3,10,0x1000,4,0x20000)]
        with self.assertRaises(AnchorError):scan_regions(b,0,A,0,budget=4096,now=lambda:0)
    def test_wrong_expected_build_no_read(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"nioh2.exe";p.write_bytes(b"fixture")
            b=Backend();b.processes=lambda:[(7,"nioh2.exe")]
            b.open=lambda pid,query_regions:contextlib.nullcontext(pid)
            b.image_path=lambda h:str(p)
            with self.assertRaises(AnchorError):
                observe_game(b,A,"0"*64,7,0,select_game=onibi.select_game,fingerprint_file=onibi.fingerprint_file)
            self.assertEqual(b.reads,[])
    def test_matching_build_counts_only(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"nioh2.exe";p.write_bytes(b"fixture")
            b=Backend();b.processes=lambda:[(7,"nioh2.exe")]
            b.open=lambda pid,query_regions:contextlib.nullcontext(pid)
            b.image_path=lambda h:str(p)
            r=observe_game(b,A,hashlib.sha256(b"fixture").hexdigest(),7,0,select_game=onibi.select_game,fingerprint_file=onibi.fingerprint_file)
            self.assertEqual(r["status"],"anchor-observation")
            self.assertEqual(r["read_bytes"],8192)
            self.assertNotIn(str(p),json.dumps(r))
    def test_wrong_or_ambiguous_values(self):
        with self.assertRaises(AnchorError):Anchors("Example Fists",1,1,2,3,4)
        with self.assertRaises(AnchorError):Anchors("Example Fists",True,2,3,4,5)
        with self.assertRaises(AnchorError):scan_regions(Backend(),0,A,64)
