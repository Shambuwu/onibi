import unittest
from display_value import describe_display_value
from inventory import InventoryError

class DisplayValueTests(unittest.TestCase):
    def test_exact_signed_percent(self):
        for raw,coefficient,places in [("+5.0%",50,1),("-7.2%",-72,1),("−6.5%",-65,1),("0.02%",2,2),("-0.00%",0,2),("10%",10,0)]:
            v=describe_display_value(raw)
            self.assertEqual((v["literal"],v["kind"],v["coefficient"],v["decimal_places"],v["display_unit"]),(raw,"percentage-display",coefficient,places,"percent-points"))
            self.assertFalse(v["semantic_unit_verified"]);self.assertFalse(v["internal_encoding_verified"])
    def test_decimal_display_not_percentage(self):
        for raw,coefficient,places in [("+8",8,0),("−4",-4,0),("0.050",50,3),("0123",123,0)]:
            v=describe_display_value(raw)
            self.assertEqual((v["kind"],v["coefficient"],v["decimal_places"],v["display_unit"]),("number-display",coefficient,places,"unspecified-number"))
    def test_letter_grades_not_numeric(self):
        for raw in ("B+","A","AA-","AAA+","D-"):
            v=describe_display_value(raw);self.assertEqual(v["kind"],"letter-grade");self.assertEqual(v["grade"],raw)
            self.assertIsNone(v["coefficient"])
    def test_ambiguous_values_remain_text(self):
        for raw in ("1,5%","1,250","1e-2","10.5 seconds","50/100","+5% (max)","10 %","AB","S+","12.3456789012345","--"," 5%"):
            v=describe_display_value(raw);self.assertEqual(v["kind"],"uninterpreted-text");self.assertEqual(v["literal"],raw);self.assertIsNone(v["coefficient"])
    def test_missing_value_not_numeric_zero(self):
        v=describe_display_value(None);self.assertEqual(v["kind"],"no-value-text");self.assertIsNone(v["coefficient"]);self.assertIsNone(v["literal"])
    def test_invalid_input_rejected(self):
        for raw in (1,"","   ","line\n2","a"*501):
            with self.assertRaises(InventoryError):describe_display_value(raw)
