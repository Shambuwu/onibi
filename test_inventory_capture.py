from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import subprocess
import sys
import unittest

from inventory import Coverage, InventoryError, Observation, ObservationState, Slot, Source, synthetic_demo
from inventory_capture import audit, template


def obs(value):
    return Observation.observed(value).to_dict()


class CaptureBundleTests(unittest.TestCase):
    def setUp(self):
        base = synthetic_demo()
        stamp = replace(base.before, source=Source.MANUAL)
        a = replace(base.items[0], effects=Observation.observed(("Fictional bonus +2.5%",)))
        b = replace(a, instance_id="fictional-identical-second")
        self.snap = replace(base, before=stamp, after=stamp, items=(a,b))
        self.a, self.b = a, b

    def bundle(self):
        d = template(self.snap)
        stock = d["stock"]
        stock["gear_locations"] = {self.a.instance_id:obs("carried"), self.b.instance_id:obs("storehouse")}
        for loc in ("carried","storehouse"):
            for kind in ("gear","stacks"):
                stock["locations"][loc][kind] = {"coverage":"complete","independent_record_count":obs(1 if kind=="gear" else 0)}
        d["effects"]["rows"][self.a.instance_id][0]["observation"] = {
            "state":"observed","value":{"name":"Fictional bonus","display_value":"+2.5%","code":None,"order":None}}
        return d

    def test_identical_models_distinct_and_no_catalogue_required(self):
        d=self.bundle();before=json.dumps(d,sort_keys=True);r=audit(d)
        self.assertEqual(r["declared_inventory_rows"],2)
        self.assertTrue(r["declared_stock_and_inventory_consistent"])
        self.assertEqual(r["known_effect_rows"],2)
        self.assertEqual(r["unstructured_effect_rows"],1)
        self.assertEqual(r["effects"]["rows"][0]["structured_display_value"]["coefficient"],25)
        self.assertEqual(r["effects"]["rows"][0]["status"],"code-unknown")
        self.assertFalse(r["live_verified"]);self.assertFalse(r["inventory_modified"])
        self.assertIsNone(r["effects"]["catalogue"])
        self.assertEqual(json.dumps(d,sort_keys=True),before)

    def test_field_evidence_separates_missing_inconsistent_and_observed_null(self):
        a = replace(self.a, intrinsic_set_id=Observation.observed(None),
                    assigned_grace_id=Observation.observed(None), locked=Observation.observed(False),
                    weight_milli=Observation.observed(0), effect_requirements=Observation.observed(()))
        b = replace(self.b, intrinsic_set_id=Observation(ObservationState.INCONSISTENT),
                    assigned_grace_id=Observation.missing(), locked=Observation.missing(),
                    weight_milli=Observation.missing(), effect_requirements=Observation.missing())
        r = audit(template(replace(self.snap, items=(a, b))))
        rows = r["item_field_evidence"]
        self.assertEqual(rows["field_states"]["intrinsic_set_id"],
                         {"observed": 1, "missing": 0, "inconsistent": 1})
        self.assertEqual(rows["field_states"]["assigned_grace_id"],
                         {"observed": 1, "missing": 1, "inconsistent": 0})
        self.assertEqual(r["missing_item_field_counts"]["weight_milli"], 1)
        self.assertEqual(r["missing_item_field_counts"]["effect_requirements"], 1)
        gaps = {row["instance_id"]: row for row in rows["items_with_gaps"]}
        self.assertIn("intrinsic_set_id", gaps[b.instance_id]["inconsistent_fields"])
        self.assertNotIn("intrinsic_set_id", gaps[a.instance_id]["missing_fields"])
        self.assertNotIn("weight_milli", gaps[a.instance_id]["missing_fields"])
        self.assertEqual(gaps[a.instance_id]["unstructured_effect_indices"], [0])

    def test_field_evidence_preserves_distinct_items_and_membership_conflicts(self):
        a = replace(self.a, intrinsic_set_id=Observation.observed("example-set"),
                    assigned_grace_id=Observation.observed("example-grace"))
        r = audit(template(replace(self.snap, items=(a, self.b))))
        rows = r["item_field_evidence"]
        self.assertEqual(rows["conflicting_set_grace_items"], 1)
        gaps = {row["instance_id"]: row for row in rows["items_with_gaps"]}
        self.assertTrue(gaps[a.instance_id]["conflicting_set_grace"])
        self.assertFalse(gaps[self.b.instance_id]["conflicting_set_grace"])
        for counts in rows["field_states"].values():
            self.assertEqual(sum(counts.values()), 2)
        self.assertFalse(r["live_verified"])

    def test_field_evidence_resolves_only_explicit_effect_display_rows(self):
        r = audit(self.bundle())
        gaps = {row["instance_id"]: row for row in r["item_field_evidence"]["items_with_gaps"]}
        self.assertEqual(gaps[self.a.instance_id]["unstructured_effect_indices"], [])
        self.assertEqual(gaps[self.b.instance_id]["unstructured_effect_indices"], [0])

    def test_declared_code_never_lookup_without_catalogue(self):
        d=self.bundle()
        d["effects"]["rows"][self.a.instance_id][0]["observation"]["value"].update(code="ABCD",order="unknown")
        row=audit(d)["effects"]["rows"][0]
        self.assertEqual(row["status"],"declared-code-no-catalogue")
        self.assertEqual(row["declared_code"],"ABCD")
        self.assertNotIn("lookup",row)

    def test_stamp_mismatch_and_untrusted_source(self):
        for field in ("effects","stock"):
            d=self.bundle();d[field]["revision"]+=1
            with self.assertRaises(InventoryError):audit(d)
        d=self.bundle();d["source"]="live"
        with self.assertRaises(InventoryError):audit(d)

    def test_missing_location_or_count_prevents_consistency(self):
        d=self.bundle();d["stock"]["gear_locations"][self.b.instance_id]=Observation.missing().to_dict()
        self.assertFalse(audit(d)["declared_stock_and_inventory_consistent"])
        d=self.bundle();d["stock"]["locations"]["carried"]["gear"]["independent_record_count"]=Observation.missing().to_dict()
        self.assertFalse(audit(d)["declared_stock_and_inventory_consistent"])

    def test_equipped_storehouse_conflict(self):
        d=self.bundle();d["stock"]["gear_locations"][self.a.instance_id]=obs("storehouse")
        r=audit(d);self.assertFalse(r["declared_stock_and_inventory_consistent"])
        self.assertEqual(r["stock"]["equipped_storehouse_conflicts"],[self.a.instance_id])

    def test_unknown_stack_quantity_blocks_exact_totals(self):
        d=self.bundle()
        d["stock"]["locations"]["carried"]["stacks"]["independent_record_count"]=obs(1)
        d["stock"]["stacks"]=[{"record_id":"fictional-stack","model_id":obs("fictional-model"),
                               "location":obs("carried"),"quantity":Observation.missing().to_dict()}]
        r=audit(d);self.assertFalse(r["declared_stock_and_inventory_consistent"])
        self.assertIn("carried:stacks:quantity-totals-not-exact",r["stock_blockers"])

    def test_no_unknown_gear_effect_promoted_to_empty(self):
        snap=replace(self.snap,items=(self.a,replace(self.b,effects=Observation.missing())))
        r=audit(template(snap))
        self.assertEqual(r["effects_unknown_for_items"],[self.b.instance_id])
        self.assertFalse(r["declared_stock_and_inventory_consistent"])

    def test_cli_template_and_audit_single_file(self):
        with TemporaryDirectory() as t:
            inv=Path(t)/"manual.json";bundle=Path(t)/"capture.json"
            inv.write_text(json.dumps(self.snap.to_dict()),encoding="utf-8")
            def run(args):return subprocess.run([sys.executable,"onibi.py",*args],capture_output=True,text=True)
            result=run(["inventory-capture-template",str(inv)])
            self.assertEqual(result.returncode,0,result.stderr+result.stdout)
            self.assertEqual(json.loads(result.stdout),template(self.snap))
            bundle.write_text(json.dumps(self.bundle()),encoding="utf-8")
            result=run(["inventory-capture-audit",str(bundle)])
            self.assertEqual(result.returncode,0,result.stderr+result.stdout)
            self.assertEqual(json.loads(result.stdout)["read_bytes"],0)
            d=self.bundle();d["stock"]["revision"]+=1
            bundle.write_text(json.dumps(d),encoding="utf-8")
            result=run(["inventory-capture-audit",str(bundle)])
            self.assertEqual(result.returncode,2,result.stderr+result.stdout)
            self.assertEqual(json.loads(result.stdout)["status"],"invalid-manual-input")


