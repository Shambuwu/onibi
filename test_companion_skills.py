"""Declared skills through actual local capture entry and reload gates."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from unittest.mock import patch

from companion_data import CaptureModel
from inventory import Observation, Source
from inventory_capture import template
from skill_plan import example_plan
import onibi

O=Observation.observed

class SkillCompanionTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/"capture.json"
        self.skills=Path(self.temp.name)/"skills.json"
        self.snap,self.plan=example_plan()
        self.write(1)

    def write(self,rev,bundle=False,consistent=False,**options):
        stamp=replace(self.snap.before,source=Source.MANUAL,revision=rev)
        snap=replace(self.snap,before=stamp,after=stamp)
        plan=replace(self.plan,stamp=stamp,**options)
        document=template(snap) if bundle else snap.to_dict()
        if bundle and consistent:
            stock=document["stock"]
            for i in snap.items:stock["gear_locations"][i.instance_id]=O("carried").to_dict()
            for loc in ("carried","storehouse"):
                for kind in ("gear","stacks"):
                    stock["locations"][loc][kind]={"coverage":"complete","independent_record_count":O(len(snap.items) if (loc,kind)==("carried","gear") else 0).to_dict()}
        self.path.write_text(json.dumps(document),encoding="utf-8")
        self.skills.write_text(json.dumps(plan.to_dict()),encoding="utf-8")

    def model(self,**kwargs):return CaptureModel(self.path,skill_path=self.skills,**kwargs)
    def cards(self,model):return {c.title:c.detail for c in model.cards}

    def test_route_points_and_command(self):
        cards=self.cards(self.model())
        self.assertIn("2 declared unlock steps",cards["Skills · goal-move"])
        self.assertIn("2 points from example-weapon",cards["Skill step 1 · route-a"])
        self.assertIn("1 point from example-weapon",cards["Skill step 2 · goal-move"])
        self.assertIn("3 of 3 declared points spent; 0 remaining",cards["Skill budget · example-weapon"])
        self.assertIn("declared unlearned",cards["Command · example-high-command"])

    def test_no_cross_tree_budget_or_claimed_route(self):
        self.write(1,balances=(("example-weapon",O(2)),("example-magic",O(100))))
        cards=self.cards(self.model())
        self.assertIn("No verified path",cards["Skills · goal-move"])
        self.assertFalse(any(k.startswith("Skill step") for k in cards))

    def test_learned_and_unknown_target(self):
        self.write(1,target=O("base-move"))
        self.assertIn("already declared learned",self.cards(self.model())["Skills · base-move"])
        self.write(1,target=Observation.missing())
        self.assertIn("Choose a target",self.cards(self.model())["Skills · not specified"])

    def test_reload_and_mismatched_revision(self):
        m=self.model()
        self.write(1,target=O("base-move"))
        self.assertEqual(m.reload().title,"Capture withheld")
        self.assertEqual(len(m.cards),1)
        self.write(2,target=O("base-move"))
        self.assertIn("Revision 2",m.reload().detail)
        self.assertIn("Skills · base-move",self.cards(m))
        d=json.loads(self.skills.read_text());d["revision"]=1
        self.skills.write_text(json.dumps(d))
        self.assertEqual(m.reload().title,"Capture withheld")
        self.skills.write_text("null")
        self.assertEqual(m.reload().title,"Capture withheld")

    def test_bundle_inconsistent_withholds_and_validates(self):
        self.write(1,bundle=True)
        m=self.model(bundle=True)
        self.assertFalse(any(c.title.startswith("Skills") for c in m.cards))
        self.skills.write_text("null")
        self.assertEqual(m.reload().title,"Capture withheld")
        self.write(2,bundle=True,consistent=True)
        m.reload()
        self.assertIn("Skills · goal-move",self.cards(m))

    def test_cli_wiring_and_optional(self):
        with patch("companion_window.launch_companion",return_value={"status":"closed"}) as launch:
            self.assertEqual(onibi.main(["companion-capture",str(self.path),"--skills",str(self.skills)]),0)
            self.assertIn("Skills · goal-move",self.cards(launch.call_args.kwargs["model"]))
        self.assertFalse(any(c.title.startswith("Skills") for c in CaptureModel(self.path).cards))
