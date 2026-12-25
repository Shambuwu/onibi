import json
import struct
import unittest
from contextlib import contextmanager
from anchor_observe import AnchorError,Region
from differential_observe import Sample
from record_observe import RecordSample
from scaled_record_observe import run_scaled_record,run_record_topology,encodings,topology,MAX_TOPOLOGY_DISTANCE
from full_reference_observe import bind_game_full_reference

A=Sample("Synthetic Alpha Fists",(123,234,345,456,567,678))
B=Sample("Synthetic Bravo Sword",(124,235,346,457,568,679))
RA=RecordSample("A1B2",123,234);RB=RecordSample("C3D4",124,235)
BASE=8192

class Backend:
    def __init__(self):
        self.map=[Region(BASE,8192,0x1000,0x04,0x20000),
                  Region(BASE+8192,4096,0x1000,0x20,0x20000)]
        self.data=bytearray(12288);self.reads=[];self.opened=0
        self.put(4090,RA,23499)
        self.put(4234,RB,23537)
    def put(self,at,s,raw,reverse=False,level=None):
        self.data[at:at+2]=s.code[::-1] if reverse else s.code
        struct.pack_into("<H",self.data,at+6,s.level if level is None else level)
        struct.pack_into("<I",self.data,at+12,raw)
    def regions(self,h): return iter(self.map)
    def region_at(self,h,a): return next(r for r in self.map if r.base<=a<r.base+r.size)
    def read_exact(self,h,a,n): self.reads.append((a,n));return bytes(self.data[a-BASE:a-BASE+n])
    def processes(self):return [(7,"nioh2.exe")]
    @contextmanager
    def open(self,pid,query_regions):self.opened+=1;yield "pinned"
    def image_path(self,h):return "/fixture/nioh2.exe"

def run(b,**kw):return run_scaled_record(b,None,A,B,RA,RB,now=lambda:0,**kw)

class ScaledRecordTests(unittest.TestCase):
    def test_fractional_scaled_headers_boundary_and_stride(self):
        b=Backend();r=run(b);check=r["record_recheck"]
        self.assertTrue(r["scan"]["coverage_complete"]);self.assertEqual(r["scan"]["read_bytes"],8192)
        self.assertEqual([x["hundredths"] for x in check["rechecked"]],[1,1])
        self.assertEqual([x["raw"] for x in check["rechecked"]],[0,0])
        self.assertEqual(next(p["pairs"] for p in check["same_region_serialized_stride_pairs"] if p["id_order"]=="catalogue" and p["encoding"]=="hundredths"),1)
        self.assertTrue(any(x["encoding"]=="hundredths" and x["level_relative"]==6 and x["familiarity_relative"]==12 for x in r["shared_profiles"]))
        self.assertFalse(r["live_layout_verified"])
        self.assertNotIn("23499",json.dumps(r));self.assertNotIn("23537",json.dumps(r))
        self.assertTrue(all(a+n<=BASE+8192 for a,n in b.reads))
    def test_raw_control_distinct_from_scaled(self):
        b=Backend();b.put(4090,RA,234);b.put(4234,RB,235);r=run(b)
        check=r["record_recheck"]
        self.assertEqual([x["raw"] for x in check["rechecked"]],[1,1])
        self.assertEqual([x["hundredths"] for x in check["rechecked"]],[0,0])
    def test_reversed_both_and_mixed_no_stride(self):
        b=Backend();b.put(4090,RA,23400,reverse=True);b.put(4234,RB,23599,reverse=True)
        q=run(b)["record_recheck"];self.assertEqual(next(p["pairs"] for p in q["same_region_serialized_stride_pairs"] if p["id_order"]=="reversed" and p["encoding"]=="hundredths"),1)
        b.put(4090,RA,23400,reverse=False);q=run(b)["record_recheck"];self.assertTrue(all(p["pairs"]==0 for p in q["same_region_serialized_stride_pairs"]))
    def test_wrong_level_and_fraction_bounds_rejected(self):
        b=Backend();b.put(4090,RA,23500);b.put(4234,RB,23500,level=999)
        r=run(b);self.assertEqual([x["hundredths"] for x in r["record_recheck"]["rechecked"]],[0,0])
        self.assertEqual(encodings(23400,234),["hundredths"])
        self.assertEqual(encodings(23399,234),[])
        self.assertEqual(encodings(23500,234),[])
    def test_changed_exact_header_is_stale(self):
        b=Backend();old=b.read_exact
        def read(h,a,n):
            if a==BASE+4090 and n==16:struct.pack_into("<I",b.data,4090+12,23401)
            return old(h,a,n)
        b.read_exact=read;r=run(b);self.assertEqual(r["record_recheck"]["stale_headers"],[1,0])
        self.assertEqual([x["hundredths"] for x in r["record_recheck"]["rechecked"]],[0,1])
    def test_partial_scan_preserves_coverage_not_negative_claim(self):
        r=run(Backend(),budget=4096);self.assertFalse(r["scan"]["coverage_complete"]);self.assertEqual(r["scan"]["stop"],"byte-budget")
    def test_failure_does_not_recheck(self):
        b=Backend();old=b.read_exact
        def fail(h,a,n):
            if a>=BASE+4096:raise OSError("denied")
            return old(h,a,n)
        b.read_exact=fail;r=run(b);self.assertIsNone(r["record_recheck"])
    def test_preset_requires_same_visible_anchors_and_build(self):
        b=Backend();fp=lambda p:{"executable_sha256":"a"*64,"executable_size":1}
        with bind_game_full_reference(b,A,B,"a"*64,1,select_game=lambda p:7,fingerprint_file=fp,preset="scaled-record",record_a=RA,record_b=RB) as measure:
            self.assertEqual(measure()["status"],"scaled-record-observation")
        self.assertEqual(b.opened,1)
        with self.assertRaises(AnchorError):run_scaled_record(b,None,A,B,RA,RecordSample("C3D4",124,236))
        with self.assertRaises(AnchorError):
            with bind_game_full_reference(b,A,B,"a"*64,1,select_game=lambda p:7,fingerprint_file=fp,preset="scaled-record") as measure:pass

