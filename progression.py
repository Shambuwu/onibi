"""Conservative stage guidance from declared progression, not invented unlocks."""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from inventory import (CaptureStamp, InventoryError, Observation, Snapshot, Source,
                       _check_obs, _nonnegative, synthetic_demo)
from manual_inventory import _object, _enum, _observation, read_json_document

SCHEMA_VERSION = 1
SOURCES = {
    "mission_progress": "https://support.gamecity.ne.jp/hc/ja/articles/41129628844569",
    "manual": "https://www.gamecity.ne.jp/manual/t2wNiSht/steam/usa/4000.html",
    "dlc": "https://www.gamecity.ne.jp/nioh2/dlc.html",
    "patch_history": "https://www.gamecity.ne.jp/nioh2/update.html",
    "community_floor_reference": "https://liukang1080.github.io/gamewiki/nioh2/world/underworld/floors/floors.html",
    "community_depths_reference": "https://www.reddit.com/r/Nioh/comments/l15av2/",
    "verified_game_build": None,
}


class Stage(StrEnum):
    SAMURAI = "samurai"
    STRONG = "strong"
    DEMON = "demon"
    WISE = "wise"
    NIOH = "nioh"
    UNDERWORLD = "underworld"
    DEPTHS = "depths"


@dataclass(frozen=True)
class StageGuide:
    title: str
    goal: str
    priorities: tuple[str, ...]


GUIDES = {
    Stage.SAMURAI: StageGuide("Dream of the Samurai", "Complete the story and establish a reliable combat loop.", (
        "Replace outdated weapons and armor after comparing real requirements and agility.",
        "Learn a repeatable Ki Pulse, a Ki-break move and one safe punish.",
        "Ready useful healing, buff or elemental jutsu only when unlocked; avoid expensive perfect-roll farming.")),
    Stage.STRONG: StageGuide("Dream of the Strong", "Assemble one working equipment synergy while opening the next Dream.", (
        "Compare Divine gear and +values where available; do not score rarity alone.",
        "Choose a set goal your owned pieces can actually meet, and check any observed set requirement reduction.",
        "Keep a usable main weapon and reserve materials for later upgrades.")),
    Stage.DEMON: StageGuide("Dream of the Demon", "Improve repeatable damage and defense while collecting compatible pieces.", (
        "Compare available graces and named sets, preserving useful bases and inheritable effects.",
        "Practice Ki pressure and applying two compatible statuses; choose bonuses your actual combat loop can sustain.",
        "Check real offered special effects; do not assume desirable star effects can be tempered.")),
    Stage.WISE: StageGuide("Dream of the Wise", "Build a provisional endgame loadout using gear you can actually obtain.", (
        "Keep useful Ethereal pieces if available; target a coherent set or grace before perfect individual rolls.",
        "Cross-check armor requirements and agility with the attribute plan.",
        "Select compatible jutsu and Soul Cores within their own budgets; only plan Ultimate stats with confirmed prerequisites.")),
    Stage.NIOH: StageGuide("Dream of the Nioh", "Prepare a consistent loadout for Underworld progression.", (
        "Complete a usable set/grace combination rather than chasing multiple incomplete capstones.",
        "Separate enhanced named-set effects from ordinary versions; confirm the actual displayed tiers.",
        "Check Underworld entry directly: official v1.20 opens it with Dream of the Nioh, not after clearing that Dream.",
        "The v1.22 Eye of the Beholder reward is an optional 108 Lapis Lazuli detour, not an Underworld entrance gate.")),
    Stage.UNDERWORLD: StageGuide("Underworld", "Clear floors consistently and prepare for the Depths.", (
        "Use available exploration/Jizo assistance when survival is the bottleneck.",
        "Improve useful base pieces and target a specific missing set component, not an assumed drop guarantee.",
        "Check floor access and Lapis Lazuli upgrade options before spending.")),
    Stage.DEPTHS: StageGuide("Depths of the Underworld", "Build toward Depths 30 with repeatable survival and resource management.", (
        "Use available checkpoints and stabilize damage, Ki and healing before pushing harder floors.",
        "Plan jutsu and Anima sustain over repeated boss encounters rather than a single opening burst.",
        "Confirm actual floor and reward access before farming Depths-only graces.")),
}


