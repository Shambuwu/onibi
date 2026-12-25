from dataclasses import replace
from itertools import product
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest
from gear_rules import Group,GroupKind,CheckState,check_configuration,group_counts,reduction_bounds,tier_estimate
from inventory import Kind,Slot,Observation,Coverage,InventoryError,synthetic_demo
from multi_planner import plan_multi,multi_demo,parse_goal
from manual_inventory import manual_template

known=Observation.observed
missing=Observation.missing
A=Group(GroupKind.NAMED_SET,'A')
B=Group(GroupKind.GRACE,'B')
BASE=synthetic_demo()

def item(i,kind=Kind.MELEE,group=None):
    n,g = (known('A'),known(None)) if group=='A' else (known(None),known('B')) if group=='B' else (missing(),known(None)) if group=='?' else (known('A'),known('B')) if group=='conflict' else (known(None),known(None))
    return replace(BASE.items[0],instance_id=f'i{i}',kind=known(kind),intrinsic_set_id=n,assigned_grace_id=g)

def snapshot(items,assign):
    return replace(BASE,items=tuple(items),equipped=tuple((s,known(assign.get(s))) for s in Slot))

def score(r,goals):
    return tuple(min(req,t['effective_pieces'][0]) for (_,req),t in zip(goals,r['candidate_tiers']))+(-len(r['changes']),)

