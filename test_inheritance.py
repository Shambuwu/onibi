from dataclasses import replace
import json
import unittest

from inventory import InventoryError, Observation, ObservationState
from manual_inventory import manual_template as inventory_template
from soul_match import example_soul, soul_demo, parse_manual_soul
from inheritance import TransferIntent, TransferKind, parse_intent

O=Observation.observed
M=Observation.missing

class InheritanceTests(unittest.TestCase):
    def setUp(self):
        self.snap,self.plan=example_soul()
        self.intent=TransferIntent(O(TransferKind.WHITE),O(0),O("Example donor effect"),
                                   O(True),O(True),O(2),O("Example useful effect"),O(2),O("Example donor effect"))

    def run_intent(self, intent=None, **changes):
        return replace(self.plan,inheritance=O(intent or self.intent),**changes).evaluate(self.snap)

    def test_white_duplicate_exact_replacement(self):
        r=self.run_intent()
        self.assertEqual(r["inheritance"]["status"],"declared-result-matches")
        self.assertEqual(r["inheritance"]["expected_removed"],["Example useful effect"])
        self.assertEqual(r["inheritance"]["extra_removed"],[])
        self.assertEqual(r["preservation"],"review-changes")
        self.assertIsNone(r["recommendation"])
        self.assertEqual(soul_demo()["inheritance"]["status"],"declared-result-matches")

    def test_orange_append_declared_not_inferred(self):
        old=self.snap.items[0]
        after=replace(old,effects=O(old.effects.value+("Example donor effect",)))
        t=replace(self.intent,kind=O(TransferKind.ORANGE),target_index=O(None),target_text=O(None),output_index=O(3))
        r=self.run_intent(t,projected=O(after))["inheritance"]
        self.assertEqual(r["status"],"declared-result-matches")
        self.assertEqual(r["expected_removed"],[])
        self.assertEqual(r["expected_added"],["Example donor effect"])

    def test_marker_and_gates_unknown_or_false(self):
        for kwargs,expected in (({"kind":M()},"unknown"),({"familiarity_met":M()},"unknown"),
                                ({"conflict_free":O(False)},"blocked"),({"familiarity_met":O(False)},"blocked")):
            with self.subTest(kwargs=kwargs):
                r=self.run_intent(replace(self.intent,**kwargs))
                self.assertEqual(r["inheritance"]["status"],expected)

    def test_effect_index_and_text_mismatch(self):
        for kwargs in ({"donor_index":O(3)},{"donor_text":O("other")},{"target_text":O("other")},
                       {"target_index":O(99)},{"output_index":O(0)},{"output_value":O("other")}):
            with self.subTest(kwargs=kwargs):
                self.assertEqual(self.run_intent(replace(self.intent,**kwargs))["inheritance"]["status"],"conflicting")

    def test_unexpected_removed_or_added_effect(self):
        after=replace(self.plan.projected.value,effects=O(("Unexpected","Example retained effect","Example donor effect")))
        r=self.run_intent(projected=O(after))["inheritance"]
        self.assertEqual(r["status"],"review-unexpected-deltas")
        self.assertEqual(r["extra_removed"],["Example useful effect"])
        self.assertEqual(r["extra_added"],["Unexpected"])

    def test_no_visible_change_not_confirmation(self):
        base=self.snap.items[0]
        t=replace(self.intent,output_value=O("Example useful effect"))
        r=self.run_intent(t,projected=O(base))
        self.assertEqual(r["inheritance"]["status"],"no-visible-change")
        self.assertEqual(r["preservation"],"unknown")

    def test_withheld_and_consumption_unknown(self):
        r=self.run_intent(menu_shown=O(False))
        self.assertEqual(r["inheritance"]["status"],"withheld")
        r=self.run_intent(material_consumed=M())
        self.assertEqual(r["inheritance"]["reason"],"material-consumption-unconfirmed")
        self.assertEqual(self.run_intent(projected=M())["inheritance"]["status"],"withheld")

    def test_rarity_declared_values(self):
        base,donor=self.snap.items
        donor=replace(donor,rarity=O("Example rarity B"))
        self.snap=replace(self.snap,items=(base,donor))
        after=replace(base,rarity=O("Example rarity B"))
        t=replace(self.intent,kind=O(TransferKind.RARITY),target_index=O(None),target_text=O(None),
                  output_index=O(None),output_value=O("Example rarity B"))
        self.assertEqual(self.run_intent(t,projected=O(after))["inheritance"]["status"],"declared-result-matches")
        self.assertEqual(self.run_intent(t,projected=O(base))["inheritance"]["status"],"conflicting")

    def test_grace_declared_values_and_intrinsic_set(self):
        base,donor=self.snap.items
        donor=replace(donor,assigned_grace_id=O("example-grace"))
        self.snap=replace(self.snap,items=(base,donor))
        after=replace(base,assigned_grace_id=O("example-grace"))
        t=replace(self.intent,kind=O(TransferKind.GRACE),target_index=O(None),target_text=O(None),
                  output_index=O(None),output_value=O("example-grace"))
        self.assertEqual(self.run_intent(t,projected=O(after))["inheritance"]["status"],"declared-result-matches")
        self.assertEqual(self.run_intent(t,projected=O(replace(after,intrinsic_set_id=O("set"))))["inheritance"]["status"],"unknown")

    def test_no_unsafe_implied_empty(self):
        t=replace(self.intent,target_index=M())
        self.assertEqual(self.run_intent(t)["inheritance"]["status"],"unknown")
        with self.assertRaises(InventoryError):
            replace(self.intent,target_index=O(None))
        with self.assertRaises(InventoryError):
            replace(self.intent,donor_index=O(True))

    def test_manual_legacy_and_roundtrip(self):
        stamp=inventory_template().before
        p=replace(self.plan,stamp=stamp,inheritance=O(self.intent))
        data=json.loads(json.dumps(p.to_dict()))
        self.assertEqual(parse_manual_soul(data),p)
        data.pop("inheritance")
        self.assertFalse(parse_manual_soul(data).inheritance.known)
        self.assertEqual(self.plan.evaluate(self.snap)["inheritance"]["status"],"not-declared")
        p=replace(self.plan,inheritance=Observation(ObservationState.INCONSISTENT))
        self.assertEqual(p.evaluate(self.snap)["inheritance"]["reason"],"inheritance-observation-inconsistent")
