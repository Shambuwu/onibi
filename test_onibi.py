import contextlib
import hashlib
import os
import shutil
import tempfile
from pathlib import Path
import json
import subprocess
import sys
import unittest
import onibi


class Backend:
    def __init__(self, names, actual="nioh2.exe"):
        self.names = names
        self.actual = actual
        self.opened = []
        self.closed = []
    def processes(self):
        return self.names
    @contextlib.contextmanager
    def open(self, pid):
        self.opened.append(pid)
        try:
            yield pid
        finally:
            self.closed.append(pid)
    def image_name(self, handle):
        return self.actual
    def read_exact(self, *args):
        raise AssertionError("Game preflight must not read unknown game bytes")


class PreflightTests(unittest.TestCase):
    def test_selects_exact_executable_and_closes(self):
        b = Backend([(5, "notnioh2.exe"), (6, "NIOH2.EXE"), (7, "nioh2.exe.bak")])
        self.assertEqual(onibi.probe_game(b), {"status":"access-ready", "game":"nioh2.exe", "inventory":"unverified", "read_bytes":0})
        self.assertEqual(b.opened, [6])
        self.assertEqual(b.closed, [6])
    def test_no_game(self):
        b = Backend([(5,"nioh2-launcher.exe")])
        with self.assertRaises(onibi.ProbeError): onibi.probe_game(b)
        self.assertEqual(b.opened, [])
    def test_ambiguous_game(self):
        b = Backend([(1,"nioh2.exe"), (2,"nioh2.exe")])
        with self.assertRaises(onibi.ProbeError): onibi.probe_game(b)
        self.assertEqual(b.opened, [])
    def test_raced_target(self):
        b = Backend([(3,"nioh2.exe")], actual="not-the-game.exe")
        with self.assertRaises(onibi.ProbeError): onibi.probe_game(b)
        self.assertEqual(b.closed, [3])
    def test_bounds(self):
        onibi.check_read(1,1)
        onibi.check_read(1,onibi.MAX_READ)
        for address, count in [(0,1),(-1,1),(1,0),(1,4097),(2**64-1,2),(True,1)]:
            with self.subTest(address=address,count=count), self.assertRaises(onibi.ProbeError):
                onibi.check_read(address,count)
    def test_build_fingerprint(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "nioh2.exe"
            data = b"synthetic-executable-fixture"
            path.write_bytes(data)
            result = onibi.fingerprint_file(path)
            self.assertEqual(result, {"executable_size": len(data), "executable_sha256": hashlib.sha256(data).hexdigest()})
            self.assertNotIn(str(path), json.dumps(result))
            with self.assertRaises(onibi.ProbeError):
                onibi.fingerprint_file(path.with_name("other.exe"))
    def test_probe_fingerprint_checks_identity(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "nioh2.exe"
            data = b"synthetic-image"
            path.write_bytes(data)
            b = Backend([(8, "nioh2.exe")])
            b.image_path = lambda handle: str(path)
            result = onibi.probe_game(b, True)
            self.assertEqual(result["build"]["executable_sha256"], hashlib.sha256(data).hexdigest())
            self.assertEqual(result["read_bytes"], 0)
            self.assertEqual(b.closed, [8])
            self.assertNotIn(str(path), json.dumps(result))
    def test_probe_fingerprint_rejects_changed_path(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "nioh2.exe"
            path.write_bytes(b"synthetic")
            b = Backend([(8, "nioh2.exe")])
            values = iter([str(path), str(path.with_name("another.exe"))])
            b.image_path = lambda handle: next(values)
            with self.assertRaises(onibi.ProbeError):
                onibi.probe_game(b, True)
            self.assertEqual(b.closed, [8])
    @unittest.skipUnless(sys.platform == "win32" and os.environ.get("ONIBI_PACKAGED_EXE"), "Packaged Windows fixture only")
    def test_packaged_build_identity(self):
        # Only CI supplies this opt-in path. Never overwrite an existing executable.
        exe = Path(os.environ["ONIBI_PACKAGED_EXE"]).resolve()
        target = exe.with_name("nioh2.exe")
        self.assertFalse(target.exists())
        child = None
        try:
            shutil.copyfile(exe, target)
            child = subprocess.Popen([str(target), "_fixture"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            self.assertEqual(json.loads(child.stdout.readline())["length"], len(onibi.FIXTURE))
            proc = subprocess.run([str(exe), "probe", "--fingerprint"], capture_output=True, text=True, timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            result = json.loads(proc.stdout)
            self.assertEqual(result["build"], {"executable_size": target.stat().st_size,
                "executable_sha256": hashlib.sha256(target.read_bytes()).hexdigest()})
            self.assertEqual(result["read_bytes"], 0)
            self.assertEqual(result["inventory"], "unverified")
            self.assertNotIn(str(target), proc.stdout)
        finally:
            if child is not None:
                child.stdin.close()
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
                child.stdout.close()
            target.unlink(missing_ok=True)
    def test_empty_fingerprint_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "nioh2.exe"
            path.write_bytes(b"")
            with self.assertRaises(onibi.ProbeError): onibi.fingerprint_file(path)
    def test_access_mask(self):
        self.assertEqual(onibi.ACCESS, 0x1010)
    @unittest.skipUnless(sys.platform == "win32", "Windows native API only")
    def test_cross_process_fixture(self):
        self.assertEqual(onibi.self_test(onibi.WinReadOnly())["status"], "pass")
    @unittest.skipUnless(sys.platform != "win32", "Non-Windows error path")
    def test_non_windows_fails_closed(self):
        proc = subprocess.run([sys.executable,"onibi.py","probe"], capture_output=True,text=True)
        self.assertEqual(proc.returncode,2)
        self.assertEqual(json.loads(proc.stdout)["status"],"unavailable")

if __name__ == "__main__":
    unittest.main()
