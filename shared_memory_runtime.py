"""Fail-closed adapter for Hermes task-local tool execution identity."""
import hashlib
import json


def current_host_context(session_id=''):
    try:
        from gateway.session_context import bound_session_key
        from tools import approval_context
        key = bound_session_key()
        # Bound by model_tools._execute_tool, restored after registry.dispatch.
        # These ContextVars have no env fallback. Missing/incompatible hosts deny.
        ids = {name: getattr(approval_context, '_approval_'+name).get()
               for name in ('session_id','turn_id','tool_call_id')}
    except (ImportError, AttributeError):
        raise ValueError('trusted tool context is unavailable') from None
    parts = str(key or '').split(':')
    if len(parts) < 3 or parts[0] != 'agent' or not parts[1] or not all(ids.values()):
        raise ValueError('trusted group tool context is incomplete')
    if session_id and session_id != ids['session_id']:
        raise ValueError('tool session does not match the executing session')
    profile = 'default' if parts[1] == 'main' else ('main' if parts[1] == 'main~' else parts[1])
    return {**ids, 'profile':profile, 'session_key':key}


def tool_request_id(runtime):
    values = [runtime.get(k) for k in ('profile','session_id','turn_id','tool_call_id')]
    if not all(isinstance(x,str) and x for x in values):
        raise ValueError('trusted request correlation is incomplete')
    return hashlib.sha256(json.dumps(values,separators=(',',':')).encode()).hexdigest()
