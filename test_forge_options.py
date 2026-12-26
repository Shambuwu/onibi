from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import subprocess
import sys
import unittest

from forge_recipe import example_forge
from forge_options import compare_options
from inventory import Coverage, InventoryError, Observation, Source

O=Observation.observed

class ForgeOptionsTests(unittest.TestCase):
    def setUp(self):
        self.snap,self.a=example_forge()
        self.a=replace(self.a,count=1)
        self.b=replace(self.a,variant_id="other-variant",costs=O((
            replace(self.a.costs.value[0],amount=O(400)),
            replace(self.a.costs.value[1],amount=O(3)))))

    def check(self,a=None,b=None,snap=None):
        return compare_options(snap or self.snap,(a or self.a,b or self.b))

    def test_mixed_cost_tradeoff_and_no_probability(self):
        r=self.check()
        row=r["pairwise_costs"][0]
        self.assertEqual(row["status"],"mixed-resource-tradeoff")
        self.assertEqual([x["right_minus_left"] for x in row["resources"]],[-100,1])
        self.assertTrue(row["same_displayed_rarity_labels"])
        self.assertIsNone(r["recommendation"]);self.assertIsNone(r["roll_probability"])
        self.assertFalse(r["performed"])

    def test_less_cost_equal_rarity_labels_not_recommendation(self):
        b=replace(self.b,costs=O((self.b.costs.value[0],self.a.costs.value[1])))
        r=self.check(b=b);self.assertEqual(r["pairwise_costs"][0]["status"],"right-less-cost-in-declared-resources")
        self.assertIsNone(r["recommendation"])

    def test_same_costs_and_two_declared_budget_orders(self):
        b=replace(self.b,costs=self.a.costs,balances=tuple(reversed(self.a.balances)),
                  reserves=O(tuple(reversed(self.a.reserves.value))))
        self.assertEqual(self.check(b=b)["pairwise_costs"][0]["status"],"equal-declared-cost")

    def test_not_unlocked_invalid_quote_or_partial_capture_withholds(self):
        for b in (replace(self.b,unlocked=O(False)),replace(self.b,selection_confirmed=O(False)),
                  replace(self.b,costs=Observation.missing()),
                  replace(self.b,costs=O((replace(self.b.costs.value[0],amount=Observation.missing()),)))):
            self.assertEqual(self.check(b=b)["pairwise_costs"][0]["status"],"cost-comparison-withheld")
        r=self.check(snap=replace(self.snap,coverage=Coverage.PARTIAL))
        self.assertEqual(r["pairwise_costs"][0]["status"],"cost-comparison-withheld")
        self.assertIsNone(r["pairwise_costs"][0]["same_displayed_rarity_labels"])

    def test_repeat_quote_required_for_batch(self):
        a,b=replace(self.a,count=2),replace(self.b,count=2,repeat_quote=Observation.missing())
        self.assertEqual(self.check(a,b)["pairwise_costs"][0]["status"],"cost-comparison-withheld")

    def test_bad_shared_context_rejected(self):
        for b in (replace(self.b,recipe_id="wrong"),replace(self.b,variant_id=self.a.variant_id),
                  replace(self.b,count=2),replace(self.b,balances=()),
                  replace(self.b,reserves=Observation.missing()),
                  replace(self.b,stamp=replace(self.b.stamp,revision=999))):
            with self.assertRaises(InventoryError): self.check(b=b)

    def test_actual_cli_optional_input(self):
        with TemporaryDirectory() as t:
            p,q=(Path(t)/f"{n}.json" for n in ("inventory","options"))
            stamp=replace(self.snap.before,source=Source.MANUAL)
            snap=replace(self.snap,before=stamp,after=stamp)
            p.write_text(json.dumps(snap.to_dict()),encoding="utf-8")
            d={"forge_options_schema_version":1,"previews":[replace(x,stamp=stamp).to_dict() for x in (self.a,self.b)]}
            q.write_text(json.dumps(d),encoding="utf-8")
            cmd=([os.environ["ONIBI_PACKAGED_EXE"]] if os.environ.get("ONIBI_PACKAGED_EXE") else [sys.executable,"onibi.py"])
            args=cmd+["forge-options-check",str(p),"--forge-options",str(q)]
            r=subprocess.run(args,capture_output=True,text=True)
            self.assertEqual(r.returncode,0,r.stderr+"\n"+r.stdout)
            self.assertEqual(json.loads(r.stdout)["forge"]["pairwise_costs"][0]["status"],"mixed-resource-tradeoff")
            d["previews"][1]["revision"]=999;q.write_text(json.dumps(d),encoding="utf-8")
            self.assertEqual(subprocess.run(args,capture_output=True).returncode,2)
