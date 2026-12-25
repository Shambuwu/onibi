import json
import struct
import unittest
from anchor_observe import AnchorError, Region
from differential_observe import Sample
from record_observe import RecordSample
from full_observe import run_full

A=Sample('Synthetic Alpha',(123,234,345,456,567,678))
B=Sample('Synthetic Bravo',(124,235,346,457,568,679))
RA=RecordSample('A1B2',123,234)
RB=RecordSample('C3D4',124,235)
BASE=8192

def data_fixture():
    data=bytearray(12288)
    for at,s,r in ((4090,A,RA),(4234,B,RB)):
        data[at:at+2]=r.code
        data[at+6:at+8]=struct.pack('<H',s.values[0])
        data[at+12:at+16]=struct.pack('<I',s.values[1])
        for off,val in zip((18,20,22,24),s.values[2:]):
            data[at+off:at+off+2]=struct.pack('<H',val)
    for at,s in ((8190,A),(9000,B)):
        val=s.name.encode('utf-16-le');data[at:at+len(val)]=val
    return bytes(data)

class Backend:
    def __init__(self):
        self.map=[Region(BASE,12288,0x1000,0x04,0x20000), Region(BASE+12288,4096,0x1000,0x02,0x40000), Region(BASE+16384,4096,0x1000,0x08,0x1000000), Region(BASE+20480,4096,0x1000,0x20,0x1000000), Region(BASE+24576,4096,0x1000,0x104,0x20000), Region(BASE+28672,4096,0x2000,0x04,0x20000)]
        self.data=data_fixture()+bytes(8192)
        self.reads=[]
    def regions(self,h): return iter(self.map)
    def region_at(self,h,addr):
        return next(r for r in self.map if r.base<=addr<r.base+r.size)
    def read_exact(self,h,addr,n):
        self.reads.append((addr,n));return self.data[addr-BASE:addr-BASE+n]

def run(b,**kw): return run_full(b,None,A,B,RA,RB,now=lambda:0,**kw)

class FullTests(unittest.TestCase):
    def test_complete_cross_boundary_no_duplicate_and_no_dump(self):
        b=Backend();r=run(b)
        self.assertEqual(r['scan']['eligible_bytes'],20480)
        self.assertEqual(r['scan']['read_bytes'],20480)
        self.assertEqual(r['scan']['by_kind']['mapped']['read_bytes'],4096)
        self.assertEqual(r['scan']['by_kind']['image-data']['read_bytes'],4096)
        self.assertTrue(r['scan']['coverage_complete']);self.assertTrue(r['scan']['eligible_map_stable'])
        self.assertEqual(r['record_recheck']['same_region_serialized_stride_pairs'],1)
        self.assertEqual(r['record_recheck']['rechecked_catalogue_headers'],[1,1])
        self.assertEqual([x['counts']['name_utf-16-le'] for x in r['visible_anchors']],[1,1])
        self.assertGreaterEqual(r['shared_six_value_profile_count'],1)
        self.assertFalse(r['live_layout_verified']);self.assertNotIn(A.name,json.dumps(r));self.assertNotIn(RA.catalog_code,json.dumps(r));self.assertNotIn('absolute_address',json.dumps(r))
        self.assertTrue(all(addr+n<=BASE+20480 for addr,n in b.reads))
    def test_partial_budget_explicit(self):
        r=run(Backend(),budget=4096)
        self.assertEqual(r['scan']['stop'],'byte-budget');self.assertFalse(r['scan']['coverage_complete']);self.assertIsNone(r['record_recheck'])
        self.assertEqual(r['scan']['read_bytes'],4096)
    def test_read_failure_stops_without_retry(self):
        b=Backend();old=b.read_exact
        def fail(h,addr,n):
            if addr>=BASE+4096:raise OSError('denied')
            return old(h,addr,n)
        b.read_exact=fail;r=run(b)
        self.assertFalse(r['scan']['coverage_complete']);self.assertEqual(r['scan']['stop'],'read-failed');self.assertEqual(r['scan']['read_bytes'],4096)
    def test_map_change_detected(self):
        b=Backend();old=b.region_at
        b.region_at=lambda h,addr: Region(BASE,4096,0x1000,0x04,0x20000) if addr==BASE else old(h,addr)
        r=run(b);self.assertEqual(r['scan']['stop'],'region-map-changed');self.assertEqual(r['scan']['skipped_changed_regions'],1);self.assertEqual(r['scan']['read_bytes'],8192);self.assertTrue(all(addr>=BASE+12288 for addr,n in b.reads))
    def test_changed_final_map_no_recheck(self):
        b=Backend();maps=iter([b.map,b.map[:-4]])
        b.regions=lambda h:iter(next(maps))
        r=run(b);self.assertTrue(r['scan']['coverage_complete']);self.assertFalse(r['scan']['eligible_map_stable']);self.assertIsNone(r['record_recheck'])
    def test_no_eligible(self):
        b=Backend();b.map=b.map[-3:];r=run(b)
        self.assertFalse(r['scan']['coverage_complete']);self.assertEqual(r['scan']['stop'],'no-eligible-regions');self.assertFalse(b.reads)
    def test_time_and_mismatched_anchor(self):
        clock=iter([0,181,181])
        r=run_full(Backend(),None,A,B,RA,RB,now=lambda:next(clock));self.assertEqual(r['scan']['stop'],'time-budget')
        with self.assertRaises(AnchorError):run_full(Backend(),None,A,B,RB,RA)
    def test_adjacent_regions_do_not_assemble_name(self):
        b=Backend();b.map=[Region(BASE,8192,0x1000,0x04,0x20000),Region(BASE+8192,4096,0x1000,0x04,0x20000)]
        r=run(b);self.assertEqual(r['visible_anchors'][0]['counts']['name_utf-16-le'],0)

if __name__=='__main__':unittest.main()
