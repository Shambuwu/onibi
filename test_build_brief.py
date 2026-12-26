from dataclasses import replace
from pathlib import Path
import tempfile
import json
import subprocess
import sys
import unittest

from build_brief import build_brief,brief_fixture
from inventory import Attribute, Coverage, Kind, Slot, StatRequirement, Observation, InventoryError, Source
from loadout_budget import Pool,Allocation

O=Observation.observed
M=Observation.missing

class BriefTests(unittest.TestCase):
    def setUp(self):
        self.snap,self.profile,self.budget,self.stage=brief_fixture()

    def brief(self,**changes):
        args=dict(snapshot=self.snap,profile=self.profile,budget=self.budget,progress=self.stage)
        args.update(changes)
        return build_brief(**args)

    def test_known_priorities_before_missing_and_stage(self):
        r=self.brief()
        self.assertEqual(r["status"],"declared-brief")
        self.assertEqual([x["code"] for x in r["priorities"][:2]],["capacity-excess","attribute-minimum"])
        self.assertEqual(r["priorities"][0]["minimum_excess_milli"],2500)
        self.assertEqual(r["attribute_minima"][0]["points_short"],4)
        self.assertEqual(r["readiness"],"unknown")
        self.assertFalse(r["performed"])

    def test_same_stat_is_maximum_not_sum(self):
        item=replace(self.snap.items[0],instance_id="example-armor",kind=O(Kind.HEAD),
                     effect_requirements=O((StatRequirement(Attribute.SKILL,15),)))
        snap=replace(self.snap,items=self.snap.items+(item,),
                     equipped=tuple((s,O(item.instance_id) if s==Slot.HEAD else v) for s,v in self.snap.equipped))
        x=self.brief(snapshot=snap)["attribute_minima"][0]
        self.assertEqual((x["minimum"],x["points_short"],x["affected_items"]),(15,7,2))

    def test_missing_and_unassigned_are_distinct(self):
        r=self.brief()
        self.assertIn("guardian-primary",[x.get("pool") for x in r["priorities"] if x["code"]=="capacity-unknown"])
        self.assertNotIn("guardian-secondary",[x.get("pool") for x in r["priorities"]])
        empty=self.brief(profile=None,budget=None,progress=None)
        self.assertEqual(empty["attribute_minima"],[])
        self.assertIn("profile-missing",[x["code"] for x in empty["priorities"]])
        self.assertEqual(empty["readiness"],"unknown")

    def test_partial_pool_can_prove_excess(self):
        pools=tuple(replace(p,coverage=Coverage.PARTIAL,allocations=p.allocations+(Allocation("unknown",M(),O(1)),))
                    if p.pool==Pool.ONMYO else p for p in self.budget.pools)
        r=self.brief(budget=replace(self.budget,pools=pools))
        self.assertEqual(r["priorities"][0]["minimum_excess_milli"],2500)

    def test_invalid_or_partial_inventory(self):
        r=self.brief(snapshot=replace(self.snap,coverage=Coverage.PARTIAL))
        self.assertEqual(r["status"],"withheld")
        self.assertEqual([x["code"] for x in r["priorities"]],["inventory"])

    def test_stale_auxiliary_rejected(self):
        for name,obj in (("profile",self.profile),("budget",self.budget),("progress",self.stage)):
            with self.subTest(name=name),self.assertRaises(InventoryError):
                self.brief(**{name:replace(obj,stamp=replace(self.snap.before,revision=99))})

    def test_inconsistent_stage_no_stage_advice(self):
        f=tuple((s,O(False) if s==self.stage.current.value else o) for s,o in self.stage.access)
        r=self.brief(progress=replace(self.stage,access=f))
        self.assertEqual(r["progression_status"],"inconsistent")
        self.assertFalse(any(x["kind"]=="stage" for x in r["priorities"]))

    def test_unknown_requirement_with_known_deficit(self):
        item=replace(self.snap.items[0],effect_requirements=O((StatRequirement(Attribute.SKILL,12),StatRequirement(Attribute.HEART,10))))
        r=self.brief(snapshot=replace(self.snap,items=(item,)))
        self.assertEqual(r["attribute_minima"][0]["points_short"],4)
        self.assertIn("requirements-unknown",[x["code"] for x in r["priorities"]])

    def test_capacity_relief_in_brief_and_local_cards(self):
        from companion_data import capacity_option_cards
        r=self.brief()
        row=next(x for x in r["capacity_review"] if x["pool"]=="onmyo")
        self.assertEqual(row["single_line_relief"]["options"][0]["after_count"],2)
        cards=capacity_option_cards(r)
        self.assertEqual(len(cards),1)
        self.assertIn("example-talisman 3 → 2; 1 capacity remaining",cards[0].detail)
        self.assertIn("Allowed count unverified",cards[0].detail)
        self.assertEqual(capacity_option_cards(self.brief(snapshot=replace(self.snap,coverage=Coverage.PARTIAL))),[])

    def test_manual_cli_all_matching_files(self):
        stamp=replace(self.snap.before,source=Source.MANUAL)
        snap=replace(self.snap,before=stamp,after=stamp)
        with tempfile.TemporaryDirectory() as d:
            paths={}
            for name,obj in (("inventory",snap),("profile",replace(self.profile,stamp=stamp)),
                             ("loadout",replace(self.budget,stamp=stamp)),("progress",replace(self.stage,stamp=stamp))):
                p=Path(d)/f"{name}.json";p.write_text(json.dumps(obj.to_dict()),encoding="utf-8");paths[name]=str(p)
            p=subprocess.run([sys.executable,"onibi.py","build-brief-check",paths["inventory"],"--profile",paths["profile"],"--loadout",paths["loadout"],"--progress",paths["progress"]],capture_output=True,text=True)
            self.assertEqual(p.returncode,0,p.stdout+p.stderr)
            self.assertEqual(json.loads(p.stdout)["brief"]["priorities"][0]["code"],"capacity-excess")
