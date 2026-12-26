from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import copy
import json
import os
import subprocess
import sys
import unittest

from companion_data import CaptureModel
from effect_catalogue import template
from gear_compare import compare_fixture, compare_swap
from inventory import Coverage, InventoryError, Kind, Observation, Slot, Source
from inventory_capture import template as bundle_template

O=Observation.observed

class SwapEffectDisplayTests(unittest.TestCase):
    def setUp(self):
        snap,_,self.slot,self.candidate=compare_fixture()
        stamp=replace(snap.before,source=Source.MANUAL)
        self.a=[("Example Ki damage","+5.5%"),("Example gold","+3.4%"),("Example critical consumption","−8.1%")]
        self.b=[("Example gold","+2.6%"),("Example Ki damage","+5.5%"),("Example critical consumption","−6.4%")]
        self.base=replace(snap,before=stamp,after=stamp)
        self.snap,self.doc=self.fixture(self.a,self.b)

    def fixture(self, before, candidate, *, fam=(80,20), missing=False, unknown=False, conflict=False):
        def texts(values):
            return O(tuple(name+(" "+v if v is not None else "") for name,v in values))
        old,new=self.base.items
        # Same model name, separate instances. No name-based identity merging.
        old=replace(old,name=O("Example paired weapon"),familiarity=O(fam[0]) if fam[0] is not None else Observation.missing(),effects=texts(before))
        new=replace(new,name=old.name,familiarity=O(fam[1]) if fam[1] is not None else Observation.missing(),effects=Observation.missing() if unknown else texts(candidate))
        s=replace(self.base,items=(old,new))
        d=template(s)
        for item,values in ((old,before),(new,candidate)):
            for idx,(row,(name,value)) in enumerate(zip(d["rows"].get(item.instance_id,[]),values)):
                if missing and item==new and idx==0: continue
                code=("ABCD" if item==old else "DEAD") if conflict else None
                row["observation"]=O({"name":name,"display_value":value,
                                      "code":code,"order":"unknown" if code else None}).to_dict()
        return s,d

    def review(self,fixture=None,slot=None,candidate=None):
        s,d=fixture if fixture is not None else (self.snap,self.doc)
        return compare_swap(s,slot or self.slot,candidate or self.candidate,effect_document=d)

    def test_realistic_two_distinct_copies_not_text_loss(self):
        raw=json.dumps(self.doc,sort_keys=True)
        result=self.review()
        r=result["effect_display_comparison"]
        self.assertEqual(r["status"],"declared-effect-label-comparison")
        self.assertNotEqual(r["current_id"],r["candidate_id"])
        by_label={x["label"]:x for x in r["rows"]}
        self.assertEqual(by_label["Example gold"]["display_difference"],{"coefficient":-8,"decimal_places":1,"display_unit":"percent-points"})
        self.assertEqual(by_label["Example critical consumption"]["display_difference"]["coefficient"],17)
        self.assertEqual(by_label["Example Ki damage"]["display_difference"]["coefficient"],0)
        self.assertEqual(by_label["Example gold"]["before_indices"],[1])
        self.assertEqual(by_label["Example gold"]["after_indices"],[0])
        self.assertEqual(r["familiarity"]["status"],"different-raw-values")
        self.assertFalse(r["base_roll_comparable"])
        self.assertFalse(r["game_effect_identity_verified"])
        self.assertFalse(r["comparison_target_verified"])
        self.assertIsNone(r["recommendation"])
        self.assertTrue(result["effects"]["removed"]) # exact original strings still retained
        codes=[p["code"] for p in result["priorities"]]
        self.assertNotIn("effect-text-loss",codes)
        self.assertNotIn("effect-label-not-listed",codes)
        self.assertIn("effect-display-values-differ",codes)
        self.assertIn("effect-familiarity-context",codes)
        self.assertEqual(json.dumps(self.doc,sort_keys=True),raw)

    def test_absence_from_declaration_not_mechanical_loss(self):
        result=self.review(self.fixture([("Example original","+2%")],[("Example replacement","+5%")]))
        rows={r["label"]:r for r in result["effect_display_comparison"]["rows"]}
        self.assertEqual(rows["Example original"]["status"],"label-not-listed-after")
        self.assertEqual(rows["Example original"]["before_display_texts"],["Example original +2%"])
        self.assertEqual(rows["Example replacement"]["status"],"label-not-listed-before")
        self.assertTrue(all(r["display_difference"] is None for r in rows.values()))
        self.assertIn("effect-label-not-listed",[p["code"] for p in result["priorities"]])

    def test_duplicate_label_and_conflict_withhold_value_pair(self):
        for fixture in (self.fixture([("Ki","+1%"),("Ki","+2%")],[("Ki","+4%")]),
                        self.fixture([("Ki","+1%")],[("Ki","+4%")],conflict=True)):
            result=self.review(fixture)
            row=result["effect_display_comparison"]["rows"][0]
            self.assertIn(row["status"],("duplicate-label-ambiguous","conflicting-code-declarations"))
            self.assertIsNone(row["display_difference"])
            self.assertIn("effect-label-ambiguous",[p["code"] for p in result["priorities"]])
            self.assertNotIn("effect-display-values-differ",[p["code"] for p in result["priorities"]])

    def test_incomplete_effects_are_not_empty_or_label_pairs(self):
        for kw,expected in (({"missing":True},"withheld-unstructured-effects"),({"unknown":True},"effects-unobserved")):
            r=self.review(self.fixture(self.a,self.b,**kw))["effect_display_comparison"]
            self.assertEqual(r["status"],expected)
            self.assertEqual(r["rows"],[])
            self.assertFalse(r["base_roll_comparable"])

    def test_empty_slot_not_compared_with_zero(self):
        r=self.review(slot=Slot.MELEE_2)
        self.assertEqual(r["effect_display_comparison"]["status"],"no-current-item")
        self.assertEqual(r["effect_display_comparison"]["rows"],[])

    def test_no_result_for_partial_same_or_unowned(self):
        for snapshot,candidate,reason in (
            (replace(self.snap,coverage=Coverage.PARTIAL),self.candidate,"inventory_not_complete"),
            (self.snap,self.snap.items[0].instance_id,"same-item"),
            (self.snap,"unowned","instance_not_owned")):
            result=compare_swap(snapshot,self.slot,candidate,effect_document=self.doc)
            self.assertEqual(result["effect_display_comparison"]["status"],"withheld")
            self.assertEqual(result["effect_display_comparison"]["reason"],reason)
            self.assertEqual(result["effect_display_comparison"]["rows"],[])

    def test_invalid_stale_and_wrong_row_rejected(self):
        for doc in (None,dict(self.doc,revision=99),dict(self.doc,source="live")):
            with self.assertRaises(InventoryError):
                compare_swap(self.snap,self.slot,self.candidate,effect_document=doc)
        doc=copy.deepcopy(self.doc);doc["rows"][self.candidate][0]["display_text"]="wrong"
        with self.assertRaises(InventoryError):
            compare_swap(self.snap,self.slot,self.candidate,effect_document=doc)

    def test_raw_familiarity_equality_not_normalized(self):
        for fam,status in (((0,0),"equal-raw-values"),((0,None),"unknown")):
            report=self.review(self.fixture(self.a,self.b,fam=fam))["effect_display_comparison"]
            self.assertEqual(report["familiarity"]["status"],status)
            self.assertFalse(report["familiarity"]["maximum_or_progress_verified"])
            self.assertFalse(report["base_roll_comparable"])

    def test_grade_and_null_values_not_ranked_or_coerced(self):
        r=self.review(self.fixture([("Grade","B+"),("Null",None)],[("Grade","A"),("Null","0")]))["effect_display_comparison"]
        rows={x["label"]:x for x in r["rows"]}
        self.assertEqual(rows["Grade"]["status"],"different-display-label")
        self.assertEqual(rows["Null"]["status"],"display-kind-changed")
        self.assertTrue(all(x["display_difference"] is None for x in rows.values()))

    def bundle(self,complete):
        bundle=bundle_template(self.snap)
        bundle["effects"]=self.doc
        if complete:
            stock=bundle["stock"]
            for item in self.snap.items:stock["gear_locations"][item.instance_id]=O("carried").to_dict()
            for loc in ("carried","storehouse"):
                for kind in ("gear","stacks"):
                    stock["locations"][loc][kind]={"coverage":"complete","independent_record_count":O(len(self.snap.items) if loc=="carried" and kind=="gear" else 0).to_dict()}
        return bundle

    def test_companion_bundle_auto_and_stock_gate(self):
        with TemporaryDirectory() as d:
            p=Path(d)/"capture.json"
            for complete in (False,True):
                p.write_text(json.dumps(self.bundle(complete)),encoding="utf-8")
                model=CaptureModel(p,comparison=(self.slot,self.candidate),bundle=True)
                cards={c.title:c.detail for c in model.cards}
                if complete:
                    self.assertIn("−6.4%",cards["Swap effect · Example critical consumption"])
                    self.assertIn("Displayed difference: -0.8 percentage points",cards["Swap effect · Example gold"])
                    self.assertIn("different raw values",cards["Swap · Effect value evidence"])
                    self.assertNotIn("Swap · Removed effect text",cards)
                else:
                    self.assertFalse(any(t.startswith("Swap effect ·") for t in cards))

    def test_companion_explicit_stale_and_bundle_mixed(self):
        with TemporaryDirectory() as d:
            p=Path(d)/"capture.json";e=Path(d)/"effects.json"
            p.write_text(json.dumps(self.snap.to_dict()),encoding="utf-8")
            e.write_text(json.dumps(self.doc),encoding="utf-8")
            model=CaptureModel(p,comparison=(self.slot,self.candidate),effect_path=e)
            self.assertTrue(any(c.title.startswith("Swap effect ·") for c in model.cards))
            changed=copy.deepcopy(self.doc)
            changed["rows"][self.candidate][0]["observation"]=Observation.missing().to_dict()
            e.write_text(json.dumps(changed),encoding="utf-8")
            self.assertEqual(model.reload().title,"Capture withheld")
            p.write_text(json.dumps(self.bundle(True)),encoding="utf-8")
            mixed=CaptureModel(p,comparison=(self.slot,self.candidate),bundle=True,effect_path=e)
            self.assertEqual(mixed.card.title,"Capture withheld")

    def test_actual_cli(self):
        with TemporaryDirectory() as d:
            p=Path(d)/"capture.json";e=Path(d)/"effects.json"
            p.write_text(json.dumps(self.snap.to_dict()),encoding="utf-8")
            e.write_text(json.dumps(self.doc),encoding="utf-8")
            cmd=[os.environ["ONIBI_PACKAGED_EXE"]] if os.getenv("ONIBI_PACKAGED_EXE") else [sys.executable,"onibi.py"]
            run=lambda args:subprocess.run(cmd+args,text=True,capture_output=True)
            args=["gear-compare",str(p),"--compare-slot",self.slot.value,"--candidate-id",self.candidate]
            original=run(args)
            self.assertEqual(original.returncode,0,original.stderr)
            self.assertNotIn("effect_display_comparison",json.loads(original.stdout)["comparison"])
            result=run(args+["--effect-observations",str(e)])
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(json.loads(result.stdout)["comparison"],self.review())
            self.assertEqual(run(["gear-check",str(p),"--effect-observations",str(e)]).returncode,2)
            self.assertEqual(run(["companion-capture",str(p),"--effect-observations",str(e)]).returncode,2)
            self.assertEqual(run(["companion-capture",str(p),"--capture-bundle",*args[2:],"--effect-observations",str(e)]).returncode,2)
            e.write_text("null",encoding="utf-8")
            self.assertEqual(run(args+["--effect-observations",str(e)]).returncode,2)
