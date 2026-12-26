from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import subprocess
import sys
import unittest
from inventory import (InventoryError, Observation, ObservationState, Source,
                       synthetic_demo)
from item_display_stats import audit, template, NUMERIC_FIELDS, SCALING_FIELDS
from manual_inventory import parse_json_bytes


def observed(value):
    return Observation.observed(value).to_dict()


class DisplayEvidenceTests(unittest.TestCase):
    def setUp(self):
        snap = synthetic_demo()
        stamp = replace(snap.before, source=Source.MANUAL)
        self.a = snap.items[0]
        self.b = replace(self.a, instance_id="fictional-second-instance")
        self.snap = replace(snap, before=stamp, after=stamp, items=(self.a, self.b))

    def recorded(self):
        d = template(self.snap)
        row = d["items"][self.a.instance_id]
        row["display_context"] = observed("comparison-candidate")
        row["numbers"] = {"attack": observed(123), "base_attack": observed(100),
                          "break": observed(None), "block": observed(0),
                          "toughness": Observation(ObservationState.INCONSISTENT).to_dict()}
        row["scaling"] = {"heart": observed("B+"), "magic": observed(None)}
        return d

    def test_exact_instance_and_display_values_not_computed(self):
        d = self.recorded(); before = json.dumps(d, sort_keys=True)
        result = audit(self.snap, d)
        x,y = result["items"]
        self.assertEqual(x["instance_id"], self.a.instance_id)
        self.assertEqual(y["instance_id"], self.b.instance_id)
        self.assertEqual(x["numbers"]["attack"], observed(123))
        self.assertEqual(x["numbers"]["base_attack"], observed(100))
        self.assertEqual(x["display_context"], observed("comparison-candidate"))
        self.assertEqual(x["scaling"]["heart"], observed("B+"))
        self.assertEqual(y["numbers"], {})
        self.assertEqual(set(y["missing_numeric_fields"]), set(NUMERIC_FIELDS))
        self.assertFalse(result["live_verified"]); self.assertFalse(result["inventory_modified"])
        self.assertIsNone(result["recommendation"])
        self.assertEqual(json.dumps(d,sort_keys=True), before)

    def test_zero_null_missing_and_inconsistent_are_distinct(self):
        r = audit(self.snap, self.recorded()); counts = r["numeric_counts"]
        self.assertEqual(counts["block"], {"value-observed": 1, "not-displayed": 0, "missing": 1, "inconsistent": 0})
        self.assertEqual(counts["break"], {"value-observed": 0, "not-displayed": 1, "missing": 1, "inconsistent": 0})
        self.assertEqual(counts["toughness"], {"value-observed": 0, "not-displayed": 0, "missing": 1, "inconsistent": 1})
        self.assertEqual(r["scaling_counts"]["magic"]["not-displayed"], 1)
        for c in (*r["numeric_counts"].values(), *r["scaling_counts"].values()):
            self.assertEqual(sum(c.values()), 2)

    def test_required_explicit_context(self):
        for state in (Observation.missing(), Observation(ObservationState.INCONSISTENT)):
            d = self.recorded(); d["items"][self.a.instance_id]["display_context"] = state.to_dict()
            with self.assertRaisesRegex(InventoryError,"context"):
                audit(self.snap, d)
        d = self.recorded(); d["items"][self.a.instance_id]["display_context"] = observed("comparison-current")
        with self.assertRaises(InventoryError): audit(self.snap, d)

    def test_unknown_row_and_field_rejected(self):
        d = self.recorded(); d["items"]["unowned-id"] = d["items"][self.a.instance_id]
        with self.assertRaises(InventoryError): audit(self.snap,d)
        d = self.recorded(); d["items"][self.a.instance_id]["numbers"]["score"] = observed(99)
        with self.assertRaises(InventoryError): audit(self.snap,d)
        d = self.recorded(); d["items"][self.a.instance_id]["scaling"]["luck"] = observed("A")
        with self.assertRaises(InventoryError): audit(self.snap,d)

    def test_reject_invalid_values_and_no_numeric_grade_conversion(self):
        for value in (True, -1, 1.5, "123", 2**31):
            d = self.recorded(); d["items"][self.a.instance_id]["numbers"]["attack"] = observed(value)
            with self.assertRaises(InventoryError): audit(self.snap,d)
        for value in (1, "", " A+", "A\n", "x"*17):
            d = self.recorded(); d["items"][self.a.instance_id]["scaling"]["heart"] = observed(value)
            with self.assertRaises(InventoryError): audit(self.snap,d)
        d = self.recorded(); d["items"][self.a.instance_id]["scaling"]["heart"] = observed("AA+")
        self.assertEqual(audit(self.snap,d)["items"][0]["scaling"]["heart"], observed("AA+"))

    def test_same_revision_edit_and_digest_replacement_rejected(self):
        d = self.recorded(); updated = replace(self.snap, items=(replace(self.a, level=Observation.observed(99)),self.b))
        with self.assertRaises(InventoryError): audit(updated,d)
        d["inventory_sha256"] = "0" * 64
        with self.assertRaises(InventoryError): audit(self.snap,d)
        d = self.recorded(); d["revision"] = True
        with self.assertRaises(InventoryError): audit(self.snap,d)

    def test_sparse_missing_row_is_not_zero_or_not_displayed(self):
        d = self.recorded(); del d["items"][self.b.instance_id]
        row = audit(self.snap,d)["items"][1]
        self.assertEqual(row["display_context"], Observation.missing().to_dict())
        self.assertEqual(row["missing_scaling_attributes"],list(SCALING_FIELDS))

    def test_manual_only_and_unverified_identity_not_claimed(self):
        with self.assertRaises(InventoryError): template(synthetic_demo())
        s = replace(self.snap,items=(replace(self.a,name=Observation.missing()),self.b))
        self.assertFalse(audit(s,template(s))["items"][0]["identity_metadata_known"])

    def test_duplicate_json_keys_rejected(self):
        with self.assertRaises(InventoryError): parse_json_bytes(b'{"numbers":{"attack":1,"attack":2}}')

    def test_cli_end_to_end_and_flag_scoping(self):
        with TemporaryDirectory() as t:
            a = Path(t)/"manual.json"; b = Path(t)/"display.json"
            a.write_text(json.dumps(self.snap.to_dict()),encoding="utf-8")
            b.write_text(json.dumps(self.recorded()),encoding="utf-8")
            run=lambda *args: subprocess.run([sys.executable,"onibi.py",*args],capture_output=True,text=True)
            res=run("item-display-template",str(a)); self.assertEqual(res.returncode,0,res.stderr); self.assertEqual(json.loads(res.stdout),template(self.snap))
            res=run("item-display-audit",str(a),"--item-display",str(b)); self.assertEqual(res.returncode,0,res.stderr)
            self.assertEqual(json.loads(res.stdout)["read_bytes"],0)
            self.assertNotEqual(run("inventory-demo","--item-display",str(b)).returncode,0)
            self.assertNotEqual(run("item-display-audit",str(a)).returncode,0)
            self.assertNotEqual(run("item-display-template").returncode,0)
            d=self.recorded();d["inventory_sha256"]="f"*64;b.write_text(json.dumps(d),encoding="utf-8")
            res=run("item-display-audit",str(a),"--item-display",str(b));self.assertEqual(res.returncode,2,res.stderr);self.assertEqual(json.loads(res.stdout)["status"],"invalid-manual-input")

if __name__ == "__main__": unittest.main()
