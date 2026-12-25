from dataclasses import replace
import json
import subprocess
import sys
import unittest

from inventory import (CaptureStamp, Coverage, InventoryError, Kind, Observation,
                       ObservationState, Slot, Snapshot, SnapshotGate, Source,
                       synthetic_demo)


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.demo = synthetic_demo()
        self.stamp = self.demo.before

    def capture(self, **kw):
        return replace(self.demo, **kw)

    def equip(self, slot, obs):
        return tuple((s, obs if s == slot else value) for s, value in self.demo.equipped)

    def test_unknown_not_empty_or_zero(self):
        d = self.demo.to_dict()
        self.assertEqual(d["source"], "synthetic")
        self.assertEqual(d["items"][0]["plus_value"], {"state":"missing","value":None})
        self.assertEqual(d["items"][0]["intrinsic_set_id"], {"state":"observed","value":None})
        self.assertEqual(d["equipped"]["head"], {"state":"observed","value":None})
        self.assertEqual(json.loads(json.dumps(d)), d)

    def test_observed_zero(self):
        item = replace(self.demo.items[0], plus_value=Observation.observed(0))
        self.assertEqual(item.to_dict()["plus_value"], {"state":"observed","value":0})

    def test_guess_rejected(self):
        with self.assertRaises(InventoryError):
            Observation(ObservationState.MISSING, 0)
        with self.assertRaises(InventoryError):
            replace(self.demo.items[0], level=Observation.observed(True))

    def test_unknown_effects_distinct_from_empty_list(self):
        a = replace(self.demo.items[0], effects=Observation.missing())
        b = replace(self.demo.items[0], effects=Observation.observed(()))
        self.assertEqual(a.to_dict()["effects"], {"state":"missing","value":None})
        self.assertEqual(b.to_dict()["effects"], {"state":"observed","value":[]})

    def test_capture_changes_rejected(self):
        for changed in (replace(self.stamp, revision=2), replace(self.stamp, session="other"),
                        replace(self.stamp, character="other"), replace(self.stamp, build_sha256="a"*64)):
            with self.subTest(changed=changed), self.assertRaises(InventoryError):
                self.capture(after=changed)

    def test_duplicate_owned_instance(self):
        with self.assertRaises(InventoryError):
            self.capture(items=self.demo.items * 2)

    def test_identical_items_distinct_instances(self):
        item = replace(self.demo.items[0], instance_id="fixture-sword-b")
        snapshot = self.capture(items=(*self.demo.items, item),
                                equipped=self.equip(Slot.MELEE_2, Observation.observed(item.instance_id)))
        self.assertEqual(len(snapshot.items), 2)

    def test_reused_instance(self):
        with self.assertRaises(InventoryError):
            self.capture(equipped=self.equip(Slot.MELEE_2, Observation.observed(self.demo.items[0].instance_id)))

    def test_missing_instance(self):
        with self.assertRaises(InventoryError):
            self.capture(items=())

    def test_wrong_kind(self):
        item = replace(self.demo.items[0], kind=Observation.observed(Kind.HEAD))
        with self.assertRaises(InventoryError):
            self.capture(items=(item,))

    def test_missing_kind(self):
        item = replace(self.demo.items[0], kind=Observation.missing())
        with self.assertRaises(InventoryError):
            self.capture(items=(item,))

    def test_missing_slot(self):
        with self.assertRaises(InventoryError):
            self.capture(equipped=self.demo.equipped[:-1])

    def test_duplicate_slot(self):
        with self.assertRaises(InventoryError):
            self.capture(equipped=self.demo.equipped + self.demo.equipped[:1])

    def test_partial_is_not_recommendable(self):
        unknown = self.equip(Slot.HEAD, Observation.missing())
        with self.assertRaises(InventoryError):
            self.capture(equipped=unknown)
        p = self.capture(coverage=Coverage.PARTIAL, equipped=unknown)
        self.assertFalse(p.ready_for_comparison)
        self.assertEqual(p.to_dict()["equipped"]["head"]["state"], "missing")

    def test_unavailable_must_not_include_observations(self):
        with self.assertRaises(InventoryError):
            self.capture(coverage=Coverage.UNAVAILABLE)
        unavailable = self.capture(coverage=Coverage.UNAVAILABLE, items=(),
            equipped=tuple((s, Observation.missing()) for s in Slot))
        self.assertFalse(unavailable.ready_for_comparison)

    def test_gate_invalidates_on_torn_and_stale(self):
        gate = SnapshotGate()
        d = self.demo
        gate.accept(d.before, d.after, d.coverage, d.items, d.equipped)
        self.assertEqual(gate.comparison_input, d)
        rev2 = replace(self.stamp, revision=2)
        with self.assertRaises(InventoryError):
            gate.accept(rev2, replace(rev2, revision=3), d.coverage, d.items, d.equipped)
        self.assertIsNone(gate.comparison_input)
        with self.assertRaises(InventoryError):
            gate.accept(rev2, rev2, d.coverage, d.items, d.equipped)
        self.assertIsNone(gate.current)
        rev4 = replace(rev2, revision=4)
        gate.accept(rev4, rev4, Coverage.PARTIAL, d.items,
                    self.equip(Slot.HEAD, Observation.missing()))
        self.assertIsNone(gate.comparison_input)
        self.assertIsNotNone(gate.current)

    def test_character_switch_accepts_new_revision(self):
        gate = SnapshotGate()
        d = self.demo
        gate.accept(d.before, d.after, d.coverage, d.items, d.equipped)
        other = replace(self.stamp, revision=0, character="other")
        with self.assertRaises(InventoryError):
            gate.accept(other, other, d.coverage, d.items, d.equipped)
        self.assertIsNone(gate.current)
        gate.reset()
        gate.accept(other, other, d.coverage, d.items, d.equipped)
        self.assertEqual(gate.comparison_input.before.character, "other")
        gate.reset()
        self.assertIsNone(gate.current)

    def test_only_explicit_provenance(self):
        with self.assertRaises(InventoryError):
            CaptureStamp("live", "s", "c", 1)
        self.assertEqual(CaptureStamp(Source.MANUAL, "s", "c", 1).source, Source.MANUAL)

    def test_cli_demo_no_game_required(self):
        proc = subprocess.run([sys.executable, "onibi.py", "inventory-demo"],
                              capture_output=True, text=True, timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(result["status"], "synthetic-demo")
        self.assertEqual(result["inventory"]["source"], "synthetic")
        self.assertEqual(result["read_bytes"], 0)


if __name__ == "__main__":
    unittest.main()
