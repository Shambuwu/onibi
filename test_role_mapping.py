import copy
import json
import unittest

from inventory import InventoryError
from role_mapping import audit, audit_bytes, template


class RoleMappingTests(unittest.TestCase):
    def setUp(self):
        self.context = dict(preview_version='0.1.57', build_sha256='a'*64, language='nl-NL',
                            report_sequence=1, capture_revision=1,
                            report_sha256='c'*64, capture_sha256='d'*64)
        self.doc = template(**self.context)
        self.rows = self.doc['confirmations']
        self.original = copy.deepcopy(self.doc)
        for role, target, text in [('waist', 'feet', 'Category A'), ('legs', 'legs', 'Category B')]:
            self.rows[role].update(target=target, visible_category=text, confirmed=True)

    def reject(self, doc):
        with self.assertRaises(InventoryError):
            audit(doc, **self.context)

    def test_no_default_or_inferred_confirmation(self):
        for role, row in self.original['confirmations'].items():
            self.assertEqual(row, dict(target=None, visible_category=None, confirmed=False))
            one = copy.deepcopy(self.doc)
            one['confirmations'][role] = row
            self.reject(one)
            del one['confirmations'][role]
            self.reject(one)
        self.reject(self.original)

    def test_both_permutations_preserve_inputs(self):
        for first, second in [('feet', 'legs'), ('legs', 'feet')]:
            self.rows['waist']['target'], self.rows['legs']['target'] = first, second
            before = copy.deepcopy(self.doc)
            report = audit(self.doc, **self.context)
            self.assertEqual(report['labels'], {'waist':first, 'legs':second})
            self.assertFalse(report['inventory_modified'])
            self.assertFalse(report['live_verified'])
            self.assertEqual(report, audit_bytes(json.dumps(self.doc).encode(), **self.context))
            self.assertEqual(self.doc, before)
            self.assertNotIn('confirmations', report['binding'])

    def test_explicit_supported_version_binding(self):
        for version in ('0.1.57','0.1.58','0.1.59','0.1.60','0.1.61','0.1.62','0.1.63','0.1.64','0.1.65','0.1.66','0.1.67','0.1.68','0.1.69','0.1.70','0.1.71','0.1.72','0.1.73','0.1.74','0.1.75','0.1.76','0.1.77','0.1.78','0.1.79','0.1.80','0.1.81','0.1.82','0.1.83','0.1.84','0.1.85','0.1.86'):
            context=dict(self.context,preview_version=version)
            document=template(**context)
            for role,row in self.rows.items():
                document['confirmations'][role].update(row)
            self.assertEqual(audit(document,**context)['binding']['preview_version'],version)
            if version!='0.1.57':
                with self.assertRaises(InventoryError):
                    audit(document,**self.context)

    def test_conflicting_or_mistyped_rows(self):
        for field, values in [('confirmed', [False, 1, 'true', None]),
                              ('visible_category', [' category   a ', '', ' ', 'a\n', 'x'*81, None, []]),
                              ('target', ['feet', 'waist', None, [], 1])]:
            for value in values:
                with self.subTest(field=field, value=value):
                    doc = copy.deepcopy(self.doc)
                    doc['confirmations']['legs'][field] = value
                    self.reject(doc)

    def test_context_must_match_exactly(self):
        for key, value in self.doc.items():
            if key == 'confirmations':
                continue
            if isinstance(value, list):
                variants = [value[:-1], value[::-1], value+[value[0]]]
            elif isinstance(value, int):
                variants = [True, 1.0, 2]
            else:
                variants = [None, 'b'*64, 'en-US', '0.1.58']
            for other in variants:
                with self.subTest(key=key, value=other):
                    self.reject({**self.doc, key:other})

    def test_independent_context_cannot_be_replaced_by_document(self):
        for key, other in [('preview_version','0.1.58'), ('language','en-US'),
                           ('capture_revision',2), ('report_sequence',2), ('build_sha256','b'*64),
                           ('report_sha256','e'*64), ('capture_sha256','e'*64),
                           ('language',''), ('build_sha256',None), ('report_sequence',True),
                           ('capture_revision',1.0)]:
            with self.assertRaises(InventoryError):
                audit(self.doc, **{**self.context, key:other})

    def test_reject_promotion_and_extra_fields(self):
        for path in [(), ('confirmations',), ('confirmations','legs')]:
            doc = copy.deepcopy(self.doc)
            node = doc
            for key in path:
                node = node[key]
            node['instance_id'] = 'fictional'
            self.reject(doc)

    def test_duplicate_keys_and_oversize(self):
        raw = json.dumps(self.doc).encode()
        for bad in [raw.replace(b'"confirmed": true', b'"confirmed": false,"confirmed": true'),
                    raw + b' '*8192, raw.decode(), b'[]']:
            with self.assertRaises(InventoryError):
                audit_bytes(bad, **self.context)


