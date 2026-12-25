import json
import struct
import unittest
from contextlib import contextmanager
from anchor_observe import AnchorError,Region
from differential_observe import Sample
from locale_key_observe import run_locale_key
from full_reference_observe import bind_game_full_reference

A=Sample("Synthetic Alpha Fists",(123,234,345,456,567,678))
B=Sample("Synthetic Bravo Sword",(124,235,346,457,568,679))
BASE=8192
KEYS=(0x76543210,0x76543212)

class Backend:
    def __init__(self):
        self.map=[Region(BASE,8192,0x1000,0x04,0x20000),
                  Region(BASE+8192,4096,0x1000,0x02,0x40000),
                  Region(BASE+12288,4096,0x1000,0x08,0x1000000),
                  Region(BASE+16384,4096,0x1000,0x20,0x1000000)]
        self.data=bytearray(16384);self.reads=[];self.passes=0;self.opened=0
        # A exact UTF16 name crosses the page boundary; B in mapped data.
        for n,r,k,s in ((4092,1024,KEYS[0],A),(9000,13000,KEYS[1],B)):
            name=s.name.encode("utf-16-le");self.data[n-8:n]=struct.pack("<II",k,len(name)//2+1)
            self.data[n:n+len(name)]=name
            self.data[r:r+4]=struct.pack("<I",k)
            self.data[r+16:r+40]=struct.pack("<6I",*s.values)
    def regions(self,h):self.passes+=1;return iter(self.map)
    def region_at(self,h,addr):return next(r for r in self.map if r.base<=addr<r.base+r.size)
    def read_exact(self,h,addr,n):
        self.reads.append((addr,n));return bytes(self.data[addr-BASE:addr-BASE+n])
    def processes(self):return [(7,"nioh2.exe")]
    @contextmanager
    def open(self,pid,query_regions):self.opened+=1;yield "pinned"
    def image_path(self,h):return "/fixture/nioh2.exe"

def run(b,**kw):return run_locale_key(b,None,A,B,now=lambda:0,**kw)

class LocaleTests(unittest.TestCase):
    def test_exact_known_headers_and_shared_key_reference(self):
        b=Backend();r=run(b)
        self.assertEqual(r["key_gate"],"two-exact-shapes-rechecked")
        self.assertTrue(r["name_pass"]["coverage_complete"]);self.assertTrue(r["reference_pass"]["coverage_complete"])
        self.assertEqual([x["rechecked_headers"] for x in r["items"]],[1,1])
        self.assertEqual([x["aligned_key_matches_excluding_locale_headers"] for x in r["items"]],[1,1])
        self.assertEqual([x["own_locale_records_excluded"] for x in r["items"]],[1,1])
        self.assertTrue(any(x["width_bits"]==32 and x["level_relative_to_key_reference"]==16 and x["common_extra_relative"] for x in r["shared_key_pair_profiles"]))
        self.assertFalse(r["live_layout_verified"])
        data=json.dumps(r)
        for k in KEYS:self.assertNotIn(str(k),data);self.assertNotIn(hex(k),data)
        self.assertNotIn(A.name,data);self.assertNotIn("absolute_address",data)
        self.assertTrue(all(addr+n<=BASE+16384 for addr,n in b.reads))

    def test_wrong_length_no_second_pass(self):
        b=Backend();b.data[4088:4092]=struct.pack("<I",99)
        r=run(b);self.assertEqual(r["key_gate"],"shape-missing-or-ambiguous");self.assertIsNone(r["reference_pass"])

    def test_nul_and_distinct_nonzero_keys(self):
        b=Backend();n=4092+len(A.name.encode("utf-16-le"));b.data[n:n+2]=b"x\x00"
        self.assertIsNone(run(b)["reference_pass"])
        b=Backend();b.data[4084:4088]=bytes(4)
        self.assertIsNone(run(b)["reference_pass"])
        b=Backend();b.data[8992:8996]=struct.pack("<I",KEYS[0])
        r=run(b);self.assertEqual(r["key_gate"],"keys-not-distinct");self.assertIsNone(r["reference_pass"])

    def test_multiple_names_ambiguous_even_if_only_one_header(self):
        b=Backend();name=A.name.encode("utf-16-le");b.data[512:512+len(name)]=name
        r=run(b);self.assertEqual(r["items"][0]["exact_utf16_names"],2);self.assertIsNone(r["reference_pass"])

    def test_budget_and_read_failure_stop(self):
        r=run(Backend(),budget=4096);self.assertIsNone(r["reference_pass"]);self.assertEqual(r["name_pass"]["stop"],"byte-budget")
        b=Backend();old=b.read_exact
        def fail(h,addr,n):
            if addr>=BASE+8192:raise OSError("denied")
            return old(h,addr,n)
        b.read_exact=fail;r=run(b);self.assertEqual(r["key_gate"],"name-access-interrupted");self.assertIsNone(r["reference_pass"])

    def test_header_recheck_changed_prevents_key_pass(self):
        b=Backend();old=b.read_exact
        def modify(h,addr,n):
            if addr==BASE+4084 and n<256:b.data[4084:4088]=b"\x00"*4
            return old(h,addr,n)
        b.read_exact=modify;r=run(b);self.assertEqual(r["key_gate"],"header-stale");self.assertIsNone(r["reference_pass"])

    def test_changed_header_after_key_pass_discards(self):
        b=Backend();old=b.read_exact;checks=[0]
        def stale(h,addr,n):
            if addr==BASE+4084 and n<256:
                checks[0]+=1
                if checks[0]>1:b.data[4084:4088]=bytes(4)
            return old(h,addr,n)
        b.read_exact=stale;r=run(b)
        self.assertEqual(r["key_gate"],"headers-changed-during-key-pass")
        self.assertEqual(r["shared_key_pair_profile_count"],0)
        self.assertEqual([x["aligned_key_matches_excluding_locale_headers"] for x in r["items"]],[0,0])

    def test_pinned_preset(self):
        b=Backend();fp=lambda p:{"executable_sha256":"a"*64,"executable_size":1}
        with bind_game_full_reference(b,A,B,"a"*64,1,select_game=lambda p:7,fingerprint_file=fp,preset="locale-key") as measure:
            self.assertEqual(measure()["status"],"locale-key-observation")
        self.assertEqual(b.opened,1)
        with self.assertRaises(AnchorError):
            with bind_game_full_reference(b,A,B,"a"*64,1,select_game=lambda p:7,fingerprint_file=fp,preset="unknown"):pass
