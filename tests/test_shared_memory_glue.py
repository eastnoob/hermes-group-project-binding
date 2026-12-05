"""Exercise deployed hook definitions without importing the Hermes runtime."""
import ast
import contextvars
from copy import deepcopy
from pathlib import Path
import threading
import unittest

from binding import preserve_shared_memory_settings


def hook(name, namespace):
    source=ast.parse((Path(__file__).resolve().parents[1]/'__init__.py').read_text(encoding='utf-8'))
    definition=next(node for node in source.body if isinstance(node,ast.FunctionDef) and node.name==name)
    exec(compile(ast.Module(body=[definition],type_ignores=[]),'__init__.py','exec'),namespace)
    return namespace[name]


class SharedGlueTests(unittest.TestCase):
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
