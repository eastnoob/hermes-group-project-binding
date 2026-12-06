"""Owner-controlled repair of one frozen canonical group session's tool selection.

This management RPC never runs on a model turn. The host authorizes its exact
session before dispatch, and its own authority performs the fenced policy commit.
"""
import asyncio
from copy import deepcopy
from functools import partial
import hashlib
import json
import os
from pathlib import Path
import stat

TOOLSET = 'group_shared_memory'
_ACTIONS = frozenset({'audit', 'apply', 'rollback'})


def _disabled(config):
    agent = config.get('agent') or {}
    value = agent.get('disabled_toolsets') or []
    if isinstance(value, str):
        value = value.replace(',', ' ').split()
    return set(value)


def propose_tool_repair(stored, allowed_toolsets, live_config):
    """Return a minimal proposed policy and reason, without mutating inputs."""
    if stored.get('source') != 'bot_room' or stored.get('platform') != 'bot_room':
        return None, 'not_group_session'
    if stored.get('safe_mode') or stored.get('ignore_user_config'):
        return None, 'isolated_session'
    request = json.loads(stored['request_json'])
    if 'toolsets' in request or stored.get('editor_mcp_json') is not None:
        return None, 'session_toolsets_pinned'
    if TOOLSET in _disabled(json.loads(stored['config_json'])):
        return None, 'session_toolset_disabled'
    if TOOLSET in _disabled(live_config):
        return None, 'profile_toolset_disabled'
    if TOOLSET not in allowed_toolsets:
        return None, 'profile_toolset_not_enabled'
    toolsets = stored.get('toolsets')
    if not isinstance(toolsets, list) or any(not isinstance(name, str) for name in toolsets):
        raise ValueError('stored tool selection is invalid')
    if TOOLSET in toolsets:
        return None, 'already_enabled'
    proposed = deepcopy(stored)
    proposed['toolsets'].append(TOOLSET)
    return proposed, 'repairable'


def propose_tool_rollback(stored, backup):
    """Undo this addition only while its entire applied policy is unchanged."""
    before, after = backup['before'], backup['after']
    if stored.get('source') != 'bot_room' or stored.get('platform') != 'bot_room':
        raise ValueError('only canonical group sessions can be repaired')
    if TOOLSET in before.get('toolsets', []) or after.get('toolsets', []) != before.get('toolsets', []) + [TOOLSET]:
        raise ValueError('repair backup does not describe this tool addition')
    # Credential references are legitimately rebound to the new policy identity.
    fields = set(before) | set(after)
    if any(before.get(key) != after.get(key) for key in fields - {'toolsets', 'credential_ref', 'config_secret_ref'}):
        raise ValueError('repair backup contains unrelated policy changes')
    # Rebinding an old whole-policy reference upgrades its credential refs on
    # rollback. A retry is still a no-op when the tool is absent and every
    # non-credential field is exactly the original receipt. No write follows.
    without_refs = lambda value: {key: item for key, item in value.items()
                                 if key not in {'credential_ref', 'config_secret_ref'}}
    if without_refs(stored) == without_refs(before):
        return None
    if stored != after:
        raise ValueError('session policy changed after the repair; rollback refused')
    return deepcopy(before)


def _backup_path(authority, session_id):
    digest = hashlib.sha256(session_id.encode()).hexdigest()
    return (Path(authority.profile_id) / 'plugin-state' / 'group-project-binding'
            / 'session-tool-repairs' / (digest + '.json'))


def _read_backup(path):
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0)
    descriptor = os.open(path, flags)
    with os.fdopen(descriptor, 'r', encoding='utf-8') as stream:
        details = os.fstat(stream.fileno())
        if not stat.S_ISREG(details.st_mode) or (os.name != 'nt' and details.st_mode & 0o077):
            raise ValueError('repair backup is not private')
        return json.load(stream)


