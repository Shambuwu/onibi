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
        for version in ('0.1.57','0.1.58','0.1.59','0.1.60','0.1.61'):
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
