import copy
import unittest
from memory_management import clear_memory, archive_memory
from shared_memory_activation import activate_group_source


class Hub:
    def __init__(self):
        self.assets = {'a':['self-a','mem-placeholder','chat_memory-team-unrelated'], 'b':['self-b','mem-placeholder']}
        self.fail_agent = None
        self.deleted = []
    def get_asset(self, asset):
        return {'id':asset,'team_id':'team','asset_type':'chat_memory'}
    def list_agent_assets(self, agent):
        return [{'id':i} for i in self.assets[agent]]
    def allocate(self, team, agent, asset):
        if agent == self.fail_agent and asset == 'chat_memory-team-agt-source':
            raise ValueError('allocation failed')
        if asset not in self.assets[agent]:
            self.assets[agent].append(asset)
    def unbind(self, team, agent, asset):
        if asset in self.assets[agent]:
            self.assets[agent].remove(asset)
    def clear(self, asset):
        return {'cleared':asset}
    def archive(self, asset):
        return {'archived':asset}


class MigrationTests(unittest.TestCase):
    def test_clear_and_archive_refuse_assets_referenced_by_another_project(self):
        self.context['other_project_agent_refs']={'mem-placeholder':['other-agent']}
        for action in (clear_memory,archive_memory):
            with self.subTest(action=action.__name__),self.assertRaisesRegex(ValueError,'another project'):
                action({},self.context,'mem-placeholder','request',client=self.hub)

    def test_owner_disabled_source_is_not_reactivated_by_old_status(self):
        self.context['scope']['shared_memory_source']={'asset_id':self.source['asset_id'],'enabled':False}
        before=copy.deepcopy(self.hub.assets)
        with self.assertRaisesRegex(ValueError,'disabled'):
            activate_group_source({},self.context,self.source,'request',client=self.hub)
        self.assertEqual(before,self.hub.assets)
    def setUp(self):
        self.hub = Hub()
        self.source = {'asset_id':'chat_memory-team-agt-source','agent_id':'agt-source','status':'ready'}
        self.scope = {'room_id':'room','team_id':'team','task_id':'task', 'roles':{'m1':{'agent_id':'a'},'m2':{'agent_id':'b'}},
                      'shared_memory_policy':{'writer_member_id':'m1','policy_version':2},
                      'shared_memory_bindings':[{'memory_id':'mem-placeholder','purpose':'project_context','priority':100,'enabled':True,'bound_agent_ids':['a','b']}]}
        self.context = {'scope':self.scope,'managed_placeholder_ids':['mem-placeholder'],'other_project_agent_refs':{}}

    def test_placeholder_replaced_without_deleting_unrelated_assets_or_private_history(self):
        persisted=[]
        result=activate_group_source({},self.context,self.source,'request',client=self.hub,persist=persisted.append)
        self.assertEqual([x['memory_id'] for x in result['shared_memory_bindings']], [self.source['asset_id']])
        self.assertEqual(result['shared_memory_policy'],self.scope['shared_memory_policy'])
        self.assertEqual(set(self.hub.assets['a']),{'self-a','chat_memory-team-unrelated',self.source['asset_id']})
        self.assertEqual(set(self.hub.assets['b']),{'self-b',self.source['asset_id']})
        self.assertEqual(persisted,[result])
        self.assertEqual(self.hub.deleted,[])

    def test_partial_allocation_failure_restores_original(self):
        old=copy.deepcopy(self.hub.assets)
        self.hub.fail_agent='b'
        with self.assertRaises(ValueError):
            activate_group_source({},self.context,self.source,'r',client=self.hub)
        self.assertEqual({a:set(v) for a,v in self.hub.assets.items()},{a:set(v) for a,v in old.items()})

    def test_binding_persistence_failure_restores_allocations(self):
        old=copy.deepcopy(self.hub.assets)
        def fail(_): raise ValueError('epoch changed')
        with self.assertRaises(ValueError):
            activate_group_source({},self.context,self.source,'r',client=self.hub,persist=fail)
        self.assertEqual({a:set(v) for a,v in self.hub.assets.items()},{a:set(v) for a,v in old.items()})

    def test_full_borrowing_quota_fails_before_any_change(self):
        self.hub.assets['a'] += ['chat_memory-team-second-unrelated']
        old=copy.deepcopy(self.hub.assets)
        with self.assertRaisesRegex(ValueError,'limit'):
            activate_group_source({},self.context,self.source,'r',client=self.hub)
        self.assertEqual(old,self.hub.assets)

    def test_does_not_unbind_unproven_or_other_project_placeholder(self):
        self.context['managed_placeholder_ids']=[]
        result=activate_group_source({},self.context,self.source,'r',client=self.hub)
        self.assertIn('mem-placeholder',self.hub.assets['a'])
        self.assertIn('mem-placeholder',[x['memory_id'] for x in result['shared_memory_bindings']])

    def test_cross_project_conflict_is_not_bypassed(self):
        self.context['other_project_agent_refs']={'other-asset':['a']}
        old=copy.deepcopy(self.hub.assets)
        with self.assertRaisesRegex(ValueError,'another project'):
            activate_group_source({},self.context,self.source,'r',client=self.hub)
        self.assertEqual(old,self.hub.assets)
