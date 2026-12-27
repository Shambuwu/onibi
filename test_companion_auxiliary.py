from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
from unittest.mock import patch
import copy
import json
import unittest

from inventory import Source, Observation, synthetic_demo
from inventory_capture import template as capture_template
from auxiliary_inventory import template, CORE_FIELDS, SCROLL_FIELDS
from companion_data import CaptureModel, Pose
import onibi


def obs(value):
    return Observation.observed(value).to_dict()


def missing():
    return Observation.missing().to_dict()


class CompanionAuxiliaryTests(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.capture_path=Path(temp.name)/"capture.json"
        self.aux_path=Path(temp.name)/"auxiliary.json"
        base=synthetic_demo()
        self.base=replace(base,before=replace(base.before,source=Source.MANUAL),
                          after=replace(base.after,source=Source.MANUAL))
        self.write(1)

    def write(self, revision):
        s=replace(self.base,before=replace(self.base.before,revision=revision),
                  after=replace(self.base.after,revision=revision))
        self.capture=capture_template(s)
        self.capture["stock"]["gear_locations"][s.items[0].instance_id]=obs("carried")
        for loc in ("carried","storehouse"):
            for kind in ("gear","stacks"):
                n=1 if loc=="carried" and kind=="gear" else 0
                self.capture["stock"]["locations"][loc][kind]={"coverage":"complete","independent_record_count":obs(n)}
        self.aux=template(self.capture)
        self.aux["soul_cores"]=[
            {"instance_id":f"fictional-core-{i}","location":obs("carried"),
             **{field:missing() for field in CORE_FIELDS},"name":obs("Fictional core")}
            for i in range(revision)]
        self.aux["scopes"]["carried-cores"]={"coverage":"complete","independent_record_count":obs(revision)}
        self.aux["picture_scrolls"]=[
            {"instance_id":"fictional-scroll",**{field:missing() for field in SCROLL_FIELDS},
             "name":obs("Fictional scroll"),"cleared":obs(True)}]
        self.aux["scopes"]["scroll-list"]={"coverage":"complete","independent_record_count":obs(1)}
        self.aux["equipped_scroll"]=obs("fictional-scroll")
        self.capture_path.write_text(json.dumps(self.capture),encoding="utf-8")
        self.write_aux()

    def write_aux(self):
        self.aux_path.write_text(json.dumps(self.aux),encoding="utf-8")

    def model(self):
        return CaptureModel(self.capture_path,bundle=True,auxiliary_path=self.aux_path)

    @staticmethod
    def cards(model):
        return {c.title:c for c in model.cards}

    def test_summary_is_visible_without_promoting_unknowns(self):
        model=self.model(); cards=self.cards(model)
        self.assertIn("1 declared rows; declared count matches",cards["Soul Cores · carried"].detail)
        self.assertIn("Not observed",cards["Soul Cores · storehouse"].detail)
        self.assertNotIn("0",cards["Soul Cores · storehouse"].detail)
        self.assertIn("1 declared rows",cards["Picture Scrolls · list"].detail)
        self.assertIn("Fictional scroll; declared cleared",cards["Equipped scroll evidence"].detail)
        self.assertIn("purified: 1 unknown",cards["Soul Core metadata"].detail)
        self.assertEqual(cards["Soul Cores · carried"].pose,Pose.THINKING)
        self.assertEqual(cards["Soul Cores · storehouse"].pose,Pose.ALERT)
        self.assertIn("Local inventory",cards) # auxiliary unknowns do not change unrelated gear advice
        self.assertNotIn("Live inventory",cards)

    def test_optional_absent_does_not_change_original_cards(self):
        m=CaptureModel(self.capture_path,bundle=True)
        self.assertNotIn("Soul Cores · carried",self.cards(m))
        self.assertNotIn("Capture withheld",self.cards(m))

    def test_unlocated_and_conflicting_scroll_are_explicit(self):
        self.aux["soul_cores"][0]["location"]=missing()
        self.aux["picture_scrolls"][0]["cleared"]=obs(False)
        self.write_aux()
        cards=self.cards(self.model())
        self.assertIn("unknown location",cards["Soul Core location"].detail)
        self.assertIn("conflicting evidence",cards["Picture Scrolls · list"].detail)
        self.assertIn("Conflict",cards["Equipped scroll evidence"].detail)
        self.assertEqual(cards["Equipped scroll evidence"].pose,Pose.ALERT)

    def test_unknown_versus_none_and_sanitized_name(self):
        self.aux["equipped_scroll"]=missing();self.write_aux()
        self.assertIn("unknown",self.cards(self.model())["Equipped scroll evidence"].detail)
        self.aux["equipped_scroll"]=obs(None);self.write_aux()
        self.assertIn("No equipped scroll declared",self.cards(self.model())["Equipped scroll evidence"].detail)
        self.aux["equipped_scroll"]=obs("fictional-scroll")
        self.aux["picture_scrolls"][0]["name"]=obs("A\n\x01"+"B"*250)
        self.aux["picture_scrolls"][0]["cleared"]=missing();self.write_aux()
        detail=self.cards(self.model())["Equipped scroll evidence"].detail
        self.assertNotIn("\n",detail);self.assertNotIn("\x01",detail)
        self.assertLess(len(detail),120);self.assertIn("clearance unknown",detail)

    def test_same_revision_edit_withholds_and_restores(self):
        m=self.model()
        old=copy.deepcopy(self.aux)
        self.aux["equipped_scroll"]=obs(None);self.write_aux()
        self.assertEqual(m.card.title,"Inventory capture evidence")
        self.assertEqual(m.reload().title,"Capture withheld")
        self.assertEqual(len(m.cards),1)
        self.aux=old;self.write_aux()
        self.assertEqual(m.reload().title,"Inventory capture evidence")
        self.assertIn("Fictional scroll",self.cards(m)["Equipped scroll evidence"].detail)

    def test_revision_and_capture_fingerprint_gate(self):
        m=self.model()
        old=copy.deepcopy(self.aux)
        self.write(2);new=copy.deepcopy(self.aux)
        self.aux=old;self.write_aux()
        self.assertEqual(m.reload().title,"Capture withheld")
        self.assertEqual(len(m.cards),1)
        self.aux=new;self.write_aux()
        self.assertIn("Revision 2",m.reload().detail)
        self.assertIn("2 declared rows",self.cards(m)["Soul Cores · carried"].detail)
        self.write(1)
        self.assertEqual(m.reload().title,"Capture withheld")

    def test_malformed_auxiliary_never_keeps_old_cards(self):
        m=self.model()
        self.aux_path.write_text("null",encoding="utf-8")
        self.assertEqual(m.reload().title,"Capture withheld")
        self.assertEqual(len(m.cards),1)
        self.write_aux()
        self.assertEqual(m.reload().title,"Inventory capture evidence")

    def test_nonbundle_never_reads_auxiliary_sidecar(self):
        with patch("companion_data.read_json_document") as reader:
            m=CaptureModel(self.capture_path,auxiliary_path=self.aux_path)
            self.assertEqual(m.card.title,"Capture withheld")
            reader.assert_not_called()

    def test_cli_wires_bundle_and_refuses_unrelated_flags(self):
        with patch("companion_window.launch_companion",return_value={"status":"closed"}) as launch:
            with redirect_stdout(StringIO()):
                result=onibi.main(["companion-capture",str(self.capture_path),"--capture-bundle",
                                   "--auxiliary-evidence",str(self.aux_path)])
            self.assertEqual(result,0)
            model=launch.call_args.kwargs["model"]
            self.assertIn("Soul Cores · carried",self.cards(model))
        for args in (["companion-capture",str(self.capture_path),"--auxiliary-evidence",str(self.aux_path)],
                     ["inventory-import",str(self.capture_path),"--auxiliary-evidence",str(self.aux_path)]):
            with redirect_stderr(StringIO()),self.assertRaises(SystemExit) as exc:
                onibi.main(args)
            self.assertEqual(exc.exception.code,2)
