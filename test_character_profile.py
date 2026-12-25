import copy
from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from character_profile import (CharacterProfile, item_effect_check, parse_manual_profile,
                               parse_manual_profile_bytes, profile_template, synthetic_profile_demo)
from gear_rules import analyze_gear
from inventory import (Attribute, Coverage, InventoryError, Observation, ObservationState,
                       Source, StatRequirement)
from manual_inventory import manual_template, parse_manual_object

known = Observation.observed
missing = Observation.missing


class CharacterProfileTests(unittest.TestCase):
    def setUp(self):
        self.snapshot, self.profile = synthetic_profile_demo()
        self.item = self.snapshot.items[0]

    def _manual_pair(self):
        stamp = replace(self.snapshot.before, source=Source.MANUAL)
        return replace(self.snapshot, before=stamp, after=stamp), replace(self.profile, stamp=stamp)

    def test_explicit_eight_stats(self):
        d = self.profile.to_dict()
        self.assertEqual(len(d["attributes"]), 8)
        self.assertEqual(d["attributes"]["constitution"], {"state":"observed", "value":10})
        self.assertEqual(d["attributes"]["magic"], {"state":"missing", "value":None})

    def test_unknown_not_assumed_zero(self):
        stat = StatRequirement(Attribute.MAGIC, 0)
        item = replace(self.item, effect_requirements=known((stat,)))
        s = replace(self.snapshot, items=(item,))
        result = item_effect_check(s, item, self.profile)
        self.assertEqual(result["status"], "unknown")
        self.assertIsNone(result["requirements"][0]["points_short"])

    def test_below_and_met(self):
        result = item_effect_check(self.snapshot, self.item, self.profile)
        self.assertEqual(result["status"], "below-minimum")
        self.assertEqual([r["status"] for r in result["requirements"]], ["met", "below-minimum"])
        self.assertEqual(result["requirements"][1]["points_short"], 4)
        self.assertIsNone(result["can_equip"])
        self.assertIsNone(result["effects_active"])

    def test_equality_meets_minimum(self):
        p = replace(self.profile, attributes=tuple(
            (a, known(12) if a == Attribute.SKILL else o) for a, o in self.profile.attributes))
        self.assertEqual(item_effect_check(self.snapshot, self.item, p)["status"], "met")

    def test_known_below_with_unknown_is_below(self):
        item = replace(self.item, effect_requirements=known((
            StatRequirement(Attribute.SKILL, 12), StatRequirement(Attribute.MAGIC, 5))))
        r = item_effect_check(replace(self.snapshot, items=(item,)), item, self.profile)
        self.assertEqual(r["status"], "below-minimum")
        self.assertEqual(r["requirements"][1]["status"], "unknown")

    def test_missing_and_empty_requirements_distinct(self):
        for obs, expected in ((missing(), "unknown"), (known(()), "met"),
                              (Observation(ObservationState.INCONSISTENT), "unknown")):
            item = replace(self.item, effect_requirements=obs)
            r = item_effect_check(replace(self.snapshot, items=(item,)), item, self.profile)
            self.assertEqual(r["status"], expected)
            self.assertIsNone(r["effects_active"])

    def test_no_inferred_requirements_from_text(self):
        item = replace(self.item, effect_requirements=missing(),
                       effects=known(("Requires 150 Magic",)))
        self.assertEqual(item_effect_check(replace(self.snapshot, items=(item,)), item, self.profile)["status"], "unknown")

    def test_invalid_stat_types(self):
        for v in (True, -1, 1.5, None, "8"):
            with self.subTest(v=v), self.assertRaises(InventoryError):
                replace(self.profile, attributes=tuple((a, known(v) if a == Attribute.SKILL else o)
                                                        for a, o in self.profile.attributes))

    def test_no_invented_cap(self):
        p = replace(self.profile, attributes=tuple((a, known(1000) if a == Attribute.SKILL else o)
                                                    for a, o in self.profile.attributes))
        self.assertEqual(item_effect_check(self.snapshot, self.item, p)["status"], "met")

    def test_duplicate_or_missing_stat(self):
        with self.assertRaises(InventoryError):
            replace(self.profile, attributes=self.profile.attributes[1:])
        with self.assertRaises(InventoryError):
            replace(self.profile, attributes=self.profile.attributes + self.profile.attributes[:1])

    def test_invalid_requirement_values(self):
        for v in (False, -1, None, 1.5):
            with self.assertRaises(InventoryError):
                StatRequirement(Attribute.SKILL, v)
        with self.assertRaises(InventoryError):
            StatRequirement("skill", 10)

    def test_duplicate_requirement(self):
        r = StatRequirement(Attribute.SKILL, 10)
        with self.assertRaises(InventoryError):
            replace(self.item, effect_requirements=known((r, r)))

    def test_old_v1_requirements_normalize_missing(self):
        s, _ = self._manual_pair()
        d = s.to_dict()
        del d["items"][0]["effect_requirements"]
        self.assertFalse(parse_manual_object(d).items[0].effect_requirements.known)

    def test_inventory_requirements_roundtrip(self):
        s, _ = self._manual_pair()
        self.assertEqual(parse_manual_object(json.loads(json.dumps(s.to_dict()))), s)

    def test_invalid_requirement_document(self):
        s, _ = self._manual_pair()
        for value in (None, {}, [{"attribute":"luck", "minimum":10}],
                      [{"attribute":"skill", "minimum":True}],
                      [{"attribute":"skill", "minimum":2, "extra":True}]):
            d = copy.deepcopy(s.to_dict())
            d["items"][0]["effect_requirements"] = {"state":"observed", "value":value}
            with self.assertRaises(InventoryError):
                parse_manual_object(d)

    def test_profile_binding_exact(self):
        for delta in ({"source":Source.MANUAL}, {"session":"another"}, {"character":"another"},
                      {"revision":self.profile.stamp.revision + 1}, {"build_sha256":"a"*64}):
            p = replace(self.profile, stamp=replace(self.profile.stamp, **delta))
            with self.subTest(delta=delta), self.assertRaisesRegex(InventoryError, "does not match"):
                analyze_gear(self.snapshot, profile=p)
            with self.assertRaises(InventoryError):
                item_effect_check(self.snapshot, self.item, p)

    def test_unowned_or_partial_item_check_rejected(self):
        with self.assertRaises(InventoryError):
            item_effect_check(self.snapshot, replace(self.item, instance_id="other"), self.profile)
        partial = replace(self.snapshot, coverage=Coverage.PARTIAL)
        self.assertIsNone(analyze_gear(partial, profile=self.profile)["effect_requirements"])
        with self.assertRaises(InventoryError):
            item_effect_check(partial, self.item, self.profile)

    def test_manual_profile_roundtrip(self):
        _, p = self._manual_pair()
        self.assertEqual(parse_manual_profile_bytes(json.dumps(p.to_dict()).encode()), p)

    def test_reject_profile_source_and_version(self):
        _, p = self._manual_pair()
        for key, values in (("source", ["live", "synthetic"]), ("profile_schema_version", [True, 1.0, 2])):
            for value in values:
                d = p.to_dict()
                d[key] = value
                with self.assertRaises(InventoryError):
                    parse_manual_profile(d)

    def test_reject_extra_missing_or_duplicate_keys(self):
        _, p = self._manual_pair()
        d = p.to_dict()
        del d["attributes"]["magic"]
        with self.assertRaises(InventoryError):
            parse_manual_profile(d)
        d = p.to_dict()
        d["attributes"]["luck"] = {"state":"missing", "value":None}
        with self.assertRaises(InventoryError):
            parse_manual_profile(d)
        with self.assertRaises(InventoryError):
            parse_manual_profile_bytes(b'{"source":"manual","source":"live"}')

    def test_template_manual_only_matches_identity(self):
        s, _ = self._manual_pair()
        p = profile_template(s)
        self.assertEqual(p.stamp, s.before)
        self.assertTrue(all(not o.known for _,o in p.attributes))
        with self.assertRaises(InventoryError):
            profile_template(self.snapshot)

    def test_no_profile_no_assumed_stats(self):
        r = analyze_gear(self.snapshot)
        self.assertEqual(r["profile_status"], "missing")
        self.assertIsNone(r["effect_requirements"])
        self.assertEqual(r["full_legality"], "unknown")

    def test_cli_character_demo(self):
        proc = subprocess.run([sys.executable, "onibi.py", "character-demo"],
                              capture_output=True, text=True, timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        d = json.loads(proc.stdout)
        self.assertEqual(d["status"], "synthetic-character-demo")
        self.assertEqual(d["gear"]["effect_requirements"][0]["status"], "below-minimum")
        self.assertFalse(d["live_verified"])
        self.assertEqual(d["read_bytes"], 0)

    def test_cli_profile_template_and_check(self):
        with tempfile.TemporaryDirectory() as d:
            s, p = self._manual_pair()
            invpath, profilepath = Path(d)/"inventory.json", Path(d)/"profile.json"
            invpath.write_text(json.dumps(s.to_dict()), encoding="utf-8")
            cmd = [sys.executable, "onibi.py"]
            template = subprocess.run(cmd + ["character-template", str(invpath)], capture_output=True, text=True, timeout=10)
            self.assertEqual(template.returncode, 0, template.stderr)
            self.assertEqual(parse_manual_profile(json.loads(template.stdout)), profile_template(s))
            profilepath.write_text(json.dumps(p.to_dict()), encoding="utf-8")
            check = cmd + ["gear-check", str(invpath), "--profile", str(profilepath)]
            proc = subprocess.run(check, capture_output=True, text=True, timeout=10)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            gear = json.loads(proc.stdout)["gear"]
            self.assertEqual(gear["profile_status"], "matched")
            self.assertEqual(gear["effect_requirements"][0]["status"], "below-minimum")
            profilepath.write_text(json.dumps(replace(p, stamp=replace(p.stamp, revision=999)).to_dict()),
                                   encoding="utf-8")
            proc = subprocess.run(check, capture_output=True, text=True, timeout=10)
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["status"], "invalid-manual-input")
            self.assertNotIn(str(profilepath), proc.stdout)


if __name__ == "__main__":
    unittest.main()