def _write_backup(path, value):
    """Create the original private receipt once; never replace another receipt."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.parent.is_symlink() or path.is_symlink():
        raise ValueError('repair backup cannot be a symbolic link')
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    except FileExistsError:
        if _read_backup(path) != value:
            raise ValueError('a different repair backup already exists') from None
        return
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        # An incomplete receipt cannot authorize a future rollback.
        path.unlink(missing_ok=True)
        raise


def _prepare(authority, session_id, action):
    from gateway.session_local import load_profile_config
    from gateway.session_persistence import authority_persistence
    from gateway.session_policy import _resolve_toolsets, restore_policy
    from gateway.session_policy_refresh import _rebind

    store = authority_persistence(authority)
    record = store.sessions.get(session_id)
    if record is None:
        raise ValueError('authorized session does not exist')
    stored = deepcopy(store.bindings.receipt(session_id).policy)
    old = restore_policy(stored)
    path = _backup_path(authority, session_id)
    if action == 'rollback':
        backup = _read_backup(path)
        if backup.get('session_id') != session_id or backup.get('profile_id') != authority.profile_id:
            raise ValueError('repair backup belongs to another session')
        proposed = propose_tool_rollback(stored, backup)
        reason = 'rollback_available' if proposed is not None else 'already_rolled_back'
    else:
        live = load_profile_config(store.scope.profile_dir)
        # Native group creation derives a GUI policy, then relabels it bot_room.
        allowed = _resolve_toolsets({}, deepcopy(live), 'gui', old.safe_mode, old.coding_posture)
        proposed, reason = propose_tool_repair(stored, allowed, live)
    if action == 'audit' or proposed is None:
        return stored, None, record.runtime_generation, reason
    # Old references may fingerprint the whole policy. Rebind the same private
    # values through the host before persisting a different toolset identity.
    rebound = _rebind(authority, session_id, old, restore_policy(proposed), {}, set())
    # Keep the original receipt shape: restore_policy may supply later defaults.
    proposed['credential_ref'] = rebound.credential_ref
    proposed['config_secret_ref'] = rebound.config_secret_ref
    if action == 'apply':
        _write_backup(path, {'version': 1, 'profile_id': authority.profile_id,
                            'session_id': session_id,
                            'before': stored, 'after': proposed})
    return stored, proposed, record.runtime_generation, reason


async def repair_session_tools(authority, session_id, action='audit'):
    """Run only on this authority's owner loop, after host RPC authorization."""
    from gateway.session_authorities import async_owner_scope, require_serving
    from gateway.session_contract import SessionRef
    from gateway.session_local_recovery import restore_local_session
    from gateway.session_persistence import authority_persistence
    from gateway.session_policy_refresh import _publish, refresh_settled
    from gateway.session_runtime_workers import track_mutation, tracked_write

    if action not in _ACTIONS:
        raise ValueError('unknown repair action')
    require_serving(authority)
    locks = getattr(authority, '_group_memory_tool_repair_locks', None)
    if locks is None:
        locks = authority._group_memory_tool_repair_locks = {}
    lock = locks.setdefault(session_id, asyncio.Lock())

    async def run():
        async with lock, async_owner_scope(authority):
            await refresh_settled(authority, session_id)
            if action != 'audit':
                authority._require_admission_open()
            if session_id not in authority.sessions:
                # Restore its existing canonical projection; never create a session.
                restore_local_session(authority, session_id)
            ref = SessionRef(authority.profile_id, session_id)
            stored, proposed, generation, reason = await asyncio.to_thread(_prepare, authority, session_id, action)
            if proposed is None:
                return {'session_id': session_id, 'action': action, 'status': reason,
                        'changed': False, 'enabled': TOOLSET in stored.get('toolsets', []),
                        'generation': generation}
            store = authority_persistence(authority)
            await tracked_write(authority, partial(store.runtime.commit_refreshed_policy,
                authority.epoch, session_id=session_id, old=stored, new=proposed, generation=generation),
                then=lambda _generation: _publish(authority, ref))
            return {'session_id': session_id, 'action': action,
                    'status': 'applied' if action == 'apply' else 'rolled_back',
                    'changed': True, 'enabled': TOOLSET in proposed['toolsets'], 'generation': generation + 1}

    return await asyncio.shield(track_mutation(authority, run()))


def group_shared_memory_session_repair_rpc(params, *, session_id=None, **_):
    """Management-only entry point: profile and authorization come from Hermes."""
    if not isinstance(session_id, str) or not session_id.strip():
        raise ValueError('host-authorized session_id is required')
    if not isinstance(params, dict) or set(params) - {'action', 'session_id'}:
        raise ValueError('only action and the authorized session_id are accepted')
    if 'session_id' in params and params['session_id'] != session_id:
        raise ValueError('repair session does not match the authorized session')
    action = params.get('action', 'audit')
    if not isinstance(action, str) or action not in _ACTIONS:
        raise ValueError('unknown repair action')
    from gateway.run_api import _ACTIVE_RUNNER
    from gateway.session_authorities import active_authority
    runner = _ACTIVE_RUNNER
    authority = active_authority(runner) if runner is not None else None
    loop = getattr(runner, '_gateway_loop', None)
    if authority is None or loop is None or not loop.is_running():
        raise ValueError('canonical session authority is unavailable')
    try:
        current = asyncio.get_running_loop()
    except RuntimeError:
        current = None
    if current is loop:
        raise ValueError('repair management handler must run off the owner loop')
    future = asyncio.run_coroutine_threadsafe(repair_session_tools(authority, session_id, action), loop)
    # A client timeout cannot cancel a commit midway through its publication.
    return future.result(timeout=30)
