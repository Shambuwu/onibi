import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from inventory import InventoryError
from sdk_bag import audit, demo_document, BAG_SLOTS, MAX_ROW_QUANTITY


class SdkBagTests(unittest.TestCase):
    def test_duplicates_only_summed_by_raw_id(self):
        r = audit(demo_document())
        self.assertEqual(r["observed_sums_by_sdk_id"], [{"itemId":10,"sum":8},{"itemId":20,"sum":1}])
        self.assertEqual([x["index"] for x in r["rows"]], [2,19,399])
        self.assertEqual(r["quantity_checks"][0]["status"],"matches-declared-list")
        for field in ("gear_fields_available","full_inventory_verified","live_verified","inventory_modified"):
            self.assertIs(r[field],False)
        self.assertNotIn("inventory", r)

    def test_identity_and_contract(self):
        for key, value in (("sdk_commit","other"),("sdk_api","1.15.9"),("sdk_abi", True),
                           ("inventory_service_size",80),("inventory_service_version",2),
                           ("game_product_version","other"),("query_id",10),("query_id",False),
                           ("build_sha256",None),("session","some/path"),("revision",True),
                           ("source","live"),("sdk_bag_schema",True),("sdk_bag_schema",2)):
            with self.subTest(key=key,value=value), self.assertRaises(InventoryError):
                audit(dict(demo_document(), **{key:value}))
        with self.assertRaises(InventoryError):
            audit(dict(demo_document(), extra="unexpected"))

    def test_row_validation(self):
        for key,value in (("index",-1),("index",400),("index",True),("itemId",0),
                          ("itemId",65535),("itemId","1"),("quantity",0),
                          ("quantity",MAX_ROW_QUANTITY+1),("quantity",True),("quantity",1.0)):
            d=demo_document();d["samples"][0]["slots"][0][key]=value
            with self.subTest(key=key,value=value),self.assertRaises(InventoryError): audit(d)
        d=demo_document();d["samples"][0]["slots"][1]["index"]=2
        with self.assertRaises(InventoryError):audit(d)
        d=demo_document();d["samples"][0]["reported_count"]=400
        with self.assertRaises(InventoryError):audit(d)

    def test_rows_reordered_not_changed(self):
        d=demo_document();d["samples"][1]["slots"].reverse()
        self.assertTrue(audit(d)["declared_rows_equal"])

    def test_changed_slot_must_not_look_stable_despite_same_totals(self):
        d=demo_document();d["samples"][1]["slots"][0]["quantity"]=4
        d["samples"][1]["slots"][1]["quantity"]=4
        r=audit(d)
        self.assertEqual(r["status"],"declared-enumerations-differ")
        self.assertEqual(r["observed_sums_by_sdk_id"],[])
        self.assertIsNone(r["observed_records"])
        self.assertEqual(r["quantity_checks"][0]["status"],"unavailable")

    def test_empty_success_is_only_empty_for_declared_list(self):
        d=demo_document();d["samples"]=[{"result":"Ok","reported_count":0,"slots":[]} for _ in range(2)]
        d["quantity_checks"]=[{"itemId":10,"result":"Ok","total":0}]
        r=audit(d)
        self.assertEqual(r["observed_records"],0)
        self.assertEqual(r["status"],"declared-enumerations-match")
        self.assertFalse(r["full_inventory_verified"])

    def test_unavailable_not_empty(self):
        for status in ("NotReady","Updating","TooSmall","Unsupported","Conflict","Invalid"):
            d=demo_document();d["samples"][1]={"result":status,"reported_count":3 if status=="TooSmall" else 0,"slots":[]}
            r=audit(d)
            self.assertEqual(r["status"],"declared-enumeration-unavailable")
            self.assertIsNone(r["observed_records"])
            self.assertFalse(r["declared_rows_equal"])
            d["samples"][1]["slots"]=[{"index":1,"itemId":1,"quantity":1}]
            with self.assertRaises(InventoryError):audit(d)

    def test_preparation_failure(self):
        d=demo_document();d["prepare_result"]="Unsupported"
        with self.assertRaises(InventoryError):audit(d)
        d["samples"]=[]
        d["quantity_checks"]=[]
        r=audit(d)
        self.assertEqual(r["status"],"declared-preparation-unavailable")
        self.assertIsNone(r["observed_records"])

    def test_quantity_conflict_withholds_sums(self):
        d=demo_document();d["quantity_checks"][0]["total"]=9
        r=audit(d)
        self.assertEqual(r["status"],"declared-quantity-conflict")
        self.assertEqual(r["observed_sums_by_sdk_id"],[])
        self.assertEqual(r["observed_records"],3)
        self.assertEqual(r["quantity_checks"][0]["status"],"differs-from-declared-list")
        d["quantity_checks"]=[{"itemId":21,"result":"Ok","total":1}]
        self.assertEqual(audit(d)["quantity_checks"][0]["status"],"differs-from-declared-list")

    def test_unavailable_quantity_is_not_zero(self):
        d=demo_document();d["quantity_checks"][0].update(result="Updating",total=None)
        r=audit(d)
        self.assertEqual(r["quantity_checks"][0]["status"],"unavailable")
        self.assertIsNone(r["quantity_checks"][0]["reported_total"])
        d["quantity_checks"][0]["total"]=0
        with self.assertRaises(InventoryError):audit(d)

    def test_full_fixture_and_uint16_max(self):
        d=demo_document()
        rows=[{"index":i,"itemId":65534,"quantity":MAX_ROW_QUANTITY} for i in range(BAG_SLOTS)]
        d["samples"]=[{"result":"Ok","reported_count":BAG_SLOTS,"slots":copy.deepcopy(rows)} for _ in range(2)]
        d["quantity_checks"]=[{"itemId":65534,"result":"Ok","total":BAG_SLOTS*MAX_ROW_QUANTITY}]
        r=audit(d)
        self.assertEqual(r["observed_records"],400)
        self.assertEqual(r["observed_sums_by_sdk_id"],[{"itemId":65534,"sum":26214000}])
        self.assertFalse(r["full_inventory_verified"])

    def test_actual_cli(self):
        cmd = [os.environ["ONIBI_PACKAGED_EXE"]] if os.getenv("ONIBI_PACKAGED_EXE") else [sys.executable,"onibi.py"]
        run = lambda args: subprocess.run(cmd+args, text=True, capture_output=True)
        demo=run(["sdk-bag-demo"])
        self.assertEqual(demo.returncode,0,demo.stderr)
        output=json.loads(demo.stdout)
        self.assertEqual(output["status"],"synthetic-sdk-bag-demo")
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"declared.json"
            path.write_text(json.dumps(output["fixture_document"]),encoding="utf-8")
            result=run(["sdk-bag-audit",str(path)])
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(json.loads(result.stdout)["audit"],output["audit"])
            self.assertEqual(run(["inventory-import",str(path)]).returncode,2)
            self.assertEqual(run(["sdk-bag-audit"]).returncode,2)
            self.assertEqual(run(["sdk-bag-demo",str(path)]).returncode,2)
            path.write_text('{"source":"live"}',encoding="utf-8")
            self.assertEqual(run(["sdk-bag-audit",str(path)]).returncode,2)
            path.write_text('{"source":"live","source":"declared-musubi-sdk-results"}',encoding="utf-8")
            self.assertEqual(run(["sdk-bag-audit",str(path)]).returncode,2)
