from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from inventory import Coverage, InventoryError, Observation, ObservationState, Source, synthetic_demo
from loadout_budget import Allocation, LoadoutBudget, LoadoutPool, Pool, loadout_demo, manual_template, parse_manual_loadout
from manual_inventory import manual_template as inventory_template

known = Observation.observed
missing = Observation.missing


def line(i, cost=1000, count=1):
    return Allocation(i, missing() if cost is None else known(cost),
                      missing() if count is None else known(count))


def pool(lines=(), capacity=5000, coverage=Coverage.COMPLETE, kind=Pool.NINJUTSU):
    return LoadoutPool(kind, missing() if capacity is None else known(capacity), coverage, tuple(lines))


class BudgetTests(unittest.TestCase):
    def test_fractional_cost_and_exact_fit(self):
        r = pool([line("a", 1250, 4)]).evaluate()
        self.assertEqual(r["status"], "within-observed-budget")
        self.assertEqual(r["exact_cost_milli"],5000)
        self.assertEqual(r["remaining_milli"],0)

    def test_over_budget_partial_even_with_unknown_cost(self):
        r = pool([line("a", 3000, 2), line("b", None, 1)], coverage=Coverage.PARTIAL).evaluate()
        self.assertEqual(r["status"],"over-budget")
        self.assertEqual(r["minimum_excess_milli"],1000)
        self.assertIsNone(r["exact_cost_milli"])
        self.assertIsNone(r["remaining_milli"])

    def test_lower_bound_at_cap_not_exact(self):
        r = pool([line("a", 5000), line("b", None, 1)]).evaluate()
        self.assertEqual(r["status"],"unknown")
        self.assertEqual(r["known_cost_lower_milli"],5000)
        self.assertEqual(r["unknown_allocations"],1)

    def test_unknown_capacity_and_count(self):
        r = pool([line("a", 2000, None)],capacity=None).evaluate()
        self.assertEqual(r["status"],"unknown")
        self.assertIsNone(r["capacity_milli"])
        self.assertIsNone(r["exact_cost_milli"])

    def test_zero_is_known_not_unknown(self):
        r = pool([line("a",0,None), line("b",None,0)],capacity=0).evaluate()
        self.assertEqual(r["status"],"within-observed-budget")
        self.assertEqual(r["exact_cost_milli"],0)
        self.assertEqual(r["unknown_allocations"],0)

    def test_unavailable_not_empty(self):
        a = pool(coverage=Coverage.UNAVAILABLE,capacity=None).evaluate()
        b = pool(coverage=Coverage.COMPLETE,capacity=0).evaluate()
        self.assertIsNone(a["known_cost_lower_milli"])
        self.assertEqual(a["status"],"unavailable")
        self.assertEqual(b["exact_cost_milli"],0)
        self.assertEqual(b["status"],"within-observed-budget")

    def test_partial_empty_not_within(self):
        self.assertEqual(pool(coverage=Coverage.PARTIAL).evaluate()["status"],"unknown")

    def test_negative_bool_float_and_huge_rejected(self):
        for v in (-1, True, 1.5, 10**13):
            for f in (lambda:line("a",v,1), lambda:line("a",1,v), lambda:pool(capacity=v)):
                with self.assertRaises(InventoryError):
                    f()

    def test_duplicate_and_invalid_guardian_line(self):
        with self.assertRaises(InventoryError):
            pool([line("a"),line("a")])
        with self.assertRaises(InventoryError):
            pool([line("a",1000,2)],kind=Pool.PRIMARY)
        with self.assertRaises(InventoryError):
            pool([line("a")],coverage=Coverage.UNAVAILABLE)

    def test_unassigned_spirit_and_wrong_spirit_context(self):
        with self.assertRaises(InventoryError):
            LoadoutPool(Pool.PRIMARY,known(5000),Coverage.COMPLETE,(),known(None))
        with self.assertRaises(InventoryError):
            LoadoutPool(Pool.ONMYO,known(5000),Coverage.COMPLETE,(),known("a"))
        a=LoadoutPool(Pool.SECONDARY,missing(),Coverage.UNAVAILABLE,(),known(None))
        self.assertEqual(a.evaluate()["spirit_id"],{"state":"observed","value":None})

    def test_all_pools_and_unique(self):
        stamp = synthetic_demo().before
        with self.assertRaises(InventoryError):
            LoadoutBudget(stamp, (pool(),))
        with self.assertRaises(InventoryError):
            LoadoutBudget(stamp, tuple(pool() for _ in range(4)))

    def test_identity_gates_and_manual_roundtrip(self):
        snapshot=inventory_template()
        loadout=manual_template(snapshot)
        self.assertEqual(parse_manual_loadout(loadout.to_dict()),loadout)
        for kwargs in ({"revision":snapshot.before.revision+1},{"character":"other"},{"session":"other"},
                       {"source":Source.SYNTHETIC},{"build_sha256":"a"*64}):
            stamp=replace(snapshot.before,**kwargs)
            with self.assertRaises(InventoryError):
                replace(loadout,stamp=stamp).evaluate(snapshot)
        data=loadout.to_dict()
        data["source"]="synthetic"
        with self.assertRaises(InventoryError):
            parse_manual_loadout(data)

    def test_separate_budgets_and_no_legality_claim(self):
        r=loadout_demo()
        self.assertEqual([x["status"] for x in r["pools"]],
                         ["within-observed-budget","over-budget","unknown","unavailable"])
        self.assertEqual(r["pools"][1]["minimum_excess_milli"],2500)
        self.assertEqual(r["eligibility"],"unknown")

    def test_real_cli_manual_and_stale(self):
        script=Path(__file__).with_name("onibi.py")
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"manual.json"
            loadout=Path(temp)/"loadout.json"
            path.write_text(json.dumps(inventory_template().to_dict()),encoding="utf-8")
            template=subprocess.run([sys.executable,str(script),"loadout-template",str(path)],
                                    capture_output=True,text=True,check=True)
            data=json.loads(template.stdout)
            loadout.write_text(json.dumps(data),encoding="utf-8")
            cmd=[sys.executable,str(script),"loadout-check",str(path),"--loadout",str(loadout)]
            response=json.loads(subprocess.run(cmd,capture_output=True,text=True,check=True).stdout)
            self.assertFalse(response["live_verified"])
            self.assertTrue(all(x["status"]=="unavailable" for x in response["loadout"]["pools"]))
            data["revision"]+=1
            loadout.write_text(json.dumps(data),encoding="utf-8")
            self.assertEqual(subprocess.run(cmd,capture_output=True,text=True).returncode,2)
            result=json.loads(subprocess.run([sys.executable,str(script),"loadout-demo"],capture_output=True,text=True,check=True).stdout)
            self.assertEqual(result["loadout"]["pools"][1]["minimum_excess_milli"],2500)


if __name__=="__main__":
    unittest.main()
