"""Owner orchestration tested at the actual async command boundary."""
import ast
import asyncio
from contextlib import asynccontextmanager,contextmanager
from copy import deepcopy
from pathlib import Path
import unittest

from binding import proposal_digest
from shared_memory_access import configure_shared_memory_admin


class OwnerCoordinationTests(unittest.TestCase):
    def setUp(self):
        self.scope={'space_id':'space','team_id':'team','task_id':'task','room_id':'room','authority_epoch':1,
            'roles':{'a':{'profile':'lead','handle':'lead','agent_id':'agent','task_link_id':'link'}},
            'shared_memory_policy':{'writer_member_id':'a','policy_version':1}}
        self.state={'room':{'room_id':'room','authority_epoch':1,'members':[
            {'member_id':'a','profile':'lead','handle':'lead'}]}}
        self.writes=[]
        self.sync_calls=[]
        self.fail_sync=False
        self.policy_locked=False
        @asynccontextmanager
        async def attached(path):
            yield self
        async def recover(owner,directory,state,callback):
            return state
        async def save(owner,config,state,record,updated,*args):
            self.writes.append(deepcopy(updated))
            self.scope=deepcopy(updated)
        def sync(config,room,scope,request,directory,**kwargs):
            self.assertFalse(self.policy_locked,'native I/O must not hold the global policy lock')
            if kwargs.get('revalidate'):
                kwargs['revalidate']()
            self.sync_calls.append(deepcopy(scope))
            if self.fail_sync:
                raise TimeoutError('unavailable')
            return {'status':'complete','agents':{'agent':{'status':'saved','refresh':{'status':'no_sessions'}}}}
        self.namespace={'Path':Path,'asyncio':asyncio,'attached':attached,'recover_scope_update':recover,
            'state_dir':lambda c:Path('.'),'sync_shared_memory_bindings':lambda *a:None,
            '_verify_owner_rpc_context':lambda *a:'verified-owner',
            'require_current_room_owner':lambda *a:(_ for _ in ()).throw(ValueError('owner required')),
            '_memory_record':lambda *a:{'scope':deepcopy(self.scope)},
            'normalize_shared_memory_bindings':deepcopy,'_fresh_bound_scope':lambda *a:deepcopy(self.scope),
            '_project_identity':lambda s:tuple(s.get(k) for k in ('space_id','team_id','task_id','room_id')),
            'configure_shared_memory_admin':configure_shared_memory_admin,'proposal_digest':proposal_digest,
            '_save_memory_scope':save,'sync_group_guidance':sync}
        source=ast.parse((Path(__file__).resolve().parents[1]/'__init__.py').read_text(encoding='utf-8'))
        names={'_memory_management_command','_finish_memory_guidance','_current_guidance_room','group_binding_memory_rpc'}
        nodes=[n for n in source.body if isinstance(n,(ast.AsyncFunctionDef,ast.FunctionDef)) and n.name in names]
        exec(compile(ast.Module(body=nodes,type_ignores=[]),'__init__.py','exec'),self.namespace)

    async def rpc(self,method,**kwargs):
        self.assertEqual(method,'groups.state')
        return deepcopy(self.state)

    def call(self,action='configure-shared-memory-admin',**kwargs):
        payload={'member_id':'a','expected_scope_digest':proposal_digest(self.scope),'request_id':'owner-request',**kwargs}
        config={'ownerHome':'.','spaceId':'space'}
        response=asyncio.run(self.namespace['_memory_management_command'](config,'room',action,payload,'session','owner'))
        if '_finish_memory_guidance' in self.namespace:
            response=self.namespace['_finish_memory_guidance'](config,'room',payload,response,'session','owner')
        return response

    def test_policy_is_saved_before_optional_native_sync(self):
        value=self.call(mode='all_members',sync_agent_guidance=True)
        self.assertEqual(value['scope']['shared_memory_policy'],{
            'writer_member_id':'a','policy_version':2,'mode':'all_members'})
        self.assertEqual(self.sync_calls,self.writes)
        self.assertEqual(value['guidance_sync']['status'],'complete')

    def test_legacy_owner_call_does_not_write_native_profiles(self):
        self.scope['shared_memory_policy']['mode']='all_members'
        value=self.call()
        self.assertEqual(value['scope']['shared_memory_policy']['mode'],'all_members')
        self.assertEqual(self.sync_calls,[])
        self.assertEqual(self.writes,[],'unchanged policy must not rewrite group notes')

    def test_invalid_sync_flag_or_mode_rejected_before_policy_side_effect(self):
        for kwargs in ({'sync_agent_guidance':'yes'},{'sync_agent_guidance':1},{'mode':None},{'mode':'anyone'}):
            with self.subTest(kwargs=kwargs),self.assertRaises(ValueError):
                self.call(**kwargs)
        self.assertEqual(self.writes,[])
        self.assertEqual(self.sync_calls,[])

    def test_native_failure_keeps_successful_policy_save_visible(self):
        self.fail_sync=True
        value=self.call(mode='all_members',sync_agent_guidance=True)
        self.assertEqual(value['scope']['shared_memory_policy']['mode'],'all_members')
        self.assertEqual(len(self.writes),1)
        self.assertEqual(value['guidance_sync']['status'],'partial')

    def test_explicit_sync_uses_digest_gate_and_does_not_write_policy(self):
        value=self.call('sync-shared-memory-guidance')
        self.assertEqual(value['guidance_sync']['status'],'complete')
        self.assertEqual(self.writes,[])
        with self.assertRaisesRegex(ValueError,'changed'):
            self.call('sync-shared-memory-guidance',expected_scope_digest='old')
        self.assertEqual(len(self.sync_calls),1)

    def test_real_owner_rpc_releases_policy_lock_before_native_guidance_io(self):
        @contextmanager
        def policy_lock(config):
            self.policy_locked=True
            try:
                yield
            finally:
                self.policy_locked=False
        import json
        self.namespace.update(json=json,settings=lambda:{'ownerHome':'.','spaceId':'space'},
            _command_payload=json.loads,_host_owner_subject=lambda:'owner',
            shared_policy_lock=policy_lock,MEMORY_MANAGEMENT_ACTIONS={'configure-shared-memory-admin'})
        response=self.namespace['group_binding_memory_rpc']({'room_id':'room',
            'action':'configure-shared-memory-admin','request_id':'click','member_id':'a',
            'expected_scope_digest':proposal_digest(self.scope),'sync_agent_guidance':True},session_id='session')
        self.assertEqual(response['guidance_sync']['status'],'complete')
        self.assertEqual(len(self.sync_calls),1)
