from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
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

    def test_unbound_comparison_preserves_only_attributable_display_values(self):
        d = self.recorded()
        self.assertEqual(d["item_display_schema_version"], 3)
        self.assertIn("comparison-unbound", d["display_contexts"])
        d["items"][self.a.instance_id]["display_context"] = observed("comparison-unbound")
        r = audit(self.snap, d)
        row = r["items"][0]
        self.assertEqual(row["display_context"], observed("comparison-unbound"))
        self.assertEqual(row["numbers"]["attack"], observed(123))
        self.assertEqual(row["scaling"]["heart"], observed("B+"))
        self.assertIsNone(r["recommendation"])
        self.assertFalse(r["live_verified"])
        self.assertEqual(r["items"][1]["numbers"], {})

    def test_legacy_schema_preserves_original_exact_metadata_and_role_set(self):
        d = self.recorded()
        d["item_display_schema_version"] = 1
        for item in d["items"].values(): item.pop("membership_display")
        d["display_contexts"].remove("comparison-unbound")
        row = d["items"][self.a.instance_id]
        self.assertEqual(audit(self.snap, d)["items"][0]["numbers"]["attack"], observed(123))
        row["display_context"] = observed("comparison-unbound")
        with self.assertRaises(InventoryError):
            audit(self.snap, d)
        row["display_context"] = observed("inventory")
        d["display_contexts"].append("comparison-unbound")
        with self.assertRaises(InventoryError):
            audit(self.snap, d)

    def test_v2_unbound_accepted_without_new_field(self):
        d=self.recorded(); d["item_display_schema_version"]=2
        for item in d["items"].values():item.pop("membership_display")
        row=d["items"][self.a.instance_id]
        row["display_context"]=observed("comparison-unbound")
        self.assertEqual(audit(self.snap,d)["items"][0]["membership_display"],Observation.missing().to_dict())
        row["membership_display"]=Observation.missing().to_dict()
        with self.assertRaises(InventoryError):audit(self.snap,d)

    def test_membership_literal_is_not_an_id_or_complete_when_clipped(self):
        d=self.recorded()
        row=d["items"][self.a.instance_id]
        row["display_context"]=observed("comparison-unbound")
        label={"text":"  Moonlit Her... (2 PIE","kind":"unknown","completeness":"clipped"}
        row["membership_display"]=observed(label)
        before=self.snap.to_dict()
        result=audit(self.snap,d)
        self.assertEqual(result["items"][0]["membership_display"],observed(label))
        self.assertEqual(result["membership_display_counts"],{"complete":0,"clipped":1,"unknown":0,"not-displayed":0,"missing":1,"inconsistent":0})
        self.assertEqual(result["membership_label_review"]["unbound_label_rows"],1)
        self.assertEqual(result["membership_label_review"]["exact_label_multiple_declared_ids"],[])
        self.assertIsNone(result["recommendation"])
        self.assertEqual(self.snap.to_dict(),before)

    def test_exact_complete_label_multiple_ids_are_review_only(self):
        snap=replace(self.snap,items=(
            replace(self.a,intrinsic_set_id=Observation.observed("local-a"),assigned_grace_id=Observation.observed(None)),
            replace(self.b,intrinsic_set_id=Observation.observed("local-b"),assigned_grace_id=Observation.observed(None))))
        d=template(snap)
        for row in d["items"].values():
            row["display_context"]=observed("inventory")
            row["membership_display"]=observed({"text":"Fictional Guard","kind":"named-set","completeness":"complete"})
        review=audit(snap,d)["membership_label_review"]
        self.assertEqual(review["exact_label_multiple_declared_ids"],[{"kind":"named-set","display_text":"Fictional Guard","declared_ids":["local-a","local-b"]}])
        self.assertEqual(review["unbound_label_rows"],0)
        d["items"][self.b.instance_id]["membership_display"]["value"]["completeness"]="clipped"
        review=audit(snap,d)["membership_label_review"]
        self.assertEqual(review["exact_label_multiple_declared_ids"],[])
        self.assertEqual(review["unbound_label_rows"],1)
        d["items"][self.b.instance_id]["membership_display"]["value"]["completeness"]="complete"
        bad=replace(snap,items=(snap.items[0],replace(snap.items[1],assigned_grace_id=Observation.observed("other-grace"))))
        d["inventory_sha256"]=template(bad)["inventory_sha256"]
        self.assertEqual(audit(bad,d)["membership_label_review"]["unbound_label_rows"],1)
        self.assertEqual(audit(bad,d)["membership_label_review"]["exact_label_multiple_declared_ids"],[])

    def test_membership_observation_states_and_unknown_kind_separate(self):
        d=self.recorded();a=d["items"][self.a.instance_id];b=d["items"][self.b.instance_id]
        a["membership_display"]=observed(None)
        b["membership_display"]=Observation(ObservationState.INCONSISTENT).to_dict()
        result=audit(self.snap,d)
        self.assertEqual(result["membership_display_counts"]["not-displayed"],1)
        self.assertEqual(result["membership_display_counts"]["inconsistent"],1)
        a["membership_display"]=observed({"text":"A label","kind":"unknown","completeness":"unknown"})
        self.assertEqual(audit(self.snap,d)["membership_display_counts"]["unknown"],1)

    def test_membership_validates_exact_schema_and_display_context(self):
        values=({"text":"", "kind":"unknown","completeness":"complete"},
                {"text":"a\nb","kind":"unknown","completeness":"complete"},
                {"text":"x"*501,"kind":"unknown","completeness":"complete"},
                {"text":"guard","kind":"invented","completeness":"complete"},
                {"text":"guard","kind":"named-set","completeness":"guessed"},
                {"text":"guard","kind":"named-set","completeness":"complete","id":"guessed"})
        for value in values:
            d=self.recorded();d["items"][self.a.instance_id]["membership_display"]=observed(value)
            with self.assertRaises(InventoryError):audit(self.snap,d)
        d=template(self.snap)
        d["items"][self.a.instance_id]["membership_display"]=observed({"text":"guard","kind":"unknown","completeness":"clipped"})
        with self.assertRaises(InventoryError):audit(self.snap,d)

    def test_schema_metadata_validation_cannot_mix_versions(self):
        for version in (True, 0, 4, "3", None):
            d = self.recorded(); d["item_display_schema_version"] = version
            with self.assertRaises(InventoryError):
                audit(self.snap, d)
        d = self.recorded(); d["display_contexts"].remove("comparison-unbound")
        with self.assertRaises(InventoryError):
            audit(self.snap, d)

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

    def test_actual_cli_unbound_and_legacy(self):
        with TemporaryDirectory() as t:
            a = Path(t)/"manual.json"; b = Path(t)/"display.json"
            a.write_text(json.dumps(self.snap.to_dict()),encoding="utf-8")
            cmd=[os.environ["ONIBI_PACKAGED_EXE"]] if os.environ.get("ONIBI_PACKAGED_EXE") else [sys.executable,"onibi.py"]
            run=lambda *args: subprocess.run(cmd+list(args),capture_output=True,text=True)
            generated=run("item-display-template",str(a))
            self.assertEqual(generated.returncode,0,generated.stderr)
            self.assertEqual(json.loads(generated.stdout),template(self.snap))
            d=self.recorded(); row=d["items"][self.a.instance_id]
            row["display_context"]=observed("comparison-unbound")
            row["membership_display"]=observed({"text":"Fictional Guar","kind":"unknown","completeness":"clipped"})
            def check(doc):
                b.write_text(json.dumps(doc),encoding="utf-8")
                return run("item-display-audit",str(a),"--item-display",str(b))
            res=check(d)
            self.assertEqual(res.returncode,0,res.stderr)
            result=json.loads(res.stdout)
            self.assertEqual(result["read_bytes"],0)
            self.assertFalse(result["live_verified"])
            self.assertEqual(result["items"][0]["display_context"],observed("comparison-unbound"))
            self.assertEqual(result["items"][0]["numbers"]["attack"],observed(123))
            self.assertEqual(result["items"][0]["membership_display"],row["membership_display"])
            self.assertEqual(result["membership_display_counts"]["clipped"],1)
            d["item_display_schema_version"]=2
            self.assertEqual(check(d).returncode,2)
            for item in d["items"].values(): item.pop("membership_display")
            self.assertEqual(check(d).returncode,0)
            d["item_display_schema_version"]=1
            d["display_contexts"].remove("comparison-unbound")
            self.assertEqual(check(d).returncode,2)
            row["display_context"]=observed("comparison-candidate")
            self.assertEqual(check(d).returncode,0)

if __name__ == "__main__": unittest.main()
