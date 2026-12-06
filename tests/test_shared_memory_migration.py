import copy
import tempfile
import unittest
from memory_management import clear_memory, archive_memory
from shared_memory_activation import activate_group_source, initialize_group_source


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


class SourceBackend:
    def __init__(self):
        self.created = 0

    def find_sources(self, name):
        return []

    def create_source(self, scope, name, metadata):
        self.created += 1
        return {
            'agent_id': 'agt-public-source',
            'owner_user_id': 'owner',
            'team_id': scope['team_id'],
            'name': name,
            'metadata_json': metadata,
        }

    def prepare_source(self, source, scope):
        return {
            'id': 'chat_memory-' + scope['team_id'] + '-' + source['agent_id'],
            'team_id': scope['team_id'],
            'asset_type': 'chat_memory',
        }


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

    def test_initialize_group_source_creates_canonical_asset_and_binds_project_agents(self):
        source_backend = SourceBackend()
        state_dir = tempfile.TemporaryDirectory()
        self.addCleanup(state_dir.cleanup)
        config = {
            'sharedMemoryStateDir': state_dir.name,
            'spaceId': 'space',
            'userId': 'owner',
        }
        context = {
            **self.context,
            'scope': {
                **self.scope,
                'space_id': 'space',
                'room_id': 'room',
            },
            'managed_placeholder_ids': ['mem-placeholder'],
        }
        persisted = []

        result = initialize_group_source(
            config,
            context,
            'request-init',
            source_client=source_backend,
            client=self.hub,
            persist=persisted.append,
        )

        self.assertEqual(source_backend.created, 1)
        self.assertEqual(
            result['shared_memory_source']['asset_id'],
            'chat_memory-team-agt-public-source',
        )
        self.assertEqual(
            [item['memory_id'] for item in result['shared_memory_bindings']],
            ['chat_memory-team-agt-public-source'],
        )
        self.assertEqual(persisted, [result])
        self.assertIn('chat_memory-team-agt-public-source', self.hub.assets['a'])
        self.assertIn('chat_memory-team-agt-public-source', self.hub.assets['b'])

    def test_initialize_retry_reuses_empty_native_source_after_binding_rollback(self):
        source_backend = SourceBackend()
        state_dir = tempfile.TemporaryDirectory()
        self.addCleanup(state_dir.cleanup)
        config = {'sharedMemoryStateDir': state_dir.name, 'spaceId': 'space', 'userId': 'owner'}
        context = {
            **self.context,
            'scope': {**self.scope, 'space_id': 'space', 'room_id': 'room'},
        }
        before = copy.deepcopy(self.hub.assets)

        def fail_persist(_scope):
            raise ValueError('project changed before binding persisted')

        with self.assertRaisesRegex(ValueError, 'project changed'):
            initialize_group_source(
                config, context, 'request-init-failed', source_client=source_backend,
                client=self.hub, persist=fail_persist,
            )
        self.assertEqual({key: set(value) for key, value in self.hub.assets.items()},
                         {key: set(value) for key, value in before.items()})
        self.assertEqual(source_backend.created, 1)

        result = initialize_group_source(
            config, context, 'request-init-retry', source_client=source_backend,
            client=self.hub,
        )

        self.assertEqual(source_backend.created, 1)
        self.assertEqual(
            result['shared_memory_source']['asset_id'],
            'chat_memory-team-agt-public-source',
        )
        self.assertIn('chat_memory-team-agt-public-source', self.hub.assets['a'])
        self.assertIn('chat_memory-team-agt-public-source', self.hub.assets['b'])
