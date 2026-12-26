import json,tempfile,time,unittest
from pathlib import Path
from diagnostic_session import SessionFiles,MAX_RUNS
from equipment_observe import ROLES,WEAPONS
from equipment_view import EquipmentView,parse_labels,ViewError

class EquipmentViewTests(unittest.TestCase):
    def fixture(self,tmp):
        f=SessionFiles(Path(tmp)/'s');f.publish('session.json',{'version':'0.1.46','session':f.token,'measurement':'equipment-preview-header','offline_user_confirmed':True,'inventory':'unverified','max_runs':MAX_RUNS})
        declared=[{'role':r,'code':f'A0{i+1:02X}'} for i,r in enumerate(r for r in ROLES if r!='head')]
        fields=[{'declared_role':d['role'],'declared_catalogue_code':d['code'],'level_candidate':60+i,'weapon_familiarity_candidate':10+i if d['role'] in WEAPONS else None} for i,d in enumerate(declared)]
        data={'version':'0.1.46','session':f.token,'sequence':1,'game':'nioh2.exe','build':{'executable_sha256':'a'*64,'executable_size':1},'status':'equipment-preview-observation','preview_status':'candidate-fields-observed-partial-scan','inventory':'unverified','live_layout_verified':False,'global_uniqueness_verified':False,'scan':{'coverage_complete':False},'declared_models':declared,'omitted_roles':['head'],'candidate_fields':fields}
        return f,data
    def test_partial_closed_snapshot_known_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            f,d=self.fixture(tmp);f.publish('result-1.json',d);f.publish('closed.json',{'version':'0.1.46','session':f.token,'measurements':1})
            v=EquipmentView(f.path,['A001|Synthetic Fists']).read();self.assertEqual(v['banner'],'LAST CAPTURE • NOT LIVE');self.assertEqual(v['rows'][0]['label'],'Synthetic Fists');self.assertEqual(v['rows'][0]['level'],60);self.assertIsNone(v['rows'][4]['level']);self.assertEqual(v['rows'][4]['label'],'Unknown model');self.assertTrue(v['closed'])
    def test_missing_then_newest_pinned_refresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            f,d=self.fixture(tmp);v=EquipmentView(f.path);self.assertEqual(v.read()['status'],'waiting');f.publish('result-1.json',d);self.assertEqual(v.read()['sequence'],1)
            refresh={**d,'sequence':2,'measurement_kind':'pinned-cohort-refresh','preview_status':'candidate-fields-observed-pinned-refresh','scan':None,'discovery_scan':d['scan'],'refresh_read_bytes':320};refresh['candidate_fields'][0]['weapon_familiarity_candidate']=18;f.publish('result-2.json',refresh)
            snap=v.read();self.assertEqual(snap['sequence'],2);self.assertEqual(snap['rows'][0]['familiarity'],18)
    def test_withheld_hides_previous_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            f,d=self.fixture(tmp);f.publish('result-1.json',d);v=EquipmentView(f.path);self.assertEqual(v.read()['rows'][0]['level'],60)
            f.publish('result-2.json',{**d,'sequence':2,'preview_status':'withheld','candidate_fields':[]});s=v.read();self.assertEqual(s['banner'],'PREVIEW WITHHELD');self.assertTrue(all(x['level'] is None for x in s['rows']))
    def test_wrong_session_clears(self):
        with tempfile.TemporaryDirectory() as tmp:
            f,d=self.fixture(tmp);f.publish('result-1.json',d);v=EquipmentView(f.path);self.assertEqual(v.read()['sequence'],1);f.publish('result-2.json',{**d,'sequence':2,'session':'b'*32});self.assertEqual(v.read()['rows'],[])
    def test_report_replacement_clears(self):
        with tempfile.TemporaryDirectory() as tmp:
            f,d=self.fixture(tmp);f.publish('result-1.json',d);v=EquipmentView(f.path);self.assertEqual(v.read()['sequence'],1);d['candidate_fields'][0]['level_candidate']=123;(f.path/'result-1.json').write_text(json.dumps(d));self.assertEqual(v.read()['rows'],[])
    def test_sequence_gap_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            f,d=self.fixture(tmp);f.publish('result-2.json',{**d,'sequence':2});self.assertEqual(EquipmentView(f.path).read()['status'],'unavailable')
    def test_role_code_mismatch_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            f,d=self.fixture(tmp);d['candidate_fields'][0]['declared_catalogue_code']='BEEF';f.publish('result-1.json',d);self.assertEqual(EquipmentView(f.path).read()['rows'],[])
    def test_older_capture_banner(self):
        with tempfile.TemporaryDirectory() as tmp:
            f,d=self.fixture(tmp);f.publish('result-1.json',d);self.assertEqual(EquipmentView(f.path).read(now=lambda:time.time()+151)['banner'],'OLDER CAPTURE • NOT LIVE')
    def test_invalid_claim_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            f,d=self.fixture(tmp);f.publish('result-1.json',{**d,'global_uniqueness_verified':True});self.assertEqual(EquipmentView(f.path).read()['rows'],[])
    def test_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            f,d=self.fixture(tmp);target=Path(tmp)/'outside';target.write_text(json.dumps(d))
            try:(f.path/'result-1.json').symlink_to(target)
            except OSError:self.skipTest('No symlink support')
            self.assertEqual(EquipmentView(f.path).read()['status'],'unavailable')
    def test_bad_labels(self):
        for labels in (['BAD|x'],['A001|x','a001|y'],['A001|bad\nname']):
            with self.assertRaises(ViewError):parse_labels(labels)

