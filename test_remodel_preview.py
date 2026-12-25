from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from inventory import Attribute,Coverage,InventoryError,Kind,Observation
from manual_inventory import manual_template as inventory_template
from remodel_preview import RemodelKind,example_remodel,remodel_demo,parse_manual_remodel

O=Observation.observed
M=Observation.missing

class RemodelTests(unittest.TestCase):
    def setUp(self):
        self.snap,self.profile,self.plan=example_remodel()

    def test_weapon_observed_delta_and_letters(self):
        r=self.plan.evaluate(self.snap,self.profile)
        self.assertEqual(r["attack"]["delta"],8)
        self.assertEqual([x["status"] for x in r["scaling"]],["changed","changed"])
        self.assertEqual(r["transform"]["status"],"unchanged")
        self.assertEqual(r["affordability"],"affordable")
        self.assertIsNone(r["recommendation"])
        self.assertEqual(r["full_legality"],"unknown")

    def test_armor_tradeoff(self):
        r=remodel_demo()["armor"]
        self.assertEqual(r["defense"]["delta"],20)
        self.assertEqual(r["weight_milli"]["delta"],2000)
        self.assertEqual(r["requirements"]["before"]["status"],"met")
        self.assertEqual(r["requirements"]["after"]["requirements"][0]["points_short"],2)
        self.assertIsNone(r["requirements"]["after"]["effects_active"])

    def test_context_required_for_number_delta(self):
        for profile in (None,self.profile):
            p=replace(self.plan,equal_stat_context=M())
            self.assertIsNone(p.evaluate(self.snap,profile)["attack"]["delta"])
        self.assertIsNone(self.plan.evaluate(self.snap)["attack"]["delta"])

    def test_scaling_unknown_and_absent_separate(self):
        after=replace(self.plan.after.value,scaling=O(((Attribute.SKILL,M()),)))
        r=replace(self.plan,after=O(after)).evaluate(self.snap,self.profile)
        rows={x["attribute"]:x for x in r["scaling"]}
        self.assertEqual(rows["skill"]["status"],"unknown")
        self.assertEqual(rows["heart"]["after"],{"state":"observed","value":None})
        self.assertEqual(rows["heart"]["status"],"changed")

    def test_missing_projection_does_not_hide_cost(self):
        r=replace(self.plan,projected=M()).evaluate(self.snap,self.profile)
        self.assertEqual(r["status"],"partial-preview")
        self.assertEqual(r["affordability"],"affordable")
        self.assertIsNone(r["attack"]["delta"])

    def test_locked_unknown_and_partial_withheld(self):
        for lock in (O(True),M()):
            snap=replace(self.snap,items=(replace(self.snap.items[0],locked=lock),))
            self.assertEqual(self.plan.evaluate(snap)["status"],"withheld")
        self.assertEqual(self.plan.evaluate(replace(self.snap,coverage=Coverage.PARTIAL))["reason"],"inventory_not_complete")

    def test_menu_selection_mode_and_projection_conflict(self):
        for field in ("menu_shown","selection_confirmed"):
            for o in (M(),O(False)):
                self.assertEqual(replace(self.plan,**{field:o}).evaluate(self.snap)["status"],"withheld")
        self.assertEqual(replace(self.plan,mode=O(RemodelKind.ARMOR)).evaluate(self.snap)["reason"],"item-category-mismatch")
        self.assertEqual(replace(self.plan,projected=O(replace(self.plan.projected.value,kind=O(Kind.TORSO)))).evaluate(self.snap)["reason"],"projected-kind-conflict")
        with self.assertRaises(InventoryError):
            replace(self.plan,projected=O(replace(self.plan.projected.value,instance_id="other")))

    def test_stale_snapshot_profile(self):
        with self.assertRaises(InventoryError):
            replace(self.plan,stamp=replace(self.plan.stamp,revision=99)).evaluate(self.snap)
        with self.assertRaises(InventoryError):
            self.plan.evaluate(self.snap,replace(self.profile,stamp=replace(self.profile.stamp,revision=99)))

    def test_unknown_numeric_and_duplicate_scaling(self):
        r=replace(self.plan,after=O(replace(self.plan.after.value,attack=M()))).evaluate(self.snap,self.profile)
        self.assertIsNone(r["attack"]["delta"])
        with self.assertRaises(InventoryError):
            replace(self.plan.after.value,scaling=O(((Attribute.HEART,O("A")),(Attribute.HEART,O("C")))))

    def test_unexpected_changes_and_transform(self):
        after=replace(self.plan.after.value,transform=O(Attribute.MAGIC))
        item=replace(self.plan.projected.value,effects=O(()),rarity=O("Changed"))
        r=replace(self.plan,after=O(after),projected=O(item)).evaluate(self.snap,self.profile)
        self.assertIn("transform-display-changed",r["review_flags"])
        self.assertIn("effect-text-changed",r["review_flags"])
        self.assertIn("changed-rarity",r["review_flags"])

    def test_manual_roundtrip(self):
        p=replace(self.plan,stamp=inventory_template().before)
        self.assertEqual(parse_manual_remodel(json.loads(json.dumps(p.to_dict()))),p)
        with self.assertRaises(InventoryError):
            parse_manual_remodel(self.plan.to_dict())

    def test_actual_cli_template_stale(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)/"inventory.json"; k=Path(d)/"remodel.json"
            base.write_text(json.dumps(inventory_template().to_dict()),encoding="utf-8")
            cmd=[sys.executable,str(Path(__file__).with_name("onibi.py"))]
            r=subprocess.run(cmd+["remodel-template",str(base),"--target","base","--option","other"],capture_output=True,text=True,check=True)
            data=json.loads(r.stdout)
            self.assertEqual(data["mode"]["state"],"missing")
            k.write_text(json.dumps(data),encoding="utf-8")
            args=cmd+["remodel-check",str(base),"--remodel",str(k)]
            result=json.loads(subprocess.run(args,capture_output=True,text=True,check=True).stdout)
            self.assertEqual(result["remodel"]["reason"],"inventory_not_complete")
            self.assertFalse(result["live_verified"])
            data["revision"]=999;k.write_text(json.dumps(data),encoding="utf-8")
            self.assertEqual(subprocess.run(args,capture_output=True).returncode,2)