class MultiTests(unittest.TestCase):
    def test_priority_conflict(self):
        s=snapshot([item(0),item(1,group='A'),item(2,group='B')],{Slot.MELEE_1:'i0'})
        x=plan_multi(s,((A,1),(B,1)));y=plan_multi(s,((B,1),(A,1)))
        self.assertEqual(x['candidate']['melee_1'],'i1');self.assertEqual(y['candidate']['melee_1'],'i2')
        self.assertFalse(x['all_goals_estimated_met']);self.assertTrue(x['search_complete'])
    def test_reducer_is_global_but_not_piece(self):
        items=[item(0,group='A'),item(1,group='B'),item(2,Kind.ACCESSORY),item(3,Kind.ACCESSORY),item(4,Kind.ACCESSORY)]
        s=snapshot(items,{Slot.MELEE_1:'i0',Slot.MELEE_2:'i1',Slot.ACCESSORY_1:'i2',Slot.ACCESSORY_2:'i3'})
        r=plan_multi(s,((A,2),(B,2)),{'i4':known(True),'i3':known(True)})
        self.assertTrue(r['all_goals_estimated_met']);self.assertEqual(r['changes'],[])
        self.assertEqual([x['reduction'] for x in r['candidate_tiers']],[[1,1],[1,1]])
        r=plan_multi(s,((A,3),(B,3)),{'i4':known(True),'i3':known(True)})
        self.assertEqual(score(r,((A,3),(B,3))),(2,2,0));self.assertFalse(r['all_goals_estimated_met'])
        no_group=snapshot([item(2,Kind.ACCESSORY)],{Slot.ACCESSORY_1:'i2'})
        self.assertEqual(score(plan_multi(no_group,((A,1),(B,1)),{'i2':known(True)}),((A,1),(B,1))),(0,0,0))
    def test_equivalent_compression_retains_enough_copies(self):
        items=[item(0),item(1)]+[item(i,group='A') for i in range(2,102)]
        s=snapshot(items,{Slot.MELEE_1:'i0',Slot.MELEE_2:'i1'})
        r=plan_multi(s,((A,2),(B,2)))
        self.assertEqual(r['candidate_tiers'][0]['physical_pieces'],[2,2]);self.assertEqual(len(r['changes']),2)
        self.assertEqual(r['equivalent_unequipped_excluded'],98)
        self.assertEqual(r['retained_candidate_instances'],4)
        self.assertNotEqual(r['candidate']['melee_1'],r['candidate']['melee_2'])
        self.assertEqual(r,plan_multi(replace(s,items=tuple(reversed(s.items))),((A,2),(B,2))))
    def test_unknown_conflict_and_reducer_not_confirmed(self):
        items=[item(0),item(1,group='?'),item(2,group='conflict'),replace(item(3,group='A'),kind=missing())]
        s=snapshot(items,{Slot.MELEE_1:'i0'})
        r=plan_multi(s,((A,2),(B,2)),{'i0':missing(),'i1':known(True),'i2':known(True)})
        self.assertEqual(r['changes'],[]);self.assertEqual(r['unknown_membership_items'],2);self.assertEqual(r['unknown_kind_excluded'],1)
        self.assertEqual(score(r,((A,2),(B,2))),(0,0,0))
    def test_withheld_budget_and_no_fill(self):
        s=snapshot([item(0),item(1,group='A'),item(2,group='B')],{Slot.MELEE_1:'i0'})
        r=plan_multi(s,((A,2),(B,1)),node_budget=1)
        self.assertTrue(r['candidate']['melee_2'] is None);self.assertEqual(r['status'],'budget-limited');self.assertEqual(r['nodes'],1)
        self.assertEqual(plan_multi(replace(s,coverage=Coverage.PARTIAL),((A,2),(B,1)))['status'],'withheld')
    def test_validation(self):
        s=snapshot([item(0)],{Slot.MELEE_1:'i0'})
        for goals in ((),((A,1),(A,2)),((A,0),),((A,True),),((A,13),),((A,1),('B',2))):
            with self.assertRaises(InventoryError):plan_multi(s,goals)
        for n in (0,-1,True,50001):
            with self.assertRaises(InventoryError):plan_multi(s,((A,1),),node_budget=n)
        self.assertEqual(parse_goal('named-set|A|2'),(A,2))
        with self.assertRaises(InventoryError):parse_goal('wrong|A|2')
    def test_exhaustive_oracle_with_compression_and_uncertainty(self):
        rng=random.Random(921)
        for trial in range(180):
            items=[item(i,Kind.MELEE if i<5 else Kind.ACCESSORY,rng.choice([None,'A','B','?','conflict'])) for i in range(9)]
            assign={Slot.MELEE_1:'i0',Slot.MELEE_2:'i1',Slot.ACCESSORY_1:'i5'}
            s=snapshot(items,assign)
            groups=(A,B) if rng.getrandbits(1) else (B,A)
            goals=tuple((g,rng.randint(1,4)) for g in groups)
            conf={i.instance_id:rng.choice([known(True),known(False),missing()]) for i in items}
            oracle=(-1,-1,-999)
            for picks in product(range(5),range(5),range(5,9)):
                c={slot:None for slot in Slot};c.update(zip(assign,(f'i{i}' for i in picks)))
                structure=check_configuration(s,c)
                if structure.state!=CheckState.COMPATIBLE:continue
                count=group_counts(structure);reduction=reduction_bounds(structure,conf)
                q=tuple(min(req,tier_estimate(count,g,req,reduction)['effective_pieces'][0]) for g,req in goals)+(-sum(c[k]!=v for k,v in assign.items()),)
                oracle=max(oracle,q)
            r=plan_multi(s,goals,conf)
            self.assertTrue(r['search_complete'],trial);self.assertEqual(score(r,goals),oracle,trial)
    def test_demo_and_cli(self):
        r=multi_demo();self.assertTrue(r['all_goals_estimated_met']);self.assertEqual(len(r['changes']),2)
        script=str(Path(__file__).with_name('onibi.py'))
        proc=subprocess.run([sys.executable,script,'planner-multi-demo'],capture_output=True,text=True,check=True)
        self.assertEqual(json.loads(proc.stdout)['read_bytes'],0)
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'manual.json';p.write_text(json.dumps(manual_template().to_dict()),encoding='utf-8')
            proc=subprocess.run([sys.executable,script,'gear-plan-multi',str(p),'--goal','named-set|A|3','--goal','grace|B|2'],capture_output=True,text=True,check=True)
            self.assertEqual(json.loads(proc.stdout)['plan']['status'],'withheld')

if __name__=='__main__':unittest.main()
