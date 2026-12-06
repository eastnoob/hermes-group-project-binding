import copy
import tempfile
import unittest
import shared_memory_source
from concurrent.futures import ThreadPoolExecutor

from shared_memory_source import ensure_group_source, save_shared_content, reconcile_shared_write, NativeMemoryClient, claim_request_notice


class Backend:
    def __init__(self):
        self.agents = []
        self.messages = {}
        self.writes = []
        self.lose_response = False
        self.asset_missing = False

    def find_sources(self, name):
        return [copy.deepcopy(a) for a in self.agents if a['name'] == name]

    def create_source(self, scope, name, metadata):
        a = dict(agent_id='agt-source'+str(len(self.agents)), owner_user_id='owner',
                 team_id=scope['team_id'], name=name, metadata_json=metadata)
        self.agents.append(a)
        return a

    def prepare_source(self, source, scope):
        if self.asset_missing:
            raise ValueError('asset ensure failed')
        return {'id': 'chat_memory-'+scope['team_id']+'-'+source['agent_id'], 'team_id':scope['team_id']}

    def add(self, identity, content):
        self.writes.append(dict(identity))
        row = dict(id='l0-'+str(len(self.writes)), content=content, role='user', **identity)
        self.messages[identity['session_id']] = [row]
        if self.lose_response:
            raise TimeoutError('response lost')
        return {'accepted_ids':[row['id']], 'total_count':1}

    def query(self, identity):
        return self.messages.get(identity['session_id'], [])


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config = {'sharedMemoryStateDir':self.tmp.name, 'spaceId':'space', 'userId':'owner'}
        self.context = {'scope':{'space_id':'space','team_id':'team','task_id':'task','room_id':'room'},
                        'room_id':'room','member_id':'admin','policy_version':1,'authority_epoch':2,
                        'session_id':'session','turn_id':'turn','tool_call_id':'call'}
        self.backend = Backend()

    def test_concurrent_source_creation_and_restart_reuse(self):
        with ThreadPoolExecutor(4) as pool:
            sources = list(pool.map(lambda _:ensure_group_source(dict(self.config),self.context,client=self.backend), range(4)))
        self.assertEqual(len(self.backend.agents),1)
        self.assertEqual(len({x['asset_id'] for x in sources}),1)
        self.assertEqual(ensure_group_source(dict(self.config),self.context,client=self.backend), sources[0])

    def test_different_task_and_room_use_clean_sources(self):
        a = ensure_group_source(self.config,self.context,client=self.backend)
        other = copy.deepcopy(self.context)
        other['scope']['task_id'] = 'other-task'
        b = ensure_group_source(self.config,other,client=self.backend)
        other['scope']['room_id'] = 'other-room'
        c = ensure_group_source(self.config,other,client=self.backend)
        self.assertEqual(len({x['agent_id'] for x in [a,b,c]}),3)

    def test_asset_failure_does_not_write_or_return_ready_source(self):
        self.backend.asset_missing = True
        with self.assertRaises(ValueError):
            save_shared_content(self.config,self.context,'Public fact','request',client=self.backend)
        self.assertEqual(self.backend.writes,[])

    def test_task_and_user_are_explicit_and_retries_do_not_duplicate(self):
        a = save_shared_content(self.config,self.context,'Public fact','request',client=self.backend)
        b = save_shared_content(dict(self.config),self.context,'Public fact','request',client=self.backend)
        self.assertEqual(a,b)
        self.assertEqual(len(self.backend.writes),1)
        identity = self.backend.writes[0]
        self.assertEqual(identity['task_id'],'task')
        self.assertEqual(identity['user_id'],'owner')
        self.assertEqual(a['status'],'accepted')
        with self.assertRaises(ValueError):
            save_shared_content(self.config,self.context,'different','request',client=self.backend)

    def test_lost_response_reconciles_without_resending(self):
        self.backend.lose_response = True
        a = save_shared_content(self.config,self.context,'Public fact','request',client=self.backend)
        self.assertEqual(a['status'],'reconciling')
        b = reconcile_shared_write(self.config,'request',client=self.backend)
        self.assertEqual(b['status'],'accepted')
        self.assertTrue(b['reconciliation_probe_ok'])
        self.assertEqual(len(self.backend.writes),1)

    def test_failed_native_reconciliation_exposes_unsuccessful_probe(self):
        self.backend.lose_response=True
        save_shared_content(self.config,self.context,'Public fact','request',client=self.backend)
        def unavailable(identity):
            raise TimeoutError('native query unavailable')
        self.backend.query=unavailable
        row=reconcile_shared_write(self.config,'request',client=self.backend)
        self.assertEqual(row['status'],'reconciling')
        self.assertFalse(row['reconciliation_probe_ok'])

    def test_unknown_stays_unknown_without_blind_retry(self):
        self.backend.lose_response = True
        save_shared_content(self.config,self.context,'Public fact','request',client=self.backend)
        self.backend.messages.clear()
        b = save_shared_content(self.config,self.context,'Public fact','request',client=self.backend)
        self.assertEqual(b['status'],'reconciling')
        self.assertEqual(reconcile_shared_write(self.config,'request',client=self.backend)['status'],'reconciling')
        self.assertEqual(len(self.backend.writes),1)

    def test_request_cannot_cross_group_or_task(self):
        save_shared_content(self.config,self.context,'Public fact','request',client=self.backend)
        other = copy.deepcopy(self.context)
        other['scope']['task_id']='other'
        with self.assertRaises(ValueError):
            save_shared_content(self.config,other,'Public fact','request',client=self.backend)

    def test_content_validation_uses_native_utf16_limit(self):
        for content in ['', ' ', '\U0001f600'*4097]:
            with self.assertRaises(ValueError):
                save_shared_content(self.config,self.context,content,'request',client=self.backend)
        self.assertEqual(self.backend.writes,[])

    def test_extraction_respects_native_generation_log_schema(self):
        identity={'team_id':'team','user_id':'owner','agent_id':'source','task_id':'task','session_id':'ingest'}
        class StrictClient(NativeMemoryClient):
            def request(self, method, route, payload=None, params=None):
                if route == 'memory-generation-log/list':
                    if not (params.get('start_time') and params.get('end_time')):
                        raise ValueError('start_time and end_time must be provided together')
                    return {'items':[{'log_id':'log'}]}
                if route == 'memory-generation-log/get':
                    return dict(identity,finished_at_ms=20000,output_refs=[{'record_id':'record'}])
                return {'items':[{'id':'record'}], 'total':1}
        self.assertEqual(StrictClient({}).extraction({'created_at':10,'identity':identity}),['record'])

    def test_notice_claim_is_atomic_across_workers(self):
        save_shared_content(self.config,self.context,'Public fact','request',client=self.backend)
        with ThreadPoolExecutor(4) as pool:
            results=list(pool.map(lambda _:claim_request_notice(self.config,'request'),range(4)))
        self.assertEqual(sum(results),1)

    def test_member_submission_persists_admin_review_without_copying_content(self):
        self.context.update(member_id='reader',profile='reader-profile',member={
            'member_id':'reader','profile':'reader-profile','handle':'reader'},
            policy={'writer_member_id':'admin','mode':'all_members','policy_version':2})
        self.backend.lose_response = True
        result = save_shared_content(self.config,self.context,'Private raw shared fact','review',client=self.backend)
        self.assertEqual(result['admin_review'], 'pending')
        self.assertEqual(result['administrator_at_submit'], 'admin')
        self.assertEqual(result['actor'], {'member_id':'reader','profile':'reader-profile','handle':'reader'})
        self.assertEqual(result['status'], 'reconciling')
        stored = shared_memory_source.get_request(dict(self.config),'review')
        self.assertEqual(stored['admin_review'], 'pending')
        self.assertNotIn('Private raw shared fact', shared_memory_source.state_path(self.config).read_text())

    def test_authority_is_rechecked_after_source_creation_before_ingestion(self):
        def deny():
            raise ValueError('epoch changed during source creation')
        with self.assertRaisesRegex(ValueError,'epoch changed'):
            save_shared_content(self.config,self.context,'Public fact','request',client=self.backend,revalidate=deny)
        self.assertEqual(self.backend.writes,[])

    def test_project_return_restores_its_own_public_settings_and_disable_intent(self):
        scope=copy.deepcopy(self.context['scope'])
        scope.update(roles={'admin':{'agent_id':'current-agent'}},
            shared_memory_policy={'writer_member_id':'admin','policy_version':2},
            shared_memory_source={'asset_id':'chat_memory-team-source','enabled':False},
            shared_memory_bindings=[])
        shared_memory_source.remember_group_scope(self.config,scope)
        fresh={**self.context['scope'],'roles':{'admin':{'agent_id':'current-agent'}},'shared_memory_bindings':[]}
        restored=shared_memory_source.restore_group_scope(self.config,fresh)
        self.assertEqual(restored['shared_memory_policy'],scope['shared_memory_policy'])
        self.assertFalse(restored['shared_memory_source']['enabled'])
        self.assertEqual(restored['shared_memory_bindings'],[])
        fresh['task_id']='other'
        self.assertNotIn('shared_memory_source',shared_memory_source.restore_group_scope(self.config,fresh))
