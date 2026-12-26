import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
from anchor_observe import AnchorError,Region
from record_observe import RecordSample
from lattice_observe import run_record_lattice,summarize_lattice,Evidence,MAX_HEADERS,MAX_COHORT_SPAN
from test_scaled_record import Backend,BASE

R=(RecordSample('A1B2',123,234),RecordSample('C3D4',124,235),RecordSample('E5F6',125,236),RecordSample('1020',126,237))
class LatticeBackend(Backend):
    def __init__(self):
        super().__init__();self.data[:]=b'\0'*len(self.data)
        for i,s in enumerate(R):self.put(128+i*136,s,s.familiarity*100+11)

class LatticeTests(unittest.TestCase):
    def test_exact_four_known_136_control_144(self):
        b=LatticeBackend();r=run_record_lattice(b,None,R,now=lambda:0)
        self.assertEqual([x['all_anchor_cohorts'] for x in r['lattice_groups']],[1,0]);self.assertEqual(r['lattice_groups'][0]['single_candidate_per_anchor_full_cohorts'],1)
        self.assertEqual([x['rechecked'] for x in r['candidate_counts']],[1]*4)
        self.assertEqual(r['lattice_groups'][0]['adjacent_pairs'],[{'anchors':'AB','pairs':1},{'anchors':'BC','pairs':1},{'anchors':'CD','pairs':1}])
        self.assertFalse(r['live_layout_verified']);self.assertEqual(r['inventory'],'unverified')
        self.assertNotIn('address',json.dumps(r['lattice_groups']))
    def test_distinct_anchors_same_region_only(self):
        r1=Region(BASE,4096,0x1000,0x04,0x20000);r2=Region(BASE+4096,4096,0x1000,0x04,0x20000)
        groups=summarize_lattice([[(BASE+136,r1)],[(BASE+272,r1)],[(BASE+4096+136,r2)],[(BASE+4096+272,r2)]],4)
        self.assertEqual(groups[0]['max_distinct_anchors'],2);self.assertEqual(groups[0]['all_anchor_cohorts'],0)
    def test_duplicate_anchor_is_ambiguous(self):
        r=Region(BASE,4096,0x1000,0x04,0x20000)
        groups=summarize_lattice([[(BASE+136,r),(BASE+272,r)],[(BASE+408,r)],[(BASE+544,r)]],3)
        self.assertEqual(groups[0]['all_anchor_cohorts'],1);self.assertEqual(groups[0]['single_candidate_per_anchor_full_cohorts'],0);self.assertEqual(groups[0]['ambiguous_multi_anchor_cohorts'],1);self.assertEqual(groups[0]['max_distinct_anchors'],3)
    def test_wrong_level_and_reversed_not_admitted(self):
        b=LatticeBackend();b.put(128,R[0],23417,reverse=True);b.put(264,R[1],23512,level=999)
        r=run_record_lattice(b,None,R,now=lambda:0)
        self.assertEqual([x['rechecked'] for x in r['candidate_counts']],[0,0,1,1])
        self.assertEqual(r['lattice_groups'][0]['all_anchor_cohorts'],0)
    def test_stale_header_not_admitted(self):
        b=LatticeBackend();old=b.read_exact
        def read(h,a,n):
            if a==BASE+128 and n==16:struct.pack_into('<I',b.data,140,23499)
            return old(h,a,n)
        b.read_exact=read;r=run_record_lattice(b,None,R,now=lambda:0)
        self.assertEqual(r['candidate_counts'][0]['stale'],1)
        self.assertIsNone(r['lattice_groups'])
        self.assertEqual(r['spacing_assessment']['reasons'], ['stale-candidates'])
    def test_cap_disables_anchor(self):
        region=Region(BASE,4096,0x1000,0x04,0x20000);e=Evidence(R,[region]);data=bytearray(16)
        data[:2]=R[0].code;struct.pack_into('<H',data,6,R[0].level);struct.pack_into('<I',data,12,R[0].familiarity*100)
        repeated=bytes(data)*(MAX_HEADERS+1);e.collect(BASE,repeated,first=BASE,last=BASE+len(repeated))
        self.assertTrue(e.caps[0]);self.assertEqual(e.candidates[0],{})
    def test_overbudget_cohort_not_promoted(self):
        r=Region(BASE,2*MAX_COHORT_SPAN,0x1000,0x04,0x20000)
        span=(MAX_COHORT_SPAN//136+1)*136
        g=summarize_lattice([[(BASE,r)],[(BASE+136,r)],[(BASE+span,r)]],3)[0]
        self.assertEqual(g['oversized_cohorts'],1);self.assertEqual(g['all_anchor_cohorts'],0)
    def test_duplicate_or_missing_anchors_reject(self):
        with self.assertRaises(AnchorError):run_record_lattice(LatticeBackend(),None,R[:2])
        with self.assertRaises(AnchorError):run_record_lattice(LatticeBackend(),None,(R[0],R[1],RecordSample('B2A1',125,236)))
    def test_complete_cli_session_writes_verified_aggregate(self):
        import onibi,diagnostic_session
        real_session=diagnostic_session.run_session
        def stop(_):raise KeyboardInterrupt
        def session(*a,**kw):
            kw.update(now=lambda:0,sleep=stop,report=lambda _:None);return real_session(*a,**kw)
        with tempfile.TemporaryDirectory() as tmp:
            target=Path(tmp)/'lattice-test'
            with patch.object(onibi,'WinReadOnly',return_value=LatticeBackend()),patch.object(onibi,'select_game',return_value=7),patch.object(onibi,'fingerprint_file',return_value={'executable_sha256':'a'*64,'executable_size':1}),patch.object(diagnostic_session,'run_session',side_effect=session):
                result=onibi.main(['diagnostic-session','--measurement','record-lattice','--offline','--expected-build','a'*64,'--expected-size','1','--record-a','A1B2|123|234','--record-b','C3D4|124|235','--record-c','E5F6|125|236','--record-d','1020|126|237','--session-dir',str(target)])
            self.assertEqual(result,0)
            manifest=json.loads((target/'session.json').read_text());data=json.loads((target/'result-1.json').read_text());closed=json.loads((target/'closed.json').read_text())
            self.assertEqual(manifest['measurement'],'record-lattice-header');self.assertEqual(data['status'],'record-lattice-observation');self.assertEqual(data['session'],manifest['session']);self.assertEqual(data['sequence'],1);self.assertEqual(closed['session'],manifest['session']);self.assertEqual(closed['measurements'],1);self.assertEqual(data['lattice_groups'][0]['all_anchor_cohorts'],1);self.assertFalse(data['live_layout_verified'])

# Distinct visible items, but a repeated catalogue model. New unequipped
# examples may have zero familiarity. These are fictional fixture values.
I=(RecordSample('A1B2',123,234),RecordSample('C3D4',124,235),
   RecordSample('A1B2',80,0),RecordSample('E5F6',81,0))

class InventoryEvidenceBackend(Backend):
    def __init__(self):
        super().__init__();self.data[:]=b'\0'*len(self.data)
        for i,s in enumerate(I[:2]):self.put(128+i*136,s,s.familiarity*100+11)
        for i,s in enumerate(I):self.put(2048+i*144,s,s.familiarity*100)

class InventoryEvidenceTests(unittest.TestCase):
    def test_unequipped_duplicate_model_distinct_tuple_and_zero(self):
        r=run_record_lattice(InventoryEvidenceBackend(),None,I,now=lambda:0,inventory_evidence=True)
        self.assertEqual(r['status'],'record-inventory-observation');self.assertEqual(r['evidence_status'],'complete-observed-map')
        self.assertEqual([x['rechecked'] for x in r['candidate_counts']],[2,2,1,1])
        self.assertEqual([g['all_anchor_cohorts'] for g in r['lattice_groups']],[0,1])
        self.assertEqual(r['lattice_groups'][1]['single_candidate_per_anchor_full_cohorts'],1)
        self.assertEqual([s['declared_location'] for s in r['declared_samples']],['equipped-control']*2+['unequipped-carried-example']*2)
        self.assertFalse(r['live_layout_verified']);self.assertEqual(r['inventory'],'unverified')

    def test_same_exact_signature_rejected(self):
        from lattice_observe import validate_inventory_samples
        for samples in (I[:2]+(I[0],I[3]),I[:3]+(I[2],),(I[0],RecordSample('A1B2',88,222),I[2],I[3]),I[:3]+(RecordSample('B2A1',89,0),)):
            with self.assertRaises(AnchorError):validate_inventory_samples(samples)

    def test_existing_lattice_still_rejects_duplicate_and_zero(self):
        with self.assertRaises(AnchorError):run_record_lattice(InventoryEvidenceBackend(),None,I,now=lambda:0)

    def test_incomplete_coverage_withholds(self):
        r=run_record_lattice(InventoryEvidenceBackend(),None,I,now=lambda:0,budget=4096,inventory_evidence=True)
        self.assertEqual(r['evidence_status'],'withheld');self.assertIsNone(r['lattice_groups'])
        self.assertIn('incomplete-or-unstable-map',r['withheld_reasons'])

    def test_stale_exact_anchor_withholds(self):
        b=InventoryEvidenceBackend();old=b.read_exact
        def read(h,a,n):
            if a==BASE+2048+2*144 and n==16:struct.pack_into('<I',b.data,2048+2*144+12,1)
            return old(h,a,n)
        b.read_exact=read;r=run_record_lattice(b,None,I,now=lambda:0,inventory_evidence=True)
        self.assertEqual(r['evidence_status'],'withheld');self.assertIn('stale-candidates',r['withheld_reasons']);self.assertIsNone(r['lattice_groups'])

    def test_shared_plan_does_not_scan_new_region_or_claim_complete_map(self):
        b=InventoryEvidenceBackend()
        b.map[1]=Region(BASE+8192,4096,0x1000,0x04,0x20000)
        for i,sample in enumerate(I):b.put(8192+128+i*144,sample,sample.familiarity*100)
        old=b.regions;calls=0
        def regions(h):
            nonlocal calls
            calls+=1
            return iter([b.map[0]]) if calls==1 else old(h)
        b.regions=regions
        r=run_record_lattice(b,None,I,now=lambda:0,inventory_evidence=True)
        self.assertEqual(calls,2);self.assertEqual(r['scan']['eligible_regions'],1)
        self.assertEqual(r['scan']['final_map_added_or_changed_regions'],1)
        self.assertEqual(r['evidence_status'],'withheld');self.assertIsNone(r['lattice_groups'])
        self.assertEqual([x['unaccounted_hits'] for x in r['candidate_counts']],[0]*4)
        self.assertTrue(all(a+n<=BASE+8192 for a,n in b.reads))

    def test_candidate_accounting_mismatch_withholds_complete_map(self):
        old=Evidence.collect
        def collect(self,*a,**kw):
            old(self,*a,**kw);self.hits[0]+=1
        with patch.object(Evidence,'collect',collect):
            r=run_record_lattice(InventoryEvidenceBackend(),None,I,now=lambda:0,inventory_evidence=True)
        self.assertEqual(r['evidence_status'],'withheld')
        self.assertIn('candidate-accounting-mismatch',r['withheld_reasons'])
        self.assertIsNone(r['lattice_groups']);self.assertIsNone(r['partial_positive_cohorts'])
        self.assertGreater(r['candidate_counts'][0]['unaccounted_hits'],0)

    def changed_region_backend(self,size=64):
        b=InventoryEvidenceBackend()
        extra=Region(BASE+12288,size,0x1000,0x04,0x20000);b.map.append(extra)
        old=b.region_at
        def region(h,a):
            if a==extra.base:return Region(extra.base,size,0x1000,0x02,0x20000)
            return old(h,a)
        b.region_at=region
        return b

    def test_small_skipped_region_preserves_positive_local_cohort_only(self):
        r=run_record_lattice(self.changed_region_backend(),None,I,now=lambda:0,inventory_evidence=True)
        self.assertEqual(r['evidence_status'],'withheld');self.assertIsNone(r['lattice_groups'])
        self.assertEqual(r['partial_positive_cohorts'],{
            'scope':'positive-local-co-location-only','global_uniqueness_verified':False,
            'rows':[{'spacing_hypothesis_bytes':144,'observed_full_cohorts_lower_bound':1}]})
        self.assertEqual(r['withheld_reasons'],['incomplete-or-unstable-map'])
        self.assertFalse(r['live_layout_verified']);self.assertEqual(r['inventory'],'unverified')
        self.assertNotIn('address',json.dumps(r['partial_positive_cohorts']))

    def test_large_skipped_region_withholds_local_evidence(self):
        r=run_record_lattice(self.changed_region_backend(4096),None,I,now=lambda:0,inventory_evidence=True)
        self.assertIsNone(r['partial_positive_cohorts']);self.assertIsNone(r['lattice_groups'])

    def test_all_anchors_without_full_local_cohort_never_reports_negative(self):
        b=self.changed_region_backend();b.data[2048+3*144:2048+3*144+16]=bytes(16)
        b.put(2048+3*144+32,I[3],0)
        r=run_record_lattice(b,None,I,now=lambda:0,inventory_evidence=True)
        self.assertTrue(all(c['rechecked']>0 for c in r['candidate_counts']))
        self.assertIsNone(r['partial_positive_cohorts']);self.assertIsNone(r['lattice_groups'])

    def test_changed_region_missing_anchor_never_reports_absence(self):
        b=self.changed_region_backend();b.data[2048+3*144:2048+3*144+16]=bytes(16)
        r=run_record_lattice(b,None,I,now=lambda:0,inventory_evidence=True)
        self.assertIsNone(r['partial_positive_cohorts']);self.assertIsNone(r['lattice_groups'])

    def test_changed_region_stale_anchor_withholds_local_evidence(self):
        b=self.changed_region_backend();old=b.read_exact
        def read(h,a,n):
            if a==BASE+2048+2*144 and n==16:struct.pack_into('<I',b.data,2048+2*144+12,1)
            return old(h,a,n)
        b.read_exact=read;r=run_record_lattice(b,None,I,now=lambda:0,inventory_evidence=True)
        self.assertIn('stale-candidates',r['withheld_reasons']);self.assertIsNone(r['partial_positive_cohorts'])

    def test_budget_stop_never_publishes_positive_partial(self):
        r=run_record_lattice(InventoryEvidenceBackend(),None,I,now=lambda:0,budget=4096,inventory_evidence=True)
        self.assertIsNone(r['partial_positive_cohorts']);self.assertIsNone(r['lattice_groups'])

    def test_complete_map_has_only_ordinary_comparison(self):
        r=run_record_lattice(InventoryEvidenceBackend(),None,I,now=lambda:0,inventory_evidence=True)
        self.assertIsNone(r['partial_positive_cohorts']);self.assertIsNotNone(r['lattice_groups'])

    def test_complete_cli_session_writes_aggregate(self):
        import onibi,diagnostic_session
        real=diagnostic_session.run_session
        def stop(_):raise KeyboardInterrupt
        def session(*a,**kw):
            kw.update(now=lambda:0,sleep=stop,report=lambda _:None);return real(*a,**kw)
        with tempfile.TemporaryDirectory() as tmp:
            target=Path(tmp)/'inventory-evidence'
            args=['diagnostic-session','--measurement','record-inventory','--offline','--expected-build','a'*64,'--expected-size','1','--session-dir',str(target)]
            for label,sample in zip('abcd',I):
                args.extend(['--record-'+label,f'{sample.catalog_code}|{sample.level}|{sample.familiarity}'])
            with patch.object(onibi,'WinReadOnly',return_value=InventoryEvidenceBackend()),patch.object(onibi,'select_game',return_value=7),patch.object(onibi,'fingerprint_file',return_value={'executable_sha256':'a'*64,'executable_size':1}),patch.object(diagnostic_session,'run_session',side_effect=session):
                self.assertEqual(onibi.main(args),0)
            m=json.loads((target/'session.json').read_text());d=json.loads((target/'result-1.json').read_text())
            self.assertEqual(m['measurement'],'record-inventory-header');self.assertEqual(d['session'],m['session']);self.assertEqual(d['status'],'record-inventory-observation');self.assertEqual(d['lattice_groups'][1]['all_anchor_cohorts'],1)

class BoundedSpacingTests(unittest.TestCase):
    """Replay verified synthetic candidate sets. No acquisition or neighbor reads."""
    def fixture(self, offsets, *, inventory=True, neighbors=False, coverage=10000,
                cap=False, drift=False, stale=False, stop=None, stable=True):
        from unittest.mock import Mock
        samples = I if inventory else R
        region = Region(BASE, 4 * MAX_COHORT_SPAN, 0x1000, 0x04, 0x20000)
        verified = [[(BASE + offset, region) for offset in rows] for rows in offsets]
        model = Evidence(samples, [region], inventory_evidence=inventory)
        model.candidates = [{pos:(reg, 0) for pos, reg in rows} for rows in verified]
        model.hits = [len(c) for c in model.candidates]
        model.caps[0] = cap
        counts = [int(stale), 0, 0, 0]
        first = [list(reversed(rows)) for rows in verified] if drift else verified
        model.verify = Mock(side_effect=[(first, counts), (verified, counts)])
        complete = coverage == 10000 and not stop
        scan = dict(coverage_complete=complete, eligible_map_stable=stable if complete else None,
                    read_bytes=coverage, eligible_bytes=10000, eligible_regions=2,
                    regions_completed=2 if complete else 1, skipped_changed_regions=0 if complete else 1,
                    stop=stop or ('address-space-end' if complete else 'region-map-changed'))
        backend = Mock(spec=[])
        with patch('lattice_observe.checked_map', return_value=(region,)), \
             patch('lattice_observe.scan_pass', return_value=scan), \
             patch('lattice_observe.Evidence', return_value=model):
            report = run_record_lattice(backend, None, samples, inventory_evidence=inventory,
                                        neighbor_codes=['AABB'] if neighbors else None)
        self.assertEqual(backend.mock_calls, [])
        self.assertEqual(model.verify.call_count, 2 if inventory else 1)
        self.assertFalse(report['live_layout_verified'])
        self.assertEqual(report['inventory'], 'unverified')
        return report

    @staticmethod
    def outlier(stride=144):
        far = (MAX_COHORT_SPAN // stride + 8) * stride
        return [[far, 0], [stride], [2 * stride], [3 * stride]]

    def undecidable(self, report, reason):
        self.assertIsNone(report['lattice_groups'])
        assessment = report['spacing_assessment']
        self.assertEqual(assessment['status'], 'undecidable')
        self.assertIn(reason, assessment['reasons'])
        for claim in ('stride_verified', 'absence_verified', 'global_uniqueness_verified'):
            self.assertIs(assessment[claim], False)
        if 'evidence_status' in report:
            self.assertEqual(report['evidence_status'], 'withheld')
            self.assertIn(reason, report['withheld_reasons'])

    def test_far_outlier_preserves_only_a_local_lower_bound(self):
        for stride in (136, 144):
            for inventory in (True, False):
                with self.subTest(stride=stride, inventory=inventory):
                    report = self.fixture(self.outlier(stride), inventory=inventory)
                    self.undecidable(report, 'oversized-cohort')
                    self.assertEqual(report['local_positive_cohorts'], {
                        'scope':'positive-local-co-location-only', 'global_uniqueness_verified':False,
                        'rows':[{'spacing_hypothesis_bytes':stride, 'observed_full_cohorts_lower_bound':1}]})
                    self.assertIsNone(report.get('partial_positive_cohorts'))

    def test_outlier_before_local_group_and_inclusive_span(self):
        with patch('lattice_observe.MAX_COHORT_SPAN', 3 * 144):
            report = self.fixture([[0, 8*144], [9*144], [10*144], [11*144]])
            self.undecidable(report, 'oversized-cohort')
            self.assertEqual(report['local_positive_cohorts']['rows'][0]['spacing_hypothesis_bytes'], 144)
        with patch('lattice_observe.MAX_COHORT_SPAN', 3 * 144 - 1):
            report = self.fixture([[0, 8*144], [9*144], [10*144], [11*144]])
            self.undecidable(report, 'oversized-cohort')
            self.assertIsNone(report['local_positive_cohorts'])

    def test_shared_tuple_cannot_select_spacing_or_authorize_neighbors(self):
        from math import lcm
        spacing = lcm(136, 144)
        shared = [[i * spacing] for i in range(4)]
        for inventory, coverage in ((True, 10000), (True, 9500), (False, 10000)):
            with self.subTest(inventory=inventory, coverage=coverage):
                report = self.fixture(shared, inventory=inventory, neighbors=not inventory, coverage=coverage)
                self.undecidable(report, 'multiple-supported-spacings')
                key = 'partial_positive_cohorts' if coverage < 10000 else 'local_positive_cohorts'
                self.assertEqual(report[key]['rows'], [
                    {'spacing_hypothesis_bytes':s, 'observed_full_cohorts_lower_bound':1} for s in (136, 144)])
                if not inventory:
                    for group in report['neighbors']['groups']:
                        self.assertEqual(group['status'], 'withheld')
                        self.assertEqual(group['positions_checked'], 0)
                        self.assertEqual(group['candidate_fields'], [])

    def test_distinct_full_groups_do_not_rank_spacings_by_adjacency(self):
        # Separate cohorts, with only the first exhibiting direct adjacency.
        report = self.fixture([[i*136, 2048 + i*2*144] for i in range(4)])
        self.undecidable(report, 'multiple-supported-spacings')
        self.assertEqual(len(report['local_positive_cohorts']['rows']), 2)

    def test_oversized_recovery_does_not_authorize_neighbors(self):
        report = self.fixture(self.outlier(), inventory=False, neighbors=True)
        self.undecidable(report, 'oversized-cohort')
        for group in report['neighbors']['groups']:
            self.assertEqual(group['reason'], 'oversized-cohort')
            self.assertEqual(group['positions_checked'], 0)
            self.assertEqual(group['candidate_fields'], [])

    def test_no_subset_selection_or_duplicate_window_counting(self):
        for duplicate in (True, False):
            offsets = self.outlier()
            if duplicate:
                offsets[0].append(4*144)
            else:
                far = offsets[0][0]
                for i in range(1,4):
                    offsets[i].append(far + i*144)
            for coverage in (10000, 9500):
                report = self.fixture(offsets, coverage=coverage)
                self.undecidable(report, 'ambiguous-local-window')
                self.assertIsNone(report['partial_positive_cohorts'])
                self.assertIsNone(report['local_positive_cohorts'])

    def test_no_positive_without_in_span_witness(self):
        offsets = self.outlier()
        offsets[0].pop()
        report = self.fixture(offsets)
        self.undecidable(report, 'oversized-cohort')
        self.assertIsNone(report['local_positive_cohorts'])

    def test_partial_gates_and_double_recheck_still_control_recovery(self):
        accepted = self.fixture(self.outlier(), coverage=9500)
        self.undecidable(accepted, 'oversized-cohort')
        self.assertIsNone(accepted['local_positive_cohorts'])
        self.assertEqual(accepted['partial_positive_cohorts']['rows'],
                         [{'spacing_hypothesis_bytes':144, 'observed_full_cohorts_lower_bound':1}])
        for options in [dict(coverage=9499), dict(stable=False), dict(coverage=9500, stop='byte-budget'),
                        dict(coverage=9500, cap=True), dict(stale=True), dict(drift=True), dict(cap=True)]:
            with self.subTest(options=options):
                report = self.fixture(self.outlier(), **options)
                self.assertEqual(report['spacing_assessment']['status'], 'withheld')
                self.assertIsNone(report['lattice_groups'])
                self.assertIsNone(report['partial_positive_cohorts'])
                self.assertIsNone(report['local_positive_cohorts'])

    def test_maximum_bounded_input_reports_ambiguity_without_expanding_tuples(self):
        # Two widely separated runs with many duplicate controls, all in one residue.
        far = self.outlier()[0][0]
        rows = [[(i*4 + j)*144 + (far if i >= MAX_HEADERS//2 else 0)
                 for i in range(MAX_HEADERS)] for j in range(4)]
        report = self.fixture(rows)
        self.undecidable(report, 'ambiguous-local-window')
        self.assertIsNone(report['local_positive_cohorts'])

    def test_small_windows_agree_with_exhaustive_tuple_count(self):
        from itertools import product
        from lattice_observe import _window_support
        for n in (3, 4):
            with patch('lattice_observe.MAX_COHORT_SPAN', n):
                for order in product(range(n), repeat=n+2):
                    options = [[i for i, label in enumerate(order) if label == j] for j in range(n)]
                    full = sum(max(row) - min(row) <= n for row in product(*options))
                    expected = ('inconclusive', 'supported', 'ambiguous')[min(full, 2)]
                    self.assertEqual(_window_support(list(zip(order, range(len(order)))), n), expected)

    def test_ordinary_single_spacing_with_incomplete_acquisition_cannot_enable_neighbors(self):
        for options in (dict(coverage=9500), dict(stable=False), dict(stale=True)):
            report = self.fixture([[i*136] for i in range(4)], inventory=False, neighbors=True, **options)
            self.assertIsNone(report['lattice_groups'])
            self.assertEqual(report['spacing_assessment']['status'], 'withheld')
            self.assertIsNone(report['local_positive_cohorts'])
            for group in report['neighbors']['groups']:
                self.assertEqual(group['status'], 'withheld')
                self.assertEqual(group['positions_checked'], 0)

    def test_candidate_budget_and_three_anchor_case(self):
        region = Region(BASE, 4 * MAX_COHORT_SPAN, 0x1000, 0x04, 0x20000)
        rows = [[(BASE+offset, region) for offset in offsets] for offsets in self.outlier()[:3]]
        self.assertEqual(summarize_lattice(rows, 3)[1]['supported_windows'], 1)
        rows[0] = [(BASE + i*144, region) for i in range(MAX_HEADERS+1)]
        with self.assertRaises(AnchorError):
            summarize_lattice(rows, 3)
        with self.assertRaises(AnchorError):
            summarize_lattice(rows[1:], 3)
