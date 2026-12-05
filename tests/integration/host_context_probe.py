"""Run in an isolated Hermes Python process, never in its live gateway."""
import concurrent.futures
import json
import os
import sys
import threading

sys.path.insert(0, '/opt/hermes')
sys.path.insert(0, os.path.dirname(__file__))
from shared_memory_runtime import current_host_context
from gateway.session_context import scoped_session_key
from model_tools import _CallIds, _execute_tool
from tools.registry import registry

barrier = threading.Barrier(2)


def handler(args, **kwargs):
    barrier.wait(10)
    return json.dumps(current_host_context(kwargs['session_id']))


registry.register(name='shared_identity_probe', toolset='shared_identity_probe',
                  schema={'name':'shared_identity_probe','parameters':{'type':'object','properties':{}}},
                  handler=handler)


def run(profile):
    with scoped_session_key('agent:'+profile+':bot_room:isolated'):
        ids = _CallIds(task_id='task-'+profile,session_id='session-'+profile,
                       tool_call_id='call-'+profile,turn_id='turn-'+profile)
        result = _execute_tool('shared_identity_probe',{}, {},ids,user_task=None,
                               enabled_tools=['shared_identity_probe'],skip_tool_execution_middleware=True)
        return json.loads(result)


with concurrent.futures.ThreadPoolExecutor(2) as pool:
    rows = list(pool.map(run,['alpha','beta']))
assert [(r['profile'],r['turn_id'],r['tool_call_id']) for r in rows] == [
    ('alpha','turn-alpha','call-alpha'),('beta','turn-beta','call-beta')]
os.environ['HERMES_SESSION_KEY']='agent:forged:bot_room:x'
try:
    current_host_context()
except ValueError:
    pass
else:
    raise AssertionError('missing context accepted process environment')
print(json.dumps({'host_dispatch_context':'passed','parallel_profiles':2,'missing_context':'denied'}))
