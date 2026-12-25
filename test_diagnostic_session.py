import json
import tempfile
from pathlib import Path
import unittest
from diagnostic_session import SessionError,SessionFiles,run_session,session_self_test

class SessionTests(unittest.TestCase):
    def test_actual_protocol(self):
        r=session_self_test("test")
        self.assertEqual(r["measurements"],2)
        self.assertTrue(r["malformed_request_rejected"])

    def test_existing_folder_and_output_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp)/"s";f=SessionFiles(d)
            f.publish("session.json",{"a":1})
            with self.assertRaises(FileExistsError):SessionFiles(d)
            with self.assertRaises(FileExistsError):f.publish("session.json",{"a":2})
            with self.assertRaises(SessionError):f.publish("../other",{})
            self.assertEqual(json.loads((d/"session.json").read_text()),{"a":1})

    def test_exact_request_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            f=SessionFiles(Path(tmp)/"s");p=f.path/"request-2.json"
            self.assertFalse(f.request(2))
            for bad in [{"session":f.token,"operation":"cmd","sequence":2},
                        {"session":f.token,"operation":"refresh","sequence":True},
                        {"session":f.token,"operation":"refresh","sequence":2,"path":"x"},
                        {"session":"wrong","operation":"refresh","sequence":2}]:
                p.write_text(json.dumps(bad))
                with self.assertRaises(SessionError):f.request(2)
            p.write_text('{"session":"'+f.token+'","operation":"refresh","sequence":2,"sequence":2}')
            with self.assertRaises(SessionError):f.request(2)
            p.write_text("x"*513)
            with self.assertRaises(SessionError):f.request(2)
            p.write_text(json.dumps({"session":f.token,"operation":"refresh","sequence":2}))
            self.assertTrue(f.request(2))

    def test_symlink_request_rejected_without_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            target=Path(tmp)/"outside";target.write_text("not a request")
            f=SessionFiles(Path(tmp)/"s")
            try:(f.path/"request-2.json").symlink_to(target)
            except OSError:self.skipTest("Symlink creation unavailable")
            with self.assertRaises(SessionError):f.request(2)

    def test_session_timeout_no_second_measurement(self):
        with tempfile.TemporaryDirectory() as tmp:
            clock=[0];calls=[]
            def measure():
                calls.append(clock[0])
                return {"status":"full-reference-observation","inventory":"unverified","live_layout_verified":False,
                        "name_pass":{"stop":"address-space-end"},"reference_pass":None}
            r=run_session(Path(tmp)/"s",measure,"test",now=lambda:clock[0],
                          sleep=lambda n:clock.__setitem__(0,clock[0]+n),report=lambda _:None)
            self.assertEqual(r,{"status":"session-expired","measurements":1})
            self.assertEqual(calls,[0])

    def test_interrupt_stops_without_more_reads(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls=[]
            def measure():
                calls.append(1)
                return {"status":"full-reference-observation","inventory":"unverified","live_layout_verified":False,
                        "name_pass":{"stop":"read-failed"},"reference_pass":None}
            r=run_session(Path(tmp)/"s",measure,"test",report=lambda _:None)
            self.assertEqual(r,{"status":"observation-interrupted","measurements":1})
            self.assertEqual(calls,[1])

    def test_ctrl_c(self):
        with tempfile.TemporaryDirectory() as tmp:
            def cancel():raise KeyboardInterrupt
            r=run_session(Path(tmp)/"s",cancel,"test",report=lambda _:None)
            self.assertEqual(r,{"status":"user-stopped","measurements":0})

    def test_locale_preset_fixed_and_report_type(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/"s";calls=[]
            def measure():
                calls.append(1)
                return {"status":"locale-key-observation","inventory":"unverified","live_layout_verified":False,
                        "name_pass":{"stop":"read-failed"},"reference_pass":None}
            r=run_session(root,measure,"test",measurement="locale-key-header",report=lambda _:None)
            self.assertEqual(r,{"status":"observation-interrupted","measurements":1})
            self.assertEqual(json.loads((root/"session.json").read_text())["measurement"],"locale-key-header")
            self.assertEqual(json.loads((root/"result-1.json").read_text())["status"],"locale-key-observation")
            with self.assertRaises(SessionError):
                run_session(Path(tmp)/"bad",measure,"test",measurement="arbitrary",report=lambda _:None)
            self.assertFalse((Path(tmp)/"bad").exists())
            result=run_session(Path(tmp)/"wrong",measure,"test",measurement="exact-name-reference",report=lambda _:None)
            self.assertEqual(result["measurements"],0)
