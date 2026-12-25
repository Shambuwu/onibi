from dataclasses import replace
from itertools import product
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

from gear_planner import plan_set, planner_demo
from gear_rules import Group, GroupKind, CheckState, check_configuration, group_counts, reduction_bounds, tier_estimate
from inventory import Coverage, InventoryError, Kind, Observation, Slot, Source, synthetic_demo
from manual_inventory import manual_template
from character_profile import profile_template

known = Observation.observed
missing = Observation.missing
target = Group(GroupKind.NAMED_SET, "example")


def make_snapshot(items, assignments):
    return replace(synthetic_demo(), items=tuple(items), equipped=tuple(
        (s, known(assignments.get(s))) for s in Slot))


def item(i, kind=Kind.MELEE, match=False, unknown=False, conflict=False):
    return replace(synthetic_demo().items[0], instance_id=f"item-{i}", kind=known(kind),
                   intrinsic_set_id=missing() if unknown else known("example" if match else None),
                   assigned_grace_id=known("example" if conflict else None))


class PlannerTests(unittest.TestCase):
    def setUp(self):
        self.a, self.b, self.c = item(0), item(1, match=True), item(2, match=True)
        self.snapshot = make_snapshot([self.a, self.b, self.c],
                                      {Slot.MELEE_1: self.a.instance_id, Slot.MELEE_2: self.b.instance_id})

    def test_one_swap_no_reuse(self):
        r = plan_set(self.snapshot, target, 2)
        self.assertEqual(r["candidate_tier"]["effective_pieces"][0], 2)
        self.assertEqual(r["changes"], [{"slot": "melee_1", "from": "item-0", "to": "item-2"}])
        self.assertTrue(r["search_complete"])
        self.assertEqual(r["full_legality"], "unknown")
        self.assertIsNone(r["recommendation"])
        self.assertTrue(all(r["candidate"][s.value] is None for s in Slot if s.kind != Kind.MELEE))

    def test_current_goal_met(self):
        r = plan_set(self.snapshot, target, 1)
        self.assertEqual(r["changes"], [])
        self.assertEqual(r["nodes"], 0)

    def test_no_fill_empty_slot(self):
        s = make_snapshot([self.a, self.b, self.c], {Slot.MELEE_1: self.a.instance_id})
        r = plan_set(s, target, 2)
        self.assertIsNone(r["candidate"]["melee_2"])
        self.assertEqual(r["candidate_tier"]["physical_pieces"], [1, 1])

    def test_distinct_copies_required(self):
        s = make_snapshot([self.a, self.b], {Slot.MELEE_1: self.a.instance_id, Slot.MELEE_2: self.b.instance_id})
        r = plan_set(s, target, 2)
        self.assertEqual(r["candidate_tier"]["physical_pieces"][0], 1)
        self.assertEqual(r["changes"], [])

    def test_unknown_not_scored(self):
        # Distinct untyped item.
        s = make_snapshot([self.a, item(1, unknown=True), replace(self.c, kind=missing())],
                          {Slot.MELEE_1: "item-0"})
        r = plan_set(s, target, 1)
        self.assertEqual(r["changes"], [])
        self.assertEqual(r["unknown_kind_excluded"], 1)
        self.assertEqual(r["unknown_membership_items"], 1)

    def test_conflicting_membership_is_unknown(self):
        s = make_snapshot([self.a, item(1, match=True, conflict=True)], {Slot.MELEE_1: "item-0"})
        r = plan_set(s, target, 1)
        self.assertEqual(r["candidate_tier"]["physical_pieces"][0], 0)
        self.assertEqual(r["unknown_membership_items"], 1)

    def test_reducer_not_equipped_cannot_help(self):
        r = plan_set(self.snapshot, target, 3, {"not-owned": known(True)})
        self.assertEqual(r["candidate_tier"]["effective_pieces"][0], 2)

    def test_reducer_can_be_targeted_within_existing_slots(self):
        s = make_snapshot([self.a, self.b, self.c, item(3, Kind.ACCESSORY), item(4, Kind.ACCESSORY)],
                          {Slot.MELEE_1: "item-1", Slot.ACCESSORY_1: "item-3"})
        r = plan_set(s, target, 2, {"item-4": known(True)})
        self.assertEqual(r["changes"][0]["to"], "item-4")
        self.assertEqual(r["candidate_tier"]["effective_pieces"][0], 2)

    def test_partial_withheld(self):
        r = plan_set(replace(self.snapshot, coverage=Coverage.PARTIAL), target, 2)
        self.assertEqual(r["status"], "withheld")
        self.assertIsNone(r["candidate"])

    def test_budget_and_determinism(self):
        a = plan_set(self.snapshot, target, 2, node_budget=1)
        self.assertEqual(a["status"], "budget-limited")
        self.assertEqual(a["nodes"], 1)
        self.assertFalse(a["search_complete"])
        reversed_snapshot = replace(self.snapshot, items=tuple(reversed(self.snapshot.items)))
        self.assertEqual(a, plan_set(reversed_snapshot, target, 2, node_budget=1))
        self.assertEqual(plan_set(self.snapshot, target, 2), plan_set(reversed_snapshot, target, 2))

    def test_invalid_budget_threshold_and_profile(self):
        for v in (0, -1, True, 50001):
            with self.assertRaises(InventoryError):
                plan_set(self.snapshot, target, 2, node_budget=v)
        with self.assertRaises(InventoryError):
            plan_set(self.snapshot, target, 0)
        manual_stamp = replace(self.snapshot.before, source=Source.MANUAL)
        profile = profile_template(replace(self.snapshot,before=manual_stamp,after=manual_stamp))
        stamp = replace(manual_stamp, revision=2)
        with self.assertRaises(InventoryError):
            plan_set(replace(self.snapshot,before=stamp,after=stamp), target, 2, profile=profile)

    def test_exhaustive_small_oracle(self):
        rng = random.Random(177)
        for trial in range(120):
            items = [item(i, Kind.MELEE if i < 4 else Kind.ACCESSORY,
                          match=rng.choice([True,False]), unknown=rng.randrange(5)==0)
                     for i in range(7)]
            current = {Slot.MELEE_1: "item-0", Slot.MELEE_2: "item-1", Slot.ACCESSORY_1: "item-4"}
            s = make_snapshot(items, current)
            req = rng.randint(1,5)
            conf = {i.instance_id: known(rng.randrange(4)==0) for i in items}
            expected = (-1,-999)
            for picks in product(range(4),range(4),range(4,7)):
                candidate = {slot:None for slot in Slot}
                candidate.update(dict(zip(current,(f"item-{i}" for i in picks))))
                structure = check_configuration(s,candidate)
                if structure.state != CheckState.COMPATIBLE:
                    continue
                tier = tier_estimate(group_counts(structure),target,req,reduction_bounds(structure, conf))
                score = (min(req,tier["effective_pieces"][0]),-sum(candidate[k]!=v for k,v in current.items()))
                expected = max(expected,score)
            result = plan_set(s,target,req,conf)
            self.assertTrue(result["search_complete"])
            self.assertEqual((min(req,result["candidate_tier"]["effective_pieces"][0]),-len(result["changes"])),
                             expected, f"trial {trial}")

    def test_demo_and_manual_cli(self):
        result = planner_demo()
        self.assertEqual(len(result["changes"]), 1)
        self.assertEqual(result["candidate_tier"]["effective_pieces"], [3,3])
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"manual.json"
            p.write_text(json.dumps(manual_template().to_dict()), encoding="utf-8")
            cmd = [sys.executable, str(Path(__file__).with_name("onibi.py")), "gear-plan",
                   str(p), "--set-kind", "named-set", "--set-id", "example", "--pieces", "2"]
            proc = subprocess.run(cmd,capture_output=True,text=True,check=True)
            data = json.loads(proc.stdout)
            self.assertEqual(data["plan"]["status"],"withheld")
            self.assertFalse(data["live_verified"])
            demo = subprocess.run([sys.executable, str(Path(__file__).with_name("onibi.py")), "planner-demo"],
                                  capture_output=True,text=True,check=True)
            self.assertEqual(json.loads(demo.stdout)["plan"]["candidate_tier"]["status"],"estimated-active")


if __name__ == "__main__":
    unittest.main()