def _boolean(value):
    if type(value) is not bool:
        raise InventoryError("Expected explicit boolean observation")


def _stage(value):
    if not isinstance(value, Stage):
        raise InventoryError("Invalid observed stage")


def _floor(value):
    _nonnegative(value)
    if value > 10000:
        raise InventoryError("Floor observation outside input budget")


@dataclass(frozen=True)
class Progression:
    stamp: CaptureStamp
    current: Observation[Stage]
    access: tuple[tuple[Stage, Observation[bool]], ...]
    completed: tuple[tuple[Stage, Observation[bool]], ...]
    underworld_cleared: Observation[int] = Observation.missing()
    depths_cleared: Observation[int] = Observation.missing()

    def __post_init__(self):
        if not isinstance(self.stamp,CaptureStamp):
            raise InventoryError("Invalid progression capture identity")
        _check_obs(self.current,_stage)
        for entries in (self.access,self.completed):
            if not isinstance(entries,tuple):
                raise InventoryError("Progress flags must be immutable")
            seen=set()
            for pair in entries:
                if not isinstance(pair,tuple) or len(pair)!=2:
                    raise InventoryError("Invalid progress flag")
                stage,obs=pair
                if not isinstance(stage,Stage) or stage in seen:
                    raise InventoryError("Invalid or duplicate stage flag")
                seen.add(stage)
                _check_obs(obs,_boolean)
            if seen!=set(Stage):
                raise InventoryError("All seven stage flags must be declared")
        _check_obs(self.underworld_cleared,_floor)
        _check_obs(self.depths_cleared,_floor)

    def to_dict(self):
        return {"progress_schema_version":SCHEMA_VERSION,"source":self.stamp.source.value,
                "session":self.stamp.session,"character":self.stamp.character,"revision":self.stamp.revision,
                "build_sha256":self.stamp.build_sha256,"current":self.current.to_dict(),
                "access":{s.value:o.to_dict() for s,o in self.access},
                "completed":{s.value:o.to_dict() for s,o in self.completed},
                "underworld_cleared":self.underworld_cleared.to_dict(),
                "depths_cleared":self.depths_cleared.to_dict()}

    def evaluate(self,snapshot: Snapshot):
        if not isinstance(snapshot,Snapshot) or self.stamp!=snapshot.before or self.stamp!=snapshot.after:
            raise InventoryError("Progression identity or revision does not match inventory")
        access,completed=dict(self.access),dict(self.completed)
        result={"source":self.stamp.source.value,"inventory_coverage":snapshot.coverage.value,
                "status":"unknown-stage","current":self.current.to_dict(),"goal":None,"priorities":[],
                "next_stage":None,"next_access":"unknown","next_action":"Confirm current stage from the game menu.",
                "floor_checkpoint":None,"access_note":None,"sources":SOURCES.copy(),
                "roadmap":[{"stage":s.value,"title":GUIDES[s].title,"goal":GUIDES[s].goal,
                            "access":access[s].to_dict(),"completed":completed[s].to_dict()} for s in Stage]}
        if not self.current.known:
            return result
        stage=self.current.value
        if access[stage].known and access[stage].value is False:
            result["status"]="inconsistent"
            result["next_action"]="Current stage conflicts with declared access; verify the observation."
            return result
        guide=GUIDES[stage]
        result.update(status="declared-stage-guidance",goal=guide.goal,priorities=list(guide.priorities))
        sequence=list(Stage)
        next_stage=sequence[sequence.index(stage)+1] if stage!=Stage.DEPTHS else None
        if next_stage is not None:
            obs=access[next_stage]
            gate="available" if obs.known and obs.value else "not-reported-available" if obs.known else "unknown"
            result.update(next_stage=next_stage.value,next_access=gate)
            if gate=="available":
                result["next_action"]=f"{GUIDES[next_stage].title} is reported accessible; move there when your loadout is ready."
            elif gate=="not-reported-available":
                result["next_action"]=f"{GUIDES[next_stage].title} is reported unavailable; check mission completion and required content in the game."
            else:
                result["next_action"]=f"Verify access to {GUIDES[next_stage].title} before planning its rewards."
        else:
            result["next_access"]="not-applicable"
            result["next_action"]="Verify your cleared-floor record before setting a Depths goal."
        if stage in (Stage.WISE,Stage.NIOH):
            result["access_note"]="Official v1.20: Dream of the Nioh and Underworld unlock together after Wise progression with all three DLCs (or season pass). Verify actual access; a Nioh clear is not required for Underworld entry. Official v1.22 introduced the optional Eye of the Beholder reward of 108 Lapis Lazuli."
        if stage in (Stage.UNDERWORLD,Stage.DEPTHS):
            obs=self.underworld_cleared if stage==Stage.UNDERWORLD else self.depths_cleared
            cap=108 if stage==Stage.UNDERWORLD else 30
            steps=tuple(range(10,101,10))+(108,) if stage==Stage.UNDERWORLD else (5,10,15,20,25,30)
            n=obs.value if obs.known else None
            if n is None:
                status,goal="unknown",None
            elif n>cap:
                status,goal="outside-reference-range",None
            elif n==cap:
                status,goal="reported-reference-goal-cleared",None
            else:
                status,goal="community-checkpoint",next(x for x in steps if x>n)
            result["floor_checkpoint"]={"status":status,"highest_cleared":n,"planning_goal":goal,
                                         "reference_end":cap,"evidence":"community-reference-unverified-live"}
            # For Underworld, later-stage access must still be confirmed. For Depths,
            # only the supplied highest cleared figure informs a provisional checkpoint.
            if stage==Stage.DEPTHS:
                if status=="community-checkpoint":
                    result["next_action"]=f"Work toward the community-reference checkpoint {goal}; verify actual unlocked floors."
                elif status=="reported-reference-goal-cleared":
                    result["next_action"]="Depths 30 is reported cleared. Preserve the successful loadout and validate the run record."
                elif status=="outside-reference-range":
                    result["next_action"]="Floor record is outside the community roadmap; verify it before setting a goal."
        return result


