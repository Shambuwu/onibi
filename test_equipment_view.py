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
