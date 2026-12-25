"""Declared skill graph and command readiness; never unlocks or assigns anything."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from pathlib import Path
from inventory import (CaptureStamp, InventoryError, Observation, Snapshot, Source,
                       _check_obs, _id, _nonnegative, synthetic_demo)
from manual_inventory import _object, _observation, read_json_document

SCHEMA_VERSION = 1
MAX_NODES = 128
MAX_CHECKS = 8192
MAX_GROUPS = 16
MAX_ALTERNATIVES = 16
SOURCES = {
    "stances": "https://www.gamecity.ne.jp/manual/t2wNiSht/steam/bri/2020.html",
    "skills": "https://gamefaqs.gamespot.com/ps4/241160-nioh-2/faqs/78230/learning-skills-and-skill-customization",
    "verified_game_build": None,
}

def _bool(value):
    if type(value) is not bool:
        raise InventoryError("Expected explicit boolean")

def _points(value):
    _nonnegative(value)
    if value > 10**9:
        raise InventoryError("Point value outside defensive bound")

def _ids(value):
    if not isinstance(value, tuple) or len(value) > MAX_NODES:
        raise InventoryError("Invalid skill ID list")
    for v in value:
        _id(v)
    if len(set(value)) != len(value):
        raise InventoryError("Duplicate skill ID")

def _groups(value):
    if not isinstance(value, tuple) or len(value) > MAX_GROUPS:
        raise InventoryError("Invalid prerequisite groups")
    for group in value:
        _ids(group)
        if not 1 <= len(group) <= MAX_ALTERNATIVES:
            raise InventoryError("Prerequisite group requires alternatives")
    if len({frozenset(group) for group in value}) != len(value):
        raise InventoryError("Duplicate prerequisite group")

@dataclass(frozen=True)
class Skill:
    skill_id: str
    tree: str
    learned: Observation[bool]
    # External acquisition gate: explicitly true only if all non-graph, non-point
    # requirements are confirmed met (including acquisition method).
    external_gate: Observation[bool]
    point_cost: Observation[int]
    # AND of OR groups; observed empty is known no prerequisites.
    prerequisites: Observation[tuple[tuple[str, ...], ...]]

    def __post_init__(self):
        _id(self.skill_id)
        _id(self.tree)
        _check_obs(self.learned, _bool)
        _check_obs(self.external_gate, _bool)
        _check_obs(self.point_cost, _points)
        _check_obs(self.prerequisites, _groups)

    def to_dict(self):
        return {"skill_id": self.skill_id, "tree": self.tree,
                "learned": self.learned.to_dict(), "external_gate": self.external_gate.to_dict(),
                "point_cost": self.point_cost.to_dict(), "prerequisites": {
                    "state": self.prerequisites.state.value,
                    "value": [list(g) for g in self.prerequisites.value] if self.prerequisites.known else None}}

@dataclass(frozen=True)
class CommandSlot:
    # ID must represent one conflict domain, including weapon/stance/command.
    slot_id: str
    assigned: Observation[str]
    allowed: Observation[tuple[str, ...]]

    def __post_init__(self):
        _id(self.slot_id)
        _check_obs(self.assigned, lambda x: _id(x) if x is not None else None)
        _check_obs(self.allowed, _ids)

    def to_dict(self):
        return {"slot_id": self.slot_id, "assigned": self.assigned.to_dict(),
                "allowed": self.allowed.to_dict()}

@dataclass(frozen=True)
class SkillPlan:
    stamp: CaptureStamp
    balances: tuple[tuple[str, Observation[int]], ...]
    skills: tuple[Skill, ...]
    commands: tuple[CommandSlot, ...]
    target: Observation[str] = Observation.missing()

    def __post_init__(self):
        if not isinstance(self.stamp,CaptureStamp):
            raise InventoryError("Invalid skill capture identity")
        for seq in (self.balances,self.skills,self.commands):
            if not isinstance(seq,tuple) or len(seq)>MAX_NODES:
                raise InventoryError("Skill input budget exceeded")
        trees=set()
        for pair in self.balances:
            if not isinstance(pair,tuple) or len(pair)!=2:
                raise InventoryError("Invalid point balance")
            tree,obs=pair
            _id(tree)
            _check_obs(obs,_points)
            if tree in trees:
                raise InventoryError("Duplicate skill tree balance")
            trees.add(tree)
        ids=set()
        for node in self.skills:
            if not isinstance(node,Skill) or node.skill_id in ids or node.tree not in trees:
                raise InventoryError("Duplicate/invalid skill or undeclared tree")
            ids.add(node.skill_id)
        graph={n.skill_id: {ref for group in n.prerequisites.value for ref in group}
               if n.prerequisites.known else set() for n in self.skills}
        if any(not refs<=ids for refs in graph.values()):
            raise InventoryError("Missing prerequisite node; declare an unknown placeholder")
        # Conservatively reject cycles even when an OR alternative might avoid one;
        # do not interpret a potentially malformed declaration as a valid tree.
        visiting=set()
        done=set()
        def visit(node):
            if node in visiting:
                raise InventoryError("Cyclic prerequisite declaration")
            if node in done:
                return
            visiting.add(node)
            for ref in graph[node]:
                visit(ref)
            visiting.remove(node)
            done.add(node)
        for node in graph:
            visit(node)
        slots=set()
        for command in self.commands:
            if not isinstance(command,CommandSlot) or command.slot_id in slots:
                raise InventoryError("Duplicate or invalid command slot")
            slots.add(command.slot_id)
            if command.allowed.known and not set(command.allowed.value)<=ids:
                raise InventoryError("Unknown allowed skill ID")
            if command.assigned.known and command.assigned.value is not None and command.assigned.value not in ids:
                raise InventoryError("Unknown assigned skill ID")
        _check_obs(self.target,_id)
        if self.target.known and self.target.value not in ids:
            raise InventoryError("Target skill not declared")

    def to_dict(self):
        return {"skill_schema_version":SCHEMA_VERSION,"source":self.stamp.source.value,
                "session":self.stamp.session,"character":self.stamp.character,"revision":self.stamp.revision,
                "build_sha256":self.stamp.build_sha256,
                "balances":{tree:obs.to_dict() for tree,obs in self.balances},
                "skills":[n.to_dict() for n in self.skills],"commands":[c.to_dict() for c in self.commands],
                "target":self.target.to_dict()}

    def evaluate(self,snapshot:Snapshot,*,max_checks=MAX_CHECKS):
        if not isinstance(snapshot,Snapshot) or self.stamp!=snapshot.before or self.stamp!=snapshot.after:
            raise InventoryError("Skill identity or revision does not match inventory")
        if type(max_checks) is not int or not 1<=max_checks<=MAX_CHECKS:
            raise InventoryError("Invalid skill search budget")
        nodes={n.skill_id:n for n in self.skills}
        balance=dict(self.balances)
        learned=frozenset(n.skill_id for n in self.skills if n.learned.known and n.learned.value)
        def readiness(node,acquired,spent):
            if node.skill_id in learned or node.skill_id in acquired:
                return "learned"
            if not node.learned.known:
                return "learned-state-unknown"
            if not node.external_gate.known:
                return "external-gate-unknown"
            if node.external_gate.value is False:
                return "external-gate-unmet"
            if not node.prerequisites.known:
                return "prerequisites-unknown"
            available=learned|acquired
            if not all(any(req in available for req in group) for group in node.prerequisites.value):
                return "prerequisites-not-confirmed"
            if not node.point_cost.known:
                return "cost-unknown"
            b=balance[node.tree]
            if not b.known:
                return "balance-unknown"
            if node.point_cost.value > b.value-spent.get(node.tree,0):
                return "insufficient-points"
            return "declared-ready"
        rows=[{"skill_id":n.skill_id,"tree":n.tree,"learned":n.learned.to_dict(),
               "status":readiness(n,frozenset(),{}),"point_cost":n.point_cost.to_dict()}
              for n in self.skills]
        commands=[]
        for c in self.commands:
            if not c.assigned.known:
                state="assignment-unknown"
            elif c.assigned.value is None:
                state="empty"
            elif c.allowed.known and c.assigned.value not in c.allowed.value:
                state="declared-command-conflict"
            elif nodes[c.assigned.value].learned.known and nodes[c.assigned.value].learned.value is False:
                state="assigned-unlearned"
            elif not c.allowed.known or not nodes[c.assigned.value].learned.known:
                state="eligibility-unknown"
            else:
                state="declared-compatible"
            commands.append({"slot_id":c.slot_id,"assigned":c.assigned.to_dict(),"status":state})
        route={"status":"target-unknown","target":self.target.value,"steps":None,"spent":None,"checks":0}
        if self.target.known:
            target=self.target.value
            if target in learned:
                route.update(status="already-learned",steps=[],spent={})
            else:
                # Search only target's declared ancestors. Costs are nonnegative,
                # purchased set uniquely determines spent points. BFS finds a
                # shortest sequence among explicitly eligible purchases, not a
                # minimum-cost/optimal build or a proof of real availability.
                relevant=set()
                def collect(sid):
                    if sid in relevant or sid in learned:
                        return
                    relevant.add(sid)
                    n=nodes[sid]
                    if n.prerequisites.known:
                        for group in n.prerequisites.value:
                            for dep in group:
                                collect(dep)
                collect(target)
                options=tuple(sorted(relevant))
                queue=deque([(frozenset(),(),{})])
                seen={frozenset()}
                route["status"]="no-confirmed-route"
                while queue:
                    acquired,path,spent=queue.popleft()
                    if target in acquired:
                        route.update(status="declared-route-found",steps=list(path),spent=spent)
                        break
                    for sid in options:
                        if route["checks"]>=max_checks:
                            route["status"]="budget-limited"
                            queue.clear()
                            break
                        route["checks"]+=1
                        if sid in acquired or readiness(nodes[sid],acquired,spent)!="declared-ready":
                            continue
                        next_set=acquired|{sid}
                        if next_set in seen:
                            continue
                        n=nodes[sid]
                        updated=spent.copy()
                        updated[n.tree]=updated.get(n.tree,0)+n.point_cost.value
                        seen.add(next_set)
                        # A target appended at this BFS depth proves a shortest
                        # tested path; no need to enumerate sibling purchases.
                        if sid==target:
                            route.update(status="declared-route-found",steps=list(path+(sid,)),spent=updated)
                            queue.clear()
                            break
                        queue.append((next_set,path+(sid,),updated))
        return {"source":self.stamp.source.value,"inventory_coverage":snapshot.coverage.value,
                "balances":{k:o.to_dict() for k,o in self.balances},"skills":rows,"commands":commands,
                "route":route,"sources":SOURCES.copy(),"full_legality":"unknown",
                "scope":"Dry run of declared graph and point balances only. No real acquisition, command assignment, hidden-skill, proficiency, Mystic Art or combat usability verification."}

def manual_template(snapshot):
    if snapshot.before.source!=Source.MANUAL:
        raise InventoryError("Skill template requires manual inventory")
    return SkillPlan(snapshot.before,(),(),())

def _array(value,limit):
    if type(value) is not list or len(value)>limit:
        raise InventoryError("Unexpected or oversized skill array")
    return tuple(value)

def parse_manual_plan(value):
    d=_object(value,("skill_schema_version","source","session","character","revision","build_sha256",
                     "balances","skills","commands","target"))
    if type(d["skill_schema_version"]) is not int or d["skill_schema_version"]!=SCHEMA_VERSION or d["source"]!=Source.MANUAL.value:
        raise InventoryError("Skill import requires supported manual schema")
    stamp=CaptureStamp(Source.MANUAL,d["session"],d["character"],d["revision"],d["build_sha256"])
    if type(d["balances"]) is not dict or len(d["balances"])>MAX_NODES:
        raise InventoryError("Invalid skill balances")
    balances=tuple((tree,_observation(obs)) for tree,obs in d["balances"].items())
    skills=[]
    for raw in _array(d["skills"],MAX_NODES):
        s=_object(raw,("skill_id","tree","learned","external_gate","point_cost","prerequisites"))
        skills.append(Skill(s["skill_id"],s["tree"],_observation(s["learned"]),_observation(s["external_gate"]),
                            _observation(s["point_cost"]),_observation(s["prerequisites"],
                            lambda v:tuple(_array(g,MAX_ALTERNATIVES) for g in _array(v,MAX_GROUPS)))))
    slots=[]
    for raw in _array(d["commands"],MAX_NODES):
        c=_object(raw,("slot_id","assigned","allowed"))
        slots.append(CommandSlot(c["slot_id"],_observation(c["assigned"]),
                                 _observation(c["allowed"],lambda v:_array(v,MAX_NODES))))
    return SkillPlan(stamp,balances,tuple(skills),tuple(slots),_observation(d["target"]))

def read_skill_file(path:Path):
    return parse_manual_plan(read_json_document(path))

def example_plan():
    s=synthetic_demo()
    O=Observation.observed
    M=Observation.missing
    plan=SkillPlan(s.before,(("example-weapon",O(3)),("example-magic",O(1))),(
        Skill("base-move","example-weapon",O(True),O(True),O(1),O(())),
        Skill("route-a","example-weapon",O(False),O(True),O(2),O((("base-move",),))),
        Skill("route-b","example-weapon",O(False),O(True),O(4),O((("base-move",),))),
        Skill("goal-move","example-weapon",O(False),O(True),O(1),O((("route-a","route-b"),("base-move",)))),
        Skill("hidden-example","example-magic",O(False),M(),M(),M()),
    ),(CommandSlot("example-mid-command",O("base-move"),O(("base-move","goal-move"))),
       CommandSlot("example-high-command",O("route-a"),O(("route-a",))),
       CommandSlot("example-low-command",M(),M())),O("goal-move"))
    return s,plan

def skill_demo():
    s,plan=example_plan()
    return plan.evaluate(s)
