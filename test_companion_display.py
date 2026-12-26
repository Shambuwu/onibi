"""Regression coverage for explicit display data in the local companion."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from unittest.mock import patch

from companion_data import CaptureModel
from gear_compare import compare_fixture
from inventory import Observation, ObservationState, Source
from inventory_capture import template as bundle_template
from item_display_stats import template
import onibi

O = Observation.observed


class DisplayCompanionTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "capture.json"
        self.display = Path(self.temp.name) / "display.json"
        snap, _, self.slot, self.candidate = compare_fixture()
        stamp = replace(snap.before, source=Source.MANUAL)
        self.snap = replace(snap, before=stamp, after=stamp)
        self.write(1)

    def write(self, revision, bundle=False, complete=False):
        stamp = replace(self.snap.before, revision=revision)
        snap = replace(self.snap, before=stamp, after=stamp)
        d = template(snap)
        old, new = (d["items"][i.instance_id] for i in snap.items)
        old["display_context"] = O("equipped").to_dict()
        new["display_context"] = O("comparison-candidate").to_dict()
        old["numbers"] = {"base_attack": O(300).to_dict(), "attack": O(400).to_dict(), "break": O(0).to_dict(), "block": O(None).to_dict()}
        new["numbers"] = {"base_attack": O(320).to_dict(), "attack": O(450).to_dict(), "break": O(5).to_dict(), "block": Observation(ObservationState.INCONSISTENT).to_dict()}
        old["scaling"] = {"heart": O("B+").to_dict()}
        new["scaling"] = {"heart": O("A").to_dict()}
        document = bundle_template(snap) if bundle else snap.to_dict()
        if bundle and complete:
            stock = document["stock"]
            for i in snap.items:
                stock["gear_locations"][i.instance_id] = O("carried").to_dict()
            for loc in ("carried", "storehouse"):
                for kind in ("gear", "stacks"):
                    stock["locations"][loc][kind] = {"coverage":"complete","independent_record_count":O(len(snap.items) if loc=="carried" and kind=="gear" else 0).to_dict()}
        self.path.write_text(json.dumps(document), encoding="utf-8")
        self.display.write_text(json.dumps(d), encoding="utf-8")
        return d

    def model(self, **kw):
        return CaptureModel(self.path, comparison=(self.slot,self.candidate), display_path=self.display, **kw)

    def test_pair_values_and_distinct_states(self):
        m = self.model()
        cards = {c.title:c.detail for c in m.cards}
        self.assertIn("300 → 320 (+20 displayed difference)", cards["Display · Base Attack"])
        self.assertIn("400 → 450; context-dependent, no delta", cards["Display · Attack"])
        self.assertIn("0 → 5 (+5 displayed difference)", cards["Display · Break"])
        self.assertEqual(cards["Display · Block"], "not displayed → inconsistent")
        self.assertIn("B+ → A; labels only, not ranked", cards["Scaling · Heart"])
        self.assertIn("6 declared numbers",cards["Item display evidence"])

    def test_unbound_card_has_independent_values_without_pair_claim(self):
        d=json.loads(self.display.read_text())
        d["items"][self.candidate]["display_context"]=O("comparison-unbound").to_dict()
        self.display.write_text(json.dumps(d),encoding="utf-8")
        cards={c.title:c.detail for c in self.model().cards}
        self.assertIn("role unbound",cards["Swap · Display evidence"])
        self.assertIn("First: 300; second: 320",cards["Display · Base Attack"])
        self.assertIn("context unconfirmed",cards["Display · Base Attack"])
        self.assertNotIn("+20",cards["Display · Base Attack"])
        self.assertNotIn("→",cards["Display · Base Attack"])
        self.assertIn("context unconfirmed",cards["Scaling · Heart"])
        self.assertIn("1 displayed comparison",cards["Unbound comparison cards"])

    def test_membership_display_cards_mark_clipping_and_never_infer_set(self):
        d=json.loads(self.display.read_text())
        d["items"][self.candidate]["membership_display"]=O({"text":"Fictional Guar","kind":"unknown","completeness":"clipped"}).to_dict()
        self.display.write_text(json.dumps(d),encoding="utf-8")
        cards={c.title:c.detail for c in self.model().cards}
        self.assertIn("Fictional Guar (unknown, clipped)",cards["Display · Set / Grace label"])
        self.assertIn("Text only",cards["Display · Set / Grace label"])
        self.assertIn("1 clipped",cards["Set / Grace display labels"])
        self.assertIn("No set membership inferred",cards["Set / Grace display labels"])

    def test_same_revision_edit_withheld_and_new_revision_restores(self):
        m = self.model()
        d = json.loads(self.display.read_text())
        d["items"][self.candidate]["numbers"]["base_attack"] = O(999).to_dict()
        self.display.write_text(json.dumps(d))
        self.assertEqual(m.reload().title,"Capture withheld")
        self.assertEqual(len(m.cards),1)
        self.write(2)
        self.assertIn("Revision 2",m.reload().detail)

    def test_null_or_stale_sidecar_rejected_without_fallback(self):
        m = self.model()
        self.display.write_text("null")
        self.assertEqual(m.reload().title,"Capture withheld")
        self.write(2)
        stale = self.display.read_text()
        self.write(3)
        self.display.write_text(stale)
        self.assertEqual(m.reload().title,"Capture withheld")

    def test_bundle_stock_gate_preserved(self):
        self.write(1,bundle=True)
        m = self.model(bundle=True)
        self.assertIn("Advice withheld",m.card.detail)
        self.assertFalse(any(c.title.startswith("Display ·") for c in m.cards))
        self.assertTrue(any(c.title=="Item display evidence" for c in m.cards))
        self.write(2,bundle=True,complete=True)
        m.reload()
        self.assertTrue(any(c.title=="Display · Base Attack" for c in m.cards))

    def test_without_comparison_only_summary(self):
        m=CaptureModel(self.path,display_path=self.display)
        self.assertTrue(any(c.title=="Item display evidence" for c in m.cards))
        self.assertFalse(any(c.title.startswith("Display ·") for c in m.cards))
        self.assertFalse(any(c.title=="Item display evidence" for c in CaptureModel(self.path).cards))

    def test_cli_wires_explicit_sidecar(self):
        with patch("companion_window.launch_companion",return_value={"status":"closed"}) as launch:
            self.assertEqual(onibi.main(["companion-capture",str(self.path),"--item-display",str(self.display),
                  "--compare-slot",self.slot.value,"--candidate-id",self.candidate]),0)
            self.assertTrue(any(c.title=="Display · Base Attack" for c in launch.call_args.kwargs["model"].cards))
