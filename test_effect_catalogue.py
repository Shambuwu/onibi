from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib,json,subprocess,sys,unittest
from inventory import InventoryError,Observation,Source,synthetic_demo,Coverage
from inventory_catalogue import CodeOrder
from effect_catalogue import parse_catalogue_bytes,template,audit

def entry(code,name,cap="0.05",rarity="Common"):
    return {"id":code,"Effect":name,"CAP":cap,"rarity":rarity}

def catalogue(rows):return parse_catalogue_bytes(json.dumps(rows).encode())

class EffectCatalogueTests(unittest.TestCase):
    def setUp(self):
        s=synthetic_demo();st=replace(s.before,source=Source.MANUAL)
        a=replace(s.items[0],effects=Observation.observed(("Fictional Ki Damage +5.0%","Fictional Ki Damage +8.0%","Fictional Flag")))
        b=replace(a,instance_id="another-instance",effects=Observation.observed(("Fictional Ki Damage +5.0%",)))
        self.s=replace(s,before=st,after=st,items=(a,b),coverage=Coverage.PARTIAL)
        self.a=a;self.b=b
        self.raw=[entry("A1B2","Fictional Ki Damage"),entry("C3D4","Fictional Ki Damage","0.1"),entry("B2A1","Other Effect","-0.2"),entry("CCCC","Fictional Flag","unknown")]
        self.cat=catalogue(self.raw)
    def sidecar(self,code="A1B2",order="catalogue",name="Fictional Ki Damage",value="+5.0%"):
        d=template(self.s);d["rows"][self.a.instance_id][0]["observation"]={"state":"observed","value":{"code":code,"order":order,"name":name,"display_value":value}}
        return d
    def test_duplicates_names_and_reverse_orientation(self):
        r=self.cat.report();self.assertEqual(r["duplicate_name_groups"],1);self.assertEqual(r["reverse_collision_pairs"],1)
        self.assertEqual(self.cat.lookup("A1B2",CodeOrder.UNKNOWN)["status"],"ambiguous-code-order")
        self.assertEqual(self.cat.lookup("A1B2",CodeOrder.REVERSED)["candidates"][0]["name"],"Other Effect")
    def test_malformed_widths_and_duplicate_exact_code(self):
        c=catalogue([entry("04","Malformed"),entry("00000004","Malformed"),entry("A1B2","a"),entry("a1b2","b"),entry("ABAB","c")])
        r=c.report();self.assertEqual(r["malformed_code_count"],2);self.assertEqual(r["ambiguous_code_count"],1)
        self.assertEqual(c.lookup("0004",CodeOrder.CATALOGUE)["status"],"unresolved")
        self.assertEqual(c.lookup("A1B2",CodeOrder.CATALOGUE)["status"],"ambiguous-catalogue-code")
        self.assertEqual(len(c.lookup("ABAB",CodeOrder.UNKNOWN)["candidates"]),1)
    def test_exact_row_and_instance_only(self):
        before=self.s.to_dict();r=audit(self.s,self.cat,self.sidecar());self.assertEqual(r["row_counts"],{"catalogue-name-consistent":1,"code-unknown":3})
        self.assertEqual(r["rows"][0]["catalogue_name_group_size"],2);self.assertEqual(r["rows"][0]["declared_display_value"],"+5.0%")
        self.assertFalse(r["rows"][0]["value_verified"]);self.assertFalse(r["rows"][0]["cap_units_verified"])
        self.assertEqual(r["coverage"],"partial");self.assertFalse(r["live_verified"]);self.assertEqual(self.s.to_dict(),before)
    def test_unknown_orientation_not_resolved_by_name(self):
        r=audit(self.s,self.cat,self.sidecar(order="unknown"));self.assertEqual(r["rows"][0]["status"],"ambiguous-lookup")
        self.assertEqual(r["rows"][0]["matching_name_count"],1)
    def test_conflict_unknown_code_and_unknown_value_separate(self):
        r=audit(self.s,self.cat,self.sidecar(order="reversed"));self.assertEqual(r["rows"][0]["status"],"catalogue-name-conflict")
        r=audit(self.s,self.cat,self.sidecar(code="FFFF"));self.assertEqual(r["rows"][0]["status"],"code-unresolved")
        d=template(self.s);d["rows"][self.a.instance_id][2]["observation"]={"state":"observed","value":{"name":"Fictional Flag","display_value":None,"code":"CCCC","order":"catalogue"}}
        r=audit(self.s,self.cat,d);self.assertEqual(r["rows"][2]["status"],"catalogue-name-consistent");self.assertIsNone(r["rows"][2]["declared_display_value"])
    def test_stale_rows_and_unrelated_ids_are_rejected(self):
        for mutation in [lambda d:d.update(revision=d["revision"]+1),
                         lambda d:d["rows"][self.a.instance_id][0].update(display_text="changed"),
                         lambda d:d["rows"][self.a.instance_id].append(d["rows"][self.a.instance_id][0]),
                         lambda d:d["rows"].update(unknown=d["rows"][self.a.instance_id]),
                         lambda d:d["rows"][self.a.instance_id][0]["observation"]["value"].update(display_value="+7%")]:
            d=self.sidecar();mutation(d)
            with self.assertRaises(InventoryError):audit(self.s,self.cat,d)
    def test_unknown_effects_never_equate_to_empty(self):
        s=replace(self.s,items=(replace(self.a,effects=Observation.missing()),replace(self.b,effects=Observation.observed(()))))
        d=template(s);r=audit(s,self.cat,d);self.assertEqual(r["unknown_effect_items"],[self.a.instance_id])
        self.assertEqual(r["rows"],[]);self.assertNotIn(self.a.instance_id,d["rows"]);self.assertEqual(d["rows"][self.b.instance_id],[])
    def test_cli_inspect_template_audit(self):
        with TemporaryDirectory() as d:
            inv=Path(d)/"inventory.json";cat=Path(d)/"effects.json";obs=Path(d)/"obs.json"
            inv.write_text(json.dumps(self.s.to_dict()),encoding="utf-8")
            raw=json.dumps(self.raw).encode();cat.write_bytes(raw)
            obs.write_text(json.dumps(self.sidecar()),encoding="utf-8")
            def run(args):return subprocess.run([sys.executable,"onibi.py",*args],capture_output=True,text=True)
            r=run(["effect-catalogue-inspect","--catalogue",str(cat),"--catalogue-code","A1B2"])
            self.assertEqual(r.returncode,0,r.stderr+r.stdout);self.assertEqual(json.loads(r.stdout)["catalogue"]["sha256"],hashlib.sha256(raw).hexdigest())
            r=run(["effect-code-template",str(inv)]);self.assertEqual(r.returncode,0,r.stderr+r.stdout);self.assertEqual(json.loads(r.stdout),template(self.s))
            r=run(["effect-catalogue-audit",str(inv),"--catalogue",str(cat),"--effect-observations",str(obs)])
            self.assertEqual(r.returncode,0,r.stderr+r.stdout);self.assertEqual(json.loads(r.stdout)["audit"]["row_counts"]["catalogue-name-consistent"],1)

