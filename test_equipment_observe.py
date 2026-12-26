import json,struct,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from anchor_observe import AnchorError
from equipment_observe import run_equipment_preview,parse_models,ROLES,STRIDE
from test_scaled_record import Backend,BASE

MODELS=[f'{r}|A0{i+1:02X}' for i,r in enumerate(r for r in ROLES if r!='head')]
class EquipmentBackend(Backend):
    def __init__(self):
        super().__init__();self.data[:]=b'\0'*len(self.data)
        self.fill(512)
    def fill(self,start):
        for i,raw in enumerate(MODELS):
            at=start+i*STRIDE;self.data[at:at+2]=bytes.fromhex(raw.split('|')[1]);struct.pack_into('<H',self.data,at+6,51+i);struct.pack_into('<I',self.data,at+12,1200+100*i)

class EquipmentPreviewTests(unittest.TestCase):
    def test_reads_unknown_levels_without_user_supplied_values(self):
        b=EquipmentBackend();r=run_equipment_preview(b,None,MODELS,now=lambda:0)
        self.assertEqual(r['preview_status'],'candidate-fields-observed');self.assertEqual(r['omitted_roles'],['head']);self.assertEqual([x['level_candidate'] for x in r['candidate_fields']],list(range(51,61)));self.assertEqual([x['weapon_familiarity_candidate'] for x in r['candidate_fields'][:4]],[12,13,14,15]);self.assertTrue(all(x['weapon_familiarity_candidate'] is None for x in r['candidate_fields'][4:]));self.assertFalse(r['live_layout_verified'])
    def test_missing_model_withheld(self):
        b=EquipmentBackend();b.data[512+9*STRIDE:512+9*STRIDE+2]=b'\0\0'
        self.assertEqual(run_equipment_preview(b,None,MODELS,now=lambda:0)['reason'],'no-unique-complete-cohort')
    def test_duplicate_full_cohorts_withheld(self):
        b=EquipmentBackend();b.fill(5002)
        self.assertEqual(run_equipment_preview(b,None,MODELS,now=lambda:0)['reason'],'no-unique-complete-cohort')
    def test_duplicate_extra_withheld(self):
        b=EquipmentBackend();a=512+11*STRIDE;b.data[a:a+2]=bytes.fromhex(MODELS[4].split('|')[1]);struct.pack_into('<H',b.data,a+6,56)
        self.assertEqual(run_equipment_preview(b,None,MODELS,now=lambda:0)['reason'],'ambiguous-extra-model-candidates')
    def test_incomplete_coverage_withheld(self):
        self.assertEqual(run_equipment_preview(EquipmentBackend(),None,MODELS,now=lambda:0,budget=4096)['reason'],'scan-incomplete')
    def test_changed_weapon_value_withheld(self):
        b=EquipmentBackend();old=b.read_exact
        def read(h,a,n):
            if a==BASE+512 and n==16:struct.pack_into('<H',b.data,512+6,99)
            return old(h,a,n)
        b.read_exact=read;self.assertEqual(run_equipment_preview(b,None,MODELS,now=lambda:0)['reason'],'candidate-map-or-fields-changed')
    def test_unaccounted_candidate_blocks_even_single_known_cohort(self):
        from equipment_observe import Evidence
        old=Evidence.collect
        def collect(self,*a,**kw):
            old(self,*a,**kw)
            self.hits['melee_1']+=1
        with patch.object(Evidence,'collect',collect):
            r=run_equipment_preview(EquipmentBackend(),None,MODELS,now=lambda:0)
        self.assertEqual(r['preview_status'],'withheld')
        self.assertEqual(r['reason'],'candidate-accounting-mismatch')
        self.assertEqual(r['candidate_fields'],[])
        self.assertGreater(r['weapon_candidate_counts'][0]['unaccounted_hits'],0)

    def test_invalid_declarations(self):
        for m in (MODELS[:9],MODELS[:-1]+['head|630000000'],MODELS[:-1]+['accessory_2|01A0']):
            with self.assertRaises(AnchorError):parse_models(m)
    def test_full_cli_protocol(self):
        import onibi,diagnostic_session
        real_session=diagnostic_session.run_session
        def stop(_):raise KeyboardInterrupt
        def session(*a,**kw):kw.update(now=lambda:0,sleep=stop,report=lambda _:None);return real_session(*a,**kw)
        with tempfile.TemporaryDirectory() as tmp:
            target=Path(tmp)/'equipment-test'
            args=['diagnostic-session','--measurement','equipment-preview','--offline','--expected-build','a'*64,'--expected-size','1','--session-dir',str(target)]
            for m in MODELS:args.extend(['--equipment-model',m])
            with patch.object(onibi,'WinReadOnly',return_value=EquipmentBackend()),patch.object(onibi,'select_game',return_value=7),patch.object(onibi,'fingerprint_file',return_value={'executable_sha256':'a'*64,'executable_size':1}),patch.object(diagnostic_session,'run_session',side_effect=session):self.assertEqual(onibi.main(args),0)
            manifest=json.loads((target/'session.json').read_text());data=json.loads((target/'result-1.json').read_text());closed=json.loads((target/'closed.json').read_text())
            self.assertEqual(manifest['measurement'],'equipment-preview-header');self.assertEqual(data['status'],'equipment-preview-observation');self.assertEqual(data['session'],manifest['session']);self.assertEqual(data['sequence'],1);self.assertEqual(closed['measurements'],1);self.assertEqual(data['candidate_fields'][0]['level_candidate'],51)

    def test_partial_changed_small_region_stable_candidate_is_provisional(self):
        b=EquipmentBackend()
        from anchor_observe import Region
        extra=Region(BASE+12288,64,0x1000,0x04,0x20000);b.map.append(extra)
        old=b.region_at
        def region(h,a):
            if a==extra.base:return Region(extra.base,64,0x1000,0x02,0x20000)
            return old(h,a)
        b.region_at=region
        r=run_equipment_preview(b,None,MODELS,now=lambda:0)
        self.assertEqual(r['scan']['stop'],'region-map-changed')
        self.assertFalse(r['scan']['coverage_complete']);self.assertEqual(r['preview_status'],'candidate-fields-observed-partial-scan');self.assertEqual(len(r['candidate_fields']),10);self.assertEqual(r['candidate_search_scope'],'partial-region-map-changed');self.assertFalse(r['global_uniqueness_verified'])
    def test_large_changed_region_not_relaxed(self):
        b=EquipmentBackend()
        from anchor_observe import Region
        extra=Region(BASE+12288,32768,0x1000,0x04,0x20000);b.map.append(extra)
        old=b.region_at
        def region(h,a):
            if a==extra.base:return Region(extra.base,32768,0x1000,0x02,0x20000)
            return old(h,a)
        b.region_at=region
        r=run_equipment_preview(b,None,MODELS,now=lambda:0)
        self.assertEqual(r['reason'],'scan-incomplete');self.assertEqual(r['candidate_fields'],[])

