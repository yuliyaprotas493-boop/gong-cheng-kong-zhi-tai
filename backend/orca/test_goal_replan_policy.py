import copy
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import goal_replan_policy as policy
import goal_wakeup as gw
import test_goal_wakeup as base


class ReplanPolicyTests(unittest.TestCase):
    setUp = base.WakeupTests.setUp
    write = base.WakeupTests.write

    def fixture(self):
        self.config['goals'] = self.config['goals'][:1]
        self.row = self.config['goals'][0]
        self.row['replanLimit'] = 1
        self.root_row = {'id':'a','channel_id':'c','state':'waiting'}
        self.goal = {'version':1,'channelBriefDigest':'brief','dispatchCount':0,'stepIds':{},
                     'contract':{'expiresAt':99999,'maxDispatches':4,'steps':[]}}
        self.root_row['goalContract'] = self.goal
        self.children = []
        self.records = {}
        self.store = SimpleNamespace(_data={'goalReplanning':self.records},
            _require_unblocked_ancestry=lambda *_: None, get_channel=lambda *_:{'instructions':'brief'},
            _open_attention_for=lambda *_:False, _decision_pending=lambda *_:False)
        self.gc = SimpleNamespace(digest=lambda x:x,accepted=lambda t:t['state']=='completed')
        self.add('cancel','cancelled')
        self.add('dep','queued',['cancel'])
        self.add('tail','queued',['dep'])
        self.row['authorizationDigest'] = gw.authorization_digest(self.config['db'],self.root_row)
        self.write()

    def add(self,key,state,deps=()):
        self.goal['contract']['steps'].append(dict(key=key,seat='bing.1',instruction=key,action='research',effort='min',dependsOn=list(deps)))
        self.goal['stepIds'][key] = key
        self.children.append(dict(id=key,root='a',parent='a',owner='bing.1',instruction=key,state=state,
            goalStep=dict(key=key,goalVersion=1,action='research',effort='min',dependencyIds=list(deps))))

    def due(self,**kwargs):
        return policy.due(self.store,self.root_row,self.goal,self.children,self.row['replanLimit'],self.gc,now=1000,**kwargs)

    def test_verified_transitive_break_only(self):
        self.fixture()
        self.assertTrue(self.due())
        self.add('ready','queued')
        self.assertFalse(self.due())

    def test_pause_review_resource_unknown_never_trigger(self):
        self.fixture()
        for state in ('paused','running','waiting','failed'):
            self.children[1]['state']=state
            self.assertFalse(self.due())
        self.children[1]['state']='queued'
        self.children[0]['textExecution']={'status':'reconciliation_required'}
        self.assertFalse(self.due())

    def test_limit_and_existing_request_fence(self):
        self.fixture()
        self.row['replanLimit']=0
        self.assertFalse(self.due())
        self.row['replanLimit']=1
        self.records['a:1']={'goalId':'a','replanContext':{'reason':policy.REASON}}
        self.assertFalse(self.due())
        self.assertTrue(self.due(pending=True))
        self.goal['planRevision']=2
        self.assertFalse(self.due())
        self.assertFalse(self.due(pending=True))

    def test_deadline_budget_pause_and_tamper(self):
        self.fixture()
        self.root_row['state']='paused'
        self.assertFalse(self.due())
        self.root_row['state']='waiting'
        self.goal['contract']['expiresAt']=1
        self.assertFalse(self.due())
        self.goal['contract']['expiresAt']=99999
        self.goal['dispatchCount']=4
        self.assertFalse(self.due())
        self.goal['dispatchCount']=0
        self.children[1]['instruction']='tampered'
        self.assertFalse(self.due())

    def test_attention_blocks_trigger(self):
        self.fixture()
        self.store._open_attention_for=lambda tid:tid=='dep'
        self.assertFalse(self.due())

    def test_invalid_limits_rejected(self):
        self.fixture()
        for value in (-1,4,True,'1'):
            self.row['replanLimit']=value
            self.write()
            with self.assertRaises(ValueError): gw.read_config(self.path)

    def test_worker_only_proposes_and_rechecks_withdrawal(self):
        self.fixture()
        self.goal['contract']['expiresAt']=10**12
        self.row['authorizationDigest']=gw.authorization_digest(self.config['db'],self.root_row)
        self.write()
        calls=[]
        loaded=(self.root_row,self.goal,self.children)
        def replan(db,root,goal_id,reason,automatic_guard):
            calls.append(reason)
            self.assertTrue(automatic_guard(self.store,*loaded,False))
            self.records['a:1']={'goalId':'a','replanContext':{'reason':reason}}
            self.assertTrue(automatic_guard(self.store,*loaded,True))
            self.config['goals']=[]
            self.write()
            self.assertFalse(automatic_guard(self.store,*loaded,True))
            return {'state':'proposal_ready'}
        modules={'goal_runner':SimpleNamespace(load_goal=lambda *_:loaded,gc=self.gc),
                 'channel_tasks':SimpleNamespace(ChannelTasks=lambda *_:self.store),
                 'goal_planner':SimpleNamespace(replan=replan)}
        with patch.dict(sys.modules,modules):
            result=gw.advance_goal(copy.deepcopy(self.config),self.row,config_path=self.path)
        self.assertEqual(result['actions'],[{'action':'replan_proposal','state':'proposal_ready'}])
        self.assertEqual(calls,[policy.REASON])


if __name__=='__main__': unittest.main()
