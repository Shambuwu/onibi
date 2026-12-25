from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from inventory import Coverage, InventoryError, Observation, Source, synthetic_demo
from manual_inventory import manual_template as inventory_template
from temper_preview import (EffectKind,Resource,ResourceKind,TemperOffer,TemperPreview,
                            manual_template,parse_manual_preview,temper_demo)

known=Observation.observed
missing=Observation.missing


def res(id,amount,kind=ResourceKind.CURRENCY):
    return Resource(kind,id,missing() if amount is None else known(amount))


class TemperTests(unittest.TestCase):
    def setUp(self):
        base=synthetic_demo()
        self.item=replace(base.items[0],locked=known(False),effects=known(("old","fixed")))
        self.snapshot=replace(base,items=(self.item,))
        self.offer=TemperOffer("offer",known("new"),known(True),known(True),
                               known((res("gold",500),res("stone",1,ResourceKind.MATERIAL))))
        self.preview=TemperPreview(base.before,self.item.instance_id,0,known("old"),
                                   known(EffectKind.NORMAL),known(True),
                                   (res("gold",500),res("stone",1,ResourceKind.MATERIAL)),(self.offer,))

    def result(self,preview=None,snapshot=None):
        return (preview or self.preview).evaluate(snapshot or self.snapshot)

    def test_exact_affordability(self):
        r=self.result()
        self.assertEqual(r["offers"][0]["affordability"],"affordable")
        self.assertEqual(r["offers"][0]["eligibility"],"observed-preview")
        self.assertIsNone(r["recommendation"])
        self.assertEqual(r["full_legality"],"unknown")

    def test_distinct_resource_kinds_and_unknown(self):
        p=replace(self.preview,balances=(res("gold",501),res("stone",3)))
        r=self.result(p)["offers"][0]
        self.assertEqual(r["affordability"],"unknown")
        self.assertIsNone(r["costs"][1]["available"])

    def test_deficit_even_unknown_other(self):
        p=replace(self.preview,balances=(res("gold",200),))
        r=self.result(p)["offers"][0]
        self.assertEqual(r["affordability"],"insufficient")
        self.assertEqual(r["costs"][0]["deficit"],300)

    def test_unknown_cost_not_free(self):
        o=replace(self.offer,costs=missing())
        r=self.result(replace(self.preview,offers=(o,)))["offers"][0]
        self.assertEqual(r["affordability"],"unknown")
        self.assertEqual(r["costs"],[])

    def test_observed_empty_cost_list(self):
        o=replace(self.offer,costs=known(()))
        self.assertEqual(self.result(replace(self.preview,offers=(o,)))["offers"][0]["affordability"],"affordable")

    def test_lock_or_unknown_protected(self):
        for v in (known(True),missing()):
            s=replace(self.snapshot,items=(replace(self.item,locked=v),))
            r=self.result(snapshot=s)
            self.assertEqual(r["status"],"protected-preview")
            self.assertEqual(r["offers"][0]["eligibility"],"withheld")
            self.assertEqual(r["offers"][0]["affordability"],"affordable")

    def test_fixed_inheritable_unknown_nonreplaceable(self):
        for p in (replace(self.preview,effect_kind=known(EffectKind.FIXED)),
                  replace(self.preview,effect_kind=known(EffectKind.INHERITABLE)),
                  replace(self.preview,effect_kind=missing()),
                  replace(self.preview,replaceable=known(False)),
                  replace(self.preview,replaceable=missing())):
            self.assertEqual(self.result(p)["status"],"protected-preview")

    def test_visibility_and_conflict_independent_of_costs(self):
        for o in (replace(self.offer,shown=known(False)),replace(self.offer,conflict_free=known(False))):
            self.assertEqual(self.result(replace(self.preview,offers=(o,)))["offers"][0]["eligibility"],"not-confirmed")
        for o in (replace(self.offer,shown=missing()),replace(self.offer,conflict_free=missing()),replace(self.offer,effect=missing())):
            self.assertEqual(self.result(replace(self.preview,offers=(o,)))["offers"][0]["eligibility"],"unknown")

    def test_missing_or_changed_effect(self):
        for p in (replace(self.preview,effect_index=1),replace(self.preview,current_effect=known("other")),
                  replace(self.preview,current_effect=missing())):
            self.assertEqual(self.result(p)["status"],"withheld")
        s=replace(self.snapshot,items=(replace(self.item,effects=missing()),))
        self.assertEqual(self.result(snapshot=s)["reason"],"effect_unobserved")

    def test_partial_or_unowned(self):
        self.assertEqual(self.result(replace(self.preview,target_id="not-owned"))["reason"],"instance_not_owned")
        self.assertEqual(self.result(snapshot=replace(self.snapshot,coverage=Coverage.PARTIAL))["reason"],"inventory_not_complete")

    def test_schema_rejections(self):
        with self.assertRaises(InventoryError):
            replace(self.preview,balances=(res("gold",1),res("gold",2)))
        with self.assertRaises(InventoryError):
            replace(self.offer,costs=known((res("gold",1),res("gold",2))))
        with self.assertRaises(InventoryError):
            replace(self.preview,offers=(self.offer,self.offer))
        for value in (True,-1,1.5,10**13):
            with self.assertRaises(InventoryError):
                res("gold",value)
        for v in (-1,True,128):
            with self.assertRaises(InventoryError):
                replace(self.preview,effect_index=v)

    def test_stamps(self):
        for kw in ({"source":Source.MANUAL},{"session":"a"},{"character":"b"},
                   {"revision":self.snapshot.before.revision+1},{"build_sha256":"a"*64}):
            with self.assertRaises(InventoryError):
                self.result(replace(self.preview,stamp=replace(self.preview.stamp,**kw)))

    def test_manual_roundtrip_with_offers(self):
        stamp=replace(self.preview.stamp,source=Source.MANUAL)
        p=replace(self.preview,stamp=stamp)
        self.assertEqual(parse_manual_preview(p.to_dict()),p)
        d=p.to_dict()
        d["source"]="synthetic"
        with self.assertRaises(InventoryError):
            parse_manual_preview(d)

    def test_demo_options_independent(self):
        r=temper_demo()
        self.assertEqual([o["affordability"] for o in r["offers"]],["affordable","insufficient","unknown"])
        self.assertEqual(r["offers"][1]["costs"][1]["deficit"],1)

    def test_manual_cli_and_stale(self):
        script=Path(__file__).with_name("onibi.py")
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"manual.json"
            preview=Path(temp)/"temper.json"
            path.write_text(json.dumps(inventory_template().to_dict()),encoding="utf-8")
            cmd=[sys.executable,str(script),"temper-template",str(path),"--target","test","--effect-index","0"]
            template=subprocess.run(cmd,capture_output=True,text=True,check=True)
            data=json.loads(template.stdout)
            preview.write_text(json.dumps(data),encoding="utf-8")
            cmd=[sys.executable,str(script),"temper-check",str(path),"--temper",str(preview)]
            response=json.loads(subprocess.run(cmd,capture_output=True,text=True,check=True).stdout)
            self.assertFalse(response["live_verified"])
            self.assertEqual(response["temper"]["status"],"withheld")
            data["revision"]+=1
            preview.write_text(json.dumps(data),encoding="utf-8")
            self.assertEqual(subprocess.run(cmd,capture_output=True,text=True).returncode,2)

if __name__=="__main__":
    unittest.main()
