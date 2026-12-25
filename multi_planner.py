"""Bounded multi-goal structural optimizer, not a damage or legality model."""
from __future__ import annotations

from collections import defaultdict, Counter
from collections.abc import Mapping
from dataclasses import replace

from character_profile import CharacterProfile
from gear_planner import MAX_NODES
from gear_rules import (CheckState, Group, GroupKind, Structure, analyze_gear,
                        check_configuration, group_counts, reduction_bounds, tier_estimate)
from inventory import InventoryError, Kind, Observation, Slot, Snapshot, synthetic_demo

MAX_GOALS = 11


def parse_goal(raw):
    if not isinstance(raw,str) or len(raw.split('|')) != 3:
        raise InventoryError('Goal must be kind|id|required pieces')
    kind, group_id, required = raw.split('|')
    try:
        return Group(GroupKind(kind),group_id),int(required)
    except ValueError:
        raise InventoryError('Invalid goal kind or tier') from None


def plan_multi(snapshot: Snapshot, goals: tuple[tuple[Group,int], ...],
               confirmations: Mapping[str,Observation[bool]] | None = None,
               profile: CharacterProfile | None = None, node_budget: int = MAX_NODES) -> dict:
    """Maximize known effective pieces lexicographically in declared order.

    At equal capped progress, minimize changed slots. Equivalent un-equipped
    instances are interchangeable ONLY for this structural objective; retain
    enough representatives for every occupied slot of that kind. Preserve all
    current gear as a possible candidate. Never fill observed empty slots.
    """
    if not isinstance(snapshot,Snapshot) or not isinstance(goals,tuple) or not 1<=len(goals)<=MAX_GOALS:
        raise InventoryError('Expected normalized snapshot and 1–11 ordered goals')
    if any(not isinstance(g,tuple) or len(g)!=2 or not isinstance(g[0],Group) or type(g[1]) is not int or not 1<=g[1]<=len(Slot)+1 for g in goals):
        raise InventoryError('Invalid goal or requested tier')
    if len({g for g,_ in goals})!=len(goals):
        raise InventoryError('Duplicate target group')
    if type(node_budget) is not int or not 1<=node_budget<=MAX_NODES:
        raise InventoryError('Invalid planner node budget')
    if profile is not None:
        if not isinstance(profile,CharacterProfile):
            raise InventoryError('Invalid character profile')
        profile.assert_bound_to(snapshot)
    result={'source':snapshot.before.source.value,'status':'withheld','issue':None,'search_complete':False,
        'goals':[{'priority':i+1,'kind':g.kind.value,'id':g.group_id,'required':req} for i,(g,req) in enumerate(goals)],
        'current_tiers':None,'candidate_tiers':None,'candidate':None,'changes':[], 'gear':None,
        'nodes':0,'node_budget':node_budget,'unknown_kind_excluded':0,'unknown_membership_items':0,
        'equivalent_unequipped_excluded':0,'retained_candidate_instances':0,'all_goals_estimated_met':None,
        'full_legality':'unknown','recommendation':None,
        'objective':'Lexicographic capped confirmed effective pieces, then fewest slot changes; earlier goals outrank later goals.',
        'scope':'Structural preview over known owned kinds; no damage, stats optimization or verified effect activation.'}
    current={slot:obs.value for slot,obs in snapshot.equipped if obs.known}
    structural=check_configuration(snapshot,current)
    if structural.state!=CheckState.COMPATIBLE:
        result['issue']=structural.issue
        return result
    confirmations={} if confirmations is None else confirmations
    initial_reduction=reduction_bounds(structural,confirmations)
    initial_counts=group_counts(structural)
    initial=[tier_estimate(initial_counts,g,req,initial_reduction) for g,req in goals]
    result['current_tiers']=initial
    slots=[s for s in Slot if current[s] is not None]
    occupied=Counter(s.kind for s in slots)
    equipped=set(current[s] for s in slots)
    by_signature=defaultdict(list)
    member={}; reducer={}
    for item in snapshot.items:
        counts=group_counts(Structure(CheckState.COMPATIBLE,None,(item,)))
        if counts.unknown_pieces:
            result['unknown_membership_items']+=1
        i=item.instance_id
        member[i]=tuple(counts.bounds(group)[0] for group,_ in goals)
        obs=confirmations.get(i,Observation.missing())
        reducer[i]=bool(obs.known and obs.value)
        if not item.kind.known:
            result['unknown_kind_excluded']+=1
        elif occupied[item.kind.value]:
            by_signature[(item.kind.value, member[i], reducer[i])].append(i)
    by_kind=defaultdict(list)
    for (kind,_,__), ids in by_signature.items():
        # Any solution uses at most occupied[kind] unequipped instances of
        # this signature. Replacing omitted ones cannot worsen progress or
        # swaps; equipped IDs never omitted (specific slot identity matters).
        existing=sorted(i for i in ids if i in equipped)
        others=sorted(i for i in ids if i not in equipped)
        kept=others[:occupied[kind]]
        result['equivalent_unequipped_excluded']+=len(others)-len(kept)
        by_kind[kind].extend(existing+kept)
    result['retained_candidate_instances']=sum(map(len,by_kind.values()))
    candidates=[sorted(by_kind[slot.kind],key=lambda i:(tuple(-v for v in member[i]),-reducer[i],i!=current[slot],i)) for slot in slots]
    n=len(slots);m=len(goals)
    possible=[(0,)*m for _ in range(n+1)]; possible_reducer=[False]*(n+1)
    for k in range(n-1,-1,-1):
        possible[k]=tuple(possible[k+1][j]+int(any(member[i][j] for i in candidates[k])) for j in range(m))
        possible_reducer[k]=possible_reducer[k+1] or any(reducer[i] for i in candidates[k])
    required=tuple(req for _,req in goals)
    def progress(pieces,reduced):
        return tuple(min(req,p+int(reduced) if p else 0) for req,p in zip(required,pieces))
    best=current.copy(); chosen=current.copy(); used=set(); nodes=0; truncated=False
    best_score=tuple(min(req,t['effective_pieces'][0]) for req,t in zip(required,initial))+(0,)
    def visit(k,pieces,reduced,swaps):
        nonlocal best,best_score,nodes,truncated
        upper=progress(tuple(p+u for p,u in zip(pieces,possible[k])), reduced or possible_reducer[k])+(-swaps,)
        if upper<=best_score:
            return
        if k==n:
            best_score=progress(pieces,reduced)+(-swaps,);best=chosen.copy();return
        slot=slots[k]
        for i in candidates[k]:
            if nodes>=node_budget:
                truncated=True;return
            nodes+=1
            if i in used:
                continue
            chosen[slot]=i;used.add(i)
            visit(k+1,tuple(p+q for p,q in zip(pieces,member[i])),reduced or reducer[i],swaps+(i!=current[slot]))
            used.remove(i)
            if truncated:return
    visit(0,(0,)*m,False,0)
    gear=analyze_gear(snapshot,best,confirmations,goals,profile=profile)
    assert gear['slot_check']==CheckState.COMPATIBLE.value
    result.update(status='budget-limited' if truncated else 'structural-preview', search_complete=not truncated,nodes=nodes,
                  candidate_tiers=gear['tiers'],candidate={s.value:best[s] for s in Slot},
                  changes=[{'slot':s.value,'from':current[s],'to':best[s]} for s in Slot if current[s]!=best[s]],gear=gear,
                  all_goals_estimated_met=all(t['status']=='estimated-active' for t in gear['tiers']))
    return result


