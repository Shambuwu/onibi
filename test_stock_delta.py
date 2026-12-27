from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import copy
import json
import os
import subprocess
import sys
import unittest

from inventory import InventoryError, Observation, Source, synthetic_demo
from inventory_capture import template
from stock_delta import compare


def obs(v):
    return Observation.observed(v).to_dict()


def missing():
    return Observation.missing().to_dict()


def bundle(revision, rows):
    s=synthetic_demo()
    stamp=replace(s.before,source=Source.MANUAL,revision=revision)
    s=replace(s,before=stamp,after=stamp)
    d=template(s)
    stock=d["stock"]
    stock["gear_locations"][s.items[0].instance_id]=obs("carried")
    for loc in ("carried","storehouse"):
        stock["locations"][loc]["gear"]={"coverage":"complete","independent_record_count":obs(int(loc=="carried"))}
        stock["locations"][loc]["stacks"]={"coverage":"complete","independent_record_count":obs(sum(r[1]==loc for r in rows))}
    stock["stacks"]=[{"record_id":f"fictional-stack-{i}","model_id":obs(model),"location":obs(loc),"quantity":obs(q)}
                     for i,(model,loc,q) in enumerate(rows)]
    return d


class StockDeltaTests(unittest.TestCase):
    def pair(self):
        return (bundle(1,[("metal","carried",3),("metal","carried",2),("metal","storehouse",6),("cloth","storehouse",1)]),
                bundle(2,[("metal","carried",8),("metal","storehouse",3),("elixir","carried",2)]))

    def test_exact_location_and_combined_totals(self):
        a,b=self.pair()
        r=compare(a,b)
        c,s=r["locations"]["carried"],r["locations"]["storehouse"]
        self.assertTrue(c["stack_totals_comparable"])
        self.assertEqual(c["declared_stack_record_delta"],0)
        self.assertEqual(c["declared_gear_record_delta"],0)
        self.assertEqual(s["declared_stack_record_delta"],-1)
        self.assertEqual([(x["model_id"],x["declared_delta"]) for x in c["quantity_changes"]],[("elixir",2),("metal",3)])
        combined=r["combined_stack_totals"]["quantity_distribution_changes"]
        self.assertEqual([(x["model_id"],x["declared_combined_delta"]) for x in combined],[("cloth",-1),("elixir",2),("metal",0)])
        self.assertTrue(combined[-1]["offsetting_location_deltas"])
        self.assertFalse(combined[0]["storehouse"]["present_after"])
        self.assertFalse(combined[1]["carried"]["present_before"])
        for flag in ("transfer_verified","full_inventory_verified","live_verified","inventory_modified"):
            self.assertFalse(r[flag])

    def test_scope_independent_partial_storehouse(self):
        a,b=self.pair()
        b["stock"]["locations"]["storehouse"]["stacks"]["coverage"]="partial"
        r=compare(a,b)
        self.assertTrue(r["locations"]["carried"]["stack_totals_comparable"])
        s=r["locations"]["storehouse"]
        self.assertFalse(s["stack_totals_comparable"])
        self.assertIsNone(s["changed_model_count"])
        self.assertEqual(s["quantity_changes"],[])
        self.assertEqual(r["combined_stack_totals"]["status"],"withheld")

    def test_unknown_quantity_distinct_from_counts(self):
        a,b=self.pair()
        b["stock"]["stacks"][0]["quantity"]=missing()
        r=compare(a,b)
        c=r["locations"]["carried"]
        self.assertFalse(c["stack_totals_comparable"])
        self.assertEqual(c["declared_stack_record_delta"],0)
        self.assertEqual(c["quantity_changes"],[])
        self.assertEqual(r["combined_stack_totals"]["quantity_distribution_changes"],[])
        self.assertTrue(r["locations"]["storehouse"]["stack_totals_comparable"])

    def test_unknown_model_or_location_never_became_zero(self):
        for field in ("model_id","location"):
            a,b=self.pair();b["stock"]["stacks"][0][field]=missing()
            r=compare(a,b)
            self.assertFalse(r["locations"]["carried"]["stack_totals_comparable"])
            self.assertEqual(r["combined_stack_totals"]["status"],"withheld")
            if field=="location":self.assertFalse(r["locations"]["storehouse"]["stack_totals_comparable"])

    def test_counts_conflict_never_produces_deltas(self):
        a,b=self.pair()
        b["stock"]["locations"]["carried"]["stacks"]["independent_record_count"]=obs(0)
        b["stock"]["locations"]["carried"]["gear"]["independent_record_count"]=obs(0)
        r=compare(a,b)["locations"]["carried"]
        self.assertEqual(r["after_gear_status"],"conflicting-evidence")
        self.assertEqual(r["after_stack_status"],"conflicting-evidence")
        self.assertIsNone(r["declared_gear_record_delta"])
        self.assertIsNone(r["declared_stack_record_delta"])
        self.assertIsNone(r["changed_model_count"])

    def test_explicit_zero_row_presence_is_not_removed_ownership(self):
        a=bundle(1,[("sample","storehouse",0)]);b=bundle(2,[])
        r=compare(a,b)
        c=r["combined_stack_totals"]["quantity_distribution_changes"][0]
        self.assertEqual(c["declared_combined_delta"],0)
        self.assertTrue(c["storehouse"]["present_before"])
        self.assertFalse(c["storehouse"]["present_after"])
        self.assertFalse(c["offsetting_location_deltas"])

    def test_both_empty_exact_scope_not_full_inventory(self):
        r=compare(bundle(1,[]),bundle(2,[]))
        self.assertEqual(r["combined_stack_totals"]["observed_id_union_count"],0)
        self.assertEqual(r["combined_stack_totals"]["changed_model_count"],0)
        self.assertFalse(r["full_inventory_verified"])

    def test_identity_monotonic_and_malformed(self):
        a,b=self.pair()
        for bad in (a,dict(b,source="live"),dict(b,stock=dict(b["stock"],revision=0))):
            with self.assertRaises(InventoryError):compare(a,bad)
        with self.assertRaises(InventoryError):compare(b,a)
        bad=copy.deepcopy(b)
        for part in ("inventory","stock","effects"):bad[part]["character"]="other"
        with self.assertRaises(InventoryError):compare(a,bad)

    def test_actual_cli(self):
        command=[os.environ["ONIBI_PACKAGED_EXE"]] if os.getenv("ONIBI_PACKAGED_EXE") else [sys.executable,"onibi.py"]
        run=lambda args:subprocess.run(command+args,text=True,capture_output=True)
        a,b=self.pair()
        with TemporaryDirectory() as temp:
            x,y=Path(temp)/"before.json",Path(temp)/"after.json"
            x.write_text(json.dumps(a),encoding="utf-8");y.write_text(json.dumps(b),encoding="utf-8")
            r=run(["inventory-stock-diff",str(x),"--after-inventory",str(y)])
            self.assertEqual(r.returncode,0,r.stderr)
            self.assertEqual(json.loads(r.stdout)["delta"],compare(a,b))
            for args in (["inventory-stock-diff",str(x)],["inventory-stock-diff","--after-inventory",str(y)],
                         ["inventory-stock-audit",str(x),"--after-inventory",str(y)]):
                self.assertEqual(run(args).returncode,2)
            y.write_text(json.dumps(a),encoding="utf-8")
            self.assertEqual(run(["inventory-stock-diff",str(x),"--after-inventory",str(y)]).returncode,2)
