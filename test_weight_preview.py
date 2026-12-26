from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import subprocess
import sys
import unittest

from gear_compare import compare_fixture,compare_swap
from gear_rules import agility_estimate
from inventory import Coverage,InventoryError,Observation,Source
from weight_preview import WeightPreview,parse_weight_preview,compare_weight_previews

O=Observation.observed

class WeightPreviewTests(unittest.TestCase):
    def test_exact_boundaries_match_existing_estimate(self):
        for weight in (0,19999,20000,20001,29999,30000,30001,69999,70000,70001,99999,100000,100001):
            for state in ("true","false","unknown"):
                expected=agility_estimate(O(weight),O(100000),Observation.missing() if state=="unknown" else O(state=="true"))
                r=WeightPreview(weight,weight,100000,100000,state).evaluate()
                self.assertEqual(r["grade"],expected["grade"])
                self.assertCountEqual(r["possible_grades"],expected["possible_grades"])

    def test_rounding_range_preserves_uncertainty(self):
        r=parse_weight_preview("69950|70050|100000|100000|false").evaluate()
        self.assertEqual(r["possible_grades"],["B","C"])
        self.assertIsNone(r["grade"])
        row=next(x for x in r["threshold_margins"] if x["threshold_percent"]==70)
        self.assertEqual(row["headroom_milli"],[-50,50])
        self.assertEqual(row["status"],"uncertain")

    def test_capacity_uncertainty_not_assumed_same(self):
        r=WeightPreview(70,70,99,101,"false").evaluate()
        self.assertEqual(r["possible_grades"],["B","C"])
        self.assertEqual(r["threshold_margins"][2]["headroom_milli"],[-1,0])
        x=compare_weight_previews(WeightPreview(68,68,100,100,"false"),WeightPreview(70,70,95,95,"false"))
        self.assertEqual(x["grade_transition"],"estimated-worse")
        self.assertEqual(x["threshold_transitions"][2]["transition"],"estimated-crossed-over")

    def test_unknown_ultimate_does_not_infer_aa(self):
        r=WeightPreview(10,10,100,100,"unknown").evaluate()
        self.assertIsNone(r["grade"])
        self.assertEqual(r["possible_grades"],["AA","A"])
        self.assertEqual(compare_weight_previews(WeightPreview(10,10,100,100,"unknown"),WeightPreview(31,31,100,100,"false"))["grade_transition"],"estimated-worse")

    def test_conservative_envelope_covers_all_small_integer_states(self):
        for lo in range(5):
            for hi in range(lo,8):
                for caplo in range(1,5):
                    for caphi in range(caplo,8):
                        r=WeightPreview(lo,hi,caplo,caphi,"unknown").evaluate()
                        for t in range(lo,hi+1):
                            for c in range(caplo,caphi+1):
                                self.assertTrue(set(agility_estimate(O(t),O(c),Observation.missing())["possible_grades"])<=set(r["possible_grades"]))
                                for row in r["threshold_margins"]:
                                    self.assertLessEqual(row["headroom_milli"][0],c*row["threshold_percent"]//100-t)
                                    self.assertGreaterEqual(row["headroom_milli"][1],c*row["threshold_percent"]//100-t)

    def test_invalid_or_missing_context_rejected(self):
        for raw in ("1|0|1|1|true","0|0|0|1|false","0|1|2|1|unknown","-1|1|2|2|true","1|1|2|2|maybe","1|1|2|2","1.2|2|2|2|true","1000000000001|1000000000001|1|1|false"):
            with self.subTest(raw=raw),self.assertRaises(InventoryError):parse_weight_preview(raw)
        with self.assertRaises(InventoryError):WeightPreview(True,1,1,1,"false")

    def test_swap_priority_and_structural_withholding(self):
        snap,profile,slot,candidate=compare_fixture()
        previews=(WeightPreview(68,68,100,100,"false"),WeightPreview(71,71,100,100,"false"))
        result=compare_swap(snap,slot,candidate,profile,weight_previews=previews)
        self.assertEqual(result["weight_review"]["grade_transition"],"estimated-worse")
        self.assertIn("estimated-agility-loss",[r["code"] for r in result["priorities"]])
        self.assertFalse(result["performed"])
        self.assertEqual(compare_swap(replace(snap,coverage=Coverage.PARTIAL),slot,candidate,weight_previews=previews)["weight_review"]["status"],"withheld")
        r=compare_swap(snap,slot,"unowned",weight_previews=previews)
        self.assertEqual(r["weight_review"]["reason"],"instance_not_owned")

    def test_actual_cli_packaged(self):
        snap,_,slot,candidate=compare_fixture()
        stamp=replace(snap.before,source=Source.MANUAL)
        snap=replace(snap,before=stamp,after=stamp)
        with TemporaryDirectory() as temp:
            path=Path(temp)/"inventory.json";path.write_text(json.dumps(snap.to_dict()),encoding="utf-8")
            cmd=[os.environ["ONIBI_PACKAGED_EXE"]] if os.environ.get("ONIBI_PACKAGED_EXE") else [sys.executable,"onibi.py"]
            def run(args):return subprocess.run(cmd+args,capture_output=True,text=True)
            out=run(["gear-check",str(path),"--weight-preview","69950|70050|100000|100000|false"])
            self.assertEqual(out.returncode,0,out.stderr)
            self.assertEqual(json.loads(out.stdout)["gear"]["weight_review"]["possible_grades"],["B","C"])
            args=["gear-compare",str(path),"--compare-slot",slot.value,"--candidate-id",candidate,"--weight-preview","68000|68000|100000|100000|false"]
            self.assertEqual(run(args).returncode,2)
            out=run(args+["--after-weight-preview","71000|71000|100000|100000|false"])
            self.assertEqual(out.returncode,0,out.stderr)
            self.assertEqual(json.loads(out.stdout)["comparison"]["weight_review"]["grade_transition"],"estimated-worse")
            self.assertEqual(run(["gear-check",str(path),"--after-weight-preview","71000|71000|100000|100000|false"]).returncode,2)
