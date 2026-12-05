"""Exercise the installed Hermes notice pipeline in an isolated Python process.

No real gateway is started, no model/Tencent calls run, and no messaging adapter
is attached. Local SessionEvents observers receive the actual host notifications.
Run inside the Hermes environment, with --plugin-dir pointing at this checkout.
"""
import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from uuid import uuid4


def probe_shared_notices(plugin_dir, directory, homes, routes, sources, contexts, events,
                         scoped_session_key, bind_live_source, bound_session_key):
    """Fake extraction state only; run the product worker, store and host post."""
    modules, configs, observed_routes = {}, {}, {}
    for profile, home in zip(('alpha', 'beta'), homes):
        plugin_copy = Path(directory) / ('shared-plugin-' + profile)
        plugin_copy.mkdir()
        for source in Path(plugin_dir).glob('*.py'):
            shutil.copyfile(source, plugin_copy / source.name)
        config = {
            'profile': profile, 'ownerHome': str(home), 'rooms': [], 'projects': {},
            'core': 'http://127.0.0.1:1', 'userKey': 'isolated-unused',
            'userId': 'probe', 'spaceId': 'probe',
            'sharedMemoryStateDir': str(plugin_copy / 'state'),
            'memoryStatus': {'enabled': True, 'groupNoticeEnabled': True},
        }
        (plugin_copy / 'project-options.json').write_text(json.dumps(config), encoding='utf-8')
        state_path = plugin_copy / 'state' / 'state.json'
        state_path.parent.mkdir()
        state_path.write_text(json.dumps({
            'version': 1, 'sources': {},
            'requests': {'shared-' + profile: {
                'request_id': 'shared-' + profile, 'status': 'verified',
                'notice_status': 'pending',
            }},
        }), encoding='utf-8')
        name = '_isolated_notice_plugin_' + uuid4().hex
        spec = importlib.util.spec_from_file_location(
            name, plugin_copy / '__init__.py', submodule_search_locations=[str(plugin_copy)])
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        module.MEMORY_STATUS_CONTEXT = contexts[profile]

        async def verified_runtime(_config, host):
            observed_routes[host['profile']] = bound_session_key()
            return host

        module._shared_runtime = verified_runtime
        module._shared_status_for_runtime = lambda *_args: {'status': 'verified'}
        modules[profile], configs[profile] = module, config

    for profile in ('alpha', 'beta'):
        with scoped_session_key(routes[profile]), bind_live_source(sources[profile]):
            modules[profile]._start_shared_monitor(
                configs[profile], {'profile': profile}, 'shared-' + profile)
    deadline = time.monotonic() + 12
    while any(module.SHARED_WORKERS for module in modules.values()) and time.monotonic() < deadline:
        time.sleep(0.02)
    for profile in ('alpha', 'beta'):
        module, config = modules[profile], configs[profile]
        assert not module.SHARED_WORKERS, 'shared notice worker did not finish'
        assert observed_routes[profile] == routes[profile], observed_routes
        assert len(events[profile]) == 2, (profile, events[profile])
        event = events[profile][1]['params']
        assert event['type'] == 'notification.show', event
        assert event['session_id'] == sources[profile].chat_id, event
        assert event['payload']['text'] == '🧠 L1 已写入：公共记忆；全部群成员共享读取已验证。', event
        row = module.get_request(config, 'shared-' + profile)
        assert row['notice_status'] == 'sent', row
        with scoped_session_key(routes[profile]), bind_live_source(sources[profile]):
            assert module._poll_shared_request(config, {'profile': profile}, 'shared-' + profile)
        assert len(events[profile]) == 2, 'persisted shared notice was duplicated'
        for name in list(sys.modules):
            if name == module.__name__ or name.startswith(module.__name__ + '.'):
                del sys.modules[name]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--hermes-root', default='/opt/hermes')
    parser.add_argument('--plugin-dir', default=str(Path(__file__).resolve().parents[2]))
    options = parser.parse_args()
    sys.path.insert(0, options.hermes_root)
    sys.path.insert(0, options.plugin_dir)

    from gateway.config import Platform
    from gateway import run as gateway_run
    from gateway.plugin_messages import bind_live_source
    from gateway.run_plugin_injection import GatewayPluginInjectionMixin
    from gateway.session import SessionSource
    from gateway.session_authorities import SessionAuthorities
    from gateway.session_authority import LiveSession
    from gateway.session_context import bound_session_key, scoped_session_key
    from hermes_cli.plugins_context import PluginContext
    from hermes_cli.plugins_manifest import PluginManifest
    from memory_status import MemoryStatusCoordinator, MemoryStatusNotifier, MemoryStatusStore, TurnObservationContext
    from memory_status_source import MemoryCheckResult

    if gateway_run._gateway_runner_ref() is not None:
        raise RuntimeError('Run this probe in a new Python process, never inside a live gateway')

    class IsolatedRunner(GatewayPluginInjectionMixin):
        """In-memory registry; uses the real profile authorization and event paths."""
        def __init__(self, homes, loop):
            self._gateway_loop = loop
            self._running = True
            self.session_authorities = SessionAuthorities(homes[0], multiplexed=True)
            self.entries = {}
            self.session_store = SimpleNamespace(lookup_by_session_key=self.entries.get)

        def _restored_source(self, entry):
            return entry.origin

    ready = threading.Event()
    loop = asyncio.new_event_loop()

    def run_loop():
        asyncio.set_event_loop(loop)
        ready.set()
        loop.run_forever()
        loop.run_until_complete(loop.shutdown_asyncgens())
        loop.run_until_complete(loop.shutdown_default_executor())
        loop.close()

    loop_worker = threading.Thread(target=run_loop, name='isolated-notice-loop', daemon=True)
    loop_worker.start()
    assert ready.wait(3), 'isolated event loop did not start'
    previous_runner_ref = gateway_run._gateway_runner_ref
    try:
        with tempfile.TemporaryDirectory(prefix='hermes-notice-probe-') as directory:
            homes = [Path(directory) / name for name in ('alpha', 'beta')]
            runner = IsolatedRunner(homes, loop)
            gateway_run._gateway_runner_ref = lambda: runner
            barrier = threading.Barrier(2)
            routes, sources, contexts, coordinators, events = {}, {}, {}, {}, {}
            observed_routes = {}

            class Source:
                def __init__(self, profile):
                    self.profile = profile

                def snapshot_baseline(self, observation):
                    return frozenset()

                def wait_for_terminal(self, observation, baseline, **_kwargs):
                    observed_routes[self.profile] = bound_session_key()
                    barrier.wait(timeout=10)
                    return MemoryCheckResult(status='updated', layer='L1',
                                             new_ids=('isolated-' + self.profile + '-record',))

            for profile, home in zip(('alpha', 'beta'), homes):
                home.mkdir()
                route = 'agent:' + profile + ':local:isolated-notice'
                source = SessionSource(Platform.LOCAL, chat_id='isolated-' + profile, profile=profile)
                live = LiveSession(source, route)
                events[profile] = []
                live.event_stream.observers.add(events[profile].append)
                runner.session_authorities.add(home, SimpleNamespace(sessions={source.chat_id: live}), name=profile)
                runner.entries[route] = SimpleNamespace(origin=source)
                ctx = PluginContext(PluginManifest(name='hermes-group-project-binding'),
                                    SimpleNamespace(home_path=home))
                notifier = MemoryStatusNotifier(ctx.post_message,
                                                capability={'enabled': True, 'editable': True})
                coordinators[profile] = MemoryStatusCoordinator(
                    store=MemoryStatusStore(home / 'status.jsonl'), notifier=notifier,
                    source=Source(profile), deadline_seconds=5,
                )
                routes[profile], sources[profile], contexts[profile] = route, source, ctx

            def observe(profile):
                with scoped_session_key(routes[profile]), bind_live_source(sources[profile]):
                    coordinators[profile].observe(TurnObservationContext(
                        surface='bot_room', room_id='isolated-' + profile, authority_epoch=1,
                        source_event_seq=1, binding_revision='isolated-revision',
                        expected_member_ids=(profile,), scopes={profile: {}},
                    ))

            with ThreadPoolExecutor(2) as executor:
                list(executor.map(observe, ('alpha', 'beta')))
            for coordinator in coordinators.values():
                for worker in list(coordinator._polling.values()):
                    worker.join(12)
                    assert not worker.is_alive(), 'notice worker did not finish'

            for profile in ('alpha', 'beta'):
                assert observed_routes[profile] == routes[profile], (profile, observed_routes)
                assert len(events[profile]) == 1, (profile, 'missing/duplicate notification', events[profile])
                event = events[profile][0]['params']
                assert event['type'] == 'notification.show', event
                assert event['session_id'] == sources[profile].chat_id, event
                assert profile in event['payload']['text'], event
                assert event['payload']['key'].startswith('plugin-message:hermes-group-project-binding:'), event
                rows = coordinators[profile].store.snapshot()
                assert rows[0]['notice_status'] == 'sent', rows

            probe_shared_notices(options.plugin_dir, directory, homes, routes, sources, contexts,
                                 events, scoped_session_key, bind_live_source, bound_session_key)

            # Negative controls call the actual PluginContext.post_message too.
            unbound = []
            worker = threading.Thread(target=lambda: unbound.append(contexts['alpha'].post_message('unbound probe')))
            worker.start()
            worker.join(3)
            assert len(unbound) == 1 and not unbound[0].ok and unbound[0].error == 'no_conversation', unbound
            with scoped_session_key(routes['alpha']), bind_live_source(sources['alpha']):
                wrong_profile = contexts['beta'].post_message('cross profile probe')
            assert not wrong_profile.ok and wrong_profile.error == 'no_conversation', wrong_profile
            assert all(len(rows) == 2 for rows in events.values()), events
            print(json.dumps({
                'host_notice_pipeline': 'passed', 'parallel_profiles': 2,
                'observed_notifications': 4, 'personal_notifications': 2, 'shared_notifications': 2,
                'shared_product_worker': 'passed', 'persisted_shared_notice_deduplication': 'passed',
                'persisted_delivery_states': ['sent', 'sent', 'sent', 'sent'],
                'unbound_thread': 'denied', 'cross_profile': 'denied',
                'external_messages_sent': 0, 'live_gateway_modified': False,
            }))
    finally:
        gateway_run._gateway_runner_ref = previous_runner_ref
        loop.call_soon_threadsafe(loop.stop)
        loop_worker.join(5)
        assert not loop_worker.is_alive(), 'isolated loop did not shut down'


if __name__ == '__main__':
    main()