class PinnedPreviewTests(unittest.TestCase):
    def test_only_exact_cohort_headers_on_refresh(self):
        from equipment_observe import EquipmentPreviewSession
        b=EquipmentBackend();s=EquipmentPreviewSession(b,None,MODELS)
        first=s.measure(now=lambda:0);self.assertEqual(first['measurement_kind'],'bounded-discovery')
        b.reads.clear();struct.pack_into('<I',b.data,512+12,1555)
        r=s.measure(now=lambda:0)
        self.assertEqual(r['preview_status'],'candidate-fields-observed-pinned-refresh');self.assertEqual(r['refresh_read_bytes'],320)
        self.assertEqual(r['candidate_fields'][0]['weapon_familiarity_candidate'],15);self.assertIsNone(r['scan']);self.assertFalse(r['global_uniqueness_verified'])
        self.assertEqual(len(b.reads),20);self.assertTrue(all(n==16 for a,n in b.reads));self.assertEqual(set(a for a,n in b.reads),{BASE+512+i*136 for i in range(10)})
    def test_model_change_stops_permanently_no_rescan(self):
        from equipment_observe import EquipmentPreviewSession
        b=EquipmentBackend();s=EquipmentPreviewSession(b,None,MODELS);s.measure(now=lambda:0)
        b.data[512:514]=b'\x11\x22';b.reads.clear();r=s.measure(now=lambda:0)
        self.assertEqual(r['reason'],'pinned-map-model-or-fields-changed');self.assertEqual(r['candidate_fields'],[]);self.assertLessEqual(len(b.reads),10)
        b.fill(512);b.reads.clear();self.assertEqual(s.measure(now=lambda:0)['reason'],'no-valid-pinned-cohort');self.assertEqual(b.reads,[])
    def test_mapping_change_no_header_reads(self):
        from equipment_observe import EquipmentPreviewSession
        from anchor_observe import Region
        b=EquipmentBackend();s=EquipmentPreviewSession(b,None,MODELS);s.measure(now=lambda:0);b.map[0]=Region(BASE,8192,0x1000,0x02,0x20000);b.reads.clear()
        r=s.measure(now=lambda:0);self.assertEqual(r['reason'],'pinned-map-model-or-fields-changed');self.assertEqual(b.reads,[])
    def test_unstable_refresh_withheld(self):
        from equipment_observe import EquipmentPreviewSession
        b=EquipmentBackend();s=EquipmentPreviewSession(b,None,MODELS);s.measure(now=lambda:0);old=b.read_exact;visits=0
        def read(h,a,n):
            nonlocal visits
            if a==BASE+512 and n==16:
                visits+=1;struct.pack_into('<I',b.data,512+12,1200+visits)
            return old(h,a,n)
        b.read_exact=read;r=s.measure(now=lambda:0);self.assertEqual(r['preview_status'],'withheld');self.assertEqual(r['candidate_fields'],[])
    def test_no_discovery_retry_on_initial_failure(self):
        from equipment_observe import EquipmentPreviewSession
        b=EquipmentBackend();b.data[512:514]=b'\0\0';s=EquipmentPreviewSession(b,None,MODELS);self.assertEqual(s.measure(now=lambda:0)['preview_status'],'withheld');b.fill(512);b.reads.clear();self.assertEqual(s.measure(now=lambda:0)['reason'],'no-valid-pinned-cohort');self.assertEqual(b.reads,[])
    def test_limit_two_refreshes(self):
        from equipment_observe import EquipmentPreviewSession
        b=EquipmentBackend();s=EquipmentPreviewSession(b,None,MODELS);s.measure(now=lambda:0);s.measure(now=lambda:0);s.measure(now=lambda:0);b.reads.clear();self.assertEqual(s.measure(now=lambda:0)['reason'],'no-valid-pinned-cohort');self.assertEqual(b.reads,[])
    def test_real_binder_session_request_reuses_cohort(self):
        import diagnostic_session
        from full_reference_observe import bind_game_full_reference
        b=EquipmentBackend();clock=[0.0]
        with tempfile.TemporaryDirectory() as tmp:
            target=Path(tmp)/'refresh-test'
            def sleep(n):
                clock[0]+=n
                if clock[0]==120:
                    manifest=json.loads((target/'session.json').read_text());(target/'request-2.json').write_text(json.dumps({'session':manifest['session'],'operation':'refresh','sequence':2}));struct.pack_into('<I',b.data,512+12,1888);b.reads.clear()
                if clock[0]>120:raise KeyboardInterrupt
            with bind_game_full_reference(b,None,None,'a'*64,1,select_game=lambda p:7,fingerprint_file=lambda p:{'executable_sha256':'a'*64,'executable_size':1},preset='equipment-preview',equipment_models=MODELS) as measure:
                result=diagnostic_session.run_session(target,measure,'test',measurement='equipment-preview-header',now=lambda:clock[0],sleep=sleep,report=lambda _:None)
            self.assertEqual(result['measurements'],2)
            first=json.loads((target/'result-1.json').read_text());second=json.loads((target/'result-2.json').read_text())
            self.assertEqual(first['measurement_kind'],'bounded-discovery');self.assertEqual(second['measurement_kind'],'pinned-cohort-refresh');self.assertEqual(second['candidate_fields'][0]['weapon_familiarity_candidate'],18);self.assertEqual(second['refresh_read_bytes'],320);self.assertEqual(len(b.reads),20)