class RoleMappingFileTests(unittest.TestCase):
    def setUp(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from dataclasses import replace
        from inventory import Source, synthetic_demo
        from diagnostic_session import SessionFiles, MAX_RUNS
        from test_equipment_view import ProducerEvidenceTests
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base=Path(self.temp.name)
        self.files=SessionFiles(base/"report")
        self.identity=dict(version="0.1.61",session=self.files.token)
        self.files.publish("session.json",dict(self.identity,measurement="equipment-preview-header",
                            max_runs=MAX_RUNS,offline_user_confirmed=True,inventory="unverified"))
        data=ProducerEvidenceTests().reports()[0]
        self.report=dict(data,**self.identity,sequence=1,game="nioh2.exe",
                         build=dict(executable_sha256="a"*64,executable_size=1))
        self.files.publish("result-1.json",self.report)
        self.capture=base/"capture.json"
        s=synthetic_demo()
        stamp=replace(s.before,source=Source.MANUAL,build_sha256="a"*64)
        self.doc=replace(s,before=stamp,after=stamp).to_dict()
        self.capture.write_text(json.dumps(self.doc),encoding="utf-8")
        self.mapping=base/"mapping.json"

    def close(self):
        self.files.publish("closed.json",dict(self.identity,measurements=1))

    def context(self,**kwargs):
        from role_mapping import context_from_files
        return context_from_files(self.files.path,self.capture,
                                  **dict(preview_language="nl-NL",capture_language="nl-NL",**kwargs))

    def confirmed(self):
        doc=template(**self.context())
        doc["confirmations"]["waist"].update(target="legs",visible_category="Category A",confirmed=True)
        doc["confirmations"]["legs"].update(target="feet",visible_category="Category B",confirmed=True)
        return doc

    def test_exact_document_fingerprints_and_no_request_writes(self):
        import hashlib
        self.close(); before=set(self.files.path.iterdir())
        context=self.context()
        self.assertEqual(context["report_sha256"],hashlib.sha256((self.files.path/"result-1.json").read_bytes()).hexdigest())
        self.assertEqual(context["capture_sha256"],hashlib.sha256(self.capture.read_bytes()).hexdigest())
        self.assertEqual(context["report_sequence"],1)
        result=audit(self.confirmed(),**context)
        self.assertEqual(result["labels"],dict(waist="legs",legs="feet"))
        self.assertFalse(result["live_verified"])
        self.assertEqual(set(self.files.path.iterdir()),before)

    def test_bytes_change_even_with_unchanged_logical_fields(self):
        self.close(); doc=self.confirmed()
        self.capture.write_text(json.dumps(self.doc,indent=2),encoding="utf-8")
        with self.assertRaises(InventoryError):
            audit(doc,**self.context())
        self.capture.write_text(json.dumps(self.doc),encoding="utf-8")
        p=self.files.path/"result-1.json"
        p.write_text(json.dumps(self.report,indent=2),encoding="utf-8")
        with self.assertRaises(InventoryError):
            audit(doc,**self.context())

    def test_unclosed_and_wrong_build_or_languages(self):
        with self.assertRaises(InventoryError):self.context()
        self.close()
        from role_mapping import context_from_files
        with self.assertRaises(InventoryError):
            context_from_files(self.files.path,self.capture,preview_language="nl-NL",capture_language="en-US")
        self.doc["build_sha256"]="b"*64
        self.capture.write_text(json.dumps(self.doc),encoding="utf-8")
        with self.assertRaises(InventoryError):self.context()

    def test_cli_template_and_audit(self):
        import subprocess,sys
        self.close()
        def run(command,extra=()):
            return subprocess.run([sys.executable,"onibi.py",command,str(self.capture),
                                   "--session-dir",str(self.files.path),"--preview-language","nl-NL",
                                   "--capture-language","nl-NL",*extra],capture_output=True,text=True)
        r=run("role-mapping-template");self.assertEqual(r.returncode,0,r.stdout+r.stderr)
        self.assertEqual(json.loads(r.stdout),template(**self.context()))
        self.mapping.write_text(json.dumps(self.confirmed()),encoding="utf-8")
        r=run("role-mapping-audit",["--role-map",str(self.mapping)])
        self.assertEqual(r.returncode,0,r.stdout+r.stderr)
        self.assertFalse(json.loads(r.stdout)["live_verified"])
        self.capture.write_text(json.dumps(self.doc,indent=2),encoding="utf-8")
        r=run("role-mapping-audit",["--role-map",str(self.mapping)])
        self.assertEqual(r.returncode,2,r.stdout+r.stderr)

    def test_missing_role_or_invalid_preview_not_bound(self):
        self.close()
        # Invalid report cannot be used even if a declaration could be generated from arbitrary text.
        self.report["candidate_fields"]=[row for row in self.report["candidate_fields"] if row["declared_role"]!="waist"]
        (self.files.path/"result-1.json").write_text(json.dumps(self.report),encoding="utf-8")
        with self.assertRaises(InventoryError):self.context()
