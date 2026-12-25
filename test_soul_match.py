from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from inventory import Coverage, InventoryError, Kind, Observation, Slot
from manual_inventory import manual_template as inventory_template
from soul_match import SoulMatch, example_soul, manual_template, parse_manual_soul

O=Observation.observed
M=Observation.missing

class SoulTests(unittest.TestCase):
    def setUp(self):
        self.snap,self.plan=example_soul()

    def test_consumption_and_duplicate_effect_loss(self):
        r=self.plan.evaluate(self.snap)
        self.assertEqual(r["status"],"declared-preview")
        self.assertTrue(r["material_consumed"]["value"])
        self.assertEqual(r["affordability"],"insufficient")
        self.assertEqual(r["costs"][0]["deficit"],300)
        self.assertEqual(r["effects"]["removed"],["Example useful effect"])
        self.assertEqual(r["effects"]["added"],["Example donor effect"])
        self.assertEqual(r["preservation"],"review-changes")
        self.assertIsNone(r["recommendation"])

    def test_identical_and_unowned(self):
        with self.assertRaises(InventoryError):
            replace(self.plan,material_id=self.plan.base_id)
        self.assertEqual(replace(self.plan,material_id="not-owned").evaluate(self.snap)["reason"],"instance_not_owned")

    def test_lock_or_unknown_protect_both(self):
        for index,label in ((0,"base"),(1,"material")):
            for obs,prefix in ((O(True),"locked-"),(M(),"unknown-lock-")):
                with self.subTest(index=index,obs=obs):
                    items=list(self.snap.items);items[index]=replace(items[index],locked=obs)
                    r=self.plan.evaluate(replace(self.snap,items=tuple(items)))
                    self.assertEqual(r["reason"],prefix+label)
                    self.assertEqual(r["status"],"withheld")
                    self.assertEqual(r["fields"],[])

    def test_equipped_donor_protected(self):
        equipped=tuple((slot,O(self.plan.material_id) if slot==Slot.MELEE_2 else obs) for slot,obs in self.snap.equipped)
        r=self.plan.evaluate(replace(self.snap,equipped=equipped))
        self.assertEqual(r["reason"],"equipped-material")

    def test_partial_withholds(self):
        r=self.plan.evaluate(replace(self.snap,coverage=Coverage.PARTIAL))
        self.assertEqual(r["reason"],"inventory_not_complete")

    def test_stale(self):
        with self.assertRaises(InventoryError):
            replace(self.plan,stamp=replace(self.plan.stamp,revision=999)).evaluate(self.snap)

    def test_mismatched_selection_and_projection(self):
        for field in ("menu_shown","selection_confirmed"):
            for obs in (M(),O(False)):
                r=replace(self.plan,**{field:obs}).evaluate(self.snap)
                self.assertEqual(r["reason"],"menu-or-selection-unconfirmed")
                self.assertEqual(r["affordability"],"unknown")
        with self.assertRaises(InventoryError):
            replace(self.plan,projected=O(replace(self.plan.projected.value,instance_id=self.plan.material_id)))
        r=replace(self.plan,projected=O(replace(self.plan.projected.value,kind=O(Kind.HEAD)))).evaluate(self.snap)
        self.assertEqual(r["reason"],"projected-kind-conflict")
        self.assertEqual(r["affordability"],"unknown")

    def test_missing_result_does_not_hide_cost(self):
        r=replace(self.plan,projected=M()).evaluate(self.snap)
        self.assertEqual(r["status"],"partial-preview")
        self.assertEqual(r["affordability"],"insufficient")
        self.assertEqual(r["preservation"],"unknown")
        self.assertEqual(r["fields"],[])

    def test_unknown_effects_never_treated_as_empty(self):
        r=replace(self.plan,projected=O(replace(self.plan.projected.value,effects=M()))).evaluate(self.snap)
        self.assertIsNone(r["effects"]["removed"])
        self.assertIn("unknown-effects",r["review_flags"])

    def test_affordable_not_safe_or_recommended(self):
        balances=(replace(self.plan.balances[0],amount=O(1300)),)
        r=replace(self.plan,balances=balances).evaluate(self.snap)
        self.assertEqual(r["affordability"],"affordable")
        self.assertEqual(r["preservation"],"review-changes")
        self.assertIsNone(r["recommendation"])

    def test_same_text_multiset_no_false_removed(self):
        after=replace(self.snap.items[0],level=O(15),effects=O(tuple(reversed(self.snap.items[0].effects.value))))
        r=replace(self.plan,projected=O(after)).evaluate(self.snap)
        self.assertEqual(r["effects"]["status"],"same-declared-text-multiset")
        self.assertEqual(r["preservation"],"no-declared-base-loss")
        self.assertEqual(r["full_legality"],"unknown")
        r=replace(self.plan,projected=O(after),material_consumed=M()).evaluate(self.snap)
        self.assertEqual(r["preservation"],"unknown")
        r=replace(self.plan,projected=O(after),material_consumed=O(False)).evaluate(self.snap)
        self.assertIn("material-consumption-not-confirmed",r["review_flags"])

    def test_known_none_grace_and_change_detection(self):
        after=replace(self.snap.items[0],assigned_grace_id=O("example-grace"),level=O(1))
        r=replace(self.plan,projected=O(after)).evaluate(self.snap)
        self.assertIn("assigned_grace_id-changed",r["review_flags"])
        self.assertIn("level-decreased",r["review_flags"])
        grace=next(f for f in r["fields"] if f["field"]=="assigned_grace_id")
        self.assertEqual(grace["before"],{"state":"observed","value":None})

    def test_manual_parser(self):
        with self.assertRaises(InventoryError):
            parse_manual_soul(self.plan.to_dict())
        stamp=inventory_template().before
        p=replace(self.plan,stamp=stamp)
        data=json.loads(json.dumps(p.to_dict()))
        self.assertEqual(parse_manual_soul(data),p)
        data["costs"]["value"].append(data["costs"]["value"][0])
        with self.assertRaises(InventoryError):
            parse_manual_soul(data)

    def test_actual_cli_template_stale(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)/"inventory.json"; k=Path(d)/"soul.json"
            base.write_text(json.dumps(inventory_template().to_dict()),encoding="utf-8")
            cmd=[sys.executable,str(Path(__file__).with_name("onibi.py"))]
            r=subprocess.run(cmd+["soul-template",str(base),"--base","base","--material","donor"],capture_output=True,text=True,check=True)
            data=json.loads(r.stdout)
            self.assertEqual(data["projected"]["state"],"missing")
            k.write_text(json.dumps(data),encoding="utf-8")
            args=cmd+["soul-check",str(base),"--soul",str(k)]
            result=json.loads(subprocess.run(args,capture_output=True,text=True,check=True).stdout)
            self.assertEqual(result["soul"]["reason"],"inventory_not_complete")
            self.assertFalse(result["live_verified"])
            data["revision"]=999;k.write_text(json.dumps(data),encoding="utf-8")
            self.assertEqual(subprocess.run(args,capture_output=True).returncode,2)
