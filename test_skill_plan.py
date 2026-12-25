from dataclasses import replace
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from inventory import InventoryError, Observation, Source, CaptureStamp
from manual_inventory import manual_template as inventory_template
from skill_plan import Skill, CommandSlot, SkillPlan, example_plan, manual_template, parse_manual_plan

O=Observation.observed
M=Observation.missing

class SkillTests(unittest.TestCase):
    def setUp(self):
        self.snap,self.plan=example_plan()
    def change(self,index,**kwargs):
        nodes=list(self.plan.skills)
        nodes[index]=replace(nodes[index],**kwargs)
        return replace(self.plan,skills=tuple(nodes))
    def test_exact_route_alternate_and_budget(self):
        result=self.plan.evaluate(self.snap)
        self.assertEqual(result["route"]["steps"],["route-a","goal-move"])
        self.assertEqual(result["route"]["spent"],{"example-weapon":3})
        self.assertEqual(result["skills"][2]["status"],"insufficient-points")
        self.assertEqual(result["full_legality"],"unknown")
        self.assertEqual(result["commands"][1]["status"],"assigned-unlearned")
    def test_no_point_transfer(self):
        p=replace(self.plan,balances=(("example-weapon",O(2)),("example-magic",O(100))))
        self.assertEqual(p.evaluate(self.snap)["route"]["status"],"no-confirmed-route")
    def test_missing_balance_not_zero(self):
        p=replace(self.plan,balances=(("example-weapon",M()),("example-magic",O(100))))
        self.assertEqual(p.evaluate(self.snap)["skills"][1]["status"],"balance-unknown")
        self.assertIsNone(p.evaluate(self.snap)["route"]["steps"])
    def test_zero_cost_zero_budget(self):
        p=self.change(1,point_cost=O(0))
        nodes=list(p.skills);nodes[3]=replace(nodes[3],point_cost=O(0))
        p=replace(p,skills=tuple(nodes),balances=(("example-weapon",O(0)),("example-magic",O(4))))
        self.assertEqual(p.evaluate(self.snap)["route"]["spent"],{"example-weapon":0})
    def test_unknown_learned_and_gate_withhold(self):
        for kwargs in ({"learned":M()},{"external_gate":M()},{"external_gate":O(False)},
                       {"point_cost":M()},{"prerequisites":M()}):
            with self.subTest(kwargs=kwargs):
                p=self.change(1,**kwargs)
                self.assertEqual(p.evaluate(self.snap)["route"]["status"],"no-confirmed-route")
    def test_and_requires_all_groups(self):
        p=self.change(3,prerequisites=O((("route-a",),("route-b",))))
        self.assertEqual(p.evaluate(self.snap)["route"]["status"],"no-confirmed-route")
    def test_already_learned_no_cost(self):
        p=replace(self.plan,target=O("base-move"))
        self.assertEqual(p.evaluate(self.snap)["route"]["steps"],[])
        self.assertEqual(p.evaluate(self.snap)["route"]["spent"],{})
    def test_bounded_route_never_claims_result(self):
        result=self.plan.evaluate(self.snap,max_checks=1)["route"]
        self.assertEqual(result["status"],"budget-limited")
        self.assertEqual(result["checks"],1)
        self.assertIsNone(result["steps"])
    def test_cycle_and_missing_node(self):
        for refs in ((("goal-move",),),(("missing-node",),)):
            with self.assertRaises(InventoryError):
                self.change(1,prerequisites=O(refs))
    def test_invalid_groups_and_duplicates(self):
        for refs in (((),),(("base-move","base-move"),),(("base-move",),("base-move",))):
            with self.assertRaises(InventoryError):
                self.change(1,prerequisites=O(refs))
        with self.assertRaises(InventoryError):
            replace(self.plan,skills=self.plan.skills+(self.plan.skills[0],))
    def test_unknown_command_not_empty_and_conflicts(self):
        slots=(CommandSlot("mid",O("base-move"),O(("goal-move",))),
               CommandSlot("high",O(None),M()),
               CommandSlot("low",M(),M()),
               CommandSlot("other",O("base-move"),M()))
        values=replace(self.plan,commands=slots).evaluate(self.snap)["commands"]
        self.assertEqual([x["status"] for x in values],["declared-command-conflict","empty","assignment-unknown","eligibility-unknown"])
        with self.assertRaises(InventoryError):
            replace(self.plan,commands=slots+(slots[0],))
    def test_stale_bound(self):
        with self.assertRaises(InventoryError):
            replace(self.plan,stamp=replace(self.plan.stamp,revision=999)).evaluate(self.snap)
    def test_manual_roundtrip_and_reject_synthetic(self):
        with self.assertRaises(InventoryError):
            parse_manual_plan(self.plan.to_dict())
        snap=inventory_template()
        data=replace(self.plan,stamp=snap.before).to_dict()
        clone=parse_manual_plan(json.loads(json.dumps(data)))
        self.assertEqual(clone.evaluate(snap)["route"]["steps"],["route-a","goal-move"])
        data["balances"]["example-weapon"]={"state":"observed","value":True}
        with self.assertRaises(InventoryError):
            parse_manual_plan(data)
    def test_template_and_actual_cli(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)/"inventory.json"; k=Path(d)/"skills.json"
            base.write_text(json.dumps(inventory_template().to_dict()),encoding="utf-8")
            cmd=[sys.executable,str(Path(__file__).with_name("onibi.py"))]
            r=subprocess.run(cmd+["skill-template",str(base)],capture_output=True,text=True,check=True)
            data=json.loads(r.stdout)
            self.assertEqual(data["skills"],[])
            k.write_text(json.dumps(data),encoding="utf-8")
            args=cmd+["skill-check",str(base),"--skills",str(k)]
            result=json.loads(subprocess.run(args,capture_output=True,text=True,check=True).stdout)
            self.assertEqual(result["skills"]["route"]["status"],"target-unknown")
            self.assertFalse(result["live_verified"])
            data["revision"]=999;k.write_text(json.dumps(data),encoding="utf-8")
            self.assertEqual(subprocess.run(args,capture_output=True).returncode,2)
