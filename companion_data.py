"""Presentation state for explicit normalized local captures; no game polling."""
from pathlib import Path
import hashlib
import json
from inventory import InventoryError, Source
from gear_rules import analyze_gear, CheckState
from manual_inventory import read_manual_file
from character_profile import read_profile_file
from loadout_budget import read_loadout_file
from progression import read_progress_file
from build_brief import build_brief
from dataclasses import dataclass
from enum import Enum

class Pose(str, Enum):
    IDLE = "idle"
    HAPPY = "happy"
    THINKING = "thinking"
    ALERT = "alert"

@dataclass(frozen=True)
class Card:
    title: str
    detail: str
    pose: Pose

def clean(value,limit=60):
    # Plain Tk labels only, not HTML. Keep untrusted text on one line and
    # prevent invisible control characters or huge text from obscuring UI.
    s=" ".join("".join(c if c.isprintable() else " " for c in value).split())
    return s if len(s)<=limit else s[:limit-1]+"…"

def review_cards(brief):
    """Preserve the brief's ordered, declared-only priorities in readable cards."""
    cards=[]
    for i,row in enumerate(brief["priorities"],1):
        kind=row["kind"]
        label={"review":"Review","verify":"Verify","stage":"Stage guidance"}[kind]
        detail=row["text"]
        if row["code"]=="capacity-excess":
            milli=row["minimum_excess_milli"]
            # Exact decimal formatting: smallest known excess, not guessed cost.
            amount=f"{milli//1000}.{milli%1000:03d}".rstrip("0").rstrip(".")
            detail=f"{row['pool']}: at least {amount} over declared capacity. Review allocations."
        cards.append(Card(f"{i}. {label}",clean(detail,160),Pose.ALERT if kind=="review" else Pose.THINKING))
    return cards

def capture_cards(snapshot,profile=None,budget=None,progress=None):
    if snapshot.before.source!=Source.MANUAL:
        raise InventoryError("Only explicit manual capture input is supported")
    brief=build_brief(snapshot,profile,budget,progress)
    if not snapshot.ready_for_comparison:
        return (Card("Capture incomplete","No equipment advice. Reload a complete matching capture.",Pose.ALERT),)
    checked=analyze_gear(snapshot,profile=profile)
    if checked["slot_check"]!=CheckState.COMPATIBLE.value:
        return (Card("Equipment check withheld","The supplied slots are inconsistent. No advice is shown.",Pose.ALERT),)
    by_id={i.instance_id:i for i in snapshot.items}
    equipped=[(slot,by_id[o.value]) for slot,o in snapshot.equipped if o.value is not None]
    cards=[Card("Local inventory",f"{len(snapshot.items)} owned items · {len(equipped)} equipped. Revision {clean(str(snapshot.before.revision),20)}. Not live.",Pose.IDLE)]
    cards.extend(review_cards(brief))
    counts=checked["set_counts"]
    for row in counts["known"]:
        name=clean(row["id"],36)
        cards.append(Card("Set / Grace observation",f"{name}: {row['physical_pieces']} known pieces. Active tier not verified.",Pose.THINKING))
    if counts["unknown_pieces"]:
        cards.append(Card("Unconfirmed set details",f"{counts['unknown_pieces']} equipped pieces have unknown/conflicting membership. No assumed bonus.",Pose.ALERT))
    if not counts["known"] and not counts["unknown_pieces"]:
        cards.append(Card("Set / Grace observation","No declared set or Grace pieces equipped. Active effects not verified.",Pose.THINKING))
    requirements={r["instance_id"]:r for r in checked["effect_requirements"] or []}
    if profile is None:
        cards.append(Card("Attribute evidence","No matching profile supplied. Effect requirements are unknown.",Pose.THINKING))
    else:
        below=sum(r["status"]=="below-minimum" for r in requirements.values())
        unknown=sum(r["status"]=="unknown" for r in requirements.values())
        cards.append(Card("Attribute evidence",f"{below} equipped items below a declared minimum; {unknown} unknown. No equip prohibition inferred.",Pose.ALERT if below else Pose.THINKING))
    for slot,item in equipped:
        name=clean(item.name.value,40) if item.name.known else "Unknown item name"
        level=str(item.level.value) if item.level.known else "?"
        plus=str(item.plus_value.value) if item.plus_value.known else "?"
        summary=f"{name} · Lv {level} (+{plus})"
        req=requirements.get(item.instance_id)
        if req and req["status"]=="below-minimum":
            short=[f"{r['attribute']} {r['points_short']}" for r in req["requirements"] if r["status"]=="below-minimum"]
            summary+=". Short: "+clean(", ".join(short),45)
            pose=Pose.ALERT
        else:
            summary+=". Effect activation unverified."
            pose=Pose.THINKING
        cards.append(Card(clean(slot.value.replace("-"," ").title(),40),summary,pose))
    return tuple(cards)

class CaptureModel:
    """Explicit local files, read on startup and explicit reload only.

    Do not merge old and new captures, reuse a stale revision or fall back
    to fictional advice when an input is invalid. Reopen for a new identity.
    """
    banner="ONIBI  /  LOCAL CAPTURE - NOT LIVE"
    next_label="Next card"
    def __init__(self,path:Path,profile_path:Path|None=None,loadout_path:Path|None=None,progress_path:Path|None=None):
        self.path=path
        self.profile_path=profile_path
        self.loadout_path=loadout_path
        self.progress_path=progress_path
        self._accepted=None
        self.cards=()
        self.index=0
        self.reload()

    @property
    def card(self):
        return self.cards[self.index]

    def advance(self):
        self.index=(self.index+1)%len(self.cards)
        return self.card

    def reload(self):
        self.index=0
        try:
            snapshot=read_manual_file(self.path)
            profile=read_profile_file(self.profile_path) if self.profile_path is not None else None
            budget=read_loadout_file(self.loadout_path) if self.loadout_path is not None else None
            progress=read_progress_file(self.progress_path) if self.progress_path is not None else None
            digest=hashlib.sha256(json.dumps([obj.to_dict() if obj is not None else None
                                             for obj in (snapshot,profile,budget,progress)],sort_keys=True).encode("ascii")).digest()
            if self._accepted is not None:
                old,digest_old=self._accepted
                if snapshot.before.identity!=old.identity:
                    raise InventoryError("Capture identity changed")
                if snapshot.before.revision<old.revision:
                    raise InventoryError("Stale capture")
                if snapshot.before.revision==old.revision and digest!=digest_old:
                    raise InventoryError("Capture changed without a new revision")
            self.cards=capture_cards(snapshot,profile,budget,progress)
            self._accepted=(snapshot.before,digest)
        except (InventoryError,OSError):
            # Do not expose local path, document contents, private IDs, or
            # old card content in errors. Keep revision gate metadata only.
            self.cards=(Card("Capture withheld","File invalid, stale or mismatched. Reload a valid newer capture, or reopen for a different character.",Pose.ALERT),)
        return self.card
