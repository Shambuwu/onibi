from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from inventory import synthetic_demo, Source, Coverage, Observation, Attribute, StatRequirement
from character_profile import profile_template
from companion_data import CaptureModel, capture_cards, Pose

O=Observation.observed

class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/"capture.json"
        s=synthetic_demo()
        st=replace(s.before,source=Source.MANUAL)
        self.snap=replace(s,before=st,after=st)
        self.write(self.snap)

    def write(self,snapshot):
        self.path.write_text(json.dumps(snapshot.to_dict()),encoding="utf-8")

    def revision(self,n):
        st=replace(self.snap.before,revision=n)
        return replace(self.snap,before=st,after=st)

    def test_actual_cards_not_fictional_examples(self):
        model=CaptureModel(self.path)
        self.assertIn("LOCAL CAPTURE",model.banner)
        self.assertIn("1 declared items",model.card.detail)
        self.assertTrue(any("Example weapon" in c.detail for c in model.cards))
        self.assertFalse(any(c.title=="Hello, samurai!" for c in model.cards))

    def test_explicit_reload_invalidates_and_restores(self):
        model=CaptureModel(self.path)
        self.path.write_text("invalid",encoding="utf-8")
        self.assertEqual(model.card.title,"Local inventory") # no automatic reads
        model.reload()
        self.assertEqual(model.card.pose,Pose.ALERT)
        self.assertEqual(len(model.cards),1)
        self.write(self.revision(2))
        model.reload()
        self.assertIn("Revision 2",model.card.detail)

    def test_stale_and_same_revision_changed(self):
        model=CaptureModel(self.path)
        self.write(replace(self.snap,items=(replace(self.snap.items[0],level=O(99)),)))
        self.assertEqual(model.reload().title,"Capture withheld")
        self.write(self.revision(2))
        self.assertEqual(model.reload().title,"Local inventory")
        self.write(self.snap)
        self.assertEqual(model.reload().title,"Capture withheld")

    def test_unchanged_valid_is_accepted(self):
        model=CaptureModel(self.path)
        model.advance()
        self.assertEqual(model.reload().title,"Local inventory")

    def test_new_identity_needs_reopen(self):
        model=CaptureModel(self.path)
        st=replace(self.snap.before,character="different-character")
        self.write(replace(self.snap,before=st,after=st))
        self.assertEqual(model.reload().title,"Capture withheld")
        self.assertEqual(CaptureModel(self.path).card.title,"Local inventory")

    def test_partial_clears_previous_cards(self):
        model=CaptureModel(self.path)
        self.write(replace(self.revision(2),coverage=Coverage.PARTIAL))
        self.assertEqual(model.reload().title,"Capture incomplete")
        self.assertEqual(len(model.cards),1)
        self.write(self.snap)
        self.assertEqual(model.reload().title,"Capture withheld")

    def test_profile_requirement_and_mismatch(self):
        snap=replace(self.snap,items=(replace(self.snap.items[0],effect_requirements=O((StatRequirement(Attribute.STRENGTH,10),))),))
        self.write(snap)
        profile=profile_template(snap)
        profile=replace(profile,attributes=tuple((a,O(6) if a==Attribute.STRENGTH else obs) for a,obs in profile.attributes))
        path=Path(self.temp.name)/"profile.json"
        path.write_text(json.dumps(profile.to_dict()),encoding="utf-8")
        model=CaptureModel(self.path,path)
        self.assertTrue(any("strength 4" in c.detail and c.pose==Pose.ALERT for c in model.cards))
        self.write(self.revision(2))
        self.assertEqual(model.reload().title,"Capture withheld")
        self.assertEqual(len(model.cards),1)

    def test_text_sanitized_and_bounded(self):
        snap=replace(self.snap,items=(replace(self.snap.items[0],name=O("A\n\x01"+"B"*200)),))
        cards=capture_cards(snap)
        detail=cards[-1].detail
        self.assertNotIn("\n",detail)
        self.assertNotIn("\x01",detail)
        self.assertLess(len(detail),120)

