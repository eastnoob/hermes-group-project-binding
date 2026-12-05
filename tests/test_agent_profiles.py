"""Behavior of existing-Agent edits, native permissions and cache refresh."""
from copy import deepcopy
import importlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import core_metadata
import ast
from contextlib import nullcontext, ExitStack
from concurrent.futures import ThreadPoolExecutor
import threading


class MetadataUpdateTests(unittest.TestCase):
    def test_update_changes_only_profile_fields_and_can_clear_text(self):
        update = getattr(core_metadata, 'update_agent', None)
        self.assertTrue(callable(update), 'native Agent update is not implemented')
        stored = {'agent_id':'agent', 'team_id':'team', 'owner_user_id':'owner',
                  'visibility':'private', 'name':'Old', 'description':'Old description', 'prompt':'Old prompt'}
        def native(config, route, payload):
            self.assertEqual(route, 'agent/update')
            self.assertEqual(set(payload), {'agent_id','name','description','prompt'})
            stored.update(payload)
            return deepcopy(stored)
        with patch.object(core_metadata, 'post_meta', native):
            result = update({}, 'agent', {'name':'Updated', 'description':'', 'prompt':''})
        self.assertEqual(result, {'agent_id':'agent', 'team_id':'team', 'owner_user_id':'owner',
            'visibility':'private', 'name':'Updated', 'description':'', 'prompt':''})


class AgentProfileRpcTests(unittest.TestCase):
    def rpc(self, owner='host-owner', refresh_error=False):
        source=ast.parse((Path(__file__).resolve().parents[1]/'__init__.py').read_text(encoding='utf-8'))
        node=next((item for item in source.body if isinstance(item,ast.FunctionDef) and item.name=='group_binding_agent_rpc'),None)
        self.assertIsNotNone(node, 'owner-gated Agent profile RPC is not implemented')
        self.calls=[]
        def context(config, room, team, task, **identity):
            self.calls.append(identity)
            return {'room':{'room_id':room}}, {}, {}
        def refresh(*args):
            if refresh_error:
                raise OSError('cache unavailable')
            return {'status':'refreshed'}
        namespace={'json':json,'settings':lambda:{},'_command_payload':json.loads,
            '_host_owner_subject':lambda:owner,'shared_policy_lock':lambda *a:nullcontext(),
            'ExitStack':ExitStack,'agent_profile_lock':lambda *a:nullcontext(),
            '_setup_context':context,'read_agent_profile':lambda *a:{'agent':{'agent_id':'agent'},'editable':True},
            'state_dir':lambda *a:Path('.'),'refresh_profile_sessions':refresh,
            'save_agent_profile':lambda *a:{'agent':{'agent_id':'agent'},'editable':True,'save_status':'saved'}}
        exec(compile(ast.Module(body=[node],type_ignores=[]),'__init__.py','exec'),namespace)
        return namespace['group_binding_agent_rpc']

    def test_missing_host_owner_denies_even_a_read(self):
        rpc=self.rpc(owner='')
        with self.assertRaisesRegex(ValueError,'owner'):
            rpc({'action':'get','room_id':'room'},session_id='owner-session')
        self.assertEqual(self.calls,[])

    def test_rpc_forwards_only_trusted_owner_to_scope_check(self):
        result=self.rpc()({'action':'get','room_id':'room','team_id':'team','task_id':'task',
                          'owner_subject':'forged'},session_id='owner-session')
        self.assertEqual(result['agent']['agent_id'],'agent')
        self.assertEqual(self.calls,[{'session_id':'owner-session','owner_subject':'host-owner'}])

    def test_saved_profile_is_returned_when_cache_refresh_raises(self):
        result=self.rpc(refresh_error=True)({'action':'update','room_id':'room','team_id':'team','task_id':'task'},session_id='owner-session')
        self.assertEqual(result['save_status'],'saved')
        self.assertEqual(result['refresh']['status'],'pending')

    def test_same_agent_save_waits_until_prior_cache_refresh_finishes(self):
        rpc = self.rpc()
        first_refresh = threading.Event()
        release_refresh = threading.Event()
        second_started = threading.Event()
        second_write = threading.Event()
        operation_lock = threading.Lock()
        policy_lock = threading.Lock()
        writes = []
        namespace = rpc.__globals__
        namespace['agent_profile_lock'] = lambda *a: operation_lock
        namespace['shared_policy_lock'] = lambda *a: policy_lock
        def save(config, room, payload, receipts):
            writes.append(payload['request_id'])
            if len(writes) == 2:
                second_write.set()
            return {'agent':{'agent_id':'agent'},'editable':True,'save_status':'saved'}
        def refresh(*args):
            if not first_refresh.is_set():
                first_refresh.set()
                if not release_refresh.wait(3):
                    raise RuntimeError('test refresh was not released')
            return {'status':'refreshed'}
        namespace['save_agent_profile'] = save
        namespace['refresh_profile_sessions'] = refresh
        payload = {'action':'update','room_id':'room','team_id':'team','task_id':'task'}
        def second():
            second_started.set()
            return rpc({**payload,'request_id':'B'},session_id='owner-session')
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(rpc,{**payload,'request_id':'A'},session_id='owner-session')
            self.assertTrue(first_refresh.wait(3))
            later = pool.submit(second)
            try:
                self.assertTrue(second_started.wait(3))
                self.assertFalse(second_write.wait(.2), 'a later save overtook the prior cache refresh')
            finally:
                release_refresh.set()
            self.assertEqual(first.result(timeout=3)['save_status'],'saved')
            self.assertEqual(later.result(timeout=3)['save_status'],'saved')
        self.assertEqual(writes,['A','B'])
        self.assertFalse(operation_lock.locked())


class AgentProfileTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('agent_profiles'), 'Agent profile service is not implemented')
        self.profiles = importlib.import_module('agent_profiles')
        self.temp = self.enterContext(TemporaryDirectory())
        self.config = {'userId':'owner','spaceId':'space'}
        self.room = {'room_id':'room','members':[{'member_id':'member'}]}
        self.agent = {'agent_id':'agent','team_id':'team','owner_user_id':'owner','status':'active',
            'name':'Old','description':'Original','prompt':'Original prompt','visibility':'private'}
        self.links = [{'id':'link','task_id':'task','agent_id':'agent','status':'active'}]
        self.payload = {'room_id':'room','team_id':'team','task_id':'task','member_id':'member',
            'task_link_id':'link','request_id':'edit-1'}
        self.writes = 0
        self.enterContext(patch.object(self.profiles, 'get_agent', lambda *a:deepcopy(self.agent)))
        self.enterContext(patch.object(self.profiles, 'list_task_agents', lambda *a:deepcopy(self.links)))
        self.enterContext(patch.object(self.profiles, 'update_agent', self.update_native))

    def update_native(self, config, agent_id, fields):
        self.writes += 1
        self.agent.update(fields)
        return deepcopy(self.agent)

    def draft(self, **fields):
        view = self.profiles.read_profile(self.config, self.room, self.payload)
        return {**self.payload, 'expected_digest':view['profile_digest'],
                'fields':{'name':'New','description':'','prompt':'Administrator instruction', **fields}}

    def save(self, payload):
        return self.profiles.save_profile(self.config, self.room, payload, Path(self.temp))

    def test_read_returns_native_prompt_and_owner_editability(self):
        view = self.profiles.read_profile(self.config, self.room, self.payload)
        self.assertTrue(view['editable'])
        self.assertEqual(view['agent']['prompt'], 'Original prompt')
        self.agent['owner_user_id'] = 'another-owner'
        self.assertFalse(self.profiles.read_profile(self.config,self.room,self.payload)['editable'])

    def test_save_updates_same_agent_preserving_visibility_and_links(self):
        links = deepcopy(self.links)
        result = self.save(self.draft(prompt=''))
        self.assertEqual(result['save_status'],'saved')
        self.assertEqual(result['agent']['agent_id'],'agent')
        self.assertEqual(result['agent']['description'],'')
        self.assertEqual(result['agent']['prompt'],'')
        self.assertEqual(self.agent['visibility'],'private')
        self.assertEqual(self.links,links)

    def test_other_owner_is_rejected_without_writing(self):
        draft = self.draft()
        self.agent['owner_user_id']='another-owner'
        with self.assertRaisesRegex(ValueError,'所有者'):
            self.save(draft)
        self.assertEqual(self.writes,0)

    def test_foreign_team_or_task_link_and_removed_member_are_rejected(self):
        for key, value in [('team_id','foreign'),('task_id','foreign'),('member_id','removed'),('task_link_id','foreign')]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.profiles.read_profile(self.config,self.room,{**self.payload,key:value})
        self.assertEqual(self.writes,0)

    def test_managed_public_source_is_not_an_editable_persona(self):
        self.agent['metadata_json']=json.dumps({'hermes_shared_source':'source-key'})
        with self.assertRaisesRegex(ValueError,'公共记忆来源'):
            self.profiles.read_profile(self.config,self.room,self.payload)

    def test_stale_draft_cannot_replace_a_newer_profile(self):
        draft = self.draft()
        self.agent['prompt']='Changed in another room'
        with self.assertRaisesRegex(ValueError,'重新读取'):
            self.save(draft)
        self.assertEqual(self.agent['prompt'],'Changed in another room')
        self.assertEqual(self.writes,0)

    def test_empty_name_or_non_profile_fields_are_rejected(self):
        for fields in [{'name':' '},{'visibility':'team'},{'prompt':None}]:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.save(self.draft(**fields))
        self.assertEqual(self.writes,0)

    def test_replay_reads_latest_without_reapplying_old_fields(self):
        draft = self.draft()
        self.save(draft)
        self.agent['prompt']='A later edit'
        replay = self.save(draft)
        self.assertTrue(replay['reused'])
        self.assertEqual(replay['save_status'],'superseded')
        self.assertEqual(replay['agent']['prompt'],'A later edit')
        self.assertEqual(self.writes,1)

    def test_replay_still_checks_owner_and_request_fingerprint(self):
        draft = self.draft()
        self.save(draft)
        with self.assertRaisesRegex(ValueError,'请求'):
            self.save({**draft,'fields':{**draft['fields'],'name':'Different'}})
        self.agent['owner_user_id']='another-owner'
        with self.assertRaisesRegex(ValueError,'所有者'):
            self.save(draft)
        self.assertEqual(self.writes,1)

    def test_lost_update_response_is_reconciled_by_native_read(self):
        def lost_response(config, agent_id, fields):
            self.update_native(config,agent_id,fields)
            raise core_metadata.MetadataError('response lost')
        with patch.object(self.profiles,'update_agent',lost_response):
            result = self.save(self.draft())
        self.assertEqual(result['save_status'],'saved')
        self.assertEqual(self.writes,1)

    def test_unknown_write_is_not_blindly_retried(self):
        draft=self.draft()
        with patch.object(self.profiles,'update_agent',side_effect=core_metadata.MetadataError('timeout')):
            with self.assertRaisesRegex(ValueError,'结果'):
                self.save(draft)
        with self.assertRaisesRegex(ValueError,'结果'):
            self.save(draft)
        self.assertEqual(self.writes,0)

    def test_native_refresh_distinguishes_missing_failed_and_acknowledged(self):
        root=Path(self.temp)
        for room, agent, conversation in [('one','agent','c1'),('two','agent','c2'),('three','agent','c3'),('other','another','c4')]:
            (root/f'{room}.json').write_text(json.dumps({'scope':{'space_id':'space',
                'team_id':'team','roles':{'m':{'agent_id':agent,'conversation_id':conversation}}}}),encoding='utf-8')
        def refresh(config, conversation):
            return {'c1':'refreshed','c2':'missing','c3':'failed'}[conversation]
        with patch.object(self.profiles,'refresh_native_session',refresh):
            result=self.profiles.refresh_profile_sessions(self.config,'agent',root)
        self.assertEqual(result,{'status':'pending','total':3,'refreshed':1,'missing':1,'failed':1})

    def test_no_bound_conversation_does_not_claim_a_refresh(self):
        result=self.profiles.refresh_profile_sessions(self.config,'agent',Path(self.temp))
        self.assertEqual(result['status'],'no_sessions')
        self.assertEqual(result['refreshed'],0)

    def test_code_zero_without_agent_refresh_is_not_success(self):
        class Response:
            status=200
            def read(self): return b'{"code":0,"data":{"agent_refreshed":false}}'
        class Connection:
            def __init__(self,*a,**kw): pass
            def request(self,*a,**kw): pass
            def getresponse(self): return Response()
            def close(self): pass
        with patch.object(self.profiles,'HTTPConnection',Connection):
            result=self.profiles.refresh_native_session({'spaceId':'space','userKey':'key',
                'memoryWriter':{'bridgeEndpoint':'http://tdai-proxy:8096'}},'conversation')
        self.assertEqual(result,'failed')
