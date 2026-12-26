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
        self.assertEqual(r['candidate_counts'][0]['stale'],1);self.assertEqual(r['lattice_groups'][0]['all_anchor_cohorts'],0)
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
