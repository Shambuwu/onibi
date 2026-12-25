from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from inventory import InventoryError,Observation,Source,synthetic_demo
from manual_inventory import manual_template as inventory_template
from progression import Progression,Stage,GUIDES,manual_template,parse_manual_progression,progression_demo

known=Observation.observed
missing=Observation.missing


def flags(values=None):
    values=values or {}
    return tuple((s,known(values[s]) if s in values else missing()) for s in Stage)


class ProgressTests(unittest.TestCase):
    def setUp(self):
        self.snapshot=synthetic_demo()
        self.progress=Progression(self.snapshot.before,known(Stage.WISE),flags({Stage.WISE:True}),flags())

    def test_all_stages_have_distinct_guidance(self):
        goals=set()
        for stage in Stage:
            r=replace(self.progress,current=known(stage)).evaluate(self.snapshot)
            self.assertEqual(r["status"],"declared-stage-guidance")
            self.assertGreaterEqual(len(r["priorities"]),3)
            goals.add(r["goal"])
        self.assertEqual(len(goals),7)

    def test_unknown_stage_does_not_infer_from_access(self):
        r=replace(self.progress,current=missing(),access=flags({Stage.DEPTHS:True})).evaluate(self.snapshot)
        self.assertEqual(r["status"],"unknown-stage")
        self.assertIsNone(r["goal"])
        self.assertEqual(r["priorities"],[])
        self.assertIsNone(r["next_stage"])

    def test_current_access_conflict(self):
        r=replace(self.progress,access=flags({Stage.WISE:False})).evaluate(self.snapshot)
        self.assertEqual(r["status"],"inconsistent")
        self.assertEqual(r["priorities"],[])

    def test_access_distinct_from_completion(self):
        for v,expect in [(True,"available"),(False,"not-reported-available")]:
            r=replace(self.progress,access=flags({Stage.NIOH:v}),completed=flags({Stage.WISE:True})).evaluate(self.snapshot)
            self.assertEqual(r["next_access"],expect)
        r=replace(self.progress,completed=flags({Stage.WISE:True})).evaluate(self.snapshot)
        self.assertEqual(r["next_access"],"unknown")
        self.assertIn("Verify access",r["next_action"])

    def test_revisit_earlier_dream_does_not_assume_progress(self):
        r=replace(self.progress,current=known(Stage.SAMURAI),access=flags({Stage.DEPTHS:True})).evaluate(self.snapshot)
        self.assertEqual(r["next_stage"],"strong")
        self.assertEqual(r["next_access"],"unknown")
        self.assertNotIn("Ethereal"," ".join(r["priorities"]))

    def test_nioh_underworld_concurrent_unlock_not_a_clear_gate(self):
        p=replace(self.progress,current=known(Stage.NIOH),access=flags({Stage.NIOH:True,Stage.UNDERWORLD:True}),completed=flags({Stage.NIOH:False}))
        r=p.evaluate(self.snapshot)
        self.assertEqual(r["next_access"],"available")
        self.assertIn("not required",r["access_note"])
        self.assertIn("optional",r["access_note"])
        self.assertEqual(replace(p,access=flags({Stage.NIOH:True})).evaluate(self.snapshot)["next_access"],"unknown")

    def test_underworld_checkpoints_without_unlock_inference(self):
        p=replace(self.progress,current=known(Stage.UNDERWORLD),underworld_cleared=known(22))
        r=p.evaluate(self.snapshot)
        self.assertEqual(r["floor_checkpoint"]["planning_goal"],30)
        self.assertEqual(r["next_access"],"unknown")
        r=replace(p,underworld_cleared=known(108)).evaluate(self.snapshot)
        self.assertEqual(r["floor_checkpoint"]["status"],"reported-reference-goal-cleared")
        self.assertEqual(r["next_access"],"unknown")

    def test_depths_checkpoints_and_outside_reference(self):
        p=replace(self.progress,current=known(Stage.DEPTHS))
        for floor,goal in ((0,5),(5,10),(10,15),(16,20),(25,30)):
            r=replace(p,depths_cleared=known(floor)).evaluate(self.snapshot)
            self.assertEqual(r["floor_checkpoint"]["planning_goal"],goal)
        r=replace(p,depths_cleared=known(30)).evaluate(self.snapshot)
        self.assertEqual(r["floor_checkpoint"]["status"],"reported-reference-goal-cleared")
        self.assertIn("reported cleared",r["next_action"])
        r=replace(p,depths_cleared=known(31)).evaluate(self.snapshot)
        self.assertEqual(r["floor_checkpoint"]["status"],"outside-reference-range")
        self.assertIsNone(r["floor_checkpoint"]["planning_goal"])
        self.assertEqual(p.evaluate(self.snapshot)["floor_checkpoint"]["status"],"unknown")

    def test_separate_floor_observations(self):
        r=replace(self.progress,current=known(Stage.DEPTHS),underworld_cleared=known(108)).evaluate(self.snapshot)
        self.assertIsNone(r["floor_checkpoint"]["highest_cleared"])

    def test_invalid_flags_and_floor(self):
        for bad in ((),flags()[:-1],flags()+((Stage.WISE,known(True)),)):
            with self.assertRaises(InventoryError):
                replace(self.progress,access=bad)
        with self.assertRaises(InventoryError):
            replace(self.progress,completed=flags({Stage.WISE:1}))
        for v in (False,-1,1.4,10001):
            with self.assertRaises(InventoryError):
                replace(self.progress,depths_cleared=known(v))

    def test_capture_mismatch(self):
        for kw in ({"source":Source.MANUAL},{"session":"a"},{"character":"b"},
                   {"revision":self.snapshot.before.revision+1},{"build_sha256":"a"*64}):
            with self.assertRaises(InventoryError):
                replace(self.progress,stamp=replace(self.progress.stamp,**kw)).evaluate(self.snapshot)

    def test_manual_roundtrip_and_provenance(self):
        template=manual_template(inventory_template())
        self.assertEqual(parse_manual_progression(template.to_dict()),template)
        d=template.to_dict()
        d["source"]="synthetic"
        with self.assertRaises(InventoryError):
            parse_manual_progression(d)

    def test_real_cli_manual_and_stale(self):
        script=Path(__file__).with_name("onibi.py")
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"manual.json"
            progress=Path(temp)/"progress.json"
            path.write_text(json.dumps(inventory_template().to_dict()),encoding="utf-8")
            template=subprocess.run([sys.executable,str(script),"progress-template",str(path)],
                                    capture_output=True,text=True,check=True)
            data=json.loads(template.stdout)
            progress.write_text(json.dumps(data),encoding="utf-8")
            cmd=[sys.executable,str(script),"progress-check",str(path),"--progress",str(progress)]
            response=json.loads(subprocess.run(cmd,capture_output=True,text=True,check=True).stdout)
            self.assertFalse(response["live_verified"])
            self.assertEqual(response["progress"]["status"],"unknown-stage")
            data["revision"]+=1
            progress.write_text(json.dumps(data),encoding="utf-8")
            self.assertEqual(subprocess.run(cmd,capture_output=True,text=True).returncode,2)

    def test_demo(self):
        r=progression_demo()
        self.assertEqual(r["current"]["value"],"wise")
        self.assertEqual(r["next_access"],"unknown")
        self.assertEqual(len(r["roadmap"]),7)
        self.assertIsNone(r["sources"]["verified_game_build"])


if __name__=="__main__":
    unittest.main()
