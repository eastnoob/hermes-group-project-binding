import concurrent.futures
import contextvars
import sys
import types
import unittest
from unittest.mock import patch

from shared_memory_runtime import current_host_context, tool_request_id


class RuntimeTests(unittest.TestCase):
    def test_missing_context_never_uses_process_environment(self):
        with patch.dict('os.environ', {'HERMES_SESSION_KEY':'agent:evil:room'}):
            with self.assertRaises(ValueError):
                current_host_context('forged')

    def test_request_identity_includes_call_and_turn(self):
        a = {'session_id':'s', 'turn_id':'t','tool_call_id':'c','profile':'p'}
        b = {**a,'tool_call_id':'c2'}
        self.assertNotEqual(tool_request_id(a),tool_request_id(b))
        self.assertEqual(tool_request_id(a),tool_request_id(dict(a)))
        with self.assertRaises(ValueError):
            tool_request_id({**a,'turn_id':''})

    def test_concurrent_contexts_do_not_cross_profiles(self):
        route = contextvars.ContextVar('route',default='')
        approval = types.ModuleType('tools.approval_context')
        for name in ('session_id','turn_id','tool_call_id'):
            setattr(approval,'_approval_'+name,contextvars.ContextVar(name,default=''))
        modules = {'gateway':types.ModuleType('gateway'), 'tools':types.ModuleType('tools'),
                   'tools.approval_context':approval, 'gateway.session_context':types.ModuleType('gateway.session_context')}
        modules['gateway.session_context'].bound_session_key=lambda:route.get()
        def run(p):
            route.set('agent:'+p+':bot_room:r')
            approval._approval_session_id.set('session-'+p)
            approval._approval_turn_id.set('turn-'+p)
            approval._approval_tool_call_id.set('call-'+p)
            return current_host_context('session-'+p)
        with patch.dict(sys.modules,modules):
            with concurrent.futures.ThreadPoolExecutor(2) as pool:
                rows=list(pool.map(run,['alpha','beta']))
        self.assertEqual([x['profile'] for x in rows],['alpha','beta'])
