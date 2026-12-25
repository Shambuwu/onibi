from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from prepare_public_package import prune_and_check, system_runtime

class PackageTests(unittest.TestCase):
    def test_runtime_pruning_and_allowed_binary(self):
        with TemporaryDirectory() as d:
            root=Path(d)
            for name in ("Onibi.exe","python312.dll","VCRUNTIME140.dll","ucrtbase.dll","api-ms-win-crt-runtime-l1-1-0.dll","dashboard.html"):
                (root/name).write_bytes(b"fixture")
            prune_and_check(root)
            self.assertEqual({p.name for p in root.iterdir()},{"Onibi.exe","python312.dll","dashboard.html"})
    def test_unknown_binary_rejected(self):
        with TemporaryDirectory() as d:
            root=Path(d);(root/"Onibi.exe").touch();(root/"unknown.dll").touch()
            with self.assertRaises(ValueError): prune_and_check(root)
    def test_runtime_patterns_not_generic(self):
        self.assertTrue(system_runtime("MSVCP140.dll"))
        self.assertFalse(system_runtime("libcrypto-3.dll"))
        self.assertFalse(system_runtime("api-ms-win-data.txt"))
