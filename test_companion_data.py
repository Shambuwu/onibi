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
        self.assertIn("1 owned items",model.card.detail)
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