class TopologyTests(unittest.TestCase):
    def group(self,verified,orientation="catalogue",encoding="hundredths"):
        return next(x for x in topology(verified)["groups"] if x["id_order"]==orientation and x["encoding"]==encoding)
    def test_exact_topology_from_fixture(self):
        r=run(Backend());top=r["record_recheck"]["topology"]
        g=next(x for x in top["groups"] if x["id_order"]=="catalogue" and x["encoding"]=="hundredths")
        self.assertEqual(g["region_shapes"],[{"A":1,"B":1,"regions":1}])
        self.assertEqual(g["relative_distance_rows"],[{"distance_bytes":144,"pairs":1}])
        self.assertEqual(g["same_region_pairs"],1);self.assertEqual(g["different_region_pairs"],0)
        self.assertTrue(top["coverage"]["scan_complete"])
    def test_three_copies_do_not_become_three_items(self):
        regions=[Region(BASE+i*8192,8192,0x1000,0x04,0x20000) for i in range(3)]
        a=[(r.base+32,r,"catalogue","hundredths") for r in regions]
        b=[(r.base+512,r,"catalogue","hundredths") for r in regions]
        g=self.group([a,b]);self.assertEqual(g["regions_both"],3);self.assertEqual(g["same_region_pairs"],3);self.assertEqual(g["different_region_pairs"],6)
        self.assertEqual(g["relative_distance_rows"],[{"distance_bytes":480,"pairs":3}]);self.assertEqual(g["region_shapes"],[{"A":1,"B":1,"regions":3}])
        self.assertNotIn("address",json.dumps(g));self.assertNotIn("owned",json.dumps(g))
    def test_no_same_region_not_no_inventory(self):
        r=Region(BASE,4096,0x1000,0x04,0x20000);q=Region(BASE+4096,4096,0x1000,0x04,0x20000)
        g=self.group([[(BASE+32,r,"catalogue","hundredths")],[(BASE+4096+32,q,"catalogue","hundredths")]])
        self.assertEqual(g["regions_both"],0);self.assertEqual(g["different_region_pairs"],1);self.assertEqual(g["relative_distance_rows"],[])
    def test_overlap_far_and_mixed_excluded(self):
        r=Region(BASE,2*MAX_TOPOLOGY_DISTANCE,0x1000,0x04,0x20000)
        a=[(BASE+32,r,"catalogue","hundredths")];b=[(BASE+34,r,"catalogue","hundredths"),(BASE+32+MAX_TOPOLOGY_DISTANCE+2,r,"catalogue","hundredths"),(BASE+512,r,"reversed","hundredths")]
        g=self.group([a,b]);self.assertEqual(g["overlapping_header_pairs"],1);self.assertEqual(g["out_of_distance_budget_pairs"],1);self.assertEqual(g["relative_distance_rows"],[]);self.assertEqual(g["B_candidates"],2)
    def test_histogram_bounded(self):
        r=Region(BASE,8192,0x1000,0x04,0x20000)
        g=self.group([[(BASE,r,"catalogue","hundredths")],[(BASE+16*i,r,"catalogue","hundredths") for i in range(1,65)]])
        self.assertEqual(g["same_region_pairs"],64);self.assertEqual(g["relative_distance_count"],64);self.assertEqual(len(g["relative_distance_rows"]),32);self.assertTrue(g["relative_distance_rows_truncated"])
    def test_partial_coverage_flag(self):
        r=run(Backend(),budget=4096)
        self.assertFalse(r["record_recheck"]["topology"]["coverage"]["scan_complete"])

    def test_topology_only_pass_no_profiles(self):
        r=run_record_topology(Backend(),None,RA,RB,now=lambda:0)
        self.assertEqual(r["status"],"record-topology-observation")
        self.assertEqual(r["shared_profile_count"],0)
        self.assertEqual(r["record_recheck"]["rechecked"],[{"raw":0,"hundredths":1}]*2)
        self.assertEqual(r["record_recheck"]["topology"]["groups"][1]["relative_distance_rows"],[{"distance_bytes":144,"pairs":1}])
    def test_topology_preset_build_and_no_extra_samples(self):
        b=Backend();fp=lambda p:{"executable_sha256":"a"*64,"executable_size":1}
        with bind_game_full_reference(b,None,None,"a"*64,1,select_game=lambda p:7,fingerprint_file=fp,preset="record-topology",record_a=RA,record_b=RB) as measure:
            self.assertEqual(measure()["status"],"record-topology-observation")
        with self.assertRaises(AnchorError):
            with bind_game_full_reference(b,A,B,"a"*64,1,select_game=lambda p:7,fingerprint_file=fp,preset="record-topology",record_a=RA,record_b=RB) as m:pass
        with self.assertRaises(AnchorError):run_record_topology(b,None,RA,RecordSample("B2A1",124,235))

    def test_exact_topology_cli_session_writes_actual_aggregate(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        import onibi
        import diagnostic_session
        real_session=diagnostic_session.run_session
        def stop_after_first(_):raise KeyboardInterrupt
        def run(*a,**kw):
            kw.update(now=lambda:0,sleep=stop_after_first,report=lambda _:None)
            return real_session(*a,**kw)
        with tempfile.TemporaryDirectory() as tmp:
            target=Path(tmp)/"test-topology"
            with patch.object(onibi,"WinReadOnly",return_value=Backend()),patch.object(onibi,"select_game",return_value=7),patch.object(onibi,"fingerprint_file",return_value={"executable_sha256":"a"*64,"executable_size":1}),patch.object(diagnostic_session,"run_session",side_effect=run):
                result=onibi.main(["diagnostic-session","--measurement","record-topology","--offline","--expected-build","a"*64,"--expected-size","1","--record-a","A1B2|123|234","--record-b","C3D4|124|235","--session-dir",str(target)])
            self.assertEqual(result,0)
            session=json.loads((target/"session.json").read_text());data=json.loads((target/"result-1.json").read_text());closed=json.loads((target/"closed.json").read_text())
            self.assertEqual(session["measurement"],"record-topology-header")
            self.assertEqual(data["status"],"record-topology-observation");self.assertEqual(data["session"],session["session"]);self.assertEqual(data["sequence"],1)
            self.assertEqual(closed["session"],session["session"]);self.assertEqual(closed["measurements"],1);self.assertEqual(closed["status"],"user-stopped")
            self.assertEqual(data["record_recheck"]["topology"]["groups"][1]["relative_distance_rows"],[{"distance_bytes":144,"pairs":1}]);self.assertFalse(data["live_layout_verified"])