class ControlledSwapTests(unittest.TestCase):
    def start(self):
        from equipment_observe import EquipmentPreviewSession
        b=EquipmentBackend();s=EquipmentPreviewSession(b,None,MODELS,swap='melee_1|BEEF')
        self.assertEqual(s.measure(now=lambda:0)['transition_phase'],'baseline')
        return b,s

    def alternate(self,b):
        b.data[512:514]=bytes.fromhex('BEEF');struct.pack_into('<H',b.data,518,123);struct.pack_into('<I',b.data,524,4999)

    def test_exact_alternate_and_restore(self):
        b,s=self.start();self.alternate(b);b.reads.clear()
        alt=s.measure(now=lambda:0);self.assertEqual(alt['preview_status'],'candidate-fields-observed-pinned-refresh')
        self.assertEqual(alt['transition_phase'],'alternate');self.assertEqual(alt['candidate_fields'][0]['declared_catalogue_code'],'BEEF')
        self.assertEqual(alt['candidate_fields'][0]['level_candidate'],123);self.assertEqual(alt['candidate_fields'][0]['weapon_familiarity_candidate'],49)
        self.assertEqual(alt['refresh_read_bytes'],320);self.assertEqual(len(b.reads),20)
        b.fill(512);b.reads.clear();restored=s.measure(now=lambda:0)
        self.assertEqual(restored['transition_phase'],'restored');self.assertEqual(restored['candidate_fields'][0]['level_candidate'],51)
        self.assertEqual(restored['candidate_fields'][0]['declared_catalogue_code'],'A001');self.assertEqual(len(b.reads),20)
        self.assertFalse(restored['live_layout_verified']);self.assertEqual(restored['inventory'],'unverified')

    def test_no_swap_withheld_and_never_rediscovered(self):
        b,s=self.start();self.assertEqual(s.measure(now=lambda:0)['preview_status'],'withheld')
        self.alternate(b);b.reads.clear();self.assertEqual(s.measure(now=lambda:0)['reason'],'no-valid-pinned-cohort');self.assertEqual(b.reads,[])

    def test_other_role_change_withheld(self):
        b,s=self.start();self.alternate(b);struct.pack_into('<H',b.data,512+136+6,200)
        result=s.measure(now=lambda:0);self.assertEqual(result['preview_status'],'withheld');self.assertEqual(result['candidate_fields'],[])

    def test_wrong_return_fields_withheld(self):
        b,s=self.start();self.alternate(b);self.assertTrue(s.measure(now=lambda:0)['candidate_fields'])
        b.fill(512);struct.pack_into('<I',b.data,524,1201)
        self.assertEqual(s.measure(now=lambda:0)['preview_status'],'withheld')

    def test_alternate_must_be_predeclared_unique(self):
        from equipment_observe import EquipmentPreviewSession
        for raw in ('bad|BEEF','melee_1|A001','melee_1|02A0','head|BEEF','melee_1|unknown'):
            with self.assertRaises(AnchorError):EquipmentPreviewSession(EquipmentBackend(),None,MODELS,swap=raw)

    def test_incomplete_baseline_cannot_be_used(self):
        from equipment_observe import EquipmentPreviewSession
        from anchor_observe import Region
        b=EquipmentBackend();extra=Region(BASE+12288,64,0x1000,0x04,0x20000);b.map.append(extra);old=b.region_at
        b.region_at=lambda h,a:Region(extra.base,64,0x1000,0x02,0x20000) if a==extra.base else old(h,a)
        s=EquipmentPreviewSession(b,None,MODELS,swap='melee_1|BEEF')
        self.assertEqual(s.measure(now=lambda:0)['reason'],'transition-requires-stable-complete-baseline')
        b.reads.clear();self.assertEqual(s.measure(now=lambda:0)['reason'],'no-valid-pinned-cohort');self.assertEqual(b.reads,[])

    def test_cli_swap_fixed_refresh_requests(self):
        import onibi,diagnostic_session
        from equipment_view import EquipmentView
        b=EquipmentBackend();clock=[0.0]
        real=diagnostic_session.run_session
        with tempfile.TemporaryDirectory() as tmp:
            target=Path(tmp)/'transition'
            def sleep(n):
                clock[0]+=n
                if clock[0] in (120,240):
                    if clock[0]==120:self.alternate(b)
                    else:b.fill(512)
                    viewer=EquipmentView(target)
                    preview=viewer.read()
                    self.assertTrue(preview.get('can_request_refresh'),str(preview))
                    viewer.request_refresh()
            def session(*a,**kw):kw.update(now=lambda:clock[0],sleep=sleep,report=lambda _:None);return real(*a,**kw)
            args=['diagnostic-session','--measurement','equipment-preview','--offline','--expected-build','a'*64,'--expected-size','1','--session-dir',str(target),'--equipment-swap','melee_1|BEEF']
            for m in MODELS:args.extend(['--equipment-model',m])
            with patch.object(onibi,'WinReadOnly',return_value=b),patch.object(onibi,'select_game',return_value=7),patch.object(onibi,'fingerprint_file',return_value={'executable_sha256':'a'*64,'executable_size':1}),patch.object(diagnostic_session,'run_session',side_effect=session):self.assertEqual(onibi.main(args),0)
            snap=EquipmentView(target).read()
            self.assertEqual(snap['sequence'],3);self.assertTrue(snap['closed']);self.assertEqual(snap['rows'][0]['code'],'A001')
            self.assertEqual(json.loads((target/'result-2.json').read_text())['candidate_fields'][0]['declared_catalogue_code'],'BEEF')
