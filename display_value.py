"""Lossless interpretation of explicitly transcribed effect display text.

This is not a decoder of internal magnitudes or actual damage units. No game
value or effect semantics are inferred from catalogue metadata.
"""
import re
from inventory import InventoryError


def describe_display_value(value):
    result={"literal":value,"kind":"uninterpreted-text","coefficient":None,
            "decimal_places":None,"grade":None,"display_unit":None,
            "internal_encoding_verified":False,"semantic_unit_verified":False}
    if value is None:
        result["kind"]="no-value-text"
        return result
    if not isinstance(value,str) or not 1<=len(value)<=500 or not all(c.isprintable() for c in value) or not value.strip():
        raise InventoryError("Invalid display value")
    # Only an unambiguous ASCII decimal, optionally signed or with a literal
    # Unicode minus. Do not guess locale, grouping, fractions or percentages
    # without a % glyph. Retain the literal sign and precision even at zero.
    match=re.fullmatch(r"([+\-−]?)([0-9]+)(?:\.([0-9]+))?(%)?",value)
    if match:
        sign,whole,frac,percent=match.groups();frac=frac or ""
        if len(whole)+len(frac)<=12:
            coefficient=int(whole+frac)*(-1 if sign in ("-","−") else 1)
            result.update(kind="percentage-display" if percent else "number-display",
                          coefficient=coefficient,decimal_places=len(frac),
                          display_unit="percent-points" if percent else "unspecified-number")
        return result
    if re.fullmatch(r"([A-E])\1{0,2}[+-]?",value):
        result.update(kind="letter-grade",grade=value)
    return result