class CaptureComparisonTests(unittest.TestCase):
    setUp=CaptureBundleTests.setUp
    bundle=CaptureBundleTests.bundle
    def pair(self):
        before=self.bundle()
        after=json.loads(json.dumps(before))
        for key in ("inventory","stock","effects"):
            after[key]["revision"]+=1
        return before,after

    def test_equal_ids_and_identical_models_not_automatically_paired(self):
        from inventory_capture import links_template, compare
        before,after=self.pair()
        r=compare(before,after,links_template(before,after))
        self.assertEqual(r["confirmed_links"],[])
        self.assertEqual([x["same_display_model_candidates"] for x in r["unlinked_before"]],[2,2])
        self.assertEqual([x["same_display_model_candidates"] for x in r["unlinked_after"]],[2,2])
        self.assertFalse(r["live_verified"])

    def test_duplicate_review_retains_independent_values_without_pairing(self):
        from inventory_capture import links_template, compare
        before,after=self.pair()
        before["inventory"]["items"][0]["level"]=obs(84)
        before["inventory"]["items"][1]["level"]=obs(83)
        before["inventory"]["items"][1]["familiarity"]=obs(0)
        after["inventory"]["items"][0]["level"]=obs(85)
        after["inventory"]["items"][1]["level"]=Observation.missing().to_dict()
        r=compare(before,after,links_template(before,after))
        review=r["duplicate_model_review"]
        self.assertEqual(review["group_count"],1)
        g=review["groups"][0]
        self.assertEqual(g["status"],"unlinked-duplicate-model")
        left={x["instance_id"]:x for x in g["before"]}
        right={x["instance_id"]:x for x in g["after"]}
        self.assertEqual(left[self.a.instance_id]["observations"]["level"],obs(84))
        self.assertEqual(left[self.b.instance_id]["observations"]["familiarity"],obs(0))
        self.assertEqual(right[self.b.instance_id]["observations"]["level"],Observation.missing().to_dict())
        self.assertEqual(left[self.a.instance_id]["reported_slot_references"],["melee_1"])
        self.assertEqual(left[self.b.instance_id]["reported_slot_references"],[])
        self.assertEqual(left[self.b.instance_id]["location"],obs("storehouse"))
        self.assertEqual(r["confirmed_links"],[])
        self.assertFalse(review["live_verified"])

    def test_duplicate_review_excludes_linked_and_different_kind(self):
        from inventory_capture import links_template, compare
        before,after=self.pair()
        links=links_template(before,after)
        links["confirmed_links"]=[{"before_id":self.a.instance_id,"after_id":self.a.instance_id}]
        self.assertEqual(compare(before,after,links)["duplicate_model_review"]["groups"],[])
        before["inventory"]["items"][1]["kind"]=obs("head")
        after["inventory"]["items"][1]["kind"]=obs("head")
        links=links_template(before,after)
        self.assertEqual(compare(before,after,links)["duplicate_model_review"]["groups"],[])

    def test_duplicate_review_preserves_conflicting_location(self):
        from inventory_capture import links_template, compare
        before,after=self.pair()
        after["stock"]["gear_locations"][self.a.instance_id]=obs("storehouse")
        row=next(x for x in compare(before,after,links_template(before,after))["duplicate_model_review"]["groups"][0]["after"] if x["instance_id"]==self.a.instance_id)
        self.assertEqual(row["location"],obs("storehouse"))
        self.assertEqual(row["location_status"],"conflicting")

    def test_duplicate_optional_display_descriptors_are_not_deltas(self):
        from inventory_capture import links_template, compare
        from manual_inventory import parse_manual_object
        from item_display_stats import template as display_template
        before,after=self.pair()
        da=display_template(parse_manual_object(before["inventory"]))
        db=display_template(parse_manual_object(after["inventory"]))
        for document,vals in ((da,(386,382)),(db,(390,382))):
            for item,v in zip((self.a,self.b),vals):
                row=document["items"][item.instance_id]
                row["display_context"]=obs("inventory")
                row["numbers"]={"base_attack":obs(v),"block":obs(None)}
                row["membership_display"]=obs({"text":"Fictional Guar","kind":"unknown","completeness":"clipped"})
        r=compare(before,after,links_template(before,after),before_display=da,after_display=db)
        g=r["display_evidence"]["duplicate_model_descriptors"][0]
        self.assertEqual(g["status"],"unlinked-display-descriptors")
        self.assertEqual({row["instance_id"]:row["numbers"]["base_attack"]["value"] for row in g["before"]},{self.a.instance_id:386,self.b.instance_id:382})
        self.assertEqual(g["before"][0]["numbers"]["block"],obs(None))
        self.assertEqual(g["before"][0]["membership_display"],obs({"text":"Fictional Guar","kind":"unknown","completeness":"clipped"}))
        self.assertEqual(r["display_evidence"]["rows"],[])
        self.assertEqual(r["confirmed_links"],[])

    def test_duplicate_large_group_is_linear_rows(self):
        from inventory_capture import links_template, compare
        # Exact same model hundreds of times without a quadratic pair list.
        old=replace(self.snap,items=tuple(replace(self.a,instance_id=f"copy-{i}") for i in range(250)),
                    equipped=tuple((slot,Observation.observed(None)) for slot in Slot))
        stamp=replace(old.before,revision=old.before.revision+1)
        new=replace(old,before=stamp,after=stamp)
        before,after=template(old),template(new)
        r=compare(before,after,links_template(before,after))
        g=r["duplicate_model_review"]["groups"][0]
        self.assertEqual(len(g["before"])+len(g["after"]),500)
        self.assertEqual(r["confirmed_links"],[])

    def test_explicit_location_move_without_invented_instance(self):
        from inventory_capture import links_template, compare
        before,after=self.pair()
        # The unequipped second weapon moves out of storehouse.
        after["stock"]["gear_locations"][self.b.instance_id]=obs("carried")
        after["stock"]["locations"]["carried"]["gear"]["independent_record_count"]=obs(2)
        after["stock"]["locations"]["storehouse"]["gear"]["independent_record_count"]=obs(0)
        links=links_template(before,after)
        links["confirmed_links"]=[{"before_id":self.b.instance_id,"after_id":self.b.instance_id}]
        r=compare(before,after,links);row=r["confirmed_links"][0]
        self.assertEqual(row["location_transition"],{"before":"storehouse","after":"carried","changed":True})
        self.assertEqual(len(r["unlinked_before"]),1);self.assertEqual(len(r["unlinked_after"]),1)
        self.assertFalse(r["inventory_modified"])

    def test_conflicting_location_withholds_transition(self):
        from inventory_capture import links_template, compare
        before,after=self.pair()
        after["stock"]["gear_locations"][self.a.instance_id]=obs("storehouse")
        links=links_template(before,after)
        links["confirmed_links"]=[{"before_id":self.a.instance_id,"after_id":self.a.instance_id}]
        self.assertIsNone(compare(before,after,links)["confirmed_links"][0]["location_transition"])

    def test_wrong_revision_and_duplicate_link_rejected(self):
        from inventory_capture import links_template, compare
        before,after=self.pair(); links=links_template(before,after)
        links["before_revision"]+=1
        with self.assertRaises(InventoryError):compare(before,after,links)
        links=links_template(before,after)
        links["confirmed_links"]=[{"before_id":self.a.instance_id,"after_id":self.a.instance_id},
                                  {"before_id":self.b.instance_id,"after_id":self.a.instance_id}]
        with self.assertRaises(InventoryError):compare(before,after,links)

    def test_same_id_changed_model_cannot_promote_identity(self):
        from inventory_capture import links_template, compare
        before,after=self.pair();after["inventory"]["items"][0]["name"]=obs("different fictional weapon")
        links=links_template(before,after);links["confirmed_links"]=[{"before_id":self.a.instance_id,"after_id":self.a.instance_id}]
        row=compare(before,after,links)["confirmed_links"][0]
        self.assertEqual(row["status"],"conflicting-declared-identity")
        self.assertEqual(row["changed_fields"],[]);self.assertIsNone(row["location_transition"])

    def test_links_reject_same_revision_replaced_inventory_or_sidecar(self):
        from inventory_capture import links_template, compare
        for field in ("level", "location", "effect"):
            before, after = self.pair()
            links = links_template(before, after)
            links["confirmed_links"] = [{"before_id":self.a.instance_id,"after_id":self.a.instance_id}]
            if field == "level":
                after["inventory"]["items"][0]["level"] = obs(42)
            elif field == "location":
                after["stock"]["gear_locations"][self.b.instance_id] = obs("carried")
            else:
                after["effects"]["rows"][self.a.instance_id][0]["observation"]["value"]["code"] = "ABCD"
                after["effects"]["rows"][self.a.instance_id][0]["observation"]["value"]["order"] = "unknown"
            # Every edit still passes the independent bundle audit.
            audit(after)
            with self.assertRaisesRegex(InventoryError, "Capture contents changed"):
                compare(before, after, links)

    def test_links_fingerprint_is_format_independent_and_required(self):
        from inventory_capture import links_template, compare
        before, after = self.pair()
        links = links_template(before, after)
        self.assertEqual(links["capture_link_schema_version"], 2)
        self.assertNotEqual(links["before_capture_sha256"], links["after_capture_sha256"])
        reformatted = json.loads(json.dumps(before, indent=3, sort_keys=True))
        self.assertEqual(compare(before, after, links), compare(reformatted, after, links))
        old = dict(links, capture_link_schema_version=1)
        old.pop("before_capture_sha256")
        old.pop("after_capture_sha256")
        with self.assertRaises(InventoryError):
            compare(before, after, old)
        links["before_capture_sha256"] = links["after_capture_sha256"]
        with self.assertRaisesRegex(InventoryError, "Capture contents changed"):
            compare(before, after, links)

    def test_cli_links_and_comparison(self):
        from inventory_capture import links_template
        before,after=self.pair()
        with TemporaryDirectory() as t:
            p,q,k=(Path(t)/name for name in ("before.json","after.json","links.json"))
            p.write_text(json.dumps(before),encoding="utf-8")
            q.write_text(json.dumps(after),encoding="utf-8")
            def run(args):return subprocess.run(([os.environ["ONIBI_PACKAGED_EXE"]] if os.environ.get("ONIBI_PACKAGED_EXE") else [sys.executable,"onibi.py"])+args,capture_output=True,text=True)
            result=run(["inventory-capture-links-template",str(p),"--after-inventory",str(q)])
            self.assertEqual(result.returncode,0,result.stderr+result.stdout)
            self.assertEqual(json.loads(result.stdout),links_template(before,after));k.write_text(result.stdout,encoding="utf-8")
            result=run(["inventory-capture-diff",str(p),"--after-inventory",str(q),"--capture-links",str(k)])
            self.assertEqual(result.returncode,0,result.stderr+result.stdout)
            self.assertEqual(json.loads(result.stdout)["comparison"]["confirmed_links"],[])
            self.assertEqual(json.loads(result.stdout)["comparison"]["duplicate_model_review"]["group_count"],1)
            after["inventory"]["items"][0]["level"] = obs(42)
            q.write_text(json.dumps(after),encoding="utf-8")
            result=run(["inventory-capture-diff",str(p),"--after-inventory",str(q),"--capture-links",str(k)])
            self.assertEqual(result.returncode,2,result.stderr+result.stdout)
            self.assertIn("Capture contents changed",json.loads(result.stdout)["reason"])
