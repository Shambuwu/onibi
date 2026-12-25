from dataclasses import replace
from itertools import product
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

from inventory import InventoryError, Observation, Slot, Source
from soul_batch import check_batch
from soul_planner import UpgradeGoal, example_plan, select_upgrades

O=Observation.observed
M=Observation.missing

class UpgradeTests(unittest.TestCase):
    def setUp(self):
        self.snap,self.goals,self.cs,self.balances,self.reserves,self.stable=example_plan()

    def run_plan(self, **kw):
        args=dict(snapshot=self.snap,goals=self.goals,candidates=self.cs,balances=self.balances,
                  reserves=self.reserves,stable_quotes=self.stable)
        args.update(kw)
        return select_upgrades(**args)

    def test_alternative_donor_preserves_budget(self):
        r=self.run_plan()
        self.assertEqual(r["selected_indices"],[1,2])
        self.assertTrue(r["all_goals_estimated_met"])
        self.assertEqual(r["batch"]["rows"][0]["required_exact"],2500)

    def test_unknown_stable_quotes_single_action_only(self):
        r=self.run_plan(stable_quotes=M())
        self.assertEqual(r["selected_indices"],[0])
        self.assertEqual(r["quote_scope"],"at-most-one-action")

    def test_shared_donor_avoided(self):
        c=replace(self.cs[2],material_id=self.cs[1].material_id)
        r=self.run_plan(candidates=(*self.cs[:2],c))
        self.assertEqual(r["selected_indices"],[0])
        self.assertFalse(r["all_goals_estimated_met"])

    def test_goal_protected_even_if_already_met(self):
        goals=(replace(self.goals[0],minimum_level=12,minimum_plus=1),self.goals[1])
        c=replace(self.cs[2],material_id=self.goals[0].base_id)
        r=self.run_plan(goals=goals,candidates=(c,))
        self.assertEqual(r["candidates"][0]["reason"],"donor-is-protected-goal")
        self.assertEqual(r["selected_indices"],[])

    def test_already_met_requires_no_craft(self):
        goals=tuple(replace(g,minimum_level=12,minimum_plus=1) for g in self.goals)
        r=self.run_plan(goals=goals)
        self.assertTrue(r["all_goals_estimated_met"])
        self.assertEqual(r["selected_indices"],[])

    def test_missing_projection_or_exact_effect_counts(self):
        r=self.run_plan(candidates=(replace(self.cs[0],projected=M()),self.cs[2]))
        self.assertEqual(r["selected_indices"],[1])
        g=replace(self.goals[0],required_effects=("Example retained effect","Example retained effect"))
        r=self.run_plan(goals=(g,self.goals[1]))
        self.assertEqual(r["selected_indices"],[2])

    def test_unverified_current_goal_never_spent(self):
        items=tuple(replace(i,level=M(),plus_value=M()) if i.instance_id==self.goals[0].base_id else i for i in self.snap.items)
        r=self.run_plan(snapshot=replace(self.snap,items=items))
        self.assertEqual(r["selected_indices"],[2])
        self.assertEqual(r["candidates"][0]["reason"],"current-goal-unverified")

    def test_budget_limited(self):
        r=self.run_plan(node_budget=2)
        self.assertFalse(r["search_complete"])
        self.assertEqual(r["status"],"best-tested")
        self.assertEqual(r["selected_indices"],[0])

    def test_reserve_not_observed(self):
        self.assertEqual(self.run_plan(reserves=M())["status"],"withheld")

    def test_stale_rejected_even_without_target(self):
        with self.assertRaises(InventoryError):
            self.run_plan(candidates=(replace(self.cs[0],stamp=replace(self.snap.before,revision=99)),))

    def test_material_budget_is_independent(self):
        from temper_preview import Resource, ResourceKind
        material=Resource(ResourceKind.MATERIAL,"example-material",O(1))
        balances=self.balances+(material,)
        cost=replace(material,amount=O(1))
        cs=tuple(replace(c,balances=balances,costs=O(c.costs.value+(cost,))) for c in self.cs)
        r=self.run_plan(candidates=cs,balances=balances)
        self.assertEqual(r["selected_indices"],[0])
        self.assertFalse(r["all_goals_estimated_met"])
        self.assertTrue(any(row["id"]=="example-material" and row["required_exact"]==1 for row in r["batch"]["rows"]))

    def test_manual_cli(self):
        stamp=replace(self.snap.before,source=Source.MANUAL)
        snap=replace(self.snap,before=stamp,after=stamp)
        doc={"planner_schema_version":1,"goals":[g.to_dict() for g in self.goals],
             "candidates":[replace(c,stamp=stamp).to_dict() for c in self.cs],
             "balances":[r.to_dict() for r in self.balances],
             "reserves":{"state":"observed","value":[r.to_dict() for r in self.reserves.value]},
             "stable_quotes":self.stable.to_dict()}
        with tempfile.TemporaryDirectory() as d:
            inv=Path(d)/"inv.json";inv.write_text(json.dumps(snap.to_dict()),encoding="utf-8")
            plan=Path(d)/"plan.json";plan.write_text(json.dumps(doc),encoding="utf-8")
            p=subprocess.run([sys.executable,"onibi.py","soul-plan-check",str(inv),"--soul-plan",str(plan)],capture_output=True,text=True)
            self.assertEqual(p.returncode,0,p.stderr+p.stdout)
            self.assertEqual(json.loads(p.stdout)["plan"]["selected_indices"],[1,2])

    def test_exhaustive_oracle(self):
        rng=random.Random(384)
        for _ in range(100):
            gold=rng.randrange(800,5001)
            balances=(replace(self.balances[0],amount=O(gold)),)
            reserve=O((replace(self.balances[0],amount=O(rng.randrange(0,700))),))
            # Three targets and three distinct possible donors. Some options
            # compete for the same donor or the shared budget.
            third=replace(self.snap.items[0],instance_id="third-target")
            snap=replace(self.snap,items=self.snap.items+(third,))
            goals=self.goals+(replace(self.goals[0],base_id=third.instance_id),)
            donors=[i.instance_id for i in self.snap.items if i.instance_id not in {g.base_id for g in goals}]
            cs=[]
            groups=[]
            for g in goals:
                indices=[]
                for donor in rng.sample(donors,rng.randrange(1,len(donors)+1)):
                    c=replace(self.cs[0],base_id=g.base_id,material_id=donor,balances=balances,
                              projected=O(replace(self.cs[0].projected.value,instance_id=g.base_id)),
                              costs=O((replace(balances[0],amount=O(rng.randrange(0,3000))),)))
                    indices.append(len(cs));cs.append(c)
                groups.append([None,*indices])
            expected=(False,)*len(goals)
            stable=O(rng.choice((True,False)))
            for combo in product(*groups):
                selected=tuple(cs[i] for i in combo if i is not None)
                if selected and check_batch(snap,selected,balances,reserve,stable)["status"]=="declared-budget-fits":
                    expected=max(expected,tuple(i is not None for i in combo))
            r=select_upgrades(snap,goals,tuple(cs),balances,reserve,stable)
            self.assertTrue(r["search_complete"])
            self.assertEqual(tuple(g["estimated_met"] for g in r["goals"]),expected)
