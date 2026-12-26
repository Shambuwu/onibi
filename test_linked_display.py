from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import subprocess
import sys
import unittest

from inventory import InventoryError, Observation, ObservationState, Source, synthetic_demo
from inventory_capture import template as bundle, links_template, compare
from item_display_stats import template

O=Observation.observed

class LinkedDisplayTests(unittest.TestCase):
    def setUp(self):
        snap=synthetic_demo()
        stamp=replace(snap.before,source=Source.MANUAL)
        old=snap.items[0]
        self.a=replace(snap,before=stamp,after=stamp,items=(old,))
        new_stamp=replace(stamp,revision=stamp.revision+1)
        new=replace(old,instance_id="new-local-id")
        self.b=replace(self.a,before=new_stamp,after=new_stamp,items=(new,),equipped=tuple(
            (slot,O(new.instance_id) if obs.known and obs.value==old.instance_id else obs)
            for slot,obs in self.a.equipped))
        self.old,self.new=old.instance_id,new.instance_id
        self.init_documents()

    def init_documents(self):
        self.before,self.after=bundle(self.a),bundle(self.b)
        self.links=links_template(self.before,self.after)
        self.links["confirmed_links"]=[{"before_id":self.old,"after_id":self.new}]
        self.da,self.db=template(self.a),template(self.b)
        a,b=self.da["items"][self.old],self.db["items"][self.new]
        a["display_context"]=b["display_context"]=O("equipped").to_dict()
        a["numbers"]={"base_attack":O(300).to_dict(),"attack":O(400).to_dict(),"break":O(0).to_dict(),"block":O(None).to_dict()}
        b["numbers"]={"base_attack":O(320).to_dict(),"attack":O(450).to_dict(),"break":O(7).to_dict(),"block":O(0).to_dict()}
        a["scaling"]={"heart":O("B+").to_dict()}
        b["scaling"]={"heart":O("A").to_dict()}

    def run_pair(self):
        return compare(self.before,self.after,self.links,before_display=self.da,after_display=self.db)

    def test_exact_link_keeps_states_and_never_ranks(self):
        base=compare(self.before,self.after,self.links)
        r=self.run_pair()
        d=r.pop("display_evidence")
        self.assertEqual(r,base)
        self.assertNotEqual(d["before_display_sha256"],d["after_display_sha256"])
        x=d["rows"][0]
        self.assertEqual(x["status"],"same-declared-context")
        n={v["field"]:v for v in x["numeric_fields"]}
        self.assertEqual(n["base_attack"]["display_delta"],20)
        self.assertEqual(n["break"]["display_delta"],7)
        self.assertEqual(n["attack"]["status"],"context-dependent-no-delta")
        self.assertIsNone(n["attack"]["display_delta"])
        self.assertEqual(n["block"]["status"],"not-displayed")
        self.assertEqual(n["toughness"]["status"],"unobserved")
        g=next(v for v in x["scaling_labels"] if v["attribute"]=="heart")
        self.assertEqual(g["status"],"different-display-label")
        self.assertNotIn("display_delta",g)
        self.assertFalse(d["live_verified"])

    def test_unlinked_not_paired_by_model(self):
        self.links["confirmed_links"]=[]
        self.assertEqual(self.run_pair()["display_evidence"]["rows"],[])

    def test_context_switch_and_comparison_candidate_no_delta(self):
        for left,right in (("equipped","inventory"),("comparison-candidate","comparison-candidate"),
                           ("comparison-unbound","comparison-unbound"),("comparison-unbound","equipped"),
                           ("inventory","comparison-unbound")):
            self.da["items"][self.old]["display_context"]=O(left).to_dict()
            self.db["items"][self.new]["display_context"]=O(right).to_dict()
            row=self.run_pair()["display_evidence"]["rows"][0]
            self.assertEqual(row["status"],"context-unconfirmed")
            self.assertTrue(all(x["display_delta"] is None for x in row["numeric_fields"]))

    def test_membership_label_changes_remain_separate_observations(self):
        a=O({"text":"Fictional Guard","kind":"named-set","completeness":"complete"}).to_dict()
        b=O({"text":"Fictional Guar","kind":"unknown","completeness":"clipped"}).to_dict()
        self.da["items"][self.old]["membership_display"]=a
        self.db["items"][self.new]["membership_display"]=b
        base=compare(self.before,self.after,self.links)
        r=self.run_pair();d=r.pop("display_evidence")
        self.assertEqual(r,base)
        self.assertEqual(d["rows"][0]["membership_display"],{"before":a,"after":b,"status":"separate-label-observations"})

    def test_name_conflict_withholds_display(self):
        self.b=replace(self.b,items=(replace(self.b.items[0],name=O("Different model")),))
        self.init_documents()
        row=self.run_pair()["display_evidence"]["rows"][0]
        self.assertEqual(row["status"],"withheld-identity")
        self.assertEqual(row["numeric_fields"],[])

    def test_inconsistent_field_preserved(self):
        self.db["items"][self.new]["numbers"]["base_attack"]=Observation(ObservationState.INCONSISTENT).to_dict()
        row=next(x for x in self.run_pair()["display_evidence"]["rows"][0]["numeric_fields"] if x["field"]=="base_attack")
        self.assertEqual(row["status"],"inconsistent")
        self.assertIsNone(row["display_delta"])

    def test_invalid_stale_or_one_side_rejected_even_without_link(self):
        with self.assertRaises(InventoryError):
            compare(self.before,self.after,self.links,before_display=self.da)
        self.links["confirmed_links"]=[]
        self.db["revision"]=999
        with self.assertRaises(InventoryError): self.run_pair()
        self.db=None
        with self.assertRaises(InventoryError): self.run_pair()

    def test_cli_optional_pair(self):
        with TemporaryDirectory() as t:
            paths=[Path(t)/f"{i}.json" for i in range(5)]
            for p,d in zip(paths,(self.before,self.after,self.links,self.da,self.db)):
                p.write_text(json.dumps(d),encoding="utf-8")
            args=([os.environ["ONIBI_PACKAGED_EXE"]] if os.environ.get("ONIBI_PACKAGED_EXE") else [sys.executable,"onibi.py"])+["inventory-capture-diff",str(paths[0]),"--after-inventory",str(paths[1]),"--capture-links",str(paths[2])]
            opts=["--item-display",str(paths[3]),"--after-item-display",str(paths[4])]
            r=subprocess.run(args+opts,capture_output=True,text=True)
            self.assertEqual(r.returncode,0,r.stderr)
            self.assertEqual(json.loads(r.stdout)["comparison"]["display_evidence"]["status"],"declared-linked-display-evidence")
            self.assertNotEqual(subprocess.run(args+opts[:2],capture_output=True).returncode,0)
