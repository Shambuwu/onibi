from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import copy
import json
import os
import subprocess
import sys
import unittest

from inventory import InventoryError, Observation, Source, synthetic_demo
from inventory_capture import template as capture_template
from auxiliary_inventory import audit, template, CORE_FIELDS, SCROLL_FIELDS


def obs(value):
    return Observation.observed(value).to_dict()


def missing():
    return Observation.missing().to_dict()


def core(key, location, **values):
    return {"instance_id": key, "location": location,
            **{field: values.get(field, missing()) for field in CORE_FIELDS}}


def scroll(key, **values):
    return {"instance_id": key, **{field: values.get(field, missing()) for field in SCROLL_FIELDS}}


class AuxiliaryInventoryTests(unittest.TestCase):
    def setUp(self):
        base = synthetic_demo()
        stamp = replace(base.before, source=Source.MANUAL)
        self.capture = capture_template(replace(base, before=stamp, after=stamp))
        self.aux = template(self.capture)

    def complete(self):
        self.aux["soul_cores"] = [
            core("fictional-core-a", obs("carried"), name=obs("Example core"),
                 purified=obs(True), rank=obs(5), attunement_cost_milli=obs(7000), effects=obs([])),
            core("fictional-core-b", obs("storehouse"), name=obs("Example core"), purified=obs(False))]
        self.aux["picture_scrolls"] = [
            scroll("fictional-scroll-a", name=obs("Example scroll"), cleared=obs(True)),
            scroll("fictional-scroll-b", name=obs("Example scroll"), cleared=obs(False))]
        for key, n in (("carried-cores",1),("storehouse-cores",1),("scroll-list",2)):
            self.aux["scopes"][key] = {"coverage":"complete", "independent_record_count":obs(n)}
        self.aux["equipped_scroll"] = obs("fictional-scroll-a")

    def test_blank_template_unavailable_not_empty(self):
        r = audit(self.capture, self.aux)
        self.assertFalse(r["auxiliary_record_counts_consistent"])
        self.assertEqual(r["declared_scroll_records"], 0)
        self.assertEqual(r["equipped_scroll"]["state"],"missing")
        self.assertEqual({v["status"] for v in r["scopes"].values()}, {"unavailable"})
        self.assertFalse(r["full_inventory_verified"])

    def test_duplicate_models_distinct_and_equipped_reference_not_extra(self):
        self.complete()
        before=copy.deepcopy(self.aux)
        r=audit(self.capture, self.aux)
        self.assertTrue(r["auxiliary_record_counts_consistent"])
        self.assertEqual(r["declared_core_records"],2)
        self.assertEqual(r["declared_scroll_records"],2)
        self.assertEqual(r["scopes"]["scroll-list"]["observed_records"],2)
        self.assertEqual(r["equipped_scroll_clear_status"],"declared-cleared")
        self.assertEqual(r["core_field_states"]["rank"],{"observed":1,"missing":1,"inconsistent":0})
        self.assertEqual(r["core_field_states"]["effects"],{"observed":1,"missing":1,"inconsistent":0})
        self.assertEqual(r["soul_cores"][0]["effects"],obs([]))
        self.assertFalse(r["base_stock_and_inventory_consistent"])
        for key in ("full_inventory_verified","live_verified","inventory_modified"):
            self.assertFalse(r[key])
        self.assertEqual(self.aux,before)

    def test_unlocated_core_count_for_both_locations(self):
        self.complete()
        self.aux["soul_cores"][1]["location"]=missing()
        r=audit(self.capture,self.aux)
        self.assertEqual(r["unlocated_core_records"],1)
        self.assertFalse(r["auxiliary_record_counts_consistent"])
        self.assertEqual(r["scopes"]["carried-cores"]["status"],"unlocated-records")
        self.assertEqual(r["scopes"]["storehouse-cores"]["status"],"conflicting-evidence")
        self.assertTrue(r["scopes"]["scroll-list"]["record_count_consistent"])

    def test_count_unknown_partial_or_conflict(self):
        self.complete()
        for scope_decl, status in (
            ({"coverage":"complete","independent_record_count":missing()},"independent-count-missing"),
            ({"coverage":"partial","independent_record_count":obs(2)},"partial"),
            ({"coverage":"complete","independent_record_count":obs(0)},"conflicting-evidence"),
            ({"coverage":"unavailable","independent_record_count":missing()},"conflicting-evidence")):
            self.aux["scopes"]["carried-cores"]=scope_decl
            with self.subTest(status=status):
                report=audit(self.capture,self.aux)
                self.assertEqual(report["scopes"]["carried-cores"]["status"],status)
                self.assertFalse(report["auxiliary_record_counts_consistent"])

    def test_duplicate_identity_across_core_scroll_gear_and_stacks(self):
        self.complete()
        for key in ("fictional-scroll-a","fixture-sword-a","fictional-core-a"):
            d=copy.deepcopy(self.aux);d["soul_cores"][1]["instance_id"]=key
            with self.subTest(key=key),self.assertRaises(InventoryError):
                audit(self.capture,d)
        self.capture["stock"]["stacks"]=[{"record_id":"fictional-core-a","model_id":obs("sample-stack"),
                                        "location":obs("carried"),"quantity":obs(2)}]
        self.aux["capture_sha256"]=template(self.capture)["capture_sha256"]
        with self.assertRaises(InventoryError):
            audit(self.capture,self.aux)

    def test_equipped_scroll_conflict_unknown_and_empty(self):
        self.complete()
        self.aux["equipped_scroll"]=obs("fictional-scroll-b")
        r=audit(self.capture,self.aux)
        self.assertFalse(r["auxiliary_record_counts_consistent"])
        self.assertEqual(r["equipped_scroll_clear_status"],"conflicting-uncleared")
        self.aux["picture_scrolls"][1]["cleared"]=missing()
        r=audit(self.capture,self.aux)
        self.assertEqual(r["equipped_scroll_clear_status"],"clear-status-unobserved")
        self.aux["equipped_scroll"]=obs(None)
        self.assertEqual(audit(self.capture,self.aux)["equipped_scroll_clear_status"],"none-declared")
        self.aux["equipped_scroll"]=obs("fictional-core-a")
        with self.assertRaises(InventoryError):
            audit(self.capture,self.aux)

    def test_exact_capture_and_revision_binding(self):
        self.complete()
        for field,value in (("revision",True),("revision",2),("session","other"),
                            ("character","other"),("build_sha256","0"*64),
                            ("source","live"),("auxiliary_schema_version",True),
                            ("capture_sha256","0"*64)):
            d=copy.deepcopy(self.aux);d[field]=value
            with self.subTest(field=field),self.assertRaises(InventoryError):
                audit(self.capture,d)
        self.capture["stock"]["gear_locations"]["fixture-sword-a"]=obs("carried")
        with self.assertRaises(InventoryError):
            audit(self.capture,self.aux)

    def test_strict_row_fields_and_observations(self):
        self.complete()
        for field,value in (("rank",obs(True)),("level",obs(-1)),("purified",obs(1)),
                            ("attunement_cost_milli",obs(None)),("effects",obs("bad")),
                            ("location",obs("unknown")),("name",obs(""))):
            d=copy.deepcopy(self.aux);d["soul_cores"][0][field]=value
            with self.subTest(field=field),self.assertRaises(InventoryError):
                audit(self.capture,d)
        d=copy.deepcopy(self.aux);d["picture_scrolls"][0]["location"]=obs("storehouse")
        with self.assertRaises(InventoryError):
            audit(self.capture,d)
        d=copy.deepcopy(self.aux);d["soul_cores"][0]["rank"]={"state":"inconsistent","value":None}
        self.assertEqual(audit(self.capture,d)["core_field_states"]["rank"]["inconsistent"],1)

    def test_zero_declared_counts_are_only_scope_consistency(self):
        for key in self.aux["scopes"]:
            self.aux["scopes"][key]={"coverage":"complete","independent_record_count":obs(0)}
        r=audit(self.capture,self.aux)
        self.assertTrue(r["auxiliary_record_counts_consistent"])
        self.assertFalse(r["full_inventory_verified"])
        self.assertEqual(r["equipped_scroll"]["state"],"missing")

    def test_actual_cli(self):
        command=[os.environ["ONIBI_PACKAGED_EXE"]] if os.getenv("ONIBI_PACKAGED_EXE") else [sys.executable,"onibi.py"]
        run=lambda args: subprocess.run(command+args,text=True,capture_output=True)
        with TemporaryDirectory() as temp:
            source, evidence=Path(temp)/"capture.json",Path(temp)/"aux.json"
            source.write_text(json.dumps(self.capture),encoding="utf-8")
            result=run(["inventory-aux-template",str(source)])
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(json.loads(result.stdout)["template"],self.aux)
            self.complete()
            evidence.write_text(json.dumps(self.aux),encoding="utf-8")
            result=run(["inventory-aux-audit",str(source),"--auxiliary-evidence",str(evidence)])
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(json.loads(result.stdout)["audit"],audit(self.capture,self.aux))
            for args in (["inventory-aux-audit",str(source)],["inventory-aux-template",str(source),"--auxiliary-evidence",str(evidence)],
                         ["inventory-aux-audit","--auxiliary-evidence",str(evidence)]):
                self.assertEqual(run(args).returncode,2)
            self.aux["revision"]+=1
            evidence.write_text(json.dumps(self.aux),encoding="utf-8")
            self.assertEqual(run(["inventory-aux-audit",str(source),"--auxiliary-evidence",str(evidence)]).returncode,2)