def multi_demo():
    base=synthetic_demo();known=Observation.observed
    def item(id,kind,named=None,grace=None):
        return replace(base.items[0],instance_id='fixture-'+id,kind=known(kind),intrinsic_set_id=known(named),assigned_grace_id=known(grace))
    a=item('plain-sword',Kind.MELEE)
    b=item('example-set-sword',Kind.MELEE,'example-set')
    c=item('example-grace-sword',Kind.MELEE,None,'example-grace')
    d=item('example-grace-accessory',Kind.ACCESSORY,None,'example-grace')
    e=item('plain-accessory',Kind.ACCESSORY)
    f=item('set-helmet',Kind.HEAD,'example-set')
    # Two distinct group pieces + one confirmed global reducer, with all
    # currently occupied slots retained. No inferred reducer or rarity.
    assignments={Slot.MELEE_1:a.instance_id,Slot.MELEE_2:c.instance_id,Slot.ACCESSORY_1:e.instance_id,Slot.HEAD:f.instance_id}
    snapshot=replace(base,items=(a,b,c,d,e,f),equipped=tuple((s,known(assignments.get(s))) for s in Slot))
    return plan_multi(snapshot,((Group(GroupKind.NAMED_SET,'example-set'),3),(Group(GroupKind.GRACE,'example-grace'),3)),{d.instance_id:known(True)})