class EquipmentRefreshButtonTests(unittest.TestCase):
    fixture=EquipmentViewTests.fixture
    def active_fixture(self,tmp):
        # A full genuine manifest shape from the fixed diagnostic protocol.
        f,d=self.fixture(tmp)
        manifest=json.loads((f.path/'session.json').read_text());manifest.update(operation='refresh',session_seconds=900,minimum_seconds_between_starts=120)
        (f.path/'session.json').write_text(json.dumps(manifest));f.publish('result-1.json',d)
        return f,d
    def test_explicit_request_writes_exact_protocol_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            f,d=self.active_fixture(tmp);v=EquipmentView(f.path);self.assertTrue(v.read()['can_request_refresh'])
            self.assertFalse((f.path/'request-2.json').exists()) # reading never requests
            self.assertEqual(v.request_refresh(),{'status':'requested','sequence':2});self.assertTrue(f.request(2))
            self.assertEqual(json.loads((f.path/'request-2.json').read_text()),{'session':f.token,'operation':'refresh','sequence':2})
            self.assertFalse(v.read()['can_request_refresh'])
            with self.assertRaises(ViewError):v.request_refresh()
            self.assertFalse((f.path/'request-3.json').exists())
    def test_closed_and_expired_disable(self):
        with tempfile.TemporaryDirectory() as tmp:
            f,d=self.active_fixture(tmp);v=EquipmentView(f.path);self.assertFalse(v.read(now=lambda:time.time()+901)['can_request_refresh']);f.publish('closed.json',{'version':'0.1.46','session':f.token,'measurements':1});self.assertFalse(v.read()['can_request_refresh'])
            with self.assertRaises(ViewError):v.request_refresh()
    def test_old_45_discovery_only_no_refresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            f,d=self.fixture(tmp);m=json.loads((f.path/'session.json').read_text());m.update(version='0.1.45',operation='refresh',session_seconds=900,minimum_seconds_between_starts=120);(f.path/'session.json').write_text(json.dumps(m));d['version']='0.1.45';f.publish('result-1.json',d);v=EquipmentView(f.path);self.assertFalse(v.read()['can_request_refresh'])
            with self.assertRaises(ViewError):v.request_refresh()
    def test_newest_response_allows_only_next_fixed_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            f,d=self.active_fixture(tmp);v=EquipmentView(f.path);v.request_refresh();f.publish('result-2.json',{**d,'sequence':2,'measurement_kind':'pinned-cohort-refresh','preview_status':'candidate-fields-observed-pinned-refresh','scan':None,'discovery_scan':d['scan'],'refresh_read_bytes':320});self.assertTrue(v.read()['can_request_refresh']);self.assertEqual(v.request_refresh()['sequence'],3);self.assertTrue(f.request(3))
    def test_existing_request_symlink_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            f,d=self.active_fixture(tmp);external=Path(tmp)/'outside';external.write_text('leave alone')
            try:(f.path/'request-2.json').symlink_to(external)
            except OSError:self.skipTest('No symlink support')
            v=EquipmentView(f.path);self.assertFalse(v.read()['can_request_refresh'])
            with self.assertRaises(ViewError):v.request_refresh()
            self.assertEqual(external.read_text(),'leave alone')

class TransitionViewTests(unittest.TestCase):
    def fixture(self,tmp):
        import copy
        f,d=EquipmentViewTests().fixture(tmp)
        m=json.loads((f.path/'session.json').read_text());m.update(version='0.1.49',operation='refresh',session_seconds=900,minimum_seconds_between_starts=120);(f.path/'session.json').write_text(json.dumps(m))
        d.update(version='0.1.49',preview_status='candidate-fields-observed',scan={'coverage_complete':True,'eligible_map_stable':True},transition_plan={'role':'melee_1','original_code':'A001','alternate_code':'BEEF'},transition_phase='baseline')
        f.publish('result-1.json',d)
        alt=copy.deepcopy(d);alt.update(sequence=2,measurement_kind='pinned-cohort-refresh',preview_status='candidate-fields-observed-pinned-refresh',scan=None,discovery_scan=d['scan'],refresh_read_bytes=320,transition_phase='alternate')
        alt['declared_models'][0]['code']='BEEF';alt['candidate_fields'][0].update(declared_catalogue_code='BEEF',level_candidate=80)
        return f,d,alt

    def test_explicit_transition_view(self):
        with tempfile.TemporaryDirectory() as tmp:
            f,d,alt=self.fixture(tmp);v=EquipmentView(f.path,['BEEF|Alt'])
            self.assertIn('Alt',v.read()['refresh_message']);f.publish('result-2.json',alt);snap=v.read()
            self.assertEqual(snap['rows'][0]['code'],'BEEF');self.assertIn('A001',snap['refresh_message'])

    def test_other_control_change_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            f,d,alt=self.fixture(tmp);alt['candidate_fields'][1]['level_candidate']=123
            f.publish('result-2.json',alt);self.assertEqual(EquipmentView(f.path).read()['status'],'unavailable')

    def test_alternate_plan_replacement_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            f,d,alt=self.fixture(tmp);alt['transition_plan']['alternate_code']='CDEF';alt['declared_models'][0]['code']='CDEF';alt['candidate_fields'][0]['declared_catalogue_code']='CDEF'
            f.publish('result-2.json',alt);self.assertEqual(EquipmentView(f.path).read()['status'],'unavailable')

    def test_discovery_instead_of_pinned_refresh_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            f,d,alt=self.fixture(tmp);alt.update(preview_status='candidate-fields-observed',scan=d['scan'])
            f.publish('result-2.json',alt);self.assertEqual(EquipmentView(f.path).read()['status'],'unavailable')