class BriefCaptureTests(unittest.TestCase):
    def setUp(self):
        from build_brief import brief_fixture
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.paths=[Path(self.temp.name)/f"{name}.json" for name in ("inventory","profile","loadout","progress")]
        self.fixture=brief_fixture()
        self.write(1)

    def write(self,revision):
        snap,profile,budget,progress=self.fixture
        stamp=replace(snap.before,source=Source.MANUAL,revision=revision)
        self.objects=[replace(snap,before=stamp,after=stamp)]+[replace(obj,stamp=stamp) for obj in (profile,budget,progress)]
        for p,obj in zip(self.paths,self.objects):
            p.write_text(json.dumps(obj.to_dict()),encoding="utf-8")

    def test_priority_order_and_declared_capacity(self):
        m=CaptureModel(*self.paths)
        self.assertIn("Not live",m.card.detail)
        self.assertIn("at least 2.5 over",m.cards[1].detail)
        self.assertEqual(m.cards[1].pose,Pose.ALERT)
        self.assertIn("4 short",m.cards[2].detail)
        stage=[i for i,c in enumerate(m.cards) if "Stage guidance" in c.title]
        self.assertTrue(stage)
        self.assertTrue(all(i>2 for i in stage))
        self.assertFalse(any("guardian-secondary" in c.detail for c in m.cards))

    def test_auxiliary_same_revision_mutation_and_recovery(self):
        m=CaptureModel(*self.paths)
        for i in (2,3):
            with self.subTest(i=i):
                obj=self.objects[i]
                if i==2:
                    obj=replace(obj,pools=tuple(replace(p,capacity_milli=O(100000)) if p.pool.value=="onmyo" else p for p in obj.pools))
                else:
                    obj=replace(obj,depths_cleared=O(3))
                self.paths[i].write_text(json.dumps(obj.to_dict()),encoding="utf-8")
                self.assertEqual(m.reload().title,"Capture withheld")
                self.assertEqual(len(m.cards),1)
                self.paths[i].write_text(json.dumps(self.objects[i].to_dict()),encoding="utf-8")
                self.assertEqual(m.reload().title,"Local inventory")

    def test_auxiliary_mismatch_clears_and_new_revision_restores(self):
        m=CaptureModel(*self.paths)
        self.write(2)
        for i in (2,3):
            with self.subTest(i=i):
                obj=self.objects[i]
                self.paths[i].write_text(json.dumps(replace(obj,stamp=replace(obj.stamp,revision=1)).to_dict()),encoding="utf-8")
                self.assertEqual(m.reload().title,"Capture withheld")
                self.assertEqual(len(m.cards),1)
                self.paths[i].write_text(json.dumps(obj.to_dict()),encoding="utf-8")
                self.assertIn("Revision 2",m.reload().detail)

    def test_invalid_auxiliary_never_displays_old_advice(self):
        m=CaptureModel(*self.paths)
        self.paths[2].write_text("invalid",encoding="utf-8")
        self.assertEqual(m.reload().title,"Capture withheld")
        self.assertEqual(len(m.cards),1)

    def test_mismatched_progress_on_partial_capture_not_ignored(self):
        snap,profile,budget,progress=self.objects
        from inventory import InventoryError
        with self.assertRaises(InventoryError):
            capture_cards(replace(snap,coverage=Coverage.PARTIAL),profile,budget,
                          replace(progress,stamp=replace(progress.stamp,revision=99)))

    def test_cli_wires_auxiliary_paths(self):
        from unittest.mock import patch
        import onibi
        with patch("companion_window.launch_companion",return_value={"status":"closed"}) as launch:
            self.assertEqual(onibi.main(["companion-capture",str(self.paths[0]),"--profile",str(self.paths[1]),
                                        "--loadout",str(self.paths[2]),"--progress",str(self.paths[3])]),0)
            model=launch.call_args.kwargs["model"]
            self.assertIn("at least 2.5 over",model.cards[1].detail)

