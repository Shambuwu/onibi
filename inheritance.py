"""Audit explicitly declared Soul Match inheritance previews; no transfer formulas."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from enum import StrEnum

from inventory import InventoryError, Item, Observation, _check_obs, _id, _text, _nonnegative
from manual_inventory import _object, _enum, _observation
from temper_preview import _bool

class TransferKind(StrEnum):
    WHITE = "white"
    ORANGE = "orange"
    RARITY = "rarity"
    GRACE = "grace"

    @property
    def text_transfer(self):
        return self in (TransferKind.WHITE,TransferKind.ORANGE)

def _index(value,nullable=False):
    if nullable and value is None:
        return
    _nonnegative(value)
    if value>=128:
        raise InventoryError("Effect index outside input budget")

def _kind(value):
    if not isinstance(value,TransferKind):
        raise InventoryError("Invalid declared inheritance marker")

@dataclass(frozen=True)
class TransferIntent:
    # Category and exact evidence are separate. A color or special marker is
    # not inferred from effect text, rarity, item type, or familiarity.
    kind: Observation[TransferKind]
    donor_index: Observation[int]
    donor_text: Observation[str]
    familiarity_met: Observation[bool]
    conflict_free: Observation[bool]
    # For effect transfers only, the independently declared replaced before
    # slot/text. Observed null/null explicitly means no intended replacement.
    target_index: Observation[int]
    target_text: Observation[str]
    # For an effect transfer the exact projected slot and text. For rarity or
    # grace, output_index is observed null and output_value is that field.
    output_index: Observation[int]
    output_value: Observation[str]

    def __post_init__(self):
        _check_obs(self.kind,_kind)
        _check_obs(self.donor_index,_index)
        _check_obs(self.donor_text,_text)
        _check_obs(self.familiarity_met,_bool)
        _check_obs(self.conflict_free,_bool)
        _check_obs(self.target_index,lambda v:_index(v,True))
        _check_obs(self.target_text,lambda v:_text(v,True))
        _check_obs(self.output_index,lambda v:_index(v,True))
        _check_obs(self.output_value,_text)
        if self.target_index.known and self.target_text.known and ((self.target_index.value is None)!=(self.target_text.value is None)):
            raise InventoryError("Target index and text must both specify a replacement or null/null")
        if self.kind.known:
            if self.kind.value.text_transfer and self.output_index.known and self.output_index.value is None:
                raise InventoryError("Effect transfer requires projected effect index")
            if not self.kind.value.text_transfer:
                for obs in (self.target_index,self.target_text,self.output_index):
                    if obs.known and obs.value is not None:
                        raise InventoryError("Rarity/grace transfer cannot specify an effect replacement")
            if self.kind.value is TransferKind.GRACE and self.output_value.known:
                _id(self.output_value.value)

    def to_dict(self):
        return {name:getattr(self,name).to_dict() for name in (
            "kind","donor_index","donor_text","familiarity_met","conflict_free",
            "target_index","target_text","output_index","output_value")}

def parse_intent(value):
    keys=("kind","donor_index","donor_text","familiarity_met","conflict_free",
          "target_index","target_text","output_index","output_value")
    d=_object(value,keys)
    return TransferIntent(_observation(d["kind"],lambda v:_enum(TransferKind,v,"inheritance marker")),
                          *(_observation(d[k]) for k in keys[1:]))

def evaluate_transfer(intent:Observation[TransferIntent],base:Item|None,donor:Item|None,
                      after:Item|None,*,soul_status:str,material_consumed:Observation[bool]):
    result={"status":"not-declared","observation_state":intent.state.value,"reason":None,"kind":None,"donor_text":None,
            "target_text":None,"output_value":None,"expected_removed":None,"expected_added":None,
            "extra_removed":None,"extra_added":None,"full_legality":"unknown",
            "scope":"Matching declared evidence only; not a transfer rule, safety guarantee or actual acquisition."}
    if not intent.known:
        if intent.state.value=="inconsistent":
            result.update(status="unknown",reason="inheritance-observation-inconsistent")
        return result
    t=intent.value
    if not isinstance(t,TransferIntent):
        raise InventoryError("Invalid transfer intent")
    result.update(kind=t.kind.value if t.kind.known else None,
                  donor_text=t.donor_text.value if t.donor_text.known else None,
                  target_text=t.target_text.value if t.target_text.known else None,
                  output_value=t.output_value.value if t.output_value.known else None)
    if soul_status!="declared-preview" or base is None or donor is None or after is None:
        result.update(status="withheld",reason="soul-preview-unconfirmed")
        return result
    if not material_consumed.known or not material_consumed.value:
        result.update(status="unknown",reason="material-consumption-unconfirmed")
        return result
    if not t.kind.known:
        result.update(status="unknown",reason="marker-unobserved")
        return result
    # False gates are known blockers, even if another field is unknown.
    if (t.familiarity_met.known and not t.familiarity_met.value) or (t.conflict_free.known and not t.conflict_free.value):
        result.update(status="blocked",reason="declared-familiarity-or-conflict-gate-unmet")
        return result
    if not t.familiarity_met.known or not t.conflict_free.known:
        result.update(status="unknown",reason="familiarity-or-conflict-unconfirmed")
        return result
    if not (donor.effects.known and t.donor_index.known and t.donor_text.known):
        result.update(status="unknown",reason="donor-effect-unobserved")
        return result
    if t.donor_index.value>=len(donor.effects.value) or donor.effects.value[t.donor_index.value]!=t.donor_text.value:
        result.update(status="conflicting",reason="donor-effect-index-or-text-mismatch")
        return result
    if not (t.output_value.known and t.output_index.known and t.target_index.known and t.target_text.known):
        result.update(status="unknown",reason="result-or-replacement-unobserved")
        return result
    if not (base.effects.known and after.effects.known and after.kind.known):
        result.update(status="unknown",reason="base-or-projected-effects-unobserved")
        return result
    before=Counter(base.effects.value)
    actual=Counter(after.effects.value)
    expected=before.copy()
    if t.kind.value.text_transfer:
        index=t.target_index.value
        if index is not None:
            if index>=len(base.effects.value) or base.effects.value[index]!=t.target_text.value:
                result.update(status="conflicting",reason="target-effect-index-or-text-mismatch")
                return result
            expected[t.target_text.value]-=1
            if expected[t.target_text.value]==0:
                del expected[t.target_text.value]
        if t.output_index.value>=len(after.effects.value) or after.effects.value[t.output_index.value]!=t.output_value.value:
            result.update(status="conflicting",reason="projected-effect-index-or-text-mismatch")
            return result
        expected[t.output_value.value]+=1
        # The text on the donor and the projected text need not match (e.g.
        # different displayed values), but the declared mapping is explicit.
        visible=expected!=before
    else:
        field="rarity" if t.kind.value is TransferKind.RARITY else "assigned_grace_id"
        old,material,new=(getattr(i,field) for i in (base,donor,after))
        if not (old.known and material.known and new.known):
            result.update(status="unknown",reason="inheritance-field-unobserved")
            return result
        if material.value!=t.output_value.value or new.value!=t.output_value.value:
            result.update(status="conflicting",reason="donor-or-projected-field-mismatch")
            return result
        visible=old.value!=new.value
        if t.kind.value is TransferKind.GRACE:
            # Unknown or simultaneous intrinsic-set membership is not proof of
            # actual grace compatibility. Only assert consistency with evidence.
            if any(not item.intrinsic_set_id.known or item.intrinsic_set_id.value is not None for item in (donor,after)):
                result.update(status="unknown",reason="projected-set-grace-compatibility-unconfirmed")
                return result
    extra_removed=list((expected-actual).elements())
    extra_added=list((actual-expected).elements())
    result.update(expected_removed=list((before-expected).elements()),
                  expected_added=list((expected-before).elements()),
                  extra_removed=extra_removed,extra_added=extra_added)
    if extra_removed or extra_added:
        result.update(status="review-unexpected-deltas",reason="additional-or-missing-effect-text")
    elif not visible:
        result.update(status="no-visible-change",reason="declared-result-does-not-distinguish-transfer")
    else:
        result.update(status="declared-result-matches",reason=None)
    return result
