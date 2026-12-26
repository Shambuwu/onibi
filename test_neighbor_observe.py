import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
from anchor_observe import AnchorError
from record_observe import RecordSample
from lattice_observe import run_record_lattice
from neighbor_observe import validate_codes,RADIUS_STEPS
from test_lattice_observe import R,LatticeBackend,BASE

N=RecordSample('AABB',77,12)
class NeighborTests(unittest.TestCase):
    def fixture(self):
        b=LatticeBackend();b.put(128+4*136,N,1234);return b
    def test_exact_neighbor_known_code_only_bounded(self):
        b=self.fixture();b.put(128+5*136,RecordSample('ABCD',82,13),1377)
        r=run_record_lattice(b,None,R,now=lambda:0,neighbor_codes=['AABB'])
        g=r['neighbors']['groups'][0]
        self.assertEqual(g['status'],'candidate-fields-observed')
        self.assertEqual(g['candidate_fields'],[{'declared_catalogue_code':'AABB','level_candidate':77,'hundredths_familiarity_candidate':12,'matching_locations':1}]);self.assertEqual(r['neighbors']['groups'][1]['status'],'withheld')
        self.assertNotIn('ABCD',json.dumps(r));self.assertNotIn('1234',json.dumps(g));self.assertLessEqual(g['positions_checked'],4*(2*RADIUS_STEPS+1));self.assertFalse(r['live_layout_verified'])
    def test_invalid_familiarity_unknown(self):
        b=LatticeBackend();b.put(128+4*136,N,120000)
        r=run_record_lattice(b,None,R,now=lambda:0,neighbor_codes=['AABB'])
        self.assertIsNone(r['neighbors']['groups'][0]['candidate_fields'][0]['hundredths_familiarity_candidate'])
    def test_bad_level_quarantined(self):
        b=LatticeBackend();b.put(128+4*136,N,1234,level=500)
        g=run_record_lattice(b,None,R,now=lambda:0,neighbor_codes=['AABB'])['neighbors']['groups'][0]
        self.assertEqual(g['candidate_fields'],[]);self.assertEqual(g['implausible_level_count'],1)
    def test_multiple_candidates_per_anchor_withhold(self):
        b=self.fixture();b.put(128+5*136,R[0],R[0].familiarity*100+11)
        g=run_record_lattice(b,None,R,now=lambda:0,neighbor_codes=['AABB'])['neighbors']['groups'][0]
        self.assertEqual(g['reason'],'ambiguous-anchor-multiplicity');self.assertEqual(g['positions_checked'],0);self.assertEqual(g['candidate_fields'],[])
    def test_unknown_or_reverse_declared_code_rejected(self):
        for codes in (['630000000'],['AABB','BBAA'],['B2A1'],['A1B2'],[]):
            with self.assertRaises(AnchorError):validate_codes(R,codes)
        with self.assertRaises(AnchorError):validate_codes(R[:3],['AABB'])
    def test_neighbor_mismatch_during_recheck(self):
        b=self.fixture();old=b.read_exact;visits=0
        def read(h,a,n):
            nonlocal visits
            if a==BASE+128+4*136 and n==16:
                visits+=1
                if visits==2:struct.pack_into('<H',b.data,128+4*136+6,76)
            return old(h,a,n)
        b.read_exact=read
        g=run_record_lattice(b,None,R,now=lambda:0,neighbor_codes=['AABB'])['neighbors']['groups'][0]
        self.assertEqual(g['candidate_fields'],[]);self.assertEqual(g['stale_candidate_count'],1)
    def test_anchor_changes_after_candidate_read_discards(self):
        b=self.fixture();old=b.read_exact
        def read(h,a,n):
            if a==BASE+128+4*136 and n==16:struct.pack_into('<I',b.data,128+12,99999)
            return old(h,a,n)
        b.read_exact=read
        g=run_record_lattice(b,None,R,now=lambda:0,neighbor_codes=['AABB'])['neighbors']['groups'][0]
        self.assertEqual(g['candidate_fields'],[]);self.assertEqual(g['reason'],'original-anchors-or-map-changed')
    def test_complete_cli_session_writes_known_candidate_only(self):
        import onibi,diagnostic_session
        real_session=diagnostic_session.run_session
        def stop(_):raise KeyboardInterrupt
        def session(*a,**kw):
            kw.update(now=lambda:0,sleep=stop,report=lambda _:None);return real_session(*a,**kw)
        with tempfile.TemporaryDirectory() as tmp:
            target=Path(tmp)/'neighbor-test'
            with patch.object(onibi,'WinReadOnly',return_value=self.fixture()),patch.object(onibi,'select_game',return_value=7),patch.object(onibi,'fingerprint_file',return_value={'executable_sha256':'a'*64,'executable_size':1}),patch.object(diagnostic_session,'run_session',side_effect=session):
                result=onibi.main(['diagnostic-session','--measurement','record-neighbors','--offline','--expected-build','a'*64,'--expected-size','1','--record-a','A1B2|123|234','--record-b','C3D4|124|235','--record-c','E5F6|125|236','--record-d','1020|126|237','--neighbor-code','AABB','--session-dir',str(target)])
            self.assertEqual(result,0)
            manifest=json.loads((target/'session.json').read_text());data=json.loads((target/'result-1.json').read_text());closed=json.loads((target/'closed.json').read_text())
            self.assertEqual(manifest['measurement'],'record-neighbors-header');self.assertEqual(data['status'],'record-neighbor-observation');self.assertEqual(data['session'],manifest['session']);self.assertEqual(data['sequence'],1);self.assertEqual(closed['measurements'],1);self.assertEqual(data['neighbors']['groups'][0]['candidate_fields'][0]['level_candidate'],77)
