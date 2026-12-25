import json
import struct
import unittest
from anchor_observe import AnchorError,Region
from record_observe import RecordSample,parse_record,Evidence,run_record

A=RecordSample("A1B2",123,234)
B=RecordSample("C3D4",124,235)
BASE=4096
def page(reversed_order=False,offset=144):
    data=bytearray(4096)
    for at,s in ((128,A),(128+offset,B)):
        data[at:at+2]=s.code[::-1] if reversed_order else s.code
        data[at+6:at+8]=struct.pack("<H",s.level)
        data[at+12:at+16]=struct.pack("<I",s.familiarity)
    return bytes(data)
class Backend:
    def __init__(self,data=None):
        self.data=page() if data is None else data
        self.reads=[]
    def regions(self,handle):
        yield Region(BASE,4096,0x1000,0x04,0x20000)
        yield Region(BASE+4096,4096,0x1000,0x104,0x20000)
    def region_at(self,handle,addr):
        return Region(BASE,4096,0x1000,0x04,0x20000)
    def read_exact(self,handle,addr,n):
        self.reads.append((addr,n))
        return self.data[addr-BASE:addr-BASE+n]

class RecordTests(unittest.TestCase):
    def test_exact_packed_headers_and_stride(self):
        r=run_record(Backend(),0,A,B,budget=4096,now=lambda:0)
        self.assertEqual(r["rechecked_catalogue_headers"],[1,1])
        self.assertEqual(r["same_region_serialized_stride_pairs"],1)
        self.assertEqual(r["items"][0]["catalogue_packed_header_matches"],1)
        self.assertFalse(r["live_layout_verified"])
        self.assertNotIn("A1B2",json.dumps(r))
        self.assertNotIn("address",json.dumps(r))
    def test_contiguous_chunk_boundary_and_unique_counts(self):
        data=bytearray(8192)
        for at,s in ((4090,A),(4234,B)):
            data[at:at+2]=s.code
            data[at+6:at+8]=struct.pack("<H",s.level)
            data[at+12:at+16]=struct.pack("<I",s.familiarity)
        b=Backend(bytes(data))
        b.regions=lambda handle: iter((Region(BASE,8192,0x1000,0x04,0x20000),))
        b.region_at=lambda handle,addr: Region(BASE,8192,0x1000,0x04,0x20000)
        r=run_record(b,0,A,B,budget=8192,now=lambda:0)
        self.assertEqual(r["items"][0]["catalogue_packed_header_matches"],1)
        self.assertEqual(r["items"][1]["catalogue_packed_header_matches"],1)
        self.assertEqual(r["rechecked_catalogue_headers"],[1,1])
        self.assertEqual(r["same_region_serialized_stride_pairs"],1)

    def test_canonical_region_recheck_not_page_suffix(self):
        data=bytearray(8192)
        for at,s in ((4090,A),(4234,B)):
            data[at:at+2]=s.code
            data[at+6:at+8]=struct.pack("<H",s.level)
            data[at+12:at+16]=struct.pack("<I",s.familiarity)
        b=Backend(bytes(data));whole=Region(BASE,8192,0x1000,0x04,0x20000)
        b.regions=lambda handle:iter((whole,))
        b.region_at=lambda handle,addr: whole if addr<BASE+4096 else Region(BASE+4096,4096,0x1000,0x04,0x20000)
        r=run_record(b,0,A,B,budget=8192,now=lambda:0)
        self.assertEqual(r["rechecked_catalogue_headers"],[1,1])
        self.assertEqual(r["same_region_serialized_stride_pairs"],1)

    def test_reverse_is_separate_hypothesis(self):
        r=run_record(Backend(page(reversed_order=True)),0,A,B,budget=4096,now=lambda:0)
        self.assertEqual(r["rechecked_catalogue_headers"],[0,0])
        self.assertEqual(r["items"][0]["reversed_packed_header_matches"],1)
        self.assertEqual(r["same_region_serialized_stride_pairs"],0)
    def test_exact_without_stride_is_not_claim(self):
        r=run_record(Backend(page(offset=150)),0,A,B,budget=4096,now=lambda:0)
        self.assertEqual(r["rechecked_catalogue_headers"],[1,1])
        self.assertEqual(r["same_region_serialized_stride_pairs"],0)
    def test_id_only_not_packed(self):
        data=bytearray(4096);data[128:130]=A.code
        r=run_record(Backend(bytes(data)),0,A,B,budget=4096,now=lambda:0)
        self.assertEqual(r["items"][0]["catalogue_id_matches"],1)
        self.assertEqual(r["items"][0]["catalogue_packed_header_matches"],0)
    def test_stale_recheck_no_return(self):
        e=Evidence(A,B);e.page(BASE,page())
        b=Backend(bytes(4096))
        r=e.verify_exact(b,0)
        self.assertEqual(r["rechecked_catalogue_headers"],[0,0])
        self.assertEqual(r["stale_headers"],[1,1])
    def test_guard_and_time_budget(self):
        b=Backend();r=run_record(b,0,A,B,budget=8192,now=lambda:0)
        self.assertEqual(r["scan"]["read_bytes"],4096)
        clock=iter([0,13,13])
        r=run_record(Backend(),0,A,B,budget=4096,now=lambda:next(clock))
        self.assertEqual(r["scan"]["stop"],"time-budget")
    def test_partial_and_invalid(self):
        b=Backend();b.read_exact=lambda *args: b"bad"
        with self.assertRaises(AnchorError):run_record(b,0,A,B,budget=4096,now=lambda:0)
        with self.assertRaises(AnchorError):parse_record("nope|1|2")
        with self.assertRaises(AnchorError):Evidence(A,A)
        self.assertEqual(parse_record("A1B2|123|234"),A)
