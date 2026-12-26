import json,struct,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from anchor_observe import AnchorError,Region
from equipment_observe import EquipmentPreviewSession,parse_models,STRIDE
from effect_observe import parse_effect_anchors
from test_equipment_observe import EquipmentBackend,MODELS
from test_scaled_record import BASE

ANCHORS=["melee_1|Fiction affix A|ABCD,AAED","melee_1|Fiction affix B|12FD",
         "ranged_1|Fiction affix C|8899","ranged_1|Fiction affix D|7654"]

class EffectProbeBackend(EquipmentBackend):
    def __init__(self):
        super().__init__()
        self.fill_effects()
    def fill_effects(self,reverse=False):
        for row,codes in [(0,("AAED","12FD")),(2,("8899","7654"))]:
            for i,code in enumerate(codes):
                b=bytes.fromhex(code)
                val=int.from_bytes(b[::-1] if reverse else b,"big")
                struct.pack_into("<I",self.data,512+row*STRIDE+48+i*12,val)
                struct.pack_into("<I",self.data,512+row*STRIDE+52+i*12,0xF1234567)

class EffectEvidenceTests(unittest.TestCase):
    def test_exact_known_group_codes_only(self):
        b=EffectProbeBackend();s=EquipmentPreviewSession(b,None,MODELS,effect_anchors=ANCHORS)
        r=s.measure(now=lambda:0);e=r["effect_observation"]
        self.assertEqual(e["status"],"known-effect-id-candidates-observed")
        self.assertEqual([o["all_declared_groups_once"] for o in e["orientations"]],[True,False])
        self.assertEqual(e["read_bytes"],2*2*(16+28+16))
        match=e["orientations"][0]["roles"][0]["groups"][0]["matching_declared_codes"]
        self.assertEqual(match,[{"candidate_slot_index":0,"declared_code":"AAED"}])
        self.assertNotIn(str(0xF1234567),json.dumps(e));self.assertFalse(e["live_effect_layout_verified"])
        self.assertFalse(r["live_layout_verified"]);self.assertEqual(r["inventory"],"unverified")

    def test_reversed_order_distinguished(self):
        b=EffectProbeBackend();b.fill_effects(reverse=True);r=EquipmentPreviewSession(b,None,MODELS,effect_anchors=ANCHORS).measure(now=lambda:0)
        self.assertEqual([o["all_declared_groups_once"] for o in r["effect_observation"]["orientations"]],[False,True])

    def test_nonzero_high_word_not_an_id_match(self):
        b=EffectProbeBackend();struct.pack_into("<I",b.data,512+48,0x0001AAED)
        r=EquipmentPreviewSession(b,None,MODELS,effect_anchors=ANCHORS).measure(now=lambda:0)
        e=r["effect_observation"]
        self.assertEqual(e["orientations"][0]["roles"][0]["groups"][0]["matching_declared_codes"],[])
        self.assertFalse(e["orientations"][0]["all_declared_groups_once"])
        self.assertNotIn(str(0x0001AAED),json.dumps(e))

    def test_duplicate_group_hit_cannot_be_unique(self):
        b=EffectProbeBackend();struct.pack_into("<I",b.data,512+48+2*12,0xAAED)
        r=EquipmentPreviewSession(b,None,MODELS,effect_anchors=ANCHORS).measure(now=lambda:0)
        self.assertFalse(r["effect_observation"]["orientations"][0]["all_declared_groups_once"])

    def test_refresh_rechecks_current_fields_without_magnitude_reads(self):
        b=EffectProbeBackend();s=EquipmentPreviewSession(b,None,MODELS,effect_anchors=ANCHORS)
        s.measure(now=lambda:0);b.reads.clear();struct.pack_into("<I",b.data,512+12,1555)
        r=s.measure(now=lambda:0);e=r["effect_observation"]
        self.assertEqual(e["status"],"known-effect-id-candidates-observed")
        self.assertEqual(r["refresh_read_bytes"],320);self.assertEqual(e["read_bytes"],240)
        exact={BASE+512+i*STRIDE for i in range(len(MODELS))}
        words={BASE+512+i*STRIDE+48+j*12 for i in (0,2) for j in range(7)}
        self.assertTrue(all((n==16 and a in exact) or (n==4 and a in words) for a,n in b.reads))

    def test_effect_drift_withholds_without_retries(self):
        b=EffectProbeBackend();s=EquipmentPreviewSession(b,None,MODELS,effect_anchors=ANCHORS)
        s.measure(now=lambda:0);old=b.read_exact;visits=0
        def read(h,a,n):
            nonlocal visits
            if a==BASE+512+48 and n==4:
                visits+=1;struct.pack_into("<I",b.data,512+48,0xAAED if visits==1 else 0xABCD)
            return old(h,a,n)
        b.read_exact=read;r=s.measure(now=lambda:0)
        self.assertEqual(r["effect_observation"]["status"],"withheld");self.assertEqual(r["effect_observation"]["orientations"],[])
        r=s.measure(now=lambda:0);self.assertEqual(r["effect_observation"]["read_bytes"],0)

    def test_partial_baseline_does_not_read_effect_words(self):
        b=EffectProbeBackend();extra=Region(BASE+12288,64,0x1000,0x04,0x20000);b.map.append(extra);old=b.region_at
        b.region_at=lambda h,a:Region(extra.base,64,0x1000,0x02,0x20000) if a==extra.base else old(h,a)
        r=EquipmentPreviewSession(b,None,MODELS,effect_anchors=ANCHORS).measure(now=lambda:0)
        self.assertEqual(r["preview_status"],"candidate-fields-observed-partial-scan");self.assertEqual(r["effect_observation"]["read_bytes"],0);self.assertNotIn('local_effect_observation',r)

    def changed_final_map_backend(self,fail=False):
        b=EffectProbeBackend()
        b.map[1]=Region(BASE+8192,4096,0x1000,0x04,0x20000)
        old=b.regions;calls=0
        def regions(h):
            nonlocal calls
            calls+=1
            if calls>=2:
                if fail:raise OSError("map query failed")
                return iter([b.map[0]])
            return old(h)
        b.regions=regions
        return b

    def test_complete_changed_final_map_only_positive_local_effects(self):
        b=self.changed_final_map_backend();s=EquipmentPreviewSession(b,None,MODELS,effect_anchors=ANCHORS)
        r=s.measure(now=lambda:0)
        self.assertTrue(r['scan']['coverage_complete'])
        self.assertEqual(r['scan']['eligible_map_recheck'],'changed')
        self.assertEqual(r['effect_observation']['status'],'withheld')
        self.assertEqual(r['effect_observation']['read_bytes'],0)
        local=r['local_effect_observation']
        self.assertEqual(local['status'],'known-local-effect-id-candidates-observed')
        self.assertFalse(local['global_uniqueness_verified']);self.assertFalse(local['live_effect_layout_verified'])
        self.assertEqual(local['read_bytes'],240)
        self.assertEqual([x['orientation_hypothesis'] for x in local['orientations']],['catalogue-word'])
        self.assertNotIn(str(0xF1234567),json.dumps(local))
        b.reads.clear();refresh=s.measure(now=lambda:0)
        self.assertNotIn('local_effect_observation',refresh)
        self.assertEqual(refresh['effect_observation']['read_bytes'],0)
        self.assertTrue(all(n==16 for _,n in b.reads))

    def test_new_final_region_with_missing_competitor_withholds_effects(self):
        b=EffectProbeBackend();b.data.extend(bytes(4096));b.fill(8192+512)
        competitor=Region(BASE+8192,4096,0x1000,0x04,0x20000)
        b.map[1]=competitor;old=b.regions;calls=0
        def regions(h):
            nonlocal calls
            calls+=1
            return iter([b.map[0]]) if calls==1 else old(h)
        b.regions=regions
        r=EquipmentPreviewSession(b,None,MODELS,effect_anchors=ANCHORS).measure(now=lambda:0)
        self.assertEqual(calls,2)
        self.assertTrue(r['scan']['coverage_complete'])
        self.assertEqual(r['scan']['final_map_added_or_changed_regions'],1)
        self.assertEqual(r['effect_observation']['status'],'withheld')
        self.assertNotIn('local_effect_observation',r)
        self.assertFalse(any(n==4 for _,n in b.reads))

    def test_final_map_query_failure_never_reads_local_effects(self):
        b=self.changed_final_map_backend(fail=True)
        r=EquipmentPreviewSession(b,None,MODELS,effect_anchors=ANCHORS).measure(now=lambda:0)
        self.assertEqual(r['scan']['eligible_map_recheck'],'query-failed')
        self.assertEqual(r['effect_observation']['status'],'withheld');self.assertNotIn('local_effect_observation',r)
        self.assertFalse(any(n==4 for _,n in b.reads))

    def test_missing_local_effect_is_not_negative_evidence(self):
        b=self.changed_final_map_backend();struct.pack_into('<I',b.data,512+48,0)
        r=EquipmentPreviewSession(b,None,MODELS,effect_anchors=ANCHORS).measure(now=lambda:0)
        local=r['local_effect_observation'];self.assertEqual(local['status'],'withheld')
        self.assertEqual(local['reason'],'no-fully-corroborated-local-orientation')
        self.assertEqual(local['orientations'],[]);self.assertEqual(local['read_bytes'],240)

    def test_local_effect_changed_between_reads_withholds(self):
        b=self.changed_final_map_backend();old=b.read_exact;visits=0
        def read(h,a,n):
            nonlocal visits
            if a==BASE+512+48 and n==4:
                visits+=1;struct.pack_into('<I',b.data,512+48,0xAAED if visits==1 else 0xABCD)
            return old(h,a,n)
        b.read_exact=read;r=EquipmentPreviewSession(b,None,MODELS,effect_anchors=ANCHORS).measure(now=lambda:0)
        self.assertEqual(r['local_effect_observation']['status'],'withheld')
        self.assertEqual(r['local_effect_observation']['orientations'],[])

    def test_ambiguous_local_equipment_never_reads_effect_words(self):
        b=self.changed_final_map_backend();b.fill(5002)
        r=EquipmentPreviewSession(b,None,MODELS,effect_anchors=ANCHORS).measure(now=lambda:0)
        self.assertEqual(r['preview_status'],'withheld');self.assertNotIn('local_effect_observation',r)
        self.assertFalse(any(n==4 for _,n in b.reads))

    def test_unrelated_or_ambiguous_declarations_rejected(self):
        for data in (ANCHORS[:2],ANCHORS[:3]+["not-a-role|x|4567"],ANCHORS[:3]+["ranged_1|Fiction affix C|7654"],
                     ["melee_1|x|ABCD,CDAB",*ANCHORS[1:]],["melee_1|x|ABCD", "melee_1|y|CDAB",*ANCHORS[2:]]):
            with self.assertRaises(AnchorError):parse_effect_anchors(data,parse_models(MODELS))
        with self.assertRaises(AnchorError):EquipmentPreviewSession(EffectProbeBackend(),None,MODELS,swap="melee_1|BEEF",effect_anchors=ANCHORS)

    def test_between_round_header_drift_invalidates_regular_and_local(self):
        for local in (False, True):
            with self.subTest(local=local):
                backend = self.changed_final_map_backend() if local else EffectProbeBackend()
                session = EquipmentPreviewSession(backend, None, MODELS, effect_anchors=ANCHORS)
                original = backend.read_exact
                words = 0

                def read(handle, address, size):
                    nonlocal words
                    if size == 4:
                        words += 1
                        # After the first role's two equal headers, before round two.
                        if words == 8:
                            backend.data[512 + 3] ^= 1
                    return original(handle, address, size)

                backend.read_exact = read
                report = session.measure(now=lambda: 0)
                effect = report['local_effect_observation' if local else 'effect_observation']
                self.assertEqual(effect['status'], 'withheld')
                self.assertEqual(effect['probe_state'], 'interrupted')
                self.assertEqual(effect['match_state'], 'withheld')
                self.assertEqual(effect['orientations'], [])
                self.assertEqual((words, effect['read_bytes']), (28, 240))
                json.dumps(report)  # internal headers never enter the report
                backend.reads.clear()
                again = session.measure(now=lambda: 0)
                self.assertNotIn('local_effect_observation', again)
                self.assertEqual(again['effect_observation']['probe_state'], 'not-run')
                self.assertEqual([n for _, n in backend.reads], [16] * 20)

    def test_both_orientations_retained_without_selection(self):
        for local in (False, True):
            with self.subTest(local=local):
                backend = self.changed_final_map_backend() if local else EffectProbeBackend()
                for row in (0, 2):
                    for offset in (48, 60):
                        start = 512 + row * STRIDE + offset
                        backend.data[start+24:start+26] = backend.data[start:start+2][::-1]
                session = EquipmentPreviewSession(backend, None, MODELS, effect_anchors=ANCHORS)
                report = session.measure(now=lambda: 0)
                effect = report['local_effect_observation' if local else 'effect_observation']
                self.assertEqual((effect['probe_state'], effect['match_state']), ('completed', 'ambiguous'))
                self.assertEqual([o['all_declared_groups_once'] for o in effect['orientations']], [True, True])
                self.assertNotIn('selected_orientation', effect)
                self.assertEqual(effect['read_bytes'], 240)
                self.assertFalse(effect['live_effect_layout_verified'])

    def test_inconclusive_is_neither_positive_nor_absence(self):
        for local in (False, True):
            with self.subTest(local=local):
                backend = self.changed_final_map_backend() if local else EffectProbeBackend()
                backend.data[512 + 48:512 + 52] = bytes(4)
                session = EquipmentPreviewSession(backend, None, MODELS, effect_anchors=ANCHORS)
                report = session.measure(now=lambda: 0)
                effect = report['local_effect_observation' if local else 'effect_observation']
                self.assertEqual(effect['probe_state'], 'completed')
                self.assertEqual(effect['match_state'], 'inconclusive')
                self.assertEqual(effect['status'], 'withheld' if local else 'inconclusive')
                self.assertEqual(len(effect['orientations']), 0 if local else 2)
                self.assertEqual(report['inventory'], 'unverified')

    def test_cli_observation(self):
        import onibi,diagnostic_session
        real=diagnostic_session.run_session
        def stop(_):raise KeyboardInterrupt
        def session(*a,**kw):kw.update(now=lambda:0,sleep=stop,report=lambda _:None);return real(*a,**kw)
        with tempfile.TemporaryDirectory() as tmp:
            target=Path(tmp)/"effect-evidence"
            args=["diagnostic-session","--measurement","equipment-preview","--offline","--expected-build","a"*64,"--expected-size","1","--session-dir",str(target)]
            for m in MODELS:args.extend(["--equipment-model",m])
            for a in ANCHORS:args.extend(["--effect-anchor",a])
            with patch.object(onibi,"WinReadOnly",return_value=EffectProbeBackend()),patch.object(onibi,"select_game",return_value=7),patch.object(onibi,"fingerprint_file",return_value={"executable_sha256":"a"*64,"executable_size":1}),patch.object(diagnostic_session,"run_session",side_effect=session):
                self.assertEqual(onibi.main(args),0)
            r=json.loads((target/"result-1.json").read_text())
            self.assertEqual(r["effect_observation"]["probe_state"], "completed")
            self.assertEqual(r["effect_observation"]["match_state"], "one-orientation")
            # Exercise the viewer CLI against the actual saved report, without a desktop.
            def inspect(model):
                snap = model.read()
                self.assertIn("supports one hypothesis", snap["detail"])
                self.assertFalse(snap["can_request_refresh"])
                return {"status":"closed"}
            with patch("equipment_view.launch_view", side_effect=inspect) as window, patch("builtins.print"):
                self.assertEqual(onibi.main(["equipment-view", "--session-dir", str(target)]), 0)
                window.assert_called_once()
            self.assertTrue(r["effect_observation"]["orientations"][0]["all_declared_groups_once"])
            self.assertEqual(r["status"],"equipment-preview-observation");self.assertFalse(r["live_layout_verified"])
