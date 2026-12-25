import json
import struct
import unittest
from anchor_observe import AnchorError,Region
from familiarity_observe import CandidateScan,run_familiarity,matches
BASE=8192

class Backend:
    def __init__(self):
        self.map=[Region(BASE,8192,0x1000,0x04,0x20000),Region(BASE+8192,4096,0x1000,0x20,0x20000)]
        self.data=bytearray(12288);self.reads=[]
        self.change(123,17)
        struct.pack_into("<I",self.data,1280,123) # constant decoy
    def change(self,value,frac):
        struct.pack_into("<H",self.data,128,value)
        struct.pack_into("<I",self.data,512,value)
        struct.pack_into("<I",self.data,4092,value*100+frac)
    def regions(self,h): return iter(self.map)
    def region_at(self,h,a): return next(r for r in self.map if r.base<=a<r.base+r.size)
    def read_exact(self,h,a,n):self.reads.append((a,n));return bytes(self.data[a-BASE:a-BASE+n])

class FamiliarityTests(unittest.TestCase):
    def test_scaled_range_crosses_byte_boundary_and_nonzero_fraction(self):
        for v in (2,123,128,999):
            for frac in (0,99):
                self.assertTrue(matches(struct.pack("<I",v*100+frac),0,"u32-hundredths",v))
            self.assertFalse(matches(struct.pack("<I",v*100+100),0,"u32-hundredths",v))
        # One range crosses a 256-byte boundary.
        c=CandidateScan(2)
        c.collect(BASE,struct.pack("<II",200,299),first=BASE,last=BASE+8)
        self.assertEqual(len(c.positions["u32-hundredths"]),2)
    def test_actual_changes_narrow_not_static_decoy(self):
        b=Backend()
        def confirm(prev,p):
            v,frac=((135,99),(149,2))[p-1];b.change(v,frac);return v
        r=run_familiarity(b,None,123,confirm,now=lambda:0)
        self.assertTrue(r["baseline"]["coverage_complete"])
        self.assertEqual(len(r["phases"]),2)
        rows={x["encoding"]:x["retained"] for x in r["phases"][-1]["candidates"]}
        self.assertEqual(rows,{"u16":2,"u32":2,"u32-hundredths":1})
        self.assertFalse(r["live_layout_verified"])
        self.assertNotIn("address",json.dumps(r["phases"]))
        self.assertTrue(all(a+n<=BASE+8192 for a,n in b.reads))
    def test_cap_disables_encoding_not_fake_complete(self):
        c=CandidateScan(123,limit=1)
        c.collect(BASE,struct.pack("<II",123,123),first=BASE,last=BASE+8)
        self.assertIn("u32",c.capped);self.assertEqual(len(c.positions["u32"]),0)
    def test_changed_mapping_does_not_read_old_pages(self):
        b=Backend()
        def confirm(prev,p):
            b.map[0]=Region(BASE,8192,0x1000,0x02,0x20000)
            b.change(140,12)
            return 140
        r=run_familiarity(b,None,123,confirm,now=lambda:0)
        self.assertEqual(r["phases"][0]["stats"]["read_bytes"],0)
        self.assertGreater(r["phases"][0]["stats"]["mapping_skips"],0)
        self.assertEqual(len(r["phases"]),1)
    def test_invalid_nonincreasing_rejected(self):
        with self.assertRaises(AnchorError):run_familiarity(Backend(),None,123,lambda prev,p:123,now=lambda:0)
    def test_partial_read_discards_survivors_and_stops(self):
        b=Backend()
        def confirm(prev,p):
            b.change(135,99)
            old=b.read_exact
            def bad(h,a,n):return old(h,a,n)[:-1]
            b.read_exact=bad
            return 135
        r=run_familiarity(b,None,123,confirm,now=lambda:0)
        self.assertEqual(r["phases"][0]["stats"]["stop"],"partial-read")
        self.assertTrue(all(x["retained"]==0 for x in r["phases"][0]["candidates"]))
    def test_user_stop_before_change(self):
        r=run_familiarity(Backend(),None,123,lambda prev,p:None,now=lambda:0)
        self.assertFalse(r["phases"])
    def test_incomplete_baseline_reports_bounds(self):
        r=run_familiarity(Backend(),None,123,lambda prev,p:None,now=lambda:0,budget=4096)
        self.assertFalse(r["baseline"]["coverage_complete"])
