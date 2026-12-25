from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from inventory import InventoryError, Observation, Slot, Source
from soul_batch import check_batch, example_batch

O = Observation.observed
M = Observation.missing

class BatchTests(unittest.TestCase):
    def setUp(self):
        self.snap,self.actions,self.balances,self.reserves,self.stable = example_batch()

    def check(self, **kw):
        args = dict(snapshot=self.snap,actions=self.actions,balances=self.balances,
                    reserves=self.reserves,stable_quotes=self.stable)
        args.update(kw)
        return check_batch(**args)

    def test_individual_affordable_but_batch_short(self):
        r=self.check()
        self.assertEqual(r["status"],"insufficient")
        self.assertEqual(r["rows"][0]["minimum_deficit"],200)
        self.assertTrue(all(a["preview"]["affordability"]=="affordable" for a in r["actions"]))
        self.assertFalse(r["performed"])

    def test_fit_with_no_reserve(self):
        self.assertEqual(self.check(reserves=O(()))["status"],"declared-budget-fits")

    def test_duplicate_donor(self):
        second=replace(self.actions[1],material_id=self.actions[0].material_id)
        r=self.check(actions=(self.actions[0],second))
        self.assertEqual(r["status"],"blocked")
        self.assertEqual(r["conflicts"][0]["first"]["role"],"donor")

    def test_reused_base(self):
        second=replace(self.actions[1],base_id=self.actions[0].base_id,projected=self.actions[0].projected)
        self.assertEqual(self.check(actions=(self.actions[0],second))["structure"],"blocked")

    def test_cross_role_conflict(self):
        second=replace(self.actions[1],base_id=self.actions[0].material_id,
                       projected=O(replace(self.actions[1].projected.value,instance_id=self.actions[0].material_id)))
        r=self.check(actions=(self.actions[0],second))
        self.assertEqual(r["conflicts"][0]["second"]["role"],"base")

    def test_unstable_quotes(self):
        r=self.check(stable_quotes=M())
        self.assertEqual(r["status"],"unknown")
        self.assertEqual(r["rows"][0]["required_lower"],1500)
        self.assertIsNone(r["rows"][0]["required_exact"])

    def test_unknown_reserve(self):
        self.assertEqual(self.check(reserves=M())["status"],"unknown")

    def test_unknown_cost_preserves_lower_bound(self):
        second=replace(self.actions[1],costs=M())
        r=self.check(actions=(self.actions[0],second))
        self.assertEqual(r["status"],"unknown")
        self.assertEqual(r["rows"][0]["required_lower"],1500)

    def test_nonmatching_balance(self):
        self.assertEqual(self.check(balances=(replace(self.balances[0],amount=O(4000)),))["status"],"blocked")

    def test_unconfirmed_consumption(self):
        second=replace(self.actions[1],material_consumed=M())
        self.assertEqual(self.check(actions=(self.actions[0],second))["status"],"blocked")

    def test_locked_and_equipped_donor(self):
        items=tuple(replace(i,locked=O(True)) if i.instance_id==self.actions[1].material_id else i for i in self.snap.items)
        self.assertEqual(self.check(snapshot=replace(self.snap,items=items))["status"],"blocked")
        equip=tuple((slot,O(self.actions[1].material_id) if slot==Slot.MELEE_2 else obs) for slot,obs in self.snap.equipped)
        self.assertEqual(self.check(snapshot=replace(self.snap,equipped=equip))["status"],"blocked")

    def test_stale_rejected(self):
        with self.assertRaises(InventoryError):
            self.check(actions=(self.actions[0],replace(self.actions[1],stamp=replace(self.snap.before,revision=99))))

    def test_manual_cli(self):
        stamp=replace(self.snap.before,source=Source.MANUAL)
        snap=replace(self.snap,before=stamp,after=stamp)
        doc={"batch_schema_version":1,
             "actions":[replace(a,stamp=stamp).to_dict() for a in self.actions],
             "balances":[r.to_dict() for r in self.balances],
             "reserves":{"state":"observed","value":[r.to_dict() for r in self.reserves.value]},
             "stable_quotes":self.stable.to_dict()}
        with tempfile.TemporaryDirectory() as d:
            inv=Path(d)/"inv.json";inv.write_text(json.dumps(snap.to_dict()),encoding="utf-8")
            batch=Path(d)/"batch.json";batch.write_text(json.dumps(doc),encoding="utf-8")
            p=subprocess.run([sys.executable,"onibi.py","soul-batch-check",str(inv),"--batch",str(batch)],capture_output=True,text=True)
            self.assertEqual(p.returncode,0,p.stderr+p.stdout)
            self.assertEqual(json.loads(p.stdout)["batch"]["status"],"insufficient")
