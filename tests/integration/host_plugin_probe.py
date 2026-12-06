"""Load this plugin through installed Hermes APIs without a live gateway.

Only source files enter a temporary plugin directory. Its configuration and
profile are synthetic. A socket audit guard proves an unconfirmed group call
is denied before any gateway/Core connection, including Unix socket access.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tempfile
from uuid import uuid4


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--hermes-root', default='/opt/hermes')
    parser.add_argument('--plugin-dir', default=str(Path(__file__).resolve().parents[2]))
    options = parser.parse_args()
    sys.path.insert(0, options.hermes_root)

    from hermes_constants import set_hermes_home_override, reset_hermes_home_override

    socket_attempts = []
    guard = {'active': False}

    def deny_socket(event, arguments):
        if guard['active'] and event == 'socket.connect':
            socket_attempts.append(event)
            raise RuntimeError('isolated probe blocked unexpected connection')

    sys.addaudithook(deny_socket)
    module_name = '_isolated_group_plugin_' + uuid4().hex
    with tempfile.TemporaryDirectory(prefix='hermes-plugin-probe-') as directory:
        root = Path(directory)
        home = root / 'profile'
        home.mkdir()
        plugin_copy = root / 'plugin'
        plugin_copy.mkdir()
        for source in Path(options.plugin_dir).glob('*.py'):
            shutil.copyfile(source, plugin_copy / source.name)
        manifest_source = Path(options.plugin_dir) / 'plugin.yaml'
        if manifest_source.is_file():
            shutil.copyfile(manifest_source, plugin_copy / manifest_source.name)
        (plugin_copy / 'project-options.json').write_text(json.dumps({
            'profile': 'probe', 'ownerHome': str(home), 'rooms': [], 'projects': {},
            'core': 'http://127.0.0.1:1', 'userKey': 'isolated-unused',
            'userId': 'probe', 'spaceId': 'probe',
            'sharedMemoryStateDir': str(root / 'state'),
            'memoryStatus': {'enabled': False, 'groupNoticeEnabled': False},
        }), encoding='utf-8')
        spec = importlib.util.spec_from_file_location(
            module_name, plugin_copy / '__init__.py',
            submodule_search_locations=[str(plugin_copy)],
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        token = set_hermes_home_override(home)
        try:
            # Set the home before model_tools imports/discovers any plugins.
            from gateway import run as gateway_run
            from gateway.session_context import scoped_session_key
            from hermes_cli.plugins import PluginManager, get_plugin_manager
            from hermes_cli.plugins_context import PluginContext
            from hermes_cli.plugins_manifest import PluginManifest
            from hermes_cli.tools_config import _get_platform_tools
            from model_tools import _CallIds, _execute_tool, get_tool_definitions
            from tools.registry import registry
            if gateway_run._gateway_runner_ref() is not None:
                raise RuntimeError('Run this probe in a new Python process, never inside a live gateway')
            spec.loader.exec_module(module)
            manager = get_plugin_manager()
            assert isinstance(manager, PluginManager)
            assert Path(manager.scope_key).resolve() == home.resolve()
            context = PluginContext(PluginManifest(
                name='hermes-group-project-binding', path=str(plugin_copy)), manager)
            module.register(context)
            from hermes_cli.plugin_rpc import plugin_rpc_handler
            profile_rpc = plugin_rpc_handler('plugin.hermes-group-project-binding.group-binding.agent')
            assert callable(profile_rpc), 'Agent profile RPC was not registered'
            expected = {'group_shared_memory_save', 'group_shared_memory_status'}
            assert expected.issubset(manager._plugin_tool_names), manager._plugin_tool_names
            definitions = get_tool_definitions(
                enabled_toolsets=['group_shared_memory'], quiet_mode=True,
                skip_tool_search_assembly=True,
            )
            advertised = {row['function']['name']: row['function'] for row in definitions}
            assert expected.issubset(advertised), sorted(advertised)
            for name, field in (('group_shared_memory_save', 'content'),
                                ('group_shared_memory_status', 'request_id')):
                parameters = advertised[name]['parameters']
                assert set(parameters['properties']) == {field}, parameters
                assert parameters['required'] == [field], parameters
                assert parameters['additionalProperties'] is False, parameters
                entry = registry.get_entry(name, scope=manager.scope_key)
                assert entry is not None and entry.handler is getattr(module, name)

            auto_toolsets = _get_platform_tools({}, 'api_server', include_default_mcp_servers=False)
            assert 'group_shared_memory' in auto_toolsets, sorted(auto_toolsets)
            automatic = get_tool_definitions(
                enabled_toolsets=sorted(auto_toolsets), quiet_mode=True,
                skip_tool_search_assembly=True,
            )
            assert expected.issubset({row['function']['name'] for row in automatic})
            explicitly_disabled = _get_platform_tools({
                'agent': {'disabled_toolsets': ['group_shared_memory']},
            }, 'api_server', include_default_mcp_servers=False)
            assert 'group_shared_memory' not in explicitly_disabled
            known_unselected = _get_platform_tools({
                'platform_toolsets': {'api_server': ['memory']},
                'known_plugin_toolsets': {'api_server': ['group_shared_memory']},
            }, 'api_server', include_default_mcp_servers=False)
            assert 'group_shared_memory' not in known_unselected

            guard['active'] = True
            try:
                with scoped_session_key('agent:probe:bot_room:isolated-plugin'):
                    ids = _CallIds(task_id='isolated-task', session_id='isolated-session',
                                   tool_call_id='isolated-call', turn_id='isolated-turn')
                    output = _execute_tool(
                        'group_shared_memory_save', {'content': 'isolated probe'}, {}, ids,
                        user_task=None, enabled_tools=['group_shared_memory_save'],
                        skip_tool_execution_middleware=True,
                    )
            finally:
                guard['active'] = False
            result = json.loads(output)
            assert result.get('error') == '当前回合没有已确认的群项目身份，请在群内新回合调用', result
            assert not socket_attempts, socket_attempts
            assert not module.SHARED_WORKERS, module.SHARED_WORKERS
            # Exercise real host dispatch and task-local IDs with an isolated
            # admitted room and an in-memory backend; never submit real memory.
            writes=[]
            monitors=[]
            member={'member_id':'fixture-admin','profile':'probe','handle':'probe'}
            scope={'room_id':'fixture-room','space_id':'probe','team_id':'fixture-team',
                'task_id':'fixture-task','authority_epoch':1,
                'roles':{'fixture-admin':dict(member,agent_id='fixture-agent',task_link_id='fixture-link')},
                'shared_memory_policy':{'writer_member_id':'fixture-admin','policy_version':1}}
            state={'room':{'room_id':'fixture-room','authority_epoch':1,'members':[member]}}
            async def fixture_runtime(config,host):
                assert host['profile'] == 'probe' and host['session_id'] == 'isolated-session'
                runtime={**host,'state':state,'member':member,'scope':scope,'binding_confirmed':True}
                runtime['turn_snapshot']=module.capture_turn_snapshot(state,member,scope,runtime)
                return runtime
            def fixture_save(config,writer,content,request_id,*,revalidate):
                revalidate()
                writes.append({'writer':writer['member_id'],'content':content})
                return {'request_id':request_id,'status':'accepted'}
            module._shared_runtime=fixture_runtime
            module.save_shared_content=fixture_save
            module._start_shared_monitor=lambda config,host,request_id:monitors.append(request_id)
            guard['active']=True
            try:
                with scoped_session_key('agent:probe:bot_room:isolated-plugin'):
                    accepted=json.loads(_execute_tool('group_shared_memory_save',{'content':'synthetic public rule'}, {}, ids,
                        user_task=None,enabled_tools=['group_shared_memory_save'],skip_tool_execution_middleware=True))
                    assert accepted['status'] == 'accepted' and accepted['visibility'] == 'team', accepted
                    scope['shared_memory_policy']['writer_member_id']='another-member'
                    other={'member_id':'another-member','profile':'other','handle':'other'}
                    state['room']['members'].append(other)
                    scope['roles']['another-member']=dict(other,agent_id='other-agent',task_link_id='other-link')
                    denied=json.loads(_execute_tool('group_shared_memory_save',{'content':'synthetic denied rule'}, {}, ids,
                        user_task=None,enabled_tools=['group_shared_memory_save'],skip_tool_execution_middleware=True))
                    assert 'only the configured' in denied.get('error',''), denied
                    assert len(writes) == 1, writes
                    scope['shared_memory_policy'].update(mode='all_members',policy_version=2)
                    member_save=json.loads(_execute_tool('group_shared_memory_save',{'content':'synthetic member rule'}, {}, ids,
                        user_task=None,enabled_tools=['group_shared_memory_save'],skip_tool_execution_middleware=True))
                    assert member_save['status'] == 'accepted', member_save
            finally:
                guard['active']=False
            assert writes == [{'writer':'fixture-admin','content':'synthetic public rule'},
                              {'writer':'fixture-admin','content':'synthetic member rule'}], writes
            assert len(monitors) == 2 and not socket_attempts
            print(json.dumps({
                'host_plugin_registration': 'passed',
                'agent_profile_rpc_registered': True,
                'advertised_tools': sorted(expected),
                'new_plugin_api_server_toolset': 'automatically_enabled',
                'explicit_disable_and_known_unselected': 'respected',
                'real_dispatch_missing_group_snapshot': 'denied',
                'real_dispatch_admin_with_in_memory_backend':'accepted',
                'real_dispatch_nonadmin_backend_calls':0,
                'real_dispatch_all_members_with_in_memory_backend':'accepted',
                'socket_connection_attempts': len(socket_attempts),
                'external_messages_sent': 0, 'live_gateway_modified': False,
            }))
        finally:
            reset_hermes_home_override(token)
            for name in list(sys.modules):
                if name == module_name or name.startswith(module_name + '.'):
                    del sys.modules[name]


if __name__ == '__main__':
    main()
