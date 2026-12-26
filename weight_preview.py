"""One-shot weight envelope estimates, based solely on declared observations.

No weight reconstruction, character-stat formula, game-derived rounding
tolerance, guaranteed agility or actual swap.
"""
from dataclasses import dataclass

from inventory import InventoryError
from gear_rules import AGILITY_RULE

MAX_MILLI=10**12
THRESHOLDS=(20,30,70,100)
ORDER=("AA","A","B","C","D")
OFFICIAL_WEIGHT_CONTEXT="https://www.gamecity.ne.jp/manual/t2wNiSht/jp/6000.html"


@dataclass(frozen=True)
class WeightPreview:
    total_low:int
    total_high:int
    capacity_low:int
    capacity_high:int
    ultimate:str

    def __post_init__(self):
        if (any(type(x) is not int or not 0<=x<=MAX_MILLI for x in
                (self.total_low,self.total_high,self.capacity_low,self.capacity_high))
                or self.total_low>self.total_high or not 0<self.capacity_low<=self.capacity_high
                or self.ultimate not in ("true","false","unknown")):
            raise InventoryError("Invalid declared weight or capacity range")

    def evaluate(self):
        # The smallest ratio is low total / high capacity, the largest
        # high total / low capacity. Bounds are conservative independent
        # envelopes, not a claim every intermediate ratio is attainable.
        lo,hi=self.total_low*100,self.total_high*100
        caplo,caphi=self.capacity_low,self.capacity_high
        def intersects(lower,upper):
            return (lower is None or hi>lower*caplo) and (upper is None or lo<=upper*caphi)
        grades=[]
        if self.ultimate!="false" and intersects(None,20):
            grades.append("AA")
        if ((self.ultimate!="true" and intersects(None,20)) or intersects(20,30)):
            grades.append("A")
        for label,lower,upper in (("B",30,70),("C",70,100),("D",100,None)):
            if intersects(lower,upper):
                grades.append(label)
        thresholds=[]
        for threshold in THRESHOLDS:
            # Integer milli-unit headroom for the inclusive threshold.
            # Negative means that much over; no display-rounding assumption.
            low=caplo*threshold//100-self.total_high
            high=caphi*threshold//100-self.total_low
            thresholds.append({"threshold_percent":threshold,
                               "headroom_milli":[low,high],
                               "status":"estimated-within" if low>=0 else "estimated-over" if high<0 else "uncertain"})
        return {"status":"estimate" if len(grades)==1 else "uncertain",
                "total_weight_range_milli":[self.total_low,self.total_high],
                "capacity_range_milli":[caplo,caphi],
                "ultimate_stamina":self.ultimate,
                "ratio_percent_bounds":[{"numerator":lo,"denominator":caphi},
                                        {"numerator":hi,"denominator":caplo}],
                "possible_grades":grades,"grade":grades[0] if len(grades)==1 else None,
                "threshold_margins":thresholds,"evidence":AGILITY_RULE.copy(),
                "official_weight_context":OFFICIAL_WEIGHT_CONTEXT,
                "scope":"Provisional community thresholds applied to explicit independent declared ranges only. No rounding tolerance inferred, no actual agility or weight formula verified."}


def parse_weight_preview(raw):
    if type(raw) is not str:
        raise InventoryError("Explicit weight range is required")
    parts=raw.split("|")
    if len(parts)!=5 or any(not x.isascii() or not x.isdecimal() or len(x)>13 for x in parts[:4]):
        raise InventoryError("Weight preview must be total_low|total_high|capacity_low|capacity_high|true, false or unknown")
    return WeightPreview(*(int(x) for x in parts[:4]),parts[4])


def compare_weight_previews(before,after):
    if not isinstance(before,WeightPreview) or not isinstance(after,WeightPreview):
        raise InventoryError("Both declared weight contexts required")
    a,b=before.evaluate(),after.evaluate()
    x,y=[ORDER.index(g) for g in a["possible_grades"]],[ORDER.index(g) for g in b["possible_grades"]]
    transition=("estimated-worse" if min(y)>max(x) else
                "estimated-better" if max(y)<min(x) else
                "same-estimated-grade" if len(x)==len(y)==1 and x==y else "uncertain")
    thresholds=[]
    for p,q in zip(a["threshold_margins"],b["threshold_margins"]):
        old,new=p["status"],q["status"]
        crossing=("uncertain" if "uncertain" in (old,new) else
                  "same-estimated-side" if old==new else
                  "estimated-crossed-over" if new=="estimated-over" else "estimated-crossed-within")
        thresholds.append({"threshold_percent":p["threshold_percent"],"before_headroom_milli":p["headroom_milli"],
                           "after_headroom_milli":q["headroom_milli"],"transition":crossing})
    return {"status":"declared-weight-comparison","before":a,"after":b,
            "grade_transition":transition,"threshold_transitions":thresholds,
            "scope":"Two explicitly declared independent contexts. Not a calculated swap weight or verified agility, damage, effect activation or equip legality."}
