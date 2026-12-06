"""Exercise deployed hook definitions without importing the Hermes runtime."""
import ast
import contextvars
from copy import deepcopy
from pathlib import Path
import threading
import unittest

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
                   'shared_memory_instruction':lambda s,m:shared_memory_tools.shared_memory_instruction(s,m),
                   'note_trace':lambda *a,**kw:None}
        request={'messages':[{'role':'system','content':'stale role'},
            {'role':'user','content':'private history'},{'role':'assistant','content':'old answer'},
            {'role':'user','content':'host wrapper'},
            {'role':'assistant','content':'','tool_calls':[{'id':'call'}]},
            {'role':'tool','tool_call_id':'call','content':'accepted'}]}
        apply=hook('apply_scope',namespace)
        result=apply(request,'session','turn')['request']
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

    def test_new_admitted_turn_refreshes_existing_monitor_context(self):
        workers={'request':({'turn_id':'old'},contextvars.copy_context())}
        namespace={'SHARED_WORKERS_LOCK':threading.Lock(),'SHARED_WORKERS':workers,
                   'contextvars':contextvars}
        host={'turn_id':'new'}
        hook('_start_shared_monitor',namespace)({},host,'request')
        self.assertEqual(workers['request'][0],host)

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
