import json
import struct
import unittest
from anchor_observe import AnchorError,Region
from familiarity_observe import CandidateScan,run_familiarity,matches
from record_observe import RecordSample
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

class RecordBindingTests(unittest.TestCase):
    def fixture(self):
        b=Backend()
        b.data[4080:4082]=bytes.fromhex("A1B2")
        struct.pack_into("<H",b.data,4086,84)
        return b
    def test_exact_persistent_header_and_initial_value(self):
        b=self.fixture()
        def confirm(prev,p):
            value=(135,149)[p-1];b.change(value,38);return value
        r=run_familiarity(b,None,123,confirm,record=RecordSample("A1B2",84,123),now=lambda:0)
        self.assertEqual(r["initial_display"],123)
        self.assertEqual(r["record_binding"]["baseline"],{"catalogue":1,"reversed":0})
        self.assertEqual([p["retained"]["catalogue"] for p in r["record_binding"]["phases"]],[1,1])
        self.assertFalse(r["live_layout_verified"])
    def test_changed_header_cannot_reenter(self):
        b=self.fixture()
        def confirm(prev,p):
            value=(135,149)[p-1];b.change(value,38)
            b.data[4080:4082]=bytes.fromhex("B2A1" if p==1 else "A1B2")
            return value
        r=run_familiarity(b,None,123,confirm,record=RecordSample("A1B2",84,123),now=lambda:0)
        self.assertEqual([p["retained"] for p in r["record_binding"]["phases"]],[{"catalogue":0,"reversed":0}]*2)
        self.assertEqual(r["phases"][-1]["candidates"][-1]["retained"],1)
    def test_reversed_separate(self):
        b=self.fixture();b.data[4080:4082]=bytes.fromhex("B2A1")
        def confirm(prev,p):
            value=(135,149)[p-1];b.change(value,38);return value
        r=run_familiarity(b,None,123,confirm,record=RecordSample("A1B2",84,123),now=lambda:0)
        self.assertEqual(r["record_binding"]["phases"][-1]["retained"],{"catalogue":0,"reversed":1})
    def test_same_familiarity_wrong_level_not_bound(self):
        b=self.fixture()
        r=run_familiarity(b,None,123,lambda p,n:None,record=RecordSample("A1B2",85,123),now=lambda:0)
        self.assertEqual(r["record_binding"]["baseline"],{"catalogue":0,"reversed":0})
    def test_mismatch_rejected(self):
        with self.assertRaises(AnchorError):run_familiarity(self.fixture(),None,123,lambda p,n:None,record=RecordSample("A1B2",84,124),now=lambda:0)
    def test_competing_header_formed_later_not_admitted(self):
        b=Backend()
        def confirm(prev,p):
            value=(135,149)[p-1];b.change(value,38)
            b.data[4080:4082]=bytes.fromhex("A1B2");struct.pack_into("<H",b.data,4086,84)
            return value
        r=run_familiarity(b,None,123,confirm,record=RecordSample("A1B2",84,123),now=lambda:0)
        self.assertEqual(r["record_binding"]["phases"][-1]["retained"],{"catalogue":0,"reversed":0})
    def test_header_candidate_cap_invalidates_all(self):
        c=CandidateScan(123,record=RecordSample("A1B2",84,123))
        record=bytearray(16);record[:2]=bytes.fromhex("A1B2");struct.pack_into("<H",record,6,84);struct.pack_into("<I",record,12,12300)
        data=bytes(record)*129;c.collect(BASE,data,first=BASE,last=BASE+len(data))
        self.assertTrue(c.bound_capped);self.assertEqual(c.bound,{})
