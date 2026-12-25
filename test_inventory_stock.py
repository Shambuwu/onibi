from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import subprocess
import sys
import unittest

from inventory import Coverage, InventoryError, Observation, Slot, Source, synthetic_demo
from inventory_stock import audit, demo, template

def O(v):
    return Observation.observed(v).to_dict()

def M():
    return Observation.missing().to_dict()

def scope(coverage="complete", count=0):
    return {"coverage": coverage, "independent_record_count": M() if count is None else O(count)}

def row(key="row", model="model", location="carried", quantity=5):
    return {"record_id":key, "model_id": M() if model is None else O(model),
            "location": M() if location is None else O(location),
            "quantity": M() if quantity is None else O(quantity)}

class StockTests(unittest.TestCase):
    def setUp(self):
        s=synthetic_demo();st=replace(s.before,source=Source.MANUAL)
        self.s=replace(s,before=st,after=st)
        self.d=template(self.s)

    def test_demo_distinct_locations_and_stack_records(self):
        r=demo();carry=r["locations"]["carried"];storage=r["locations"]["storehouse"]
        self.assertEqual(carry["gear"]["observed_records"],1)
        self.assertEqual(carry["stacks"]["observed_records"],2)
        self.assertEqual(carry["stacks"]["models"][0]["observed_quantity_sum"],13)
        self.assertTrue(carry["stacks"]["declared_quantity_totals_exact_for_scope"])
        self.assertEqual(storage["stacks"]["status"],"unavailable")
        self.assertFalse(storage["stacks"]["declared_quantity_totals_exact_for_scope"])
        self.assertFalse(r["live_verified"])

    def test_location_separation(self):
        self.d["stacks"]=[row("a",quantity=2),row("b",location="storehouse",quantity=10)]
        for loc in ("carried","storehouse"):
            self.d["locations"][loc]["stacks"]=scope(count=1)
        r=audit(self.s,self.d)["locations"]
        self.assertEqual(r["carried"]["stacks"]["models"][0]["observed_quantity_sum"],2)
        self.assertEqual(r["storehouse"]["stacks"]["models"][0]["observed_quantity_sum"],10)

    def test_count_is_records_not_units(self):
        self.d["stacks"]=[row(quantity=50)]
        self.d["locations"]["carried"]["stacks"]=scope(count=50)
        r=audit(self.s,self.d)["locations"]["carried"]["stacks"]
        self.assertEqual(r["status"],"conflicting-evidence")
        self.assertFalse(r["declared_quantity_totals_exact_for_scope"])

    def test_unknown_location_prevents_count_match(self):
        self.d["stacks"]=[row(location=None),row("b")]
        self.d["locations"]["carried"]["stacks"]=scope(count=1)
        r=audit(self.s,self.d)
        self.assertEqual(r["unlocated_stack_records"],1)
        self.assertEqual(r["locations"]["carried"]["stacks"]["status"],"unlocated-records")

    def test_partial_unknown_quantity_not_zero(self):
        self.d["stacks"]=[row("a",quantity=2),row("b",quantity=None)]
        self.d["locations"]["carried"]["stacks"]=scope("partial",None)
        r=audit(self.s,self.d)["locations"]["carried"]["stacks"]
        self.assertEqual(r["unknown_quantity_rows"],1)
        self.assertEqual(r["models"][0]["observed_quantity_sum"],2)
        self.assertFalse(r["declared_quantity_totals_exact_for_scope"])

    def test_all_unknown_quantities_are_not_zero(self):
        self.d["stacks"]=[row(quantity=None)]
        self.d["locations"]["carried"]["stacks"]=scope(count=1)
        r=audit(self.s,self.d)["locations"]["carried"]["stacks"]
        self.assertIsNone(r["models"][0]["observed_quantity_sum"])
        self.assertEqual(r["models"][0]["known_quantity_rows"],0)
        self.d["stacks"]=[row(quantity=0)]
        r=audit(self.s,self.d)["locations"]["carried"]["stacks"]
        self.assertEqual(r["models"][0]["observed_quantity_sum"],0)
        self.assertEqual(r["models"][0]["known_quantity_rows"],1)

    def test_missing_model_withholds_exact_totals(self):
        self.d["stacks"]=[row(model=None)]
        self.d["locations"]["carried"]["stacks"]=scope(count=1)
        r=audit(self.s,self.d)["locations"]["carried"]["stacks"]
        self.assertTrue(r["record_count_consistent"])
        self.assertFalse(r["declared_quantity_totals_exact_for_scope"])

    def test_unknown_or_missing_count(self):
        self.d["locations"]["carried"]["stacks"]=scope(count=None)
        r=audit(self.s,self.d)["locations"]["carried"]["stacks"]
        self.assertEqual(r["status"],"independent-count-missing")

    def test_observed_empty_is_distinct_from_unavailable(self):
        self.d["locations"]["carried"]["stacks"]=scope(count=0)
        r=audit(self.s,self.d)["locations"]
        self.assertTrue(r["carried"]["stacks"]["declared_quantity_totals_exact_for_scope"])
        self.assertFalse(r["storehouse"]["stacks"]["declared_quantity_totals_exact_for_scope"])

    def test_equipped_storehouse_conflict(self):
        key=self.s.items[0].instance_id
        self.d["gear_locations"][key]=O("storehouse")
        self.d["locations"]["storehouse"]["gear"]=scope(count=1)
        r=audit(self.s,self.d)
        self.assertEqual(r["equipped_storehouse_conflicts"],[key])
        self.assertEqual(r["locations"]["storehouse"]["gear"]["status"],"conflicting-evidence")

    def test_missing_gear_location_not_inferred_carried(self):
        self.d["locations"]["carried"]["gear"]=scope(count=0)
        r=audit(self.s,self.d)
        self.assertEqual(r["unlocated_gear_records"],1)
        self.assertEqual(r["locations"]["carried"]["gear"]["status"],"unlocated-records")

    def test_unknown_gear_and_duplicate_ids_rejected(self):
        self.d["gear_locations"]["not-owned"]=O("carried")
        with self.assertRaises(InventoryError):
            audit(self.s,self.d)
        del self.d["gear_locations"]["not-owned"]
        self.d["stacks"]=[row("same"),row("same")]
        with self.assertRaises(InventoryError):
            audit(self.s,self.d)
        self.d["stacks"]=[row(self.s.items[0].instance_id)]
        with self.assertRaises(InventoryError):
            audit(self.s,self.d)

    def test_mismatched_stamp_and_invalid_values(self):
        self.d["revision"]+=1
        with self.assertRaises(InventoryError):
            audit(self.s,self.d)
        self.d["revision"]-=1
        for value in (True,-1,"5"):
            self.d["stacks"]=[row(quantity=value)]
            with self.assertRaises(InventoryError):
                audit(self.s,self.d)

    def test_unavailable_scope_cannot_contain_rows(self):
        self.d["stacks"]=[row()]
        r=audit(self.s,self.d)["locations"]["carried"]["stacks"]
        self.assertEqual(r["status"],"conflicting-evidence")

    def test_actual_cli(self):
        with TemporaryDirectory() as d:
            p=Path(d)/"inventory.json";v=Path(d)/"stock.json"
            p.write_text(json.dumps(self.s.to_dict()))
            v.write_text(json.dumps(self.d))
            cmd=[sys.executable,"onibi.py","inventory-stock-audit",str(p),"--stock-evidence",str(v)]
            x=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(x.returncode,0,x.stderr)
            r=json.loads(x.stdout);self.assertEqual(r["status"],"manual-stock-evidence")
            self.assertFalse(r["live_verified"]);self.assertEqual(r["read_bytes"],0)
            x=subprocess.run([sys.executable,"onibi.py","inventory-stock-template",str(p)],capture_output=True,text=True)
            self.assertEqual(x.returncode,0,x.stderr)
            self.assertEqual(json.loads(x.stdout),self.d)

if __name__=="__main__":
    unittest.main()