class DisplayOnlyEvidenceTests(unittest.TestCase):
    setUp=EffectCatalogueTests.setUp
    sidecar=EffectCatalogueTests.sidecar
    def test_display_only_new_version_keeps_code_unknown(self):
        d=self.sidecar()
        d["rows"][self.a.instance_id][0]["observation"]["value"].update(code=None,order=None)
        r=audit(self.s,self.cat,d);row=r["rows"][0]
        self.assertEqual(row["status"],"code-unknown");self.assertTrue(row["display_observed"])
        self.assertNotIn("lookup",row);self.assertEqual(row["structured_display_value"]["coefficient"],50)
        self.assertEqual(row["structured_display_value"]["display_unit"],"percent-points");self.assertFalse(row["value_verified"])
        self.assertFalse(r["rows"][1]["display_observed"]);self.assertIsNone(r["rows"][1]["structured_display_value"])

    def test_old_schema_code_observation_compatible(self):
        d=self.sidecar();d["effect_schema_version"]=1
        self.assertEqual(audit(self.s,self.cat,d)["rows"][0]["status"],"catalogue-name-consistent")
        d["rows"][self.a.instance_id][0]["observation"]["value"].update(code=None,order=None)
        with self.assertRaises(InventoryError):audit(self.s,self.cat,d)

    def test_partial_identity_rejected(self):
        for code,order in ((None,"unknown"),("A1B2",None)):
            d=self.sidecar();d["rows"][self.a.instance_id][0]["observation"]["value"].update(code=code,order=order)
            with self.assertRaises(InventoryError):audit(self.s,self.cat,d)
