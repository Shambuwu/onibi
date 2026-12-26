from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from unittest.mock import patch

from companion_data import CaptureModel
from forge_recipe import example_forge
from inventory import Observation, Source
from inventory_capture import template
import onibi

O=Observation.observed

class ForgeCompanionTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/"capture.json"
        self.forge=Path(self.temp.name)/"forge.json"
        snap,quote=example_forge()
        self.snap=snap
        self.quote=quote
        self.write(1)

    def write(self,rev,bundle=False,consistent=False):
        stamp=replace(self.snap.before,source=Source.MANUAL,revision=rev)
        snap=replace(self.snap,before=stamp,after=stamp)
        a=replace(self.quote,stamp=stamp,count=2,variant_id="a")
        b=replace(a,variant_id="b",costs=O((
            replace(a.costs.value[0],amount=O(400)),
            replace(a.costs.value[1],amount=O(3)))))
        d={"forge_options_schema_version":1,"previews":[a.to_dict(),b.to_dict()]}
        self.forge.write_text(json.dumps(d),encoding="utf-8")
        document=template(snap) if bundle else snap.to_dict()
        if bundle and consistent:
            stock=document["stock"]
            for i in snap.items: stock["gear_locations"][i.instance_id]=O("carried").to_dict()
            for loc in ("carried","storehouse"):
                for kind in ("gear","stacks"):
                    stock["locations"][loc][kind]={"coverage":"complete","independent_record_count":O(len(snap.items) if (loc,kind)==("carried","gear") else 0).to_dict()}
        self.path.write_text(json.dumps(document),encoding="utf-8")
        return d

    def cards(self,model):
        return {c.title:c.detail for c in model.cards}

    def test_budget_and_material_shortfall_plain_language(self):
        m=CaptureModel(self.path,forge_path=self.forge)
        c=self.cards(m)
        self.assertIn("Fits declared budget and reserves",c["Forge · a"])
        self.assertIn("Reserve shortfall: 1 example-material",c["Forge · b"])
        self.assertIn("gold -200",c["Forge · b vs a"])
        self.assertIn("example-material +2",c["Forge · b vs a"])
        self.assertIn("no roll ranking",c["Forge · Keep your reserve"])

    def test_unknown_repeat_quote_never_exact(self):
        d=self.write(1)
        d["previews"][1]["repeat_quote"]=Observation.missing().to_dict()
        self.forge.write_text(json.dumps(d),encoding="utf-8")
        c=self.cards(CaptureModel(self.path,forge_path=self.forge))
        self.assertIn("Budget unconfirmed",c["Forge · b"])
        self.assertNotIn("Forge · b vs a",c)

    def test_locked_variant_separate_from_fits(self):
        d=self.write(1)
        d["previews"][0]["unlocked"]=O(False).to_dict()
        self.forge.write_text(json.dumps(d))
        c=self.cards(CaptureModel(self.path,forge_path=self.forge))
        self.assertIn("Reported locked",c["Forge · a"])
        self.assertNotIn("Forge · b vs a",c)

    def test_explicit_reload_rejects_stale_same_revision_and_null(self):
        m=CaptureModel(self.path,forge_path=self.forge)
        d=self.write(1)
        d["previews"][1]["costs"]["value"][0]["amount"]=O(300).to_dict()
        self.forge.write_text(json.dumps(d))
        self.assertEqual(m.reload().title,"Capture withheld")
        self.assertEqual(len(m.cards),1)
        self.write(2);self.assertIn("Revision 2",m.reload().detail)
        self.forge.write_text("null")
        self.assertEqual(m.reload().title,"Capture withheld")
        self.write(3)
        self.assertIn("Revision 3",m.reload().detail)

    def test_bundle_incomplete_withholds_but_validates(self):
        self.write(1,bundle=True)
        m=CaptureModel(self.path,bundle=True,forge_path=self.forge)
        self.assertFalse(any(c.title.startswith("Forge") for c in m.cards))
        self.forge.write_text("null")
        self.assertEqual(m.reload().title,"Capture withheld")
        self.write(2,bundle=True,consistent=True);m.reload()
        self.assertIn("Forge · a",self.cards(m))

    def test_cli_wires_auxiliary_and_no_option_unchanged(self):
        with patch("companion_window.launch_companion",return_value={"status":"closed"}) as launch:
            self.assertEqual(onibi.main(["companion-capture",str(self.path),"--forge-options",str(self.forge)]),0)
            self.assertIn("Forge · a",self.cards(launch.call_args.kwargs["model"]))
        self.assertFalse(any(c.title.startswith("Forge") for c in CaptureModel(self.path).cards))
