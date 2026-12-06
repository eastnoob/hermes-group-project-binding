"""Exercise the installed canonical policy repair API in a disposable store.

No live gateway, production database, Core, model, or group is contacted. The
fixture is created through native canonical binding and transcript APIs. Only
the two in-memory projections of a running owner and remote connector lookup
are replaced; the policy build, durable commit and tool bridge are native.
"""
import argparse
import asyncio
import copy
from dataclasses import asdict, replace
import importlib.util
import json
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4


PLUGIN = 'hermes-group-project-binding'
TOOLSET = 'group_shared_memory'
TOOLS = {'group_shared_memory_save', 'group_shared_memory_status'}


def product_repair_probe(module, store, home, root, config, epoch):
    """Use product async implementation with native fencing, tracking and publication."""
    from datetime import datetime
    from gateway.config import Platform
    from gateway.session import SessionEntry, SessionSource
    from gateway.session_policy import build_policy, bind_launch_key, launch_key, restore_policy
    from gateway.session_policy_credentials import PREFIX, recover_config_secrets
    from persistence.authority.bindings import NewSessionBinding, local_session_id
    from persistence.conversation.messages import NewMessage

    repair = sys.modules[module.__name__ + '.shared_memory_session_repair']
    config = copy.deepcopy(config)
    config['model'] = {'default': 'isolated-model', 'provider': 'openai',
                       'api_key': 'synthetic-profile-config-key'}
    (home / 'config.yaml').write_text(json.dumps(config), encoding='utf-8')
    outcomes = []
    for kind in ('modern_bound', 'legacy_policy_hash'):
        principal, request = 'product-probe-subject', uuid4().hex
        profile = str(home)
        sid = local_session_id(profile, principal, request)
        route = 'agent:probe:local:' + sid
        source = SessionSource(platform=Platform.LOCAL, chat_id=sid, user_id=principal, chat_type='dm')
        now = datetime.now()
        entry = SessionEntry(route, sid, now, now, origin=source, platform=Platform.LOCAL)
        evictions, events, schedules, pending = [], [], [], []
        adapter = SimpleNamespace(policies={})
        runner = SimpleNamespace(adapters={Platform.LOCAL: adapter}, _evict_cached_agent=evictions.append,
                                 config=SimpleNamespace(multiplex_profiles=False), _draining=False)
        authority = SimpleNamespace(persistence=store, epoch=epoch, runner=runner, profile_id=profile,
            instance_id='isolated-product-repair', sessions={}, _require_admission_open=lambda: None,
            _schedule=schedules.append, _publish_pending=pending.append)
        private = {}
        original = build_policy({'source': 'gui', 'cwd': str(root)}, config,
                                private_secrets=private, profile_terminal=False)
        original = replace(original, source='bot_room', platform='bot_room',
                           toolsets=tuple(sorted((set(original.toolsets) | {'bot_room'}) - {TOOLSET})))
        original = bind_launch_key(authority, sid, original, 'synthetic-launch-only-key', config_secrets=private)
        assert original.credential_ref and original.config_secret_ref and private
        if kind == 'legacy_policy_hash':
            reference = json.loads(original.config_secret_ref[len(PREFIX):])
            reference.pop('bound')
            original = replace(original, config_secret_ref=PREFIX + json.dumps(reference, sort_keys=True))
        adapter.policies[sid] = original
        authority.sessions[sid] = SimpleNamespace(source=source, route=route,
            event_stream=SimpleNamespace(publish=lambda *args, **kwargs: events.append((args, kwargs))))
        store.bindings.reserve(epoch=epoch, binding=NewSessionBinding(profile, principal, request, sid,
            route, entry.to_dict(), asdict(original), 'bot_room'), owner=None)
        store.messages.append(sid, NewMessage('user', 'product probe synthetic retained message'))
        authority._local_config_secrets = {}  # Force real profile fingerprint recovery, not cached values.
        assert recover_config_secrets(authority, original) == private
        generation = store.sessions.get(sid).runtime_generation

        async def exercise():
            with patch('gateway.session_local.local_session_info', return_value={'fixture': True}):
                audit = await repair.repair_session_tools(authority, sid, 'audit')
                assert audit['status'] == 'repairable' and not audit['changed']
                applied = await repair.repair_session_tools(authority, sid, 'apply')
                assert applied['status'] == 'applied' and applied['generation'] == generation + 1
                current = restore_policy(store.bindings.receipt(sid).policy)
                assert current == adapter.policies[sid] and TOOLSET in current.toolsets
                authority._local_config_secrets = {}
                assert recover_config_secrets(authority, current) == private
                assert launch_key(authority, current) == 'synthetic-launch-only-key'
                no_op = await repair.repair_session_tools(authority, sid, 'apply')
                assert no_op['status'] == 'already_enabled' and not no_op['changed']
                rolled = await repair.repair_session_tools(authority, sid, 'rollback')
                assert rolled['status'] == 'rolled_back' and rolled['generation'] == generation + 2
                current = restore_policy(store.bindings.receipt(sid).policy)
                assert TOOLSET not in current.toolsets and current == adapter.policies[sid]
                authority._local_config_secrets = {}
                assert recover_config_secrets(authority, current) == private
                assert launch_key(authority, current) == 'synthetic-launch-only-key'
                assert len(events) == len(schedules) == len(pending) == len(evictions) == 2
                rolled_no_op = await repair.repair_session_tools(authority, sid, 'rollback')
                assert rolled_no_op['status'] == 'already_rolled_back' and not rolled_no_op['changed']
                return {'credential_kind': kind, 'native_product_apply_rollback': 'passed',
                        'native_commit_and_publish': True, 'credential_recovery_without_cache': True,
                        'launch_key_preserved': True, 'apply_and_rollback_idempotent': True}

        outcomes.append(asyncio.run(exercise()))
    return outcomes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--hermes-root', default='/opt/hermes')
    parser.add_argument('--plugin-dir', default=str(Path(__file__).resolve().parents[2]))
    options = parser.parse_args()
    sys.path.insert(0, options.hermes_root)
    from hermes_constants import set_hermes_home_override, reset_hermes_home_override

    socket_attempts = []

    def deny_socket(event, arguments):
        if event == 'socket.connect':
            socket_attempts.append(event)
            raise RuntimeError('canonical policy probe blocked an unexpected connection')

    sys.addaudithook(deny_socket)
    with tempfile.TemporaryDirectory(prefix='hermes-canonical-policy-repair-') as directory:
        root = Path(directory)
        home, plugin = root / 'profile', root / 'plugin'
        home.mkdir()
        plugin.mkdir()
        for source in Path(options.plugin_dir).glob('*.py'):
            shutil.copyfile(source, plugin / source.name)
        shutil.copyfile(Path(options.plugin_dir) / 'plugin.yaml', plugin / 'plugin.yaml')
        config = {'plugins': {'enabled': [PLUGIN]},
                  'platform_toolsets': {'cli': ['hermes-cli']},
                  'agent': {'coding_context': False, 'disabled_toolsets': ['clarify']}}
        (home / 'config.yaml').write_text(json.dumps(config), encoding='utf-8')
        (plugin / 'project-options.json').write_text(json.dumps({
            'profile': 'probe', 'ownerHome': str(home), 'rooms': [], 'projects': {},
            'core': 'http://127.0.0.1:1', 'userKey': 'isolated-unused',
            'userId': 'probe', 'spaceId': 'probe',
            'sharedMemoryStateDir': str(root / 'memory-state'),
            'memoryStatus': {'enabled': False, 'groupNoticeEnabled': False},
        }), encoding='utf-8')
        module_name = '_canonical_repair_probe_' + uuid4().hex
        spec = importlib.util.spec_from_file_location(
            module_name, plugin / '__init__.py', submodule_search_locations=[str(plugin)])
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        token = set_hermes_home_override(home)
        backend = None
        try:
            from gateway import run as gateway_run
            from gateway.config import Platform
            from gateway.session import SessionEntry, SessionSource
            from gateway.session_local import publish_local_policy
            from gateway.session_policy import build_policy, restore_policy, _resolve_toolsets
            from hermes_cli.plugins import get_plugin_manager
            from hermes_cli.plugins_context import PluginContext
            from hermes_cli.plugins_manifest import PluginManifest
            from model_tools import _CallIds, _dispatch_bridge_tool
            from persistence import AuthorityRefusal, ProfileScope
            from persistence.authority.bindings import NewSessionBinding, local_session_id
            from persistence.conversation.messages import NewMessage
            from persistence.sqlite import SQLiteBackend
            from datetime import datetime

            assert gateway_run._gateway_runner_ref() is None, 'Never run inside a live gateway'
            spec.loader.exec_module(module)
            manager = get_plugin_manager()
            module.register(PluginContext(PluginManifest(name=PLUGIN, path=str(plugin)), manager))
            assert Path(manager.scope_key).resolve() == home.resolve()

            # Match CanonicalHostedRoomService: gui policy first, then room labels.
            policy = build_policy({'source': 'gui', 'cwd': str(root)}, config,
                                  private_secrets={}, profile_terminal=False)
            policy = replace(policy, source='bot_room', platform='bot_room',
                             toolsets=tuple(sorted((set(policy.toolsets) | {'bot_room'}) - {TOOLSET})))
            assert TOOLSET not in policy.toolsets
            assert 'toolsets' not in json.loads(policy.request_json)
            allowed = _resolve_toolsets({}, config, 'gui', False)
            assert TOOLSET in allowed
            disabled = copy.deepcopy(config)
            disabled['agent']['disabled_toolsets'].append(TOOLSET)
            assert TOOLSET not in _resolve_toolsets({}, disabled, 'gui', False)
            known = copy.deepcopy(config)
            known['known_plugin_toolsets'] = {'cli': [TOOLSET]}
            assert TOOLSET not in _resolve_toolsets({}, known, 'gui', False)

            scope = ProfileScope(home, 'isolated')
            backend = SQLiteBackend({scope.hermes_home_key: home / 'state.db'})
            store = backend.open(scope)
            epoch = store.runtime.begin_epoch(instance_id='isolated-policy-repair-probe')
            principal, profile, request = 'isolated-subject', 'isolated-profile', uuid4().hex
            sid = local_session_id(profile, principal, request)
            route = 'agent:probe:local:' + sid
            source = SessionSource(platform=Platform.LOCAL, chat_id=sid, user_id=principal, chat_type='dm')
            now = datetime.now()
            entry = SessionEntry(route, sid, now, now, origin=source, platform=Platform.LOCAL)
            store.bindings.reserve(epoch=epoch, binding=NewSessionBinding(
                profile, principal, request, sid, route, entry.to_dict(), asdict(policy), 'bot_room'), owner=None)
            store.messages.append(sid, NewMessage('user', 'synthetic retained message'))
            store.messages.append(sid, NewMessage('assistant', 'synthetic retained response'))
            evictions = []
            adapter = SimpleNamespace(policies={sid: policy})
            runner = SimpleNamespace(adapters={Platform.LOCAL: adapter}, _evict_cached_agent=evictions.append)
            authority = SimpleNamespace(persistence=store, epoch=epoch, runner=runner,
                sessions={sid: SimpleNamespace(source=source, route=route)})

            def read_snapshot():
                with sqlite3.connect(f'file:{home / "state.db"}?mode=ro', uri=True) as db:
                    db.row_factory = sqlite3.Row
                    return {
                        'messages': [dict(row) for row in db.execute('SELECT * FROM messages ORDER BY id')],
                        'sessions': [dict(row) for row in db.execute('SELECT * FROM sessions ORDER BY id')],
                        'meta': [dict(row) for row in db.execute('SELECT * FROM state_meta ORDER BY key')],
                        'routing': [dict(row) for row in db.execute('SELECT * FROM gateway_routing ORDER BY scope,session_key')],
                    }

            def native_commit(old, new, generation, epoch_value=epoch):
                return store.runtime.commit_refreshed_policy(epoch_value, session_id=sid,
                    old=old, new=new, generation=generation)

            ids = _CallIds(task_id='synthetic-task', session_id=sid,
                           tool_call_id='synthetic-call', turn_id='synthetic-turn')

            def search(toolsets):
                result, routed = _dispatch_bridge_tool('tool_search', {'queries': sorted(TOOLS)},
                                                       list(toolsets), None, ids)
                assert routed is None, routed
                return set(json.loads(result).get('tools', {}))

            with patch('tools.tool_search.connections_in_scope', return_value=False):
                assert not TOOLS.intersection(search(adapter.policies[sid].toolsets))
                old = dict(store.bindings.receipt(sid).policy)
                generation = store.sessions.get(sid).runtime_generation
                new = copy.deepcopy(old)
                new['toolsets'] = sorted(set(old['toolsets']) | {TOOLSET})
                before = read_snapshot()
                result = native_commit(old, new, generation)
                publish_local_policy(authority, sid)
                after = read_snapshot()
                assert result == generation + 1
                assert store.sessions.get(sid).runtime_generation == generation + 1
                assert dict(store.bindings.receipt(sid).policy) == new
                assert {k: v for k, v in old.items() if k != 'toolsets'} == {
                    k: v for k, v in new.items() if k != 'toolsets'}
                assert set(new['toolsets']) - set(old['toolsets']) == {TOOLSET}
                assert before['messages'] == after['messages']
                assert before['routing'] == after['routing']
                for row in after['sessions']:
                    row['runtime_generation'] -= 1
                assert before['sessions'] == after['sessions']
                before_meta = {row['key']: row['value'] for row in before['meta']}
                after_meta = {row['key']: row['value'] for row in after['meta']}
                receipt_key = 'gateway.local_policy.v1:' + sid
                saved_before, saved_after = json.loads(before_meta.pop(receipt_key)), json.loads(after_meta.pop(receipt_key))
                assert before_meta == after_meta
                saved_before['policy'] = new
                assert saved_before == saved_after
                assert evictions == [route]
                assert TOOLS.issubset(search(adapter.policies[sid].toolsets))
                assert adapter.policies[sid] == restore_policy(new)

                # The maintenance planner's no-op path must not bump generation.
                current = dict(store.bindings.receipt(sid).policy)
                assert TOOLSET in current['toolsets']
                assert store.sessions.get(sid).runtime_generation == result

                refusals = {}

                def refuses(label, reason, operation):
                    snapshot = read_snapshot()
                    try:
                        operation()
                    except AuthorityRefusal as exc:
                        assert exc.reason == reason, (label, exc.reason)
                        refusals[label] = exc.reason
                    else:
                        raise AssertionError(label + ' unexpectedly committed')
                    assert read_snapshot() == snapshot, label + ' wrote despite refusal'

                refuses('stale_epoch', 'stale_epoch', lambda: native_commit(new, new, result, epoch + 1))
                refuses('stale_generation', 'revision_conflict', lambda: native_commit(new, new, result - 1))
                refuses('stale_old_policy', 'revision_conflict', lambda: native_commit(old, new, result))
                admission, created = store.admissions.admit(epoch=epoch, principal_id=principal,
                    session_id=sid, request_id=uuid4().hex, payload={'text': 'synthetic queued input'})
                assert created
                refuses('queued_turn', 'session_busy', lambda: native_commit(new, new, result))
                claimed = store.admissions.claim(epoch=epoch, session_id=sid)
                assert claimed and claimed is not False
                refuses('started_turn', 'session_busy', lambda: native_commit(new, new, result))
                store.admissions.mark_unknown(epoch=epoch, admission_id=claimed.admission_id,
                                              generation=claimed.generation)
                refuses('unknown_turn', 'unknown_execution', lambda: native_commit(new, new, result))

            assert not socket_attempts
            assert not module.SHARED_WORKERS
            product_outcomes = product_repair_probe(module, store, home, root, config, epoch)
            assert not socket_attempts
            print(json.dumps({
                'canonical_frozen_toolsets_before': 'missing_shared_tools',
                'native_policy_commit': 'passed',
                'native_owner_publish': 'passed',
                'shared_tools_searchable_after_publish': sorted(TOOLS),
                'only_policy_toolsets_and_generation_changed': True,
                'history_routes_identity_approvals_and_other_policy_preserved': True,
                'current_profile_disabled_and_known_unselected': 'respected',
                'native_refusal_no_write_checks': refusals,
                'socket_connection_attempts': len(socket_attempts),
                'external_messages_sent': 0, 'production_memory_writes': 0,
                'production_store_opened': False, 'legacy_tui_refresh_used': False,
                'product_repair_with_credentials': product_outcomes,
            }))
        finally:
            if backend is not None:
                backend.close()
            reset_hermes_home_override(token)
            for name in list(sys.modules):
                if name == module_name or name.startswith(module_name + '.'):
                    del sys.modules[name]


if __name__ == '__main__':
    main()
