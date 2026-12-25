from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import subprocess
import sys
import unittest
from gear_compare import compare_swap,compare_fixture
from inventory import Coverage,InventoryError,Observation,Slot,Kind,Source
from companion_data import CaptureModel,capture_cards,Pose

O=Observation.observed;M=Observation.missing

class SwapReviewTests(unittest.TestCase):
    def setUp(self):
        self.snap,self.profile,self.slot,self.candidate=compare_fixture()
        self.old,self.new=self.snap.items
    def review(self,**kwargs):
        args={"snapshot":self.snap,"slot":self.slot,"candidate_id":self.candidate,"profile":self.profile}
        args.update(kwargs);return compare_swap(**args)
    def test_numeric_and_set_deltas_not_score(self):
        r=self.review()
        self.assertEqual(r["status"],"declared-swap-review")
        self.assertEqual({x["field"]:x["delta"] for x in r["numeric_changes"]},
                         {"level":10,"plus_value":1,"familiarity":None,"weight_milli":1500})
        self.assertEqual({x["id"]:x["physical_delta"] for x in r["membership_changes"]},{"example-set":-1,"example-grace":1})
        self.assertEqual(r["effects"]["removed"],["Amrita earned +2%","Ki damage +5%"])
        self.assertEqual(r["effects"]["added"],["Life +100"])
        self.assertEqual(r["effects"]["unchanged"],["Ki damage +5%"])
        self.assertEqual(r["requirements"]["after"]["status"],"below-minimum")
        self.assertEqual(r["requirements"]["after"]["requirements"][0]["points_short"],4)
        self.assertIsNone(r["recommendation"]);self.assertFalse(r["performed"])
        self.assertEqual(self.snap.items,(self.old,self.new))
        self.assertEqual(r["priorities"][0]["code"],"set-piece-loss")
    def test_other_unknown_items_not_false_exact_total(self):
        armor=replace(self.old,instance_id="extra",kind=O(Kind.HEAD),intrinsic_set_id=M(),assigned_grace_id=M())
        s=replace(self.snap,items=self.snap.items+(armor,),equipped=tuple((slot,O(armor.instance_id) if slot==Slot.HEAD else o) for slot,o in self.snap.equipped))
        out=self.review(snapshot=s)
        row=next(x for x in out["membership_changes"] if x["id"]=="example-set")
        self.assertEqual(row["physical_delta"],-1)
        self.assertEqual(row["before_bounds"],[1,2]);self.assertEqual(row["after_bounds"],[0,1])
    def test_conflicting_membership_and_missing_effects_unknown(self):
        new=replace(self.new,intrinsic_set_id=O("another-set"),effects=M())
        out=self.review(snapshot=replace(self.snap,items=(self.old,new)))
        self.assertFalse(out["membership_complete_for_swap"])
        self.assertEqual(out["membership_changes"],[])
        self.assertIsNone(out["effects"]["removed"])
        self.assertIn("membership-unknown",[p["code"] for p in out["priorities"]])
    def test_wrong_kind_unknown_kind_and_reused_candidate(self):
        wrong=replace(self.new,kind=O(Kind.HEAD))
        self.assertEqual(self.review(snapshot=replace(self.snap,items=(self.old,wrong)))["issue"],"incompatible_slot")
        unknown=replace(self.new,kind=M())
        self.assertEqual(self.review(snapshot=replace(self.snap,items=(self.old,unknown)))["issue"],"item_kind_unknown")
        s=replace(self.snap,equipped=tuple((sl,O(self.candidate) if sl==Slot.MELEE_2 else o) for sl,o in self.snap.equipped))
        self.assertEqual(self.review(snapshot=s)["issue"],"instance_reused")
    def test_unowned_same_or_incomplete(self):
        self.assertEqual(self.review(candidate_id="not-owned")["issue"],"instance_not_owned")
        self.assertEqual(self.review(candidate_id=self.old.instance_id)["status"],"unchanged")
        self.assertEqual(self.review(snapshot=replace(self.snap,coverage=Coverage.PARTIAL))["issue"],"inventory_not_complete")
    def test_empty_slot_not_assumed_zero_level(self):
        r=self.review(slot=Slot.MELEE_2)
        self.assertIsNone(r["current"])
        self.assertTrue(all(x["before"] is None and x["delta"] is None for x in r["numeric_changes"]))
        self.assertEqual(r["effects"]["removed"],[])
        self.assertEqual(r["membership_changes"][0]["physical_delta"],1)
    def test_stale_profile_and_missing_are_distinct(self):
        with self.assertRaises(InventoryError):
            self.review(profile=replace(self.profile,stamp=replace(self.profile.stamp,revision=99)))
        r=self.review(profile=None)
        self.assertIsNone(r["requirements"])
        self.assertIn("profile-missing",[x["code"] for x in r["priorities"]])
    def test_local_companion_reloads_invalid_candidate_without_old_swap_card(self):
        stamp=replace(self.snap.before,source=Source.MANUAL)
        s=replace(self.snap,before=stamp,after=stamp)
        profile=replace(self.profile,stamp=stamp)
        with TemporaryDirectory() as d:
            path=Path(d)/"inventory.json";path.write_text(json.dumps(s.to_dict()),encoding="utf-8")
            pp=Path(d)/"profile.json";pp.write_text(json.dumps(profile.to_dict()),encoding="utf-8")
            m=CaptureModel(path,pp,comparison=(self.slot,self.candidate))
            self.assertEqual(m.cards[1].title,"Hypothetical swap")
            self.assertTrue(m.cards[2].pose==Pose.ALERT)
            stamp2=replace(stamp,revision=2)
            s2=replace(s,before=stamp2,after=stamp2,items=(self.old,))
            path.write_text(json.dumps(s2.to_dict()),encoding="utf-8")
            pp.write_text(json.dumps(replace(profile,stamp=stamp2).to_dict()),encoding="utf-8")
            m.reload();self.assertEqual(m.cards[1].title,"Swap review withheld")
            self.assertFalse(any(c.title=="Hypothetical swap" for c in m.cards))
    def test_cli_manual(self):
        stamp=replace(self.snap.before,source=Source.MANUAL)
        s=replace(self.snap,before=stamp,after=stamp);p=replace(self.profile,stamp=stamp)
        with TemporaryDirectory() as d:
            a=Path(d)/"inventory.json";a.write_text(json.dumps(s.to_dict()),encoding="utf-8")
            b=Path(d)/"profile.json";b.write_text(json.dumps(p.to_dict()),encoding="utf-8")
            ret=subprocess.run([sys.executable,"onibi.py","gear-compare",str(a),"--profile",str(b),"--compare-slot",self.slot.value,"--candidate-id",self.candidate],capture_output=True,text=True)
            self.assertEqual(ret.returncode,0,ret.stderr+ret.stdout)
            self.assertEqual(json.loads(ret.stdout)["comparison"]["status"],"declared-swap-review")
            wrong=subprocess.run([sys.executable,"onibi.py","gear-compare",str(a),"--candidate-id",self.candidate],capture_output=True,text=True)
            self.assertEqual(wrong.returncode,2)
