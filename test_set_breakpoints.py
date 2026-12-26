from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import subprocess
import sys
import unittest

from gear_compare import compare_fixture,compare_swap
from gear_rules import declared_set_context,Group,GroupKind
from inventory import Coverage,InventoryError,Observation,Slot,Kind,Source

O=Observation.observed

class SetBreakpointTests(unittest.TestCase):
    def setUp(self):
        snap,_,slot,_=compare_fixture()
        weapon=snap.items[0]
        grace=replace(weapon,instance_id="grace-helmet",kind=O(Kind.HEAD),intrinsic_set_id=O(None),assigned_grace_id=O("example-grace"))
        reducer=replace(weapon,instance_id="reducer",kind=O(Kind.ACCESSORY),intrinsic_set_id=O(None),assigned_grace_id=O(None))
        alternative=replace(reducer,instance_id="alternative")
        stamp=replace(snap.before,source=Source.MANUAL)
        self.snap=replace(snap,before=stamp,after=stamp,items=(weapon,grace,reducer,alternative),
                          equipped=tuple((s,O(grace.instance_id if s==Slot.HEAD else reducer.instance_id if s==Slot.ACCESSORY_1 else obs.value)) for s,obs in snap.equipped))
        self.raw=("named-set|example-set|2","grace|example-grace|2","grace|example-grace|3")
        self.reducers=("reducer|true","alternative|false",weapon.instance_id+"|false","grace-helmet|false")
        self.tiers,self.confirm=declared_set_context(self.snap,self.raw,self.reducers)
    def swap(self,**kwargs):
        args={"snapshot":self.snap,"slot":Slot.ACCESSORY_1,"candidate_id":"alternative","tiers":self.tiers,"confirmations":self.confirm}
        args.update(kwargs);return compare_swap(**args)

    def test_removing_global_reducer_changes_two_groups_without_physical_delta(self):
        result=self.swap()
        self.assertEqual(result["membership_changes"],[])
        rows=result["tier_review"]["rows"]
        self.assertEqual([x["transition"] for x in rows],["estimated-loss","estimated-loss","same-estimated-status"])
        self.assertEqual(rows[0]["before"]["physical_pieces"],[1,1])
        self.assertEqual(rows[0]["after"]["physical_pieces"],[1,1])
        self.assertEqual(rows[0]["before"]["effective_pieces"],[2,2])
        self.assertEqual(rows[0]["after"]["effective_pieces"],[1,1])
        self.assertEqual([p["code"] for p in result["priorities"]].count("estimated-tier-loss"),2)
        self.assertIsNone(result["recommendation"])
        self.assertFalse(result["performed"])

    def test_unknown_reducer_does_not_claim_loss(self):
        confirm={k:v for k,v in self.confirm.items() if k!="alternative"}
        result=self.swap(confirmations=confirm)
        self.assertEqual(result["tier_review"]["rows"][0]["transition"],"unknown")

    def test_two_reducers_do_not_stack_and_zero_membership_stays_zero(self):
        confirm=dict(self.confirm,alternative=O(True))
        result=self.swap(confirmations=confirm,tiers=self.tiers+((Group(GroupKind.GRACE,"absent"),1),))
        self.assertEqual(result["tier_review"]["rows"][0]["transition"],"same-estimated-status")
        self.assertEqual(result["tier_review"]["rows"][-1]["after"]["effective_pieces"],[0,0])

    def test_adding_global_reducer_estimates_gain_and_unknown_memberships_widen(self):
        swapped=replace(self.snap,equipped=tuple((slot,O("alternative") if slot==Slot.ACCESSORY_1 else obs) for slot,obs in self.snap.equipped))
        result=self.swap(snapshot=swapped,candidate_id="reducer")
        self.assertEqual([x["transition"] for x in result["tier_review"]["rows"]],["estimated-gain","estimated-gain","same-estimated-status"])
        items=tuple(replace(i,intrinsic_set_id=Observation.missing()) if i.instance_id=="grace-helmet" else i for i in swapped.items)
        result=self.swap(snapshot=replace(swapped,items=items),candidate_id="reducer")
        self.assertEqual(result["tier_review"]["rows"][1]["transition"],"unknown")

    def test_partial_and_reused_candidate_withhold(self):
        result=self.swap(snapshot=replace(self.snap,coverage=Coverage.PARTIAL))
        self.assertEqual(result["tier_review"]["status"],"withheld")
        self.assertEqual(result["tier_review"]["rows"],[])
        self.assertEqual(self.swap(candidate_id="reducer")["tier_review"]["reason"],"same-item")

    def test_invalid_cli_context_and_duplicate_group_threshold(self):
        for tiers,reducers in ((("named-set|example-set|2","named-set|example-set|2"),()),
             (("grace|example-grace|13",),()),(("bad|example-set|2",),()),((),("unknown|true",)),
             ((),("reducer|true","reducer|false")),((),("reducer|0",)),((),("reducer|TRUE",))):
            with self.subTest(tiers=tiers,reducers=reducers),self.assertRaises(InventoryError):
                declared_set_context(self.snap,tiers,reducers)

    def test_cli_packaged_check_swap_and_planners(self):
        with TemporaryDirectory() as d:
            p=Path(d)/"inventory.json";p.write_text(json.dumps(self.snap.to_dict()),encoding="utf-8")
            cmd=[os.environ["ONIBI_PACKAGED_EXE"]] if os.environ.get("ONIBI_PACKAGED_EXE") else [sys.executable,"onibi.py"]
            flags=[x for r in self.reducers for x in ("--set-reducer",r)]
            tiers=[x for r in self.raw for x in ("--set-tier",r)]
            def run(args):return subprocess.run(cmd+args,capture_output=True,text=True)
            result=run(["gear-check",str(p),*flags,*tiers])
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(json.loads(result.stdout)["gear"]["tiers"][0]["status"],"estimated-active")
            result=run(["gear-compare",str(p),"--compare-slot","accessory_1","--candidate-id","alternative",*flags,*tiers])
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(json.loads(result.stdout)["comparison"]["tier_review"]["rows"][1]["transition"],"estimated-loss")
            for args in (["gear-plan",str(p),"--set-kind","named-set","--set-id","example-set","--pieces","2"],
                         ["gear-plan-multi",str(p),"--goal","named-set|example-set|2","--goal","grace|example-grace|2"]):
                result=run(args+flags)
                self.assertEqual(result.returncode,0,result.stderr)
                plan=json.loads(result.stdout)["plan"]
                self.assertEqual(plan["changes"],[])
            result=run(["gear-check",str(p),"--set-reducer","unknown|true"])
            self.assertEqual(result.returncode,2)
            result=run(["gear-compare",str(p),"--compare-slot","accessory_1","--candidate-id","alternative",*flags])
            self.assertEqual(result.returncode,2)

