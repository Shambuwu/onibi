from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import subprocess
import sys
import unittest

from inventory import Observation, Source, synthetic_demo
from inventory_capture import template, links_template, compare

O=Observation.observed

class EffectDeltaTests(unittest.TestCase):
    def make_pair(self, old, new, *, missing=False, conflict=False, unknown=False):
        snap=synthetic_demo()
        stamp=replace(snap.before,source=Source.MANUAL)
        a=replace(snap,before=stamp,after=stamp,items=(replace(snap.items[0],effects=O(tuple(
            name+(" "+v if v is not None else "") for name,v in old))),))
        new_stamp=replace(stamp,revision=stamp.revision+1)
        b=replace(a,before=new_stamp,after=new_stamp,items=(replace(a.items[0],effects=Observation.missing() if unknown else O(tuple(
            name+(" "+v if v is not None else "") for name,v in new))),))
        before,after=template(a),template(b)
        key=a.items[0].instance_id
        for d,values in ((before,old),(after,new)):
            for idx,(row,(name,value)) in enumerate(zip(d["effects"]["rows"].get(key,[]),values)):
                if missing and d is after and idx==0: continue
                code="ABCD" if conflict and d is before else "DEAD" if conflict else None
                row["observation"]=O({"name":name,"display_value":value,"code":code,
                                      "order":"unknown" if code else None}).to_dict()
        links=links_template(before,after)
        links["confirmed_links"]=[{"before_id":key,"after_id":key}]
        return before,after,links

    def report(self,*args,**kw):
        return compare(*self.make_pair(*args,**kw))["confirmed_links"][0]["effect_display_comparison"]

    def test_exact_decimal_reorder_and_grades(self):
        r=self.report([("Ki","+5.0%"),("Scaling","B+"),("Break","0")],
                      [("Break","+7"),("Scaling","A"),("Ki","+5.25%")])
        self.assertEqual(r["status"],"declared-effect-label-comparison")
        rows={x["label"]:x for x in r["rows"]}
        self.assertEqual(rows["Ki"]["display_difference"],{"coefficient":25,"decimal_places":2,"display_unit":"percent-points"})
        self.assertEqual(rows["Ki"]["before_indices"],[0]);self.assertEqual(rows["Ki"]["after_indices"],[2])
        self.assertEqual(rows["Scaling"]["status"],"different-display-label")
        self.assertIsNone(rows["Scaling"]["display_difference"])
        self.assertEqual(rows["Break"]["display_difference"]["coefficient"],7)
        self.assertFalse(r["semantic_units_verified"])

    def test_duplicate_labels_never_paired(self):
        r=self.report([("Ki","+1%"),("Ki","+2%")],[("Ki","+4%")])
        self.assertEqual(r["rows"][0]["status"],"duplicate-label-ambiguous")
        self.assertIsNone(r["rows"][0]["display_difference"])

    def test_partial_or_unknown_lists_withhold(self):
        for options,status in (({"missing":True},"withheld-unstructured-effects"),({"unknown":True},"effects-unobserved")):
            r=self.report([("Ki","+1%")],[("Ki","+2%")],**options)
            self.assertEqual(r["status"],status);self.assertEqual(r["rows"],[])
        self.assertIsNone(self.report([("Ki","+1%")],[],unknown=True)["after_count"])

    def test_explicit_code_conflict_has_no_delta(self):
        r=self.report([("Ki","+1%")],[("Ki","+2%")],conflict=True)
        self.assertEqual(r["rows"][0]["status"],"conflicting-code-declarations")
        self.assertIsNone(r["rows"][0]["display_difference"])

    def test_empty_and_null_not_value_zero(self):
        r=self.report([("Ki",None),("Old","+1%")],[("Ki","0"),("New","+1%")])
        q={x["label"]:x for x in r["rows"]}
        self.assertEqual(q["Ki"]["status"],"display-kind-changed")
        self.assertEqual(q["Old"]["status"],"label-not-listed-after")
        self.assertEqual(q["New"]["status"],"label-not-listed-before")
        self.assertEqual(self.report([],[])["rows"],[])

    def test_cli_packaged_entry(self):
        with TemporaryDirectory() as t:
            paths=[Path(t)/f"{i}.json" for i in range(3)]
            for p,d in zip(paths,self.make_pair([("Ki","−5.0%")],[("Ki","−6.25%")])):
                p.write_text(json.dumps(d),encoding="utf-8")
            cmd=([os.environ["ONIBI_PACKAGED_EXE"]] if os.environ.get("ONIBI_PACKAGED_EXE") else [sys.executable,"onibi.py"])
            r=subprocess.run(cmd+["inventory-capture-diff",str(paths[0]),"--after-inventory",str(paths[1]),"--capture-links",str(paths[2])],capture_output=True,text=True)
            self.assertEqual(r.returncode,0,r.stderr)
            row=json.loads(r.stdout)["comparison"]["confirmed_links"][0]["effect_display_comparison"]["rows"][0]
            self.assertEqual(row["display_difference"],{"coefficient":-125,"decimal_places":2,"display_unit":"percent-points"})
