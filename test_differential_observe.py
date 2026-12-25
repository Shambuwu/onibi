import json
import struct
import unittest
from differential_observe import Sample,Candidates,parse_sample,baseline,phase,patterns
from anchor_observe import AnchorError,Region

A=Sample("Example Fists",(123,234,345,456,567,678))
B=Sample("Example Sword",(124,235,346,457,568,679))

def data(sample):
    name=sample.name.encode()
    return (name+b"\x00"*(64-len(name))+struct.pack("<6I",*sample.values)).ljust(4096,b"\x00")

class Backend:
    def __init__(self):
        self.data=data(A);self.reads=[];self.readable=True
    def regions(self,handle):
        yield Region(4096,4096,0x1000,0x04,0x20000)
        yield Region(8192,4096,0x1000,0x104,0x20000)
    def region_at(self,handle,addr):
        return Region(4096,4096,0x1000,0x04 if self.readable else 0x104,0x20000)
    def read_exact(self,handle,addr,n):
        self.reads.append((addr,n))
        return self.data[addr-4096:addr-4096+n]

class DifferentialTests(unittest.TestCase):
    def test_exact_transitions_and_no_private_values(self):
        backend=Backend();cand=Candidates(A,B)
        r=baseline(backend,0,cand,max_bytes=8192,now=lambda:0)
        self.assertEqual(r["read_bytes"],4096)
        backend.data=data(B)
        changed,b=phase(backend,0,cand,cand.positions,which="second",now=lambda:0)
        backend.data=data(A)
        returned,a=phase(backend,0,cand,changed,which="first",now=lambda:0)
        result=cand.report(changed,returned)
        self.assertEqual(set(result["confirmed_dynamic_fields"]),{"name","level","familiarity","attack","base_attack","break","block"})
        self.assertEqual(result["pages_with_multiple_dynamic_fields"],1)
        self.assertFalse(result["live_layout_verified"])
        self.assertNotIn(A.name,json.dumps(result))
        self.assertNotIn("4096",json.dumps(result))
    def test_static_cooccurrences_not_dynamic(self):
        backend=Backend();cand=Candidates(A,B)
        baseline(backend,0,cand,max_bytes=4096,now=lambda:0)
        changed,_=phase(backend,0,cand,cand.positions,which="second",now=lambda:0)
        returned,_=phase(backend,0,cand,changed,which="first",now=lambda:0)
        self.assertEqual(cand.report(changed,returned)["confirmed_dynamic_fields"],[])
    def test_one_way_change_not_proven(self):
        backend=Backend();cand=Candidates(A,B)
        baseline(backend,0,cand,max_bytes=4096,now=lambda:0)
        backend.data=data(B)
        changed,_=phase(backend,0,cand,cand.positions,which="second",now=lambda:0)
        returned,_=phase(backend,0,cand,changed,which="first",now=lambda:0)
        self.assertTrue(changed)
        self.assertFalse(returned)
    def test_unmapped_guarded_pages_not_read(self):
        backend=Backend();c=Candidates(A,B)
        baseline(backend,0,c,max_bytes=4096,now=lambda:0)
        backend.readable=False;reads=len(backend.reads)
        changed,r=phase(backend,0,c,c.positions,which="second",now=lambda:0)
        self.assertEqual(len(backend.reads),reads)
        self.assertGreater(r["mapping_skips"],0)
        self.assertFalse(changed)
    def test_reservoir_and_per_page_match_cap(self):
        c=Candidates(A,B,sample_limit=3)
        c.add_page(4096,struct.pack("<H",123)*2048)
        self.assertEqual(len(c.positions["level_u16"]),3)
        self.assertEqual(c.truncated_pages["level_u16"],1)
        self.assertEqual(c.counts["level_u16"],128)
    def test_baseline_time_budget(self):
        backend=Backend();c=Candidates(A,B)
        clock=iter([0,13,13])
        r=baseline(backend,0,c,now=lambda:next(clock))
        self.assertEqual(r["stop"],"time-budget")
        self.assertEqual(r["read_bytes"],0)
    def test_invalid_and_equal_inputs(self):
        with self.assertRaises(AnchorError):parse_sample("x|1|1|2|3|4|5")
        with self.assertRaises(AnchorError):parse_sample("valid name|1|2|3|4|5")
        with self.assertRaises(AnchorError):patterns(A,A)
        self.assertEqual(parse_sample("Example Fists|123|234|345|456|567|678"),A)
    def test_partial_read_fails_closed(self):
        backend=Backend();c=Candidates(A,B);backend.read_exact=lambda *args: b"bad"
        with self.assertRaises(AnchorError):baseline(backend,0,c,max_bytes=4096,now=lambda:0)
