from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from inventory import Coverage, InventoryError, Observation
from manual_inventory import manual_template as inventory_template
from forge_recipe import example_forge, parse_manual_forge, reserve_budget
from temper_preview import Resource,ResourceKind

O=Observation.observed
M=Observation.missing

class ForgeTests(unittest.TestCase):
    def setUp(self):
        self.snap,self.plan=example_forge()
    def test_reserve_and_batch_deficit(self):
        r=self.plan.evaluate(self.snap)
        self.assertEqual(r["single_attempt"]["status"],"affordable")
        self.assertEqual(r["batch"]["status"],"insufficient")
        self.assertEqual([x["minimum_deficit"] for x in r["batch"]["rows"]],[200,1])
        self.assertEqual(r["batch"]["rows"][0]["batch_cost"],1500)
        self.assertEqual(r["availability"],"reported-unlocked")
        self.assertIsNone(r["roll_probability"])
        self.assertIsNone(r["expected_attempts"])
        self.assertIsNone(r["recommendation"])
    def test_unknown_repeat_quote_never_extrapolates(self):
        for repeat in (O(False),M()):
            r=replace(self.plan,repeat_quote=repeat).evaluate(self.snap)["batch"]
            self.assertEqual(r["status"],"unknown")
            self.assertEqual(r["quote_scope"],"first-attempt-only")
            self.assertIsNone(r["rows"][0]["batch_cost"])
            self.assertEqual(r["rows"][0]["required_lower"],1200)
    def test_single_does_not_require_repeat(self):
        r=replace(self.plan,count=1,repeat_quote=M()).evaluate(self.snap)["batch"]
        self.assertEqual(r["status"],"affordable-with-declared-reserves")
        self.assertEqual(r["quote_scope"],"single-attempt")
    def test_unknown_reserve_not_zero(self):
        r=replace(self.plan,reserves=M()).evaluate(self.snap)["batch"]
        self.assertEqual(r["status"],"unknown")
        self.assertIsNone(r["rows"][0]["reserve"])
        r=replace(self.plan,reserves=O(())).evaluate(self.snap)["batch"]
        self.assertEqual(r["status"],"affordable-with-declared-reserves")
        self.assertEqual(r["rows"][0]["reserve"],0)
    def test_missing_cost_can_prove_reserve_deficit(self):
        reserves=O((replace(self.plan.reserves.value[0],amount=O(3000)),))
        r=replace(self.plan,costs=M(),reserves=reserves).evaluate(self.snap)["batch"]
        self.assertEqual(r["status"],"insufficient")
        self.assertEqual(r["rows"][0]["minimum_deficit"],1000)
        self.assertIsNone(r["rows"][0]["required_exact"])
    def test_missing_reserve_still_proves_cost_deficit(self):
        r=replace(self.plan,count=5,reserves=M()).evaluate(self.snap)["batch"]
        self.assertEqual(r["status"],"insufficient")
        self.assertEqual(r["rows"][0]["minimum_deficit"],500)
    def test_reserve_only_resource(self):
        extra=Resource(ResourceKind.MATERIAL,"other",O(1))
        r=replace(self.plan,count=1,reserves=O((extra,))).evaluate(self.snap)["batch"]
        self.assertEqual(r["status"],"unknown")
        row=next(x for x in r["rows"] if x["id"]=="other")
        self.assertEqual(row["per_attempt"],0)
        self.assertEqual(row["reserve"],1)
        self.assertIsNone(row["available"])
    def test_unknown_balance_zero_exact(self):
        r=reserve_budget(O((Resource(ResourceKind.CURRENCY,"gold",O(0)),)),(),O(()),1,M())
        self.assertEqual(r["status"],"affordable-with-declared-reserves")
        self.assertIsNone(r["rows"][0]["available"])
    def test_availability_separate_from_cost(self):
        for obs,state in ((O(False),"reported-locked"),(M(),"unknown")):
            r=replace(self.plan,unlocked=obs).evaluate(self.snap)
            self.assertEqual(r["availability"],state)
            self.assertEqual(r["single_attempt"]["status"],"affordable")
            self.assertIsNone(r["recommendation"])
    def test_menu_selection_and_partial_withhold(self):
        for name in ("menu_shown","selection_confirmed"):
            for obs in (M(),O(False)):
                r=replace(self.plan,**{name:obs}).evaluate(self.snap)
                self.assertEqual(r["reason"],"menu-or-selection-unconfirmed")
                self.assertEqual(r["single_attempt"]["status"],"unknown")
        self.assertEqual(self.plan.evaluate(replace(self.snap,coverage=Coverage.PARTIAL))["reason"],"inventory_not_complete")
    def test_invalid_bounds_and_duplicate_options(self):
        for n in (False,0,1001,-1):
            with self.assertRaises(InventoryError):
                replace(self.plan,count=n)
        with self.assertRaises(InventoryError):
            replace(self.plan.output.value,possible_rarities=O(("same","same")))
        with self.assertRaises(InventoryError):
            replace(self.plan,reserves=O((self.plan.reserves.value[0],self.plan.reserves.value[0])))
    def test_stale_and_manual_roundtrip(self):
        with self.assertRaises(InventoryError):
            replace(self.plan,stamp=replace(self.plan.stamp,revision=999)).evaluate(self.snap)
        with self.assertRaises(InventoryError):
            parse_manual_forge(self.plan.to_dict())
        p=replace(self.plan,stamp=inventory_template().before)
        self.assertEqual(parse_manual_forge(json.loads(json.dumps(p.to_dict()))),p)
    def test_actual_cli_template_stale(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)/"inventory.json"; k=Path(d)/"forge.json"
            base.write_text(json.dumps(inventory_template().to_dict()),encoding="utf-8")
            cmd=[sys.executable,str(Path(__file__).with_name("onibi.py"))]
            r=subprocess.run(cmd+["forge-template",str(base),"--recipe","example","--variant","other"],capture_output=True,text=True,check=True)
            data=json.loads(r.stdout)
            self.assertEqual(data["reserves"]["state"],"missing")
            k.write_text(json.dumps(data),encoding="utf-8")
            args=cmd+["forge-check",str(base),"--forge",str(k)]
            result=json.loads(subprocess.run(args,capture_output=True,text=True,check=True).stdout)
            self.assertEqual(result["forge"]["reason"],"inventory_not_complete")
            self.assertFalse(result["live_verified"])
            data["revision"]=999;k.write_text(json.dumps(data),encoding="utf-8")
            self.assertEqual(subprocess.run(args,capture_output=True).returncode,2)
