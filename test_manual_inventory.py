from dataclasses import replace
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from inventory import (InventoryError, Observation, Source, synthetic_demo)
from manual_inventory import (MAX_INPUT_BYTES, manual_template, parse_manual_bytes,
                              parse_manual_object, read_manual_file)


class ManualInventoryTests(unittest.TestCase):
    def setUp(self):
        fixture = synthetic_demo()
        stamp = replace(fixture.before, source=Source.MANUAL)
        item = replace(fixture.items[0], locked=Observation.observed(False))
        self.snapshot = replace(fixture, before=stamp, after=stamp, items=(item,))
        self.document = self.snapshot.to_dict()

    def parse(self, document):
        return parse_manual_bytes(json.dumps(document).encode("utf-8"))

    def test_roundtrip(self):
        self.assertEqual(self.parse(self.document), self.snapshot)
        self.assertEqual(self.parse(self.document).to_dict(), self.document)
        self.assertEqual(self.parse(self.document).items[0].locked.value, False)

    def test_template_is_partial_and_manual(self):
        d = manual_template().to_dict()
        self.assertFalse(d["ready_for_comparison"])
        self.assertEqual(d["source"], "manual")
        self.assertEqual(self.parse(d), manual_template())
        self.assertEqual(len(d["equipped"]), 11)

    def test_old_schema_lock_unknown(self):
        del self.document["items"][0]["locked"]
        snap = self.parse(self.document)
        self.assertFalse(snap.items[0].locked.known)

    def test_invalid_lock_value(self):
        for v in (0, 1, None, "false"):
            d = copy.deepcopy(self.document)
            d["items"][0]["locked"] = {"state":"observed", "value":v}
            with self.subTest(v=v), self.assertRaises(InventoryError):
                self.parse(d)

    def test_locked_true_preserved(self):
        self.document["items"][0]["locked"]["value"] = True
        self.assertTrue(self.parse(self.document).items[0].locked.value)

    def test_unknown_lock_guess_rejected(self):
        self.document["items"][0]["locked"] = {"state":"missing","value":False}
        with self.assertRaises(InventoryError):
            self.parse(self.document)

    def test_no_live_or_synthetic_import(self):
        for source in ("live", "verified-live", "synthetic", None):
            self.document["source"] = source
            with self.subTest(source=source), self.assertRaises(InventoryError):
                self.parse(self.document)

    def test_schema_version_strict(self):
        for version in (True, 1.0, "1", 2, None):
            self.document["schema_version"] = version
            with self.subTest(version=version), self.assertRaises(InventoryError):
                self.parse(self.document)

    def test_reject_unknown_fields(self):
        self.document["unrecognized"] = 1
        with self.assertRaises(InventoryError):
            self.parse(self.document)

    def test_reject_unknown_item_field(self):
        self.document["items"][0]["secret"] = "unmapped"
        with self.assertRaises(InventoryError):
            self.parse(self.document)

    def test_no_implicit_unknown_slot(self):
        del self.document["equipped"]["head"]
        with self.assertRaises(InventoryError):
            self.parse(self.document)

    def test_reject_wrong_slot_type(self):
        self.document["equipped"]["head"]["value"] = "fixture-sword-a"
        self.document["equipped"]["melee_1"]["value"] = None
        with self.assertRaises(InventoryError):
            self.parse(self.document)

    def test_reject_duplicate_nested_keys(self):
        for data in (b'{"source":"manual","source":"live"}',
                     b'{"a":{"state":"missing","state":"observed","value":1}}'):
            with self.assertRaises(InventoryError):
                parse_manual_bytes(data)

    def test_reject_nonfinite_and_non_utf8(self):
        for data in (b'{"revision":NaN}', b'{"revision":Infinity}', b'\xff\xfe'):
            with self.assertRaises(InventoryError):
                parse_manual_bytes(data)

    def test_reject_deep_and_oversized_input(self):
        with self.assertRaises(InventoryError):
            parse_manual_bytes(b'[' * 5000 + b']' * 5000)
        with self.assertRaises(InventoryError):
            parse_manual_bytes(b' ' * (MAX_INPUT_BYTES + 1))

    def test_no_fake_comparison_readiness(self):
        self.document["ready_for_comparison"] = False
        with self.assertRaises(InventoryError):
            self.parse(self.document)
        del self.document["ready_for_comparison"]
        self.assertTrue(self.parse(self.document).ready_for_comparison)

    def test_reject_unknown_effect_guess(self):
        self.document["items"][0]["effects"] = {"state":"missing", "value":[]}
        with self.assertRaises(InventoryError):
            self.parse(self.document)

    def test_reject_invalid_effect_array(self):
        self.document["items"][0]["effects"]["value"] = "not a list"
        with self.assertRaises(InventoryError):
            self.parse(self.document)

    def test_file_bom_and_unavailable_path(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            p = base / "manual.json"
            p.write_bytes(b'\xef\xbb\xbf' + json.dumps(self.document).encode("utf-8"))
            self.assertEqual(read_manual_file(p), self.snapshot)
            for path in (base / "missing", base):
                with self.assertRaises(InventoryError) as err:
                    read_manual_file(path)
                self.assertNotIn(str(path), str(err.exception))

    def test_oversized_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "large.json"
            with p.open("wb") as file:
                file.truncate(MAX_INPUT_BYTES + 1)
            with self.assertRaises(InventoryError):
                read_manual_file(p)

    def test_changed_during_read_rejected(self):
        import os
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "manual.json"
            p.write_bytes(json.dumps(self.document).encode("utf-8"))
            before = p.stat()
            changed = SimpleNamespace(st_ino=before.st_ino, st_dev=before.st_dev,
                                      st_size=before.st_size, st_mtime_ns=before.st_mtime_ns + 1)
            with patch("manual_inventory.os.fstat", side_effect=[before, changed]):
                with self.assertRaisesRegex(InventoryError, "changed"):
                    read_manual_file(p)

    def test_cli_template_and_import(self):
        tmpl = subprocess.run([sys.executable, "onibi.py", "inventory-template"],
                              capture_output=True, text=True, timeout=10)
        self.assertEqual(tmpl.returncode, 0, tmpl.stderr)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "manual.json"
            p.write_text(tmpl.stdout, encoding="utf-8")
            cmd = [sys.executable, "onibi.py", "inventory-import", str(p)]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            actual = json.loads(proc.stdout)
            self.assertEqual(actual["status"], "manual-import")
            self.assertFalse(actual["live_verified"])
            self.assertEqual(actual["read_bytes"], 0)
            self.assertEqual(actual["inventory"], json.loads(tmpl.stdout))
            p.write_bytes(b'{"source":"live"}')
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(json.loads(proc.stdout)["status"], "invalid-manual-input")
            self.assertNotIn(str(p), proc.stdout)


if __name__ == "__main__":
    unittest.main()
