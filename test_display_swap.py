from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import subprocess
import sys
import unittest
from gear_compare import compare_fixture, compare_swap
from inventory import Coverage, InventoryError, Observation, ObservationState, Source, Slot
from item_display_stats import template

O=Observation.observed


class DisplaySwapTests(unittest.TestCase):
    def setUp(self):
        s,_,self.slot,self.candidate=compare_fixture()
        stamp=replace(s.before,source=Source.MANUAL)
        self.snap=replace(s,before=stamp,after=stamp)
        self.old,self.new=self.snap.items

    def evidence(self):
        d=template(self.snap)
        a,b=(d["items"][i.instance_id] for i in self.snap.items)
        a["display_context"]=O("equipped").to_dict()
        b["display_context"]=O("comparison-candidate").to_dict()
        a["numbers"]={"attack":O(410).to_dict(),"base_attack":O(300).to_dict(),"break":O(0).to_dict(),"block":O(None).to_dict(),"defense":O(10).to_dict()}
        b["numbers"]={"attack":O(421).to_dict(),"base_attack":O(320).to_dict(),"break":O(7).to_dict(),"block":O(0).to_dict(),"defense":O(12).to_dict()}
        a["scaling"]={"heart":O("B+").to_dict(),"strength":O("C").to_dict()}
        b["scaling"]={"heart":O("A").to_dict(),"strength":O("C").to_dict()}
        return d

    def test_exact_display_pair_without_attack_or_defense_delta(self):
        d=self.evidence(); raw=json.dumps(d,sort_keys=True)
        base=compare_swap(self.snap,self.slot,self.candidate)
        r=compare_swap(self.snap,self.slot,self.candidate,display_document=d)
        display=r.pop("display_evidence"); self.assertEqual(r,base)
        self.assertEqual(display["status"],"declared-display-pair")
        nums={x["field"]:x for x in display["numeric_fields"]}
        self.assertEqual(nums["base_attack"]["display_delta"],20)
        self.assertEqual(nums["break"]["display_delta"],7)
        self.assertIsNone(nums["attack"]["display_delta"])
        self.assertEqual(nums["attack"]["status"],"context-dependent-no-delta")
        self.assertIsNone(nums["defense"]["display_delta"])
        self.assertEqual(nums["block"]["status"],"not-displayed")
        self.assertEqual(nums["toughness"]["status"],"unobserved")
        grades={x["attribute"]:x for x in display["scaling_labels"]}
        self.assertEqual(grades["heart"]["status"],"different-display-label")
        self.assertEqual(grades["strength"]["status"],"same-display-label")
        self.assertNotIn("delta",grades["heart"])
        self.assertFalse(display["comparison_target_verified"])
        self.assertFalse(display["profile_verified_for_display"])
        self.assertFalse(display["live_verified"]);self.assertIsNone(display["recommendation"])
        self.assertEqual(json.dumps(d,sort_keys=True),raw)

    def test_inventory_context_not_assumed_paired(self):
        d=self.evidence();d["items"][self.new.instance_id]["display_context"]=O("inventory").to_dict()
        out=compare_swap(self.snap,self.slot,self.candidate,display_document=d)["display_evidence"]
        self.assertEqual(out["status"],"context-unconfirmed")
        self.assertTrue(all(x["display_delta"] is None for x in out["numeric_fields"]))
        self.assertEqual(out["scaling_labels"][1]["status"],"context-unconfirmed")

    def test_unbound_display_never_enables_contextual_pair(self):
        for left,right in (("equipped","comparison-unbound"),
                           ("comparison-unbound","comparison-candidate"),
                           ("comparison-unbound","comparison-unbound")):
            d=self.evidence()
            d["items"][self.old.instance_id]["display_context"]=O(left).to_dict()
            d["items"][self.new.instance_id]["display_context"]=O(right).to_dict()
            out=compare_swap(self.snap,self.slot,self.candidate,display_document=d)["display_evidence"]
            self.assertEqual(out["status"],"context-unconfirmed")
            nums={x["field"]:x for x in out["numeric_fields"]}
            self.assertEqual(nums["base_attack"]["before"],O(300).to_dict())
            self.assertEqual(nums["base_attack"]["after"],O(320).to_dict())
            self.assertTrue(all(x["display_delta"] is None for x in out["numeric_fields"]))
            self.assertEqual(nums["base_attack"]["status"],"context-unconfirmed")
            self.assertTrue(all(x["status"]=="context-unconfirmed" for x in out["scaling_labels"]
                                if x["before"]["state"]==x["after"]["state"]=="observed"))
            self.assertFalse(out["comparison_target_verified"])
            self.assertIsNone(out["recommendation"])

    def test_membership_labels_do_not_change_swap_review(self):
        d=self.evidence()
        first=O({"text":"Fictional Guard","kind":"named-set","completeness":"complete"}).to_dict()
        second=O({"text":"Other Guar","kind":"unknown","completeness":"clipped"}).to_dict()
        d["items"][self.old.instance_id]["membership_display"]=first
        d["items"][self.new.instance_id]["membership_display"]=second
        base=compare_swap(self.snap,self.slot,self.candidate)
        r=compare_swap(self.snap,self.slot,self.candidate,display_document=d)
        display=r.pop("display_evidence")
        self.assertEqual(r,base)
        self.assertEqual(display["membership_display"],{"before":first,"after":second,"status":"separate-label-observations"})
        self.assertIsNone(display["recommendation"])

    def test_empty_slot_has_no_current_value_or_delta(self):
        out=compare_swap(self.snap,Slot.MELEE_2,self.candidate,display_document=self.evidence())["display_evidence"]
        self.assertEqual(out["status"],"no-current-item")
        self.assertIsNone(out["current_id"])
        self.assertTrue(all(x["before"] is None and x["display_delta"] is None for x in out["numeric_fields"]))

    def test_partial_or_wrong_candidate_withholds_display(self):
        s=replace(self.snap,coverage=Coverage.PARTIAL)
        r=compare_swap(s,self.slot,self.candidate,display_document=template(s))
        self.assertEqual(r["issue"],"inventory_not_complete")
        self.assertEqual(r["display_evidence"]["status"],"withheld")
        r=compare_swap(self.snap,self.slot,"unowned",display_document=self.evidence())
        self.assertEqual(r["display_evidence"]["status"],"withheld")
        self.assertNotIn("numeric_fields",r["display_evidence"])

    def test_same_item_withheld(self):
        r=compare_swap(self.snap,self.slot,self.old.instance_id,display_document=self.evidence())
        self.assertEqual(r["status"],"unchanged")
        self.assertEqual(r["display_evidence"]["reason"],"same-item")

    def test_stale_or_invalid_sidecar_not_silently_removed(self):
        d=self.evidence();d["inventory_sha256"]="0"*64
        with self.assertRaises(InventoryError):compare_swap(self.snap,self.slot,self.candidate,display_document=d)
        with self.assertRaises(InventoryError):compare_swap(self.snap,self.slot,self.candidate,display_document=None)

    def test_missing_and_inconsistent_separate(self):
        d=self.evidence();d["items"][self.new.instance_id]["numbers"]["base_attack"]=Observation(ObservationState.INCONSISTENT).to_dict()
        r=compare_swap(self.snap,self.slot,self.candidate,display_document=d)["display_evidence"]
        nums={x["field"]:x for x in r["numeric_fields"]}
        self.assertEqual(nums["base_attack"]["status"],"inconsistent")
        self.assertIsNone(nums["base_attack"]["display_delta"])

    def test_cli_optional_sidecar_and_explicit_null_rejected(self):
        with TemporaryDirectory() as t:
            a=Path(t)/"manual.json";b=Path(t)/"display.json"
            a.write_text(json.dumps(self.snap.to_dict()),encoding="utf-8")
            b.write_text(json.dumps(self.evidence()),encoding="utf-8")
            args=[sys.executable,"onibi.py","gear-compare",str(a),"--compare-slot",self.slot.value,"--candidate-id",self.candidate]
            run=lambda extra:subprocess.run(args+extra,capture_output=True,text=True)
            r=run([]);self.assertEqual(r.returncode,0,r.stderr);self.assertNotIn("display_evidence",json.loads(r.stdout)["comparison"])
            r=run(["--item-display",str(b)]);self.assertEqual(r.returncode,0,r.stderr);self.assertEqual(json.loads(r.stdout)["comparison"]["display_evidence"]["status"],"declared-display-pair")
            b.write_text("null",encoding="utf-8");r=run(["--item-display",str(b)]);self.assertEqual(r.returncode,2,r.stderr)

if __name__=="__main__":unittest.main()
