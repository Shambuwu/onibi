from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from gear_rules import (CheckState, Group, GroupKind, agility_estimate, analyze_gear,
                        check_configuration, gear_demo, group_counts, reduction_bounds,
                        tier_estimate)
from inventory import (Coverage, InventoryError, Kind, Observation, Slot, Source,
                       synthetic_demo)
from manual_inventory import manual_template

known = Observation.observed
missing = Observation.missing
named = Group(GroupKind.NAMED_SET, "example")
grace = Group(GroupKind.GRACE, "example")


class GearRulesTests(unittest.TestCase):
    def setUp(self):
        base = synthetic_demo()
        self.a = replace(base.items[0], intrinsic_set_id=known("example"), assigned_grace_id=known(None))
        self.b = replace(self.a, instance_id="other-weapon", intrinsic_set_id=known(None),
                         assigned_grace_id=known("example"))
        self.copy = replace(self.a, instance_id="copy-weapon")
        self.unknown = replace(self.a, instance_id="unknown-weapon", kind=missing())
        self.snapshot = replace(base, items=(self.a, self.b, self.copy, self.unknown))
        self.candidate = {slot: obs.value for slot, obs in base.equipped}
        self.candidate[Slot.MELEE_2] = self.b.instance_id

    def check(self, candidate=None, snapshot=None):
        return check_configuration(snapshot or self.snapshot, self.candidate if candidate is None else candidate)

    def test_correct_owned_instances(self):
        result = self.check()
        self.assertEqual(result.state, CheckState.COMPATIBLE)
        self.assertEqual(result.selected, (self.a, self.b))

    def test_identical_items_distinct_instances(self):
        self.candidate[Slot.MELEE_2] = self.copy.instance_id
        self.assertEqual(self.check().state, CheckState.COMPATIBLE)
        self.assertEqual(group_counts(self.check()).bounds(named), (2, 2))

    def test_reused_instance(self):
        self.candidate[Slot.MELEE_2] = self.a.instance_id
        self.assertEqual(self.check().issue, "instance_reused")

    def test_missing_owned_instance(self):
        self.candidate[Slot.MELEE_2] = "not-owned"
        self.assertEqual(self.check().issue, "instance_not_owned")

    def test_conflicting_slot(self):
        self.candidate[Slot.MELEE_2] = None
        self.candidate[Slot.HEAD] = self.b.instance_id
        self.assertEqual(self.check().issue, "incompatible_slot")

    def test_unknown_kind_not_illegal_or_compatible(self):
        self.candidate[Slot.MELEE_2] = self.unknown.instance_id
        self.assertEqual(self.check().state, CheckState.UNKNOWN)

    def test_requires_all_slots(self):
        del self.candidate[Slot.HEAD]
        self.assertEqual(self.check().issue, "all_slots_required")

    def test_invalid_key_type(self):
        self.candidate = {s.value: v for s, v in self.candidate.items()}
        self.assertEqual(self.check().issue, "invalid_slot")

    def test_partial_withholds_comparison(self):
        p = replace(self.snapshot, coverage=Coverage.PARTIAL)
        self.assertEqual(self.check(snapshot=p).state, CheckState.UNKNOWN)
        result = analyze_gear(p, self.candidate)
        self.assertIsNone(result["set_counts"])
        self.assertIsNone(result["recommendation"])

    def test_named_and_grace_with_same_id_are_distinct(self):
        counts = group_counts(self.check())
        self.assertEqual(counts.bounds(named), (1, 1))
        self.assertEqual(counts.bounds(grace), (1, 1))

    def test_double_set_and_grace_conflict_unresolved(self):
        conflicted = replace(self.b, intrinsic_set_id=known("example"))
        s = replace(self.snapshot, items=(self.a, conflicted, self.copy, self.unknown))
        c = group_counts(self.check(snapshot=s))
        self.assertEqual(c.bounds(named), (1, 2))
        self.assertEqual(c.bounds(grace), (0, 1))
        self.assertEqual(c.conflicting_pieces, 1)
        self.assertEqual(c.unknown_pieces, 1)

    def test_unknown_grace_not_assumed_absent(self):
        uncertain = replace(self.a, assigned_grace_id=missing())
        s = replace(self.snapshot, items=(uncertain, self.b, self.copy, self.unknown))
        counts = group_counts(self.check(snapshot=s))
        self.assertEqual(counts.bounds(named), (0, 1))
        self.assertEqual(counts.bounds(grace), (1, 2))

    def test_known_absent_not_unknown(self):
        neither = replace(self.a, intrinsic_set_id=known(None))
        s = replace(self.snapshot, items=(neither, self.b, self.copy, self.unknown))
        counts = group_counts(self.check(snapshot=s))
        self.assertEqual(counts.unknown_pieces, 0)
        self.assertEqual(counts.bounds(named), (0, 0))

    def test_unobserved_reducers_not_false(self):
        self.assertEqual(reduction_bounds(self.check(), {}), (0, 1))

    def test_double_reduction_never_stacks(self):
        self.assertEqual(reduction_bounds(self.check(), {self.a.instance_id:known(True),
                                                        self.b.instance_id:known(True)}), (1, 1))

    def test_unequipped_reducer_not_applied(self):
        self.assertEqual(reduction_bounds(self.check(), {self.a.instance_id:known(False),
            self.b.instance_id:known(False), self.copy.instance_id:known(True)}), (0, 0))

    def test_reducer_not_inferred_from_name_or_effect_text(self):
        item = replace(self.a, name=known("Yasakani-like fictional item"),
                       effects=known(("Set Bonus Requirements Reduced -1",)))
        s = replace(self.snapshot, items=(item, self.b, self.copy, self.unknown))
        self.assertEqual(reduction_bounds(self.check(snapshot=s), {}), (0, 1))

    def test_tier_bounds_known_reducer(self):
        counts = group_counts(self.check())
        r = tier_estimate(counts, named, 2, (1, 1))
        self.assertEqual(r["status"], "estimated-active")
        self.assertEqual(r["effective_pieces"], [2, 2])

    def test_tier_bounds_unknown_reducer(self):
        counts = group_counts(self.check())
        self.assertEqual(tier_estimate(counts, named, 2, (0, 1))["status"], "unknown")
        self.assertEqual(tier_estimate(counts, named, 3, (0, 1))["status"], "estimated-inactive")

    def test_no_physical_pieces_no_tier(self):
        counts = group_counts(self.check())
        r = tier_estimate(counts, Group(GroupKind.GRACE, "unowned"), 1, (1, 1))
        self.assertEqual(r["status"], "estimated-inactive")
        self.assertEqual(r["effective_pieces"], [0, 0])

    def test_invalid_reducer_observation(self):
        with self.assertRaises(InventoryError):
            reduction_bounds(self.check(), {self.a.instance_id:known(1)})

    def test_invalid_threshold(self):
        counts = group_counts(self.check())
        for n in (False, 0, -1):
            with self.assertRaises(InventoryError):
                tier_estimate(counts, named, n, (0, 0))
        with self.assertRaises(InventoryError):
            tier_estimate(counts, named, 2, (2, 2))

    def test_agility_boundaries_exact(self):
        for total, expected in ((19999,"AA"), (20000,"AA"), (20001,"A"),
                                (29999,"A"), (30000,"A"), (30001,"B"),
                                (69999,"B"), (70000,"B"), (70001,"C"),
                                (99999,"C"), (100000,"C"), (100001,"D")):
            with self.subTest(total=total):
                self.assertEqual(agility_estimate(known(total), known(100000), known(True))["grade"], expected)

    def test_unknown_ultimate_does_not_assume_aa_or_a(self):
        low = agility_estimate(known(20000), known(100000), missing())
        self.assertIsNone(low["grade"])
        self.assertEqual(low["possible_grades"], ["AA", "A"])
        self.assertEqual(agility_estimate(known(20000), known(100000), known(False))["grade"], "A")
        self.assertEqual(agility_estimate(known(70000), known(100000), missing())["grade"], "B")

    def test_weight_unknown_or_invalid(self):
        self.assertIsNone(agility_estimate(missing(), known(100), known(True))["grade"])
        self.assertIsNone(agility_estimate(known(20), missing(), known(True))["grade"])
        for total, cap in ((-1, 1), (10, 0), (True, 1)):
            with self.assertRaises(InventoryError):
                agility_estimate(known(total), known(cap), known(False))

    def test_no_full_legality_or_score_claim(self):
        r = analyze_gear(self.snapshot, self.candidate)
        self.assertEqual(r["slot_check"], "slot-compatible")
        self.assertEqual(r["full_legality"], "unknown")
        self.assertIsNone(r["recommendation"])
        self.assertIsNone(r["agility"]["grade"])

    def test_synthetic_demo(self):
        d = gear_demo()
        self.assertEqual(d["source"], "synthetic")
        self.assertEqual(d["tiers"][0]["status"], "estimated-active")
        self.assertIsNone(d["tiers"][0]["evidence"]["verified_game_build"])
        self.assertEqual(d["agility"]["grade"], "B")

    def test_cli_gear_demo(self):
        proc = subprocess.run([sys.executable, "onibi.py", "gear-demo"], capture_output=True, text=True, timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        d = json.loads(proc.stdout)
        self.assertEqual(d["status"], "synthetic-gear-demo")
        self.assertFalse(d["live_verified"])
        self.assertEqual(d["read_bytes"], 0)

    def test_cli_manual_partial_and_complete(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "manual.json"
            cmd = [sys.executable, "onibi.py", "gear-check", str(p)]
            p.write_text(json.dumps(manual_template().to_dict()), encoding="utf-8")
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            r = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(r["gear"]["slot_check"], "unknown")
            self.assertFalse(r["live_verified"])
            self.assertIsNone(r["gear"]["set_counts"])
            base = self.snapshot
            stamp = replace(base.before, source=Source.MANUAL)
            complete = replace(base, before=stamp, after=stamp)
            p.write_text(json.dumps(complete.to_dict()), encoding="utf-8")
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            r = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(r["gear"]["slot_check"], "slot-compatible")
            self.assertEqual(r["gear"]["source"], "manual")
            self.assertIsNone(r["gear"]["recommendation"])


if __name__ == "__main__":
    unittest.main()
