import json
import struct
import unittest
from differential_observe import Sample
from anchor_observe import AnchorError,Region
from reference_observe import ReferenceEvidence,run_reference,NAME_LIMIT

A=Sample("Example Fists",(123,234,345,456,567,678))
B=Sample("Example Sword",(124,235,346,457,568,679))
BASE=4096
def page(refs=True,second_offsets_same=True):
    data=bytearray(4096)
    for name_at,ref_at,sample in ((128,1024,A),(512,2048,B)):
        text=sample.name.encode("utf-16-le");data[name_at:name_at+len(text)]=text
        if refs:
            data[ref_at:ref_at+8]=struct.pack("<Q",BASE+name_at)
            offset=16 if sample is A or second_offsets_same else 28
            data[ref_at+offset:ref_at+offset+24]=struct.pack("<6I",*sample.values)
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

class ReferenceTests(unittest.TestCase):
    def test_exact_names_and_shared_profiles(self):
        r=run_reference(Backend(),0,A,B,budget=4096,now=lambda:0)
        self.assertEqual(r["status"],"reference-observation")
        self.assertEqual(r["name_pass"]["read_bytes"],4096)
        self.assertEqual(r["reference_pass"]["read_bytes"],4096)
        self.assertEqual(r["items"][0]["encodings"][1]["retained_verified_names"],1)
        self.assertEqual(r["items"][1]["encodings"][1]["exact_pointer_matches"],1)
        self.assertTrue(any(x["width_bits"]==32 and x["level_relative_to_name_reference"]==16 and x["has_additional_shared_anchor"] for x in r["shared_pair_profiles"]))
        self.assertFalse(r["live_layout_verified"])
        self.assertNotIn(A.name,json.dumps(r))
        self.assertNotIn("address",json.dumps(r))
    def test_static_names_no_pointer_not_item_schema(self):
        r=run_reference(Backend(page(refs=False)),0,A,B,budget=4096,now=lambda:0)
        self.assertEqual(r["items"][0]["encodings"][1]["name_matches"],1)
        self.assertEqual(r["items"][0]["encodings"][1]["exact_pointer_matches"],0)
        self.assertEqual(r["shared_pair_profile_count"],0)
    def test_differing_profiles_not_accepted(self):
        r=run_reference(Backend(page(second_offsets_same=False)),0,A,B,budget=4096,now=lambda:0)
        self.assertEqual(r["shared_pair_profile_count"],0)
    def test_skip_reference_pass_when_no_names(self):
        r=run_reference(Backend(bytes(4096)),0,A,B,budget=4096,now=lambda:0)
        self.assertEqual(r["reference_pass"]["stop"],"no-verified-name-candidates")
        self.assertEqual(r["reference_pass"]["read_bytes"],0)
    def test_name_cap_and_unaligned_pointer(self):
        e=ReferenceEvidence(A,B)
        text=A.name.encode()
        e.name_page(BASE,(text+b"\x00")*40)
        self.assertEqual(e.name_counts[(0,"utf-8")],40)
        self.assertEqual(len(e.names),NAME_LIMIT)
        e.reference_page(BASE,b"\x00"+struct.pack("<Q",BASE)+b"\x00"*80)
        self.assertEqual(e.refs[(0,"utf-8")],0)
    def test_changed_name_rejected_or_skipped(self):
        e=ReferenceEvidence(A,B);e.name_page(BASE,page())
        b=Backend(bytes(4096));e.verify_names(b,0)
        self.assertEqual(e.stale,2)
        self.assertEqual(e.names,[])
    def test_partial_and_time_budget(self):
        b=Backend();b.read_exact=lambda *args: b"bad"
        with self.assertRaises(AnchorError):run_reference(b,0,A,B,budget=4096,now=lambda:0)
        clock=iter([0,11,11])
        r=run_reference(Backend(),0,A,B,budget=4096,now=lambda:next(clock))
        self.assertEqual(r["name_pass"]["stop"],"time-budget")
        self.assertEqual(r["reference_pass"]["read_bytes"],0)