class CaptureBundleCompanionTests(unittest.TestCase):
    setUp = CaptureTests.setUp
    write = CaptureTests.write
    revision = CaptureTests.revision
    def make_bundle(self, snap=None):
        from inventory_capture import template
        snap = snap or self.snap
        d=template(snap)
        d["stock"]["gear_locations"][snap.items[0].instance_id]=O("carried").to_dict()
        for loc in ("carried","storehouse"):
            for kind in ("gear","stacks"):
                n=1 if loc=="carried" and kind=="gear" else 0
                d["stock"]["locations"][loc][kind]={"coverage":"complete","independent_record_count":O(n).to_dict()}
        return d

    def write_bundle(self, d):
        self.path.write_text(json.dumps(d),encoding="utf-8")

    def test_bundle_integration_and_scope(self):
        d=self.make_bundle();self.write_bundle(d)
        m=CaptureModel(self.path,bundle=True)
        self.assertIn("declared gear rows",m.card.detail)
        self.assertIn("Not live",m.card.detail)
        self.assertTrue(any(c.title=="Local inventory" for c in m.cards))
        self.assertFalse(any("owned items" in c.detail for c in m.cards))

    def test_newer_conflict_clears_build_advice(self):
        d=self.make_bundle();self.write_bundle(d);m=CaptureModel(self.path,bundle=True)
        d=self.make_bundle(self.revision(2))
        d["stock"]["gear_locations"][self.snap.items[0].instance_id]=O("storehouse").to_dict()
        self.write_bundle(d)
        self.assertIn("Advice withheld",m.reload().detail)
        self.assertFalse(any(c.title=="Local inventory" for c in m.cards))
        self.assertEqual(len(m.cards),4)
        self.write_bundle(self.make_bundle(self.revision(3)))
        self.assertIn("Revision 3",m.reload().detail)
        self.assertTrue(any(c.title=="Local inventory" for c in m.cards))

    def test_same_revision_stock_or_effect_edit_withheld(self):
        d=self.make_bundle();self.write_bundle(d);m=CaptureModel(self.path,bundle=True)
        for side in ("stock","effects"):
            changed=json.loads(json.dumps(d))
            if side=="stock":
                changed["stock"]["gear_locations"][self.snap.items[0].instance_id]=Observation.missing().to_dict()
            else:
                changed["effects"]["rows"][self.snap.items[0].instance_id][0]["observation"]={
                    "state":"observed","value":{"name":self.snap.items[0].effects.value[0],"display_value":None,"code":None,"order":None}}
            from inventory_capture import audit
            audit(changed)  # independently valid edit must still fail the revision gate
            self.write_bundle(changed)
            self.assertEqual(m.reload().title,"Capture withheld")
            self.write_bundle(d)
            self.assertIn("Revision 1",m.reload().detail)

    def test_bundle_selected_explicitly_cli(self):
        from unittest.mock import patch
        import onibi
        d=self.make_bundle();self.write_bundle(d)
        with patch("companion_window.launch_companion",return_value={"status":"closed"}) as launch:
            self.assertEqual(onibi.main(["companion-capture",str(self.path),"--capture-bundle"]),0)
            self.assertIn("declared gear rows",launch.call_args.kwargs["model"].card.detail)
        self.assertEqual(CaptureModel(self.path).card.title,"Capture withheld")
        import contextlib, io
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            onibi.main(["inventory-capture-audit",str(self.path),"--capture-bundle"])

    def test_partial_bundle_does_not_infer_empty_stock(self):
        from inventory_capture import template
        self.write_bundle(template(self.snap))
        m=CaptureModel(self.path,bundle=True)
        self.assertIn("Advice withheld",m.card.detail)
        self.assertIn("incomplete",m.cards[1].detail)
        self.assertIn("quantities unknown",m.cards[2].detail)
        self.assertEqual(len(m.cards),4)

    def test_bad_auxiliary_even_on_incomplete_capture_withholds(self):
        from inventory_capture import template
        self.write_bundle(template(self.snap))
        auxiliary=Path(self.temp.name)/"profile.json"
        auxiliary.write_text(json.dumps(profile_template(self.revision(2)).to_dict()),encoding="utf-8")
        m=CaptureModel(self.path,auxiliary,bundle=True)
        self.assertEqual(m.card.title,"Capture withheld")
        self.assertEqual(len(m.cards),1)
