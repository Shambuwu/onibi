from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import subprocess
import sys
import unittest

from inventory import Coverage, InventoryError, Kind, Observation, Slot, Source, synthetic_demo
from inventory_delta import compare, demo

O = Observation.observed
M = Observation.missing


class InventoryDeltaTests(unittest.TestCase):
    def setUp(self):
        self.first = synthetic_demo()
        self.item = self.first.items[0]

    def next(self, **kw):
        stamp = replace(self.first.before, revision=self.first.before.revision + 1)
        return replace(self.first, before=stamp, after=stamp, **kw)

    def test_partial_absence_never_removal(self):
        r = demo()
        self.assertEqual(r["counts"], {"no-observed-value-changes": 1, "not-observed-after": 1})
        self.assertFalse(r["complete_pair"])
        self.assertFalse(r["live_verified"])
        self.assertFalse(r["inventory_modified"])
        row = next(i for i in r["items"] if i["status"]=="no-observed-value-changes")
        self.assertEqual(row["changed_fields"], [])
        self.assertIn({"field": "familiarity", "before": "missing", "after": "observed"}, row["uncertain_fields"])

    def test_two_same_models_not_collapsed(self):
        added = replace(self.item, instance_id="separate")
        r = compare(self.first, self.next(items=(self.item, added)))
        self.assertEqual(r["counts"]["newly-listed"], 1)
        self.assertTrue(r["complete_pair"])

    def test_complete_absence_only_no_longer_listed(self):
        removed = replace(self.item, instance_id="separate")
        first = replace(self.first, items=(self.item, removed))
        r = compare(first, self.next())
        self.assertEqual(r["counts"]["no-longer-listed"], 1)

    def test_partial_initial_list_does_not_prove_new_item(self):
        first = replace(self.first, coverage=Coverage.PARTIAL)
        r = compare(first, self.next(items=(self.item, replace(self.item, instance_id="extra"))))
        self.assertEqual(r["counts"]["not-observed-before"], 1)

    def test_observed_values_and_null(self):
        second = replace(self.item, level=O(13), intrinsic_set_id=O("example-set"))
        r = compare(self.first, self.next(items=(second,)))
        self.assertEqual(r["items"][0]["changed_fields"], ["level", "intrinsic_set_id"])

    def test_unknown_not_changed(self):
        r = compare(self.first, self.next(items=(replace(self.item, level=M()),)))
        self.assertEqual(r["items"][0]["changed_fields"], [])
        self.assertIn({"field":"level", "before":"observed", "after":"missing"}, r["items"][0]["uncertain_fields"])

    def test_name_conflict_withholds_same_id_pair(self):
        other = replace(self.item, name=O("Another synthetic item"), level=O(100))
        r = compare(self.first, self.next(items=(other,)))
        self.assertEqual(r["items"][0]["status"], "possible-id-reuse")
        self.assertEqual(r["items"][0]["changed_fields"], [])
        self.assertEqual(r["slots"][0]["status"], "possible-id-reuse")

    def test_missing_name_uncorroborated(self):
        r = compare(self.first, self.next(items=(replace(self.item, name=M(), level=O(13)),)))
        self.assertEqual(r["items"][0]["status"], "uncorroborated-id")
        self.assertEqual(r["items"][0]["changed_fields"], [])
        self.assertEqual(r["items"][0]["candidate_changed_fields"], ["level"])
        self.assertEqual(r["slots"][0]["status"], "uncorroborated-id")

    def test_equipment_known_empty_vs_missing(self):
        slots = tuple((s, O(None) if s == Slot.MELEE_1 else obs) for s, obs in self.first.equipped)
        r = compare(self.first, self.next(equipped=slots))
        self.assertEqual(r["slots"][0]["status"], "changed")
        self.assertEqual(r["slots"][0]["after"], {"state":"observed","value":None})
        slots = tuple((s, M() if s == Slot.MELEE_1 else obs) for s, obs in self.first.equipped)
        r = compare(self.first, self.next(equipped=slots, coverage=Coverage.PARTIAL))
        self.assertEqual(r["slots"][0]["status"], "observation-state-changed")

    def test_different_identity_and_stale_fail(self):
        for changed in ({"character":"other"}, {"session":"new"}, {"source":Source.MANUAL}, {"build_sha256":"a"*64}):
            s = replace(self.first.before, revision=2, **changed)
            with self.assertRaises(InventoryError):
                compare(self.first, replace(self.first, before=s, after=s))
        with self.assertRaises(InventoryError):
            compare(self.first, self.first)

    def test_unavailable_unknown_not_empty(self):
        r = compare(self.first, self.next(coverage=Coverage.UNAVAILABLE, items=(),
                    equipped=tuple((slot,M()) for slot in Slot)))
        self.assertEqual(r["counts"], {"not-observed-after": 1})
        self.assertFalse(r["complete_pair"])

    def test_actual_cli(self):
        with TemporaryDirectory() as d:
            paths = [Path(d)/x for x in ("before.json","after.json")]
            a = replace(self.first.before, source=Source.MANUAL)
            b = replace(a, revision=2)
            for path, stamp in zip(paths,(a,b)):
                path.write_text(json.dumps(replace(self.first, before=stamp, after=stamp).to_dict()))
            cmd = [sys.executable,"onibi.py","inventory-diff",str(paths[0]),"--after-inventory",str(paths[1])]
            p = subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(p.returncode,0,p.stderr)
            result=json.loads(p.stdout)
            self.assertEqual(result["status"],"manual-inventory-delta")
            self.assertFalse(result["live_verified"])
            self.assertEqual(result["read_bytes"],0)
            q=subprocess.run([sys.executable,"onibi.py","inventory-diff",str(paths[0])],capture_output=True,text=True)
            self.assertNotEqual(q.returncode,0)


if __name__ == "__main__":
    unittest.main()
