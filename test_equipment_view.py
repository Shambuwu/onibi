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
        data.update(measurement_kind='bounded-discovery', candidate_search_scope='partial-region-map-changed',
                    complete_candidate_cohorts=1, weapon_candidate_cohorts=1,
                    weapon_candidate_counts=[dict(role=r, header_hits_lower=1, cap_hit=False) for r in sorted(WEAPONS)],
                    scan=dict(coverage_complete=False, eligible_map_stable=None, stop='region-map-changed',
                              read_bytes=9500, eligible_bytes=10000, regions_completed=1,
                              skipped_changed_regions=1, eligible_regions=2))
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
        d.update(version='0.1.49',preview_status='candidate-fields-observed',candidate_search_scope='complete-observed-map',
                 scan=dict(coverage_complete=True, eligible_map_stable=True, stop='address-space-end',
                           read_bytes=10000, eligible_bytes=10000, regions_completed=2,
                           skipped_changed_regions=0, eligible_regions=2),transition_plan={'role':'melee_1','original_code':'A001','alternate_code':'BEEF'},transition_phase='baseline')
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

class ProducerEvidenceTests(unittest.TestCase):
    def reports(self, mode='stable', runs=1):
        from test_effect_observe import ANCHORS, MODELS, EffectProbeBackend, EffectEvidenceTests
        from equipment_observe import EquipmentPreviewSession
        backend = (EffectProbeBackend() if mode == 'stable'
                   else EffectEvidenceTests().changed_final_map_backend(fail=mode == 'failed'))
        session = EquipmentPreviewSession(backend, None, MODELS, effect_anchors=ANCHORS)
        return [session.measure(now=lambda: 0) for _ in range(runs)]

    def publish(self, reports, version=None):
        import onibi
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        files = SessionFiles(Path(tmp.name) / 'session')
        identity = dict(version=version or onibi.VERSION, session=files.token)
        files.publish('session.json', dict(identity, measurement='equipment-preview-header',
                      operation='refresh', max_runs=MAX_RUNS, session_seconds=900,
                      minimum_seconds_between_starts=120, offline_user_confirmed=True, inventory='unverified'))
        for n, report in enumerate(reports, 1):
            files.publish(f'result-{n}.json', dict(report, **identity, sequence=n, game='nioh2.exe',
                          build=dict(executable_sha256='a'*64, executable_size=1)))
        return EquipmentView(files.path)

    def reject(self, reports):
        view = self.publish(reports)
        snap = view.read()
        self.assertEqual((snap['status'], snap['rows']), ('unavailable', []))
        self.assertFalse(snap.get('can_request_refresh'))
        with self.assertRaises(ViewError):
            view.request_refresh()
        self.assertFalse(list(view.path.glob('request-*.json')))

    def test_three_final_map_states_and_local_expiration(self):
        for mode, text in [('stable', 'map unchanged'), ('changed', 'map changed'), ('failed', 'map query failed')]:
            with self.subTest(mode=mode):
                reports = self.reports(mode, 3)
                first = self.publish(reports[:1]).read()
                self.assertIn(text, first['detail'])
                self.assertEqual('Local effect check' in first['detail'], mode == 'changed')
                self.assertEqual('supports one hypothesis' in first['detail'], mode != 'failed')
                for n in (2, 3):
                    snap = self.publish(reports[:n]).read()
                    self.assertIn(text, snap['detail'])
                    self.assertNotIn('Local effect check', snap['detail'])
                    self.assertEqual('supports one hypothesis' in snap['detail'], mode == 'stable')
                    self.assertEqual(snap['can_request_refresh'], n < 3)

    def test_invalid_scan_and_candidate_accounting(self):
        for change in [dict(stop='read-failed'), dict(stop='partial-read'), dict(read_bytes=1),
                       dict(eligible_regions=True), dict(regions_completed=0), dict(skipped_changed_regions=1),
                       dict(eligible_map_stable=1), dict(eligible_map_recheck='query-failed'),
                       dict(final_map_added_or_changed_regions=False), dict(final_map_removed_or_changed_regions=1)]:
            with self.subTest(change=change):
                reports = self.reports()
                reports[0]['scan'].update(change)
                self.reject(reports)
        for change in [dict(cap_hit=True), dict(unaccounted_hits=1), dict(retained_candidates=0),
                       dict(header_hits_lower=True), dict(role=[])]:
            with self.subTest(change=change):
                reports = self.reports()
                reports[0]['weapon_candidate_counts'][0].update(change)
                self.reject(reports)
        for field in ('complete_candidate_cohorts', 'weapon_candidate_counts', 'measurement_kind'):
            reports = self.reports()
            del reports[0][field]
            self.reject(reports)

    def test_partial_requires_full_prerequisites_even_in_legacy_reports(self):
        for change in [dict(stop='read-failed'), dict(eligible_map_stable=False),
                       dict(read_bytes=9499), dict(skipped_changed_regions=0), dict(regions_completed=0)]:
            with self.subTest(change=change), tempfile.TemporaryDirectory() as tmp:
                files, report = EquipmentViewTests().fixture(tmp)
                report['scan'].update(change)
                files.publish('result-1.json', report)
                self.assertEqual(EquipmentView(files.path).read()['status'], 'unavailable')

    def test_no_local_check_on_failure_addition_or_refresh(self):
        reports = self.reports('changed', 2)
        reports[1]['local_effect_observation'] = reports[0]['local_effect_observation']
        self.reject(reports)
        failed = self.reports('failed')
        failed[0]['local_effect_observation'] = reports[0]['local_effect_observation']
        self.reject(failed)
        reports[0]['scan']['final_map_added_or_changed_regions'] = 1
        self.reject(reports[:1])
        reports = self.reports('changed')
        reports[0]['effect_observation'] = self.reports()[0]['effect_observation']
        self.reject(reports)

    def test_invalid_effect_shapes_and_false_summary(self):
        for change in [dict(match_state='ambiguous'), dict(probe_state='not-run'), dict(read_bytes=True),
                       dict(global_uniqueness_verified=True), dict(live_effect_layout_verified=True),
                       dict(orientations=[None]), dict(orientations=[])]:
            with self.subTest(change=change):
                reports = self.reports('changed')
                reports[0]['local_effect_observation'].update(change)
                self.reject(reports)
        reports = self.reports('changed')
        role = reports[0]['local_effect_observation']['orientations'][0]['roles'][0]
        role['groups'][0]['matching_declared_codes'] = []
        self.reject(reports)

    def test_new_reports_require_explicit_effect_states(self):
        for mode, key in [('stable', 'effect_observation'), ('changed', 'local_effect_observation')]:
            reports = self.reports(mode)
            del reports[0][key]['match_state'], reports[0][key]['probe_state']
            self.reject(reports)
            # Those fields were not present in legacy v0.1.57 reports.
            for field in ('effect_observation','local_effect_observation'):
                if field in reports[0]:
                    reports[0][field].pop('match_state',None)
                    reports[0][field].pop('probe_state',None)
            self.assertTrue(self.publish(reports,'0.1.57').read().get('can_request_refresh'))

    def test_wrong_types_do_not_escape_view_or_enable_request(self):
        for field in ('declared_role', 'level_candidate', 'weapon_familiarity_candidate'):
            reports = self.reports()
            reports[0]['candidate_fields'][0][field] = []
            self.reject(reports)
        reports = self.reports()
        reports[0]['declared_models'][0]['code'] = 1234
        self.reject(reports)
        for field, value in [('version', []), ('session', 1), ('max_runs', 3.0)]:
            view = self.publish(self.reports())
            path = view.path / 'session.json'
            path.write_text(json.dumps({**json.loads(path.read_text()), field:value}))
            self.assertEqual(view.read()['status'], 'unavailable')
            with self.assertRaises(ViewError):
                view.request_refresh()

    def test_refresh_requires_same_discovery_and_unbroken_chain(self):
        reports = self.reports(runs=2)
        reports[1]['discovery_scan'] = dict(reports[0]['scan'], read_bytes=42, eligible_bytes=42)
        self.reject(reports)
        reports = self.reports(runs=2)
        reports[1] = reports[0]
        self.reject(reports)
        reports = self.reports(runs=3)
        reports[1].update(preview_status='withheld', candidate_fields=[],
                          effect_observation=self.reports('failed', 2)[1]['effect_observation'])
        self.reject(reports)
        reports = self.reports('changed', 2)
        reports[1]['effect_observation'] = self.reports()[0]['effect_observation']
        self.reject(reports)

    def test_stale_button_and_stale_refresh_request(self):
        view = self.publish(self.reports())
        captured = (view.path/'result-1.json').stat().st_mtime
        self.assertTrue(view.read(now=lambda:captured+150)['can_request_refresh'])
        self.assertTrue(view.read(now=lambda:captured-0.5)['can_request_refresh'])
        for delta in (151, -5):
            now = lambda: captured + delta
            self.assertFalse(view.read(now=now)['can_request_refresh'])
            with self.assertRaises(ViewError):
                view.request_refresh(now=now)
        self.assertFalse((view.path/'request-2.json').exists())

    def test_ambiguous_effects_are_visible_without_preference(self):
        import copy
        reports = self.reports('changed')
        effect = reports[0]['local_effect_observation']
        other = copy.deepcopy(effect['orientations'][0])
        other['orientation_hypothesis'] = 'reversed-word'
        for role in other['roles']:
            for group in role['groups']:
                group['matching_declared_codes'][0]['candidate_slot_index'] += 2
        effect['orientations'].append(other)
        effect['match_state'] = 'ambiguous'
        snap = self.publish(reports).read()
        self.assertIn('ambiguous (both hypotheses)', snap['detail'])
        self.assertNotIn('supports one hypothesis', snap['detail'])
        effect['selected_orientation'] = 'catalogue-word'
        self.reject(reports)

    def test_read_failure_after_accepted_report_blocks_next_effects(self):
        reports = self.reports(runs=3)
        reports[1]['effect_observation'].update(status='withheld', reason='mapping-or-fields-changed',
            probe_state='interrupted', match_state='withheld', orientations=[], read_bytes=16)
        self.assertIn('interrupted', self.publish(reports[:2]).read()['detail'])
        self.reject(reports)
        reports[2]['effect_observation'] = self.reports('failed', 2)[1]['effect_observation']
        self.assertIn('not run', self.publish(reports).read()['detail'])

    def test_new_measurement_between_display_and_click_blocks_request(self):
        reports = self.reports(runs=2)
        view = self.publish(reports)
        path = view.path / 'result-2.json'
        pending = path.with_suffix('.pending')
        path.rename(pending)
        self.assertTrue(view.read()['can_request_refresh'])
        pending.rename(path)
        with self.assertRaises(ViewError):
            view.request_refresh()
        self.assertFalse(list(view.path.glob('request-*.json')))

    def test_removed_closure_cannot_reopen_session(self):
        view = self.publish(self.reports())
        data = json.loads((view.path/'session.json').read_text())
        closed = view.path/'closed.json'
        closed.write_text(json.dumps(dict(version=data['version'], session=data['session'], measurements=1)))
        self.assertTrue(view.read()['closed'])
        closed.rename(view.path/'moved.json')
        with self.assertRaises(ViewError):
            view.request_refresh()
        self.assertFalse((view.path/'request-2.json').exists())

    def test_effect_controls_cannot_change_across_refresh(self):
        reports = self.reports(runs=2)
        for row in reports[1]['effect_observation']['orientations']:
            row['roles'][0]['groups'][0]['declared_effect_label'] = 'Fictional replacement'
        self.reject(reports)

    def test_legacy_effects_derive_support_and_keep_unconfirmed_map_unknown(self):
        for revision in range(52, 58):
            for mode in ('stable', 'changed'):
                with self.subTest(revision=revision, mode=mode):
                    reports = self.reports(mode)
                    report = reports[0]
                    if revision < 56:
                        for key in ('final_map_added_or_changed_regions','final_map_removed_or_changed_regions'):
                            del report['scan'][key]
                        for row in report['weapon_candidate_counts']:
                            del row['retained_candidates'], row['unaccounted_hits']
                    if revision < 55:
                        del report['scan']['eligible_map_recheck']
                        report.pop('local_effect_observation', None)
                    for key in ('effect_observation', 'local_effect_observation'):
                        if key in report:
                            del report[key]['probe_state'], report[key]['match_state']
                    snap = self.publish(reports, f'0.1.{revision}').read()
                    self.assertTrue(snap.get('can_request_refresh'),str(snap))
                    if revision < 55 and mode == 'changed':
                        self.assertIn('unconfirmed', snap['detail'])
                        self.assertNotIn('map changed', snap['detail'])
                    else:
                        self.assertIn('supports one hypothesis', snap['detail'])
