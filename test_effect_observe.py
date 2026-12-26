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
        self.assertEqual(r["preview_status"],"candidate-fields-observed-partial-scan");self.assertEqual(r["effect_observation"]["read_bytes"],0)

    def test_unrelated_or_ambiguous_declarations_rejected(self):
        for data in (ANCHORS[:2],ANCHORS[:3]+["not-a-role|x|4567"],ANCHORS[:3]+["ranged_1|Fiction affix C|7654"],
                     ["melee_1|x|ABCD,CDAB",*ANCHORS[1:]],["melee_1|x|ABCD", "melee_1|y|CDAB",*ANCHORS[2:]]):
            with self.assertRaises(AnchorError):parse_effect_anchors(data,parse_models(MODELS))
        with self.assertRaises(AnchorError):EquipmentPreviewSession(EffectProbeBackend(),None,MODELS,swap="melee_1|BEEF",effect_anchors=ANCHORS)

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
            self.assertTrue(r["effect_observation"]["orientations"][0]["all_declared_groups_once"])
            self.assertEqual(r["status"],"equipment-preview-observation");self.assertFalse(r["live_layout_verified"])
