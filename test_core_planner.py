from dataclasses import replace
from itertools import combinations
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

from inventory import Coverage, InventoryError, Observation, Source
from loadout_budget import Pool
from core_planner import CoreGoal, example_cores, plan_cores

O=Observation.observed
M=Observation.missing

class CoreTests(unittest.TestCase):
    def setUp(self):
        self.snap,self.budget,self.target,self.slots,self.coverage,self.cores,self.goals=example_cores()

    def run_plan(self,**kw):
        args=dict(snapshot=self.snap,budget=self.budget,target=self.target,slot_limit=self.slots,
                  coverage=self.coverage,cores=self.cores,goals=self.goals)
        args.update(kw)
        return plan_cores(**args)

    def test_budget_and_protected_other(self):
        r=self.run_plan()
        self.assertEqual(set(r["candidate"]),{"cheap","support"})
        self.assertEqual(r["proposed_cost_milli"],10000)
        self.assertTrue(r["all_goals_estimated_met"])
        self.assertEqual(r["protected_other"],["reserved"])
        self.assertFalse(r["performed"])

    def test_unknown_eligibility_purification_or_cost(self):
        for field in ("eligible","purified","cost_milli"):
            with self.subTest(field=field):
                cores=tuple(replace(c,**{field:M()}) if c.instance_id=="cheap" else c for c in self.cores)
                r=self.run_plan(cores=cores)
                self.assertNotIn("cheap",r["candidate"])
                self.assertFalse(r["all_goals_estimated_met"])

    def test_unknown_effect_not_goal(self):
        cores=tuple(replace(c,effects=M()) if c.instance_id=="support" else c for c in self.cores)
        self.assertFalse(self.run_plan(cores=cores)["all_goals_estimated_met"])

    def test_current_cost_disagreement(self):
        cores=tuple(replace(c,cost_milli=O(6000)) if c.instance_id=="old" else c for c in self.cores)
        self.assertEqual(self.run_plan(cores=cores)["reason"],"current-attunement-cost-conflict")

    def test_unknown_other_spirit_withholds(self):
        pools=tuple(replace(p,spirit_id=M()) if p.pool==Pool.SECONDARY else p for p in self.budget.pools)
        self.assertEqual(self.run_plan(budget=replace(self.budget,pools=pools))["reason"],"other-spirit-allocation-unknown")

    def test_known_other_absence(self):
        pools=tuple(replace(p,spirit_id=O(None),coverage=Coverage.UNAVAILABLE,allocations=(),capacity_milli=M())
                    if p.pool==Pool.SECONDARY else p for p in self.budget.pools)
        r=self.run_plan(budget=replace(self.budget,pools=pools))
        self.assertIn("reserved",r["candidate"])

    def test_prefer_current_when_goal_met(self):
        r=self.run_plan(goals=(CoreGoal("model","example-old"),))
        self.assertEqual(r["candidate"],["old"])
        self.assertEqual(r["changed_placements"],0)

    def test_invalid_duplicate_and_stale(self):
        with self.assertRaises(InventoryError):
            self.run_plan(cores=self.cores+(self.cores[0],))
        with self.assertRaises(InventoryError):
            self.run_plan(budget=replace(self.budget,stamp=replace(self.snap.before,revision=99)))

    def test_budget_limited(self):
        r=self.run_plan(node_budget=1)
        self.assertEqual(r["status"],"best-tested")
        self.assertFalse(r["search_complete"])
        self.assertEqual(r["candidate"],["old"])

    def test_incomplete_core_coverage(self):
        self.assertEqual(self.run_plan(coverage=Coverage.PARTIAL)["status"],"withheld")

    def test_manual_cli(self):
        stamp=replace(self.snap.before,source=Source.MANUAL)
        snap=replace(self.snap,before=stamp,after=stamp)
        doc={"core_schema_version":1,"loadout":replace(self.budget,stamp=stamp).to_dict(),"target":self.target.value,
             "slot_limit":self.slots,"coverage":self.coverage.value,"cores":[c.to_dict() for c in self.cores],
             "goals":[g.to_dict() for g in self.goals]}
        with tempfile.TemporaryDirectory() as d:
            inv=Path(d)/"inv.json";inv.write_text(json.dumps(snap.to_dict()),encoding="utf-8")
            core=Path(d)/"core.json";core.write_text(json.dumps(doc),encoding="utf-8")
            p=subprocess.run([sys.executable,"onibi.py","core-plan-check",str(inv),"--cores",str(core)],capture_output=True,text=True)
            self.assertEqual(p.returncode,0,p.stderr+p.stdout)
            self.assertTrue(json.loads(p.stdout)["plan"]["all_goals_estimated_met"])

    def test_brute_force_oracle(self):
        rng=random.Random(222)
        for _ in range(120):
            cap=rng.randrange(7000,24001)
            pools=tuple(replace(p,capacity_milli=O(cap)) if p.pool==Pool.PRIMARY else p for p in self.budget.pools)
            budget=replace(self.budget,pools=pools)
            cores=tuple(c if c.instance_id in ("old","reserved") else
                        replace(c,cost_milli=O(rng.randrange(0,14001)),
                                eligible=O(rng.choice((True,True,False))),
                                effects=O(tuple(g.value for g in self.goals if rng.choice((True,False)))))
                        for c in self.cores)
            # Add several independent model/cost/effect candidates.
            for i in range(4):
                cores+= (replace(cores[1],instance_id="extra-"+str(i),model_id=O("model-"+str(rng.randrange(3))),
                            cost_milli=O(rng.randrange(0,14001)),eligible=O(rng.choice((True,True,False))),
                            effects=O(tuple(g.value for g in self.goals if rng.choice((True,False))))),)
            slots=rng.randrange(1,4)
            r=self.run_plan(budget=budget,cores=cores,slot_limit=slots)
            self.assertTrue(r["search_complete"])
            eligible=[c for c in cores if c.instance_id!="reserved" and c.eligible.value]
            def score(cs):
                ids={c.instance_id for c in cs}
                return tuple(any(g.met(c) for c in cs) for g in self.goals),-max(len({"old"}-ids),len(ids-{"old"})),-sum(c.cost_milli.value for c in cs)
            expected=max(score(cs) for n in range(slots+1) for cs in combinations(eligible,n)
                         if len({c.model_id.value for c in cs})==len(cs) and sum(c.cost_milli.value for c in cs)<=cap)
            actual=tuple(g["proposed_estimated_met"] for g in r["goals"]),-r["changed_placements"],-r["proposed_cost_milli"]
            self.assertEqual(actual,expected)
