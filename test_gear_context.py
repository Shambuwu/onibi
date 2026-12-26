from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

from companion_data import CaptureModel
from gear_compare import compare_fixture
from gear_context import template,parse_context
from inventory import Coverage,InventoryError,Observation,Slot,Source
from inventory_capture import template as bundle_template
import onibi

O=Observation.observed

class GearContextTests(unittest.TestCase):
    def setUp(self):
        snap,_,slot,candidate=compare_fixture()
        stamp=replace(snap.before,source=Source.MANUAL)
        self.snap=replace(snap,before=stamp,after=stamp)
        self.comparison=(slot,candidate)
        self.temp=TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/"capture.json"
        self.gear=Path(self.temp.name)/"gear.json"

    def context(self,snapshot=None,comparison=True):
        s=self.snap if snapshot is None else snapshot
        d=template(s,self.comparison if comparison else None)
        d.update(set_tiers=["named-set|example-set|1"],set_reducers=[i.instance_id+"|false" for i in s.items],
                 weight_before="68000|68000|100000|100000|false",
                 weight_after="71000|71000|100000|100000|false" if comparison else None)
        return d

    def write(self, snapshot=None,comparison=True,bundle=False,consistent=False):
        s=self.snap if snapshot is None else snapshot
        d=bundle_template(s) if bundle else s.to_dict()
        if bundle and consistent:
            stock=d["stock"]
            for i in s.items:stock["gear_locations"][i.instance_id]=O("carried").to_dict()
            for loc in ("carried","storehouse"):
                for kind in ("gear","stacks"):
                    stock["locations"][loc][kind]={"coverage":"complete","independent_record_count":O(len(s.items) if loc=="carried" and kind=="gear" else 0).to_dict()}
        self.path.write_text(json.dumps(d),encoding="utf-8")
        self.gear.write_text(json.dumps(self.context(s,comparison)),encoding="utf-8")

    def test_exact_context_and_wrong_inputs(self):
        d=self.context();c=parse_context(self.snap,d,self.comparison)
        self.assertEqual(c.before.evaluate()["possible_grades"],["B"])
        self.assertEqual(c.after.evaluate()["possible_grades"],["C"])
        for bad in (None,{"unknown":True},dict(d,revision=True),dict(d,inventory_sha256="0"*64),
                    dict(d,comparison={"slot":"melee_2","candidate_id":self.comparison[1]}),
                    dict(d,weight_after=None),dict(d,set_tiers=["named-set|example-set|1"]*2),
                    dict(d,set_reducers=["unowned|true"]),dict(d,set_reducers="unowned|true")):
            with self.assertRaises(InventoryError):parse_context(self.snap,bad,self.comparison)
        with self.assertRaises(InventoryError):parse_context(self.snap,d,None)
        edited=replace(self.snap,items=(replace(self.snap.items[0],level=O(99)),self.snap.items[1]))
        with self.assertRaises(InventoryError):parse_context(edited,d,self.comparison)
        with self.assertRaises(InventoryError):parse_context(self.snap,dict(self.context(comparison=False),weight_after=d["weight_after"]))
        with self.assertRaises(InventoryError):template(self.snap,(Slot.MELEE_1,"unowned"))

    def test_actual_cli_matches_one_shot_flags_and_refuses_mixed(self):
        self.write()
        cmd=[os.environ["ONIBI_PACKAGED_EXE"]] if os.environ.get("ONIBI_PACKAGED_EXE") else [sys.executable,"onibi.py"]
        run=lambda args:subprocess.run(cmd+args,capture_output=True,text=True)
        pair=["--compare-slot",self.comparison[0].value,"--candidate-id",self.comparison[1]]
        generated=run(["gear-context-template",str(self.path),*pair])
        self.assertEqual(generated.returncode,0,generated.stderr)
        self.assertEqual(json.loads(generated.stdout),template(self.snap,self.comparison))
        d=self.context()
        args=["gear-compare",str(self.path),*pair]
        flags=[x for f,values in (("--set-tier",d["set_tiers"]),("--set-reducer",d["set_reducers"])) for v in values for x in (f,v)]
        direct=run(args+flags+["--weight-preview",d["weight_before"],"--after-weight-preview",d["weight_after"]])
        saved=run(args+["--gear-context",str(self.gear)])
        self.assertEqual(direct.returncode,0,direct.stderr);self.assertEqual(saved.returncode,0,saved.stderr)
        self.assertEqual(json.loads(saved.stdout),json.loads(direct.stdout))
        result=json.loads(saved.stdout)["comparison"]
        self.assertEqual(result["tier_review"]["rows"][0]["transition"],"estimated-loss")
        self.assertEqual(result["weight_review"]["grade_transition"],"estimated-worse")
        self.assertIsNone(result["recommendation"])
        self.assertEqual(run(args+["--gear-context",str(self.gear),*flags]).returncode,2)
        self.assertEqual(run(["gear-check",str(self.path),"--gear-context",str(self.gear)]).returncode,2)
        self.write(comparison=False)
        saved=run(["gear-check",str(self.path),"--gear-context",str(self.gear)])
        self.assertEqual(saved.returncode,0,saved.stderr)
        self.assertEqual(json.loads(saved.stdout)["gear"]["weight_review"]["grade"],"B")

    def test_companion_reloads_context_and_stale_or_null_withheld(self):
        self.write()
        model=CaptureModel(self.path,comparison=self.comparison,gear_path=self.gear)
        cards={c.title:c.detail for c in model.cards}
        self.assertIn("estimated-loss",cards["Swap tier · example-set (1)"])
        self.assertIn("B → C",cards["Swap · Agility estimate"])
        self.assertIn("2 → -1",cards["Swap weight · 70%"])
        self.assertIn("estimated-active",cards["Set tier · example-set (1)"])
        d=self.context();d["weight_after"]="69000|69000|100000|100000|false"
        self.gear.write_text(json.dumps(d),encoding="utf-8")
        self.assertEqual(model.reload().title,"Capture withheld")
        self.assertEqual(len(model.cards),1)
        stamp=replace(self.snap.before,revision=self.snap.before.revision+1)
        self.write(replace(self.snap,before=stamp,after=stamp))
        self.assertEqual(model.reload().title,"Local inventory")
        self.gear.write_text("null",encoding="utf-8")
        self.assertEqual(model.reload().title,"Capture withheld")

    def test_partial_or_bundle_stock_withholds_contextual_advice(self):
        self.write(replace(self.snap,coverage=Coverage.PARTIAL))
        model=CaptureModel(self.path,comparison=self.comparison,gear_path=self.gear)
        self.assertEqual(model.card.title,"Capture incomplete")
        self.assertEqual(len(model.cards),1)
        self.write(bundle=True)
        model=CaptureModel(self.path,comparison=self.comparison,gear_path=self.gear,bundle=True)
        self.assertIn("Advice withheld",model.card.detail)
        self.assertFalse(any(c.title.startswith("Swap tier") or c.title.startswith("Agility") for c in model.cards))
        self.write(bundle=True,consistent=True)
        self.assertEqual(model.reload().title,"Capture withheld")
        # Changed content same revision must not silently restore stale advice.
        # Reopen the accepted consistent capture instead.
        model=CaptureModel(self.path,comparison=self.comparison,gear_path=self.gear,bundle=True)
        self.assertTrue(any(c.title=="Swap · Agility estimate" for c in model.cards))

    def test_companion_cli_entrypoint(self):
        self.write()
        with patch("companion_window.launch_companion",return_value={"status":"closed"}) as launch:
            self.assertEqual(onibi.main(["companion-capture",str(self.path),"--compare-slot",self.comparison[0].value,
                                         "--candidate-id",self.comparison[1],"--gear-context",str(self.gear)]),0)
            self.assertTrue(any(c.title=="Swap · Agility estimate" for c in launch.call_args.kwargs["model"].cards))