def manual_template(snapshot:Snapshot):
    if snapshot.before.source!=Source.MANUAL:
        raise InventoryError("Manual progression template requires manual inventory")
    flags=tuple((s,Observation.missing()) for s in Stage)
    return Progression(snapshot.before,Observation.missing(),flags,flags)


def parse_manual_progression(value):
    d=_object(value,("progress_schema_version","source","session","character","revision","build_sha256",
                     "current","access","completed","underworld_cleared","depths_cleared"))
    if type(d["progress_schema_version"]) is not int or d["progress_schema_version"]!=SCHEMA_VERSION:
        raise InventoryError("Unsupported progression schema")
    if d["source"]!=Source.MANUAL.value:
        raise InventoryError("Progression import accepts only manual observations")
    stamp=CaptureStamp(Source.MANUAL,d["session"],d["character"],d["revision"],d["build_sha256"])
    def flags(raw):
        f=_object(raw,(s.value for s in Stage))
        return tuple((s,_observation(f[s.value])) for s in Stage)
    return Progression(stamp,_observation(d["current"],lambda x:_enum(Stage,x,"stage")),flags(d["access"]),
                       flags(d["completed"]),_observation(d["underworld_cleared"]),_observation(d["depths_cleared"]))


def read_progress_file(path:Path):
    return parse_manual_progression(read_json_document(path))


def progression_demo():
    snapshot=synthetic_demo()
    flags=tuple((s,Observation.observed(True) if s==Stage.WISE else Observation.missing()) for s in Stage)
    completed=tuple((s,Observation.missing()) for s in Stage)
    return Progression(snapshot.before,Observation.observed(Stage.WISE),flags,completed).evaluate(snapshot)
