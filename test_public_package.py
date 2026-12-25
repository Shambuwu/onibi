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

    def test_notice_retry_transient_only(self):
        from prepare_public_package import fetch_notice
        from urllib.error import HTTPError
        from io import BytesIO
        url="https://raw.githubusercontent.com/example/license"
        calls=[];waits=[]
        class Response(BytesIO): pass
        def fetch(u,timeout):
            calls.append(u)
            if len(calls)<3:raise HTTPError(u,503,"temporary",None,None)
            obj=Response(b"license "*30);obj.url=url;return obj
        with TemporaryDirectory() as d:
            p=Path(d)/"license.txt"
            fetch_notice(url,p,open_url=fetch,sleep=waits.append)
            self.assertEqual(p.read_bytes(),b"license "*30)
            self.assertEqual(calls,[url]*3);self.assertEqual(waits,[2,4])

    def test_pinned_notice_verification(self):
        from prepare_public_package import verified_notice,NOTICE_DIR
        with TemporaryDirectory() as d:
            target=Path(d)/"license.rst"
            src=NOTICE_DIR/"CPython-3.12.10.rst"
            verified_notice(src,target,"341832873fd316a37927e79385093fbbfd40a467428480835fe435a80cadf4e5")
            self.assertEqual(target.read_bytes(),src.read_bytes())
            with self.assertRaises(ValueError):
                verified_notice(src,target,"0"*64)
