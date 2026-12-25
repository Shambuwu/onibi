from dataclasses import replace
import json
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest

from core_fusion import compare_fusion, example_fusion
from inventory import Coverage, Observation, InventoryError, Source
from loadout_budget import Pool

O=Observation.observed
M=Observation.missing

class FusionTests(unittest.TestCase):
    def setUp(self):
        self.snap,self.budget,self.coverage,self.cores,self.quote=example_fusion()

    def compare(self,**changes):
        args=dict(snapshot=self.snap,budget=self.budget,coverage=self.coverage,cores=self.cores,quote=self.quote)
        args.update(changes)
        return compare_fusion(**args)

    def test_preview_not_operation(self):
        r=self.compare()
        self.assertEqual(r["status"],"observed-preview")
        self.assertEqual(r["numeric_changes"]["rank"]["delta"],2)
        self.assertEqual(r["effect_changes"]["added"],["Example inherited effect"])
        self.assertFalse(r["performed"])
        self.assertEqual(r["protected_attuned"],["old","reserved"])

    def test_donors_in_either_spirit_protected(self):
        for id in ("old","reserved"):
            with self.subTest(id=id):
                r=self.compare(quote=replace(self.quote,donor_id=id))
                self.assertIn("donor-attuned-protected",r["reasons"])
                self.assertEqual(r["status"],"withheld")

    def test_unknown_lock_or_purification(self):
        for field in ("locked","purified"):
            for id in ("strong","cheap"):
                cores=tuple(replace(c,**{field:M()}) if c.instance_id==id else c for c in self.cores)
                self.assertEqual(self.compare(cores=cores)["status"],"withheld")

    def test_unknown_spirit_and_partial_coverage(self):
        pools=tuple(replace(p,spirit_id=M()) if p.pool==Pool.SECONDARY else p for p in self.budget.pools)
        self.assertIn("attunement-unknown",self.compare(budget=replace(self.budget,pools=pools))["reasons"])
        self.assertEqual(self.compare(coverage=Coverage.PARTIAL)["status"],"withheld")

    def test_different_model_requires_menu_compatibility(self):
        q=replace(self.quote,donor_id="support")
        self.assertFalse(self.compare(quote=q)["same_model"])
        self.assertEqual(self.compare(quote=replace(q,compatible=M()))["status"],"withheld")
        self.assertEqual(self.compare(quote=q)["status"],"observed-preview")

    def test_loss_duplicates_and_unknown_not_empty(self):
        cores=tuple(replace(c,effects=O(("A","A"))) if c.instance_id=="strong" else c for c in self.cores)
        q=replace(self.quote,projected=replace(self.quote.projected,effects=O(("A","B"))))
        self.assertEqual(self.compare(cores=cores,quote=q)["effect_changes"],{"removed":["A"],"added":["B"]})
        q=replace(q,projected=replace(q.projected,effects=M()))
        self.assertIsNone(self.compare(cores=cores,quote=q)["effect_changes"])
        self.assertEqual(self.compare(cores=cores,quote=q)["status"],"withheld")

    def test_projection_gates(self):
        for field in ("rank","level","rarity","model_id","purified"):
            q=replace(self.quote,projected=replace(self.quote.projected,**{field:M()}))
            self.assertEqual(self.compare(quote=q)["status"],"withheld")
        for field in ("menu_visible","compatible","selection_confirmed","donor_consumed"):
            self.assertEqual(self.compare(quote=replace(self.quote,**{field:O(False)}))["status"],"withheld")

    def test_duplicate_and_stale(self):
        with self.assertRaises(InventoryError):
            self.compare(cores=self.cores+(self.cores[0],))
        with self.assertRaises(InventoryError):
            self.compare(budget=replace(self.budget,stamp=replace(self.snap.before,revision=99)))
        with self.assertRaises(InventoryError):
            replace(self.quote,donor_id=self.quote.base_id)

    def test_manual_cli(self):
        stamp=replace(self.snap.before,source=Source.MANUAL)
        snap=replace(self.snap,before=stamp,after=stamp)
        q=self.quote
        doc={"fusion_schema_version":1,"loadout":replace(self.budget,stamp=stamp).to_dict(),"coverage":"complete",
             "cores":[c.to_dict() for c in self.cores],"quote":{"base_id":q.base_id,"donor_id":q.donor_id,
                **{k:getattr(q,k).to_dict() for k in ("menu_visible","compatible","selection_confirmed","donor_consumed")},
                "projected":q.projected.to_dict()}}
        with tempfile.TemporaryDirectory() as d:
            inv=Path(d)/"inv.json";inv.write_text(json.dumps(snap.to_dict()),encoding="utf-8")
            f=Path(d)/"fusion.json";f.write_text(json.dumps(doc),encoding="utf-8")
            p=subprocess.run([sys.executable,"onibi.py","core-fusion-check",str(inv),"--fusion",str(f)],capture_output=True,text=True)
            self.assertEqual(p.returncode,0,p.stderr+p.stdout)
            self.assertEqual(json.loads(p.stdout)["fusion"]["status"],"observed-preview")
