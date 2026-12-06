"""Exercise deployed hook definitions without importing the Hermes runtime."""
import ast
import asyncio
import contextvars
from contextlib import nullcontext
import json
from copy import deepcopy
from pathlib import Path
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from binding import preserve_shared_memory_settings, binding_headers, replace_current_turn
import shared_memory_tools


def hook(name, namespace):
    source=ast.parse((Path(__file__).resolve().parents[1]/'__init__.py').read_text(encoding='utf-8'))
    definition=next(node for node in source.body if isinstance(node,ast.FunctionDef) and node.name==name)
    exec(compile(ast.Module(body=[definition],type_ignores=[]),'__init__.py','exec'),namespace)
    return namespace[name]


class SharedGlueTests(unittest.TestCase):
    def test_request_receives_current_group_instruction_after_message_isolation(self):
        scope={'team_id':'team','task_id':'task','roles':{'admin':{
            'agent_id':'agent','conversation_id':'conversation','handle':'lead'}},
            'shared_memory_policy':{'writer_member_id':'admin','policy_version':1}}
        binding={'scope':scope,'source_text':'Save this project rule as public memory.'}
        namespace={'SCOPES':{'session':('turn','admin',binding)},
                   'binding_headers':binding_headers,'replace_current_turn':replace_current_turn,
                   'shared_memory_instruction':shared_memory_tools.shared_memory_instruction,
                   'note_trace':lambda *a,**kw:None}
        request={'messages':[{'role':'system','content':'stale role'},
            {'role':'user','content':'private history'},{'role':'assistant','content':'old answer'},
            {'role':'user','content':'host wrapper'},
            {'role':'assistant','content':'','tool_calls':[{'id':'call'}]},
            {'role':'tool','tool_call_id':'call','content':'accepted'}]}
        apply=hook('apply_scope',namespace)
        trace_writes=[]
        namespace['note_trace']=hook('note_trace',{
            'append_json_line':lambda *a,**kw:trace_writes.append(a),
            'HERE':Path('.'),'RUNTIME_LOG_MAX_BYTES':1024,'RUNTIME_LOG_BACKUPS':1})
        result=apply(request,'session','turn')['request']
        self.assertEqual(trace_writes,[],'LLM middleware must not write trace files')
        self.assertEqual(result['messages'][0]['role'],'system')
        self.assertIn('你是本群公共记忆管理员',result['messages'][0]['content'])
        self.assertEqual(result['messages'][1],{'role':'user','content':binding['source_text']})
        self.assertEqual(result['messages'][2:],request['messages'][-2:])
        self.assertNotIn('private history',str(result['messages']))
        self.assertNotIn('stale role',str(result['messages']))
        self.assertEqual(result['extra_headers']['x-agent-id'],'agent')
        repeated=apply(result,'session','turn')['request']
        self.assertEqual(result,repeated)
        self.assertIsNone(apply(request,'session','different-turn'))

        binding['admin_reviews']=[{'request_id':'a'*64,'actor':{'handle':'reader'}}]
        with patch('builtins.open',side_effect=AssertionError('middleware opened a file')), \
                patch('socket.socket.connect',side_effect=AssertionError('middleware opened a socket')):
            with_reviews=apply(request,'session','turn')['request']
            self.assertIn('a'*64,with_reviews['messages'][0]['content'])
            self.assertEqual(with_reviews,apply(with_reviews,'session','turn')['request'])

    def test_background_status_path_cannot_ack_but_explicit_tool_path_can(self):
        member={'member_id':'admin','profile':'admin','handle':'admin'}
        scope={'room_id':'room','space_id':'space','team_id':'team','task_id':'task','authority_epoch':1,
            'roles':{'admin':dict(member,agent_id='agent',task_link_id='link')},
            'shared_memory_policy':{'writer_member_id':'admin','policy_version':1}}
        state={'room':{'room_id':'room','authority_epoch':1,'members':[member]}}
        runtime={'state':state,'scope':scope,'member':member,'session_id':'s','turn_id':'t',
            'tool_call_id':'call','profile':'admin','binding_confirmed':True}
        from shared_memory_access import capture_turn_snapshot
        runtime['turn_snapshot']=capture_turn_snapshot(state,member,scope,runtime)
        row={'request_id':'r','room_id':'room','space_id':'space','status':'accepted',
            'identity':{'team_id':'team','task_id':'task'},'admin_review':'pending'}
        def write(*args,**updates):
            row.update(updates)
            return dict(row)
        def status(config,runtime,rid,**kwargs):
            return shared_memory_tools.shared_request_status(config,runtime,rid,
                read=lambda *a:dict(row),probe=lambda r:[],write=write,**kwargs)
        namespace={'NativeMemoryClient':lambda c:SimpleNamespace(verify_members=lambda *a:{}),
            'shared_request_status':status,'_activate_shared_request':lambda *a:None}
        check=hook('_shared_status_for_runtime',namespace)
        self.assertEqual(check({'spaceId':'space'},runtime,'r')['admin_review'],'pending')
        self.assertEqual(check({'spaceId':'space'},runtime,'r',acknowledge_review=True)['admin_review'],'reviewed')

    def test_new_admitted_turn_refreshes_existing_monitor_context(self):
        workers={'request':({'turn_id':'old'},contextvars.copy_context())}
        namespace={'SHARED_WORKERS_LOCK':threading.Lock(),'SHARED_WORKERS':workers,
                   'contextvars':contextvars}
        host={'turn_id':'new'}
        hook('_start_shared_monitor',namespace)({},host,'request')
        self.assertEqual(workers['request'][0],host)

    def test_explicit_status_ack_removes_receipt_from_current_turn_hint(self):
        binding={'admin_reviews':[{'request_id':'r','actor':{'handle':'reader'}},
                                  {'request_id':'another','actor':{'handle':'reader'}}]}
        async def runtime(config,host):
            return {}
        namespace={'json':json,'asyncio':asyncio,'SCOPES':{'s':('t','admin',binding)},
            'current_host_context':lambda s:{'session_id':'s','turn_id':'t'},'settings':lambda:{},
            'shared_policy_lock':lambda c:nullcontext(),'_shared_runtime':runtime,
            '_shared_status_for_runtime':lambda c,r,rid,**kw:{'request_id':rid,'status':'verified',
                'admin_review':'reviewed','reviewed_by':'admin'},
            'request_needs_monitor':lambda r:False}
        response=json.loads(hook('group_shared_memory_status',namespace)({'request_id':'r'},session_id='s'))
        self.assertEqual(response['admin_review'],'reviewed')
        self.assertEqual([r['request_id'] for r in binding['admin_reviews']],['another'])

    def test_status_command_retains_administrator_and_native_source(self):
        scope={'room_id':'room','space_id':'space','team_id':'team','task_id':'task',
               'roles':{'admin':{'task_link_id':'link'}},'shared_memory_bindings':[],
               'shared_memory_policy':{'writer_member_id':'admin','policy_version':1},
               'shared_memory_source':{'agent_id':'source'}}
        fresh={k:deepcopy(v) for k,v in scope.items() if k not in {'shared_memory_policy','shared_memory_source'}}
        record={'scope':scope,'event_id':'confirmed','project':'project','proposal':{}}
        state={'room':{'room_id':'room'},'context':{'notes':'notes'}}
        namespace={
            'read_room_binding':lambda *a:record,'state_dir':lambda *a:'.',
            'read_context_binding':lambda *a:record,'resolve_dynamic_scope':lambda *a:fresh,
            'validate_role_proposal':lambda *a:None,'result':lambda value:value,
            'format_binding_status':lambda status,*a:status,
            'preserve_shared_memory_settings':preserve_shared_memory_settings,
        }
        actual=hook('_status_for_room',namespace)({},state,{'member_id':'admin'},
            {'seq':2},[{'event_id':'confirmed','seq':1}])
        self.assertEqual(actual,'confirmed')
