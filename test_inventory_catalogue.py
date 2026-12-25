from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import json
import subprocess
import sys
import unittest
from inventory import InventoryError,Observation,Source,Kind,synthetic_demo,Coverage
from inventory_catalogue import parse_catalogue_bytes,CodeOrder,audit,code_template
O=Observation.observed

def catalogue(entries):return parse_catalogue_bytes(json.dumps(entries).encode())

class CatalogueTests(unittest.TestCase):
    def setUp(self):
        s=synthetic_demo();st=replace(s.before,source=Source.MANUAL)
        self.snapshot=replace(s,before=st,after=st)
        self.item=self.snapshot.items[0]
        self.raw={"A1B2":{"name":self.item.name.value,"type":"Weapon"},"B2A1":{"name":"Other fictional weapon","type":"Weapon"}}
        self.cat=catalogue(self.raw)
    def code_data(self,code="A1B2",order="unknown"):
        q=code_template(self.snapshot)
        q["codes"][self.item.instance_id]={"state":"observed","value":{"code":code,"order":order}}
        return q
    def test_reverse_collision_never_auto_select(self):
        r=self.cat.lookup("a1b2")
        self.assertEqual(self.cat.report()["reverse_collision_pairs"],1)
        self.assertEqual(r["status"],"ambiguous-code-order")
        self.assertEqual([x["catalogue_code"] for x in r["candidates"]],["A1B2","B2A1"])
        self.assertFalse(r["resolved_live_identity"])
        self.assertEqual(self.cat.lookup("a1b2",CodeOrder.REVERSED)["candidates"][0]["catalogue_code"],"B2A1")
    def test_quarantine_malformed_keys_and_values(self):
        c=catalogue({"123":self.raw["A1B2"],"12345":self.raw["A1B2"],"0001":{}, "0002":self.raw["A1B2"],"0003":{"name":"x\x01","type":"Weapon"}})
        self.assertEqual(c.report()["malformed_code_count"],2)
        self.assertEqual(c.report()["invalid_entry_count"],2)
        self.assertEqual(c.report()["valid_entry_count"],1)
        self.assertEqual(c.lookup("0123")["status"],"unresolved")
    def test_duplicate_normalized_case_and_duplicate_json(self):
        c=catalogue({"A1B2":self.raw["A1B2"],"a1b2":self.raw["B2A1"],"B2A1":self.raw["B2A1"]})
        self.assertEqual(c.report()["ambiguous_code_count"],1)
        self.assertEqual(c.lookup("a1b2")["status"],"ambiguous-catalogue-code")
        self.assertEqual(c.lookup("a1b2",CodeOrder.CATALOGUE)["candidates"],[])
        with self.assertRaises(InventoryError):
            parse_catalogue_bytes(b'{"A1B2":{},"A1B2":{}}')
    def test_palindrome_code_no_double_candidate(self):
        c=catalogue({"ABAB":self.raw["A1B2"]})
        self.assertEqual(len(c.lookup("ABAB")["candidates"]),1)
        self.assertEqual(c.report()["reverse_collision_pairs"],0)
    def test_weapon_generic_not_assumed_melee(self):
        self.assertEqual(self.cat.lookup("A1B2",CodeOrder.CATALOGUE)["candidates"][0]["equipment_kind_hints"],["melee","ranged"])
        c=catalogue({"A1B2":{"name":self.item.name.value,"type":"Armor - Head Armor"}})
        self.assertEqual(audit(self.snapshot,c,self.code_data(order="catalogue"))["items"][0]["status"],"catalogue-conflict")
    def test_manual_name_and_ambiguous_code(self):
        q=audit(self.snapshot,self.cat,self.code_data())
        self.assertEqual(q["items"][0]["status"],"ambiguous-lookup")
        self.assertEqual(q["items"][0]["matching_name_count"],1)
        self.assertFalse(q["inventory_modified"]);self.assertFalse(q["live_verified"])
        self.assertEqual(audit(self.snapshot,self.cat,self.code_data(order="catalogue"))["items"][0]["status"],"catalogue-name-consistent")
        self.assertEqual(audit(self.snapshot,self.cat,self.code_data(order="reversed"))["items"][0]["status"],"catalogue-conflict")
    def test_unknown_display_name_not_filled(self):
        s=replace(self.snapshot,items=(replace(self.item,name=Observation.missing()),))
        before=s.to_dict()
        q=audit(s,self.cat,self.code_data(order="catalogue"))
        self.assertEqual(q["items"][0]["status"],"name-unknown")
        self.assertEqual(s.to_dict(),before)
    def test_partial_coverage_remains_partial(self):
        s=replace(self.snapshot,coverage=Coverage.PARTIAL)
        q=audit(s,self.cat,self.code_data(order="catalogue"))
        self.assertEqual(q["coverage"],"partial")
        self.assertFalse(q["live_verified"])
    def test_stale_foreign_and_guess_rejected(self):
        q=self.code_data();q["revision"]+=1
        with self.assertRaises(InventoryError):audit(self.snapshot,self.cat,q)
        q=self.code_data();q["codes"]["unknown-instance"]=q["codes"][self.item.instance_id]
        with self.assertRaises(InventoryError):audit(self.snapshot,self.cat,q)
        q=self.code_data();q["codes"][self.item.instance_id]["state"]="missing"
        with self.assertRaises(InventoryError):audit(self.snapshot,self.cat,q)
    def test_unobserved_and_unknown_code_distinct(self):
        q=audit(self.snapshot,self.cat,code_template(self.snapshot))
        self.assertEqual(q["items"][0]["status"],"code-unknown")
        self.assertEqual(audit(self.snapshot,self.cat,self.code_data("ffff"))["items"][0]["status"],"code-unresolved")
    def test_local_cli_digest_and_result(self):
        with TemporaryDirectory() as d:
            inv=Path(d)/"inventory.json";cat=Path(d)/"catalogue.json";codes=Path(d)/"codes.json"
            inv.write_text(json.dumps(self.snapshot.to_dict()),encoding="utf-8")
            raw=json.dumps(self.raw,indent=2).encode();cat.write_bytes(raw)
            codes.write_text(json.dumps(self.code_data(order="catalogue")),encoding="utf-8")
            def run(args):
                return subprocess.run([sys.executable,"onibi.py",*args],capture_output=True,text=True)
            r=run(["catalogue-inspect","--catalogue",str(cat),"--catalogue-code","a1b2"])
            self.assertEqual(r.returncode,0,r.stderr+r.stdout)
            self.assertEqual(json.loads(r.stdout)["catalogue"]["sha256"],hashlib.sha256(raw).hexdigest())
            r=run(["catalogue-audit",str(inv),"--catalogue",str(cat),"--code-observations",str(codes)])
            self.assertEqual(r.returncode,0,r.stderr+r.stdout)
            self.assertEqual(json.loads(r.stdout)["audit"]["counts"],{"catalogue-name-consistent":1})
            r=run(["catalogue-code-template",str(inv)])
            self.assertEqual(r.returncode,0,r.stderr+r.stdout)
            self.assertEqual(json.loads(r.stdout),code_template(self.snapshot))
