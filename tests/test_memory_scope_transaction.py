import asyncio
import importlib.util
import json
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import AsyncMock, patch

from binding import read_room_binding, read_context_binding_notes, replace_context_binding_notes, write_room_binding


def read_context_binding(notes):
    return read_context_binding_notes(notes)


class Host:
    def __init__(self, previous):
        self.state={'room':{'room_id':'room','authority_epoch':1},
                    'context':{'notes':replace_context_binding_notes('', 'Hermes project binding ', previous)}}
        self.events={previous['event_id']:self.state['context']['notes']}
        self.lose_response=False
        self.unreadable=False

    async def rpc(self, method, **params):
        if method=='groups.state':
            if self.unreadable:
                raise TimeoutError('temporary read failure')
            return deepcopy(self.state)
        if len(params['notes'].encode('utf-8')) > 4096:
            raise ValueError('notes must be at most 4096 bytes')
        event=params['event_id']
        if event in self.events and self.events[event] != params['notes']:
            raise ValueError('event_id already exists with different content')
        self.events[event]=params['notes']
        self.state['context']['notes']=params['notes']
        if self.lose_response:
            raise TimeoutError('committed, response lost')


class ScopeTransactionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory=Path(self.tmp.name)
        self.previous={'scope':{'room_id':'room','team_id':'team'},'event_id':'initial','authority_epoch':1}
        self.entry={**self.previous,'scope':{**self.previous['scope'],'new_policy':True},
                    'memory_revision_event_id':'memory-request'}
        self.host=Host(self.previous)
        self.synced=[]
        write_room_binding(self.directory,'room',self.previous)

    async def sync(self, before, after):
        self.synced.append((before,after))

    def test_changed_notes_use_new_revision_and_keep_initial_boundary(self):
        from memory_scope_transaction import save_scope_update
        actual=asyncio.run(save_scope_update(self.host,self.directory,self.host.state,
            self.previous,self.entry,self.sync))
        self.assertEqual(actual,self.entry)
        self.assertEqual(read_context_binding(self.host.state['context']['notes']),self.entry)
        self.assertEqual(actual['event_id'],'initial')
        self.assertIn('memory-request',self.host.events)

    def test_lost_response_reconciles_committed_context_without_rollback(self):
        from memory_scope_transaction import save_scope_update
        self.host.lose_response=True
        actual=asyncio.run(save_scope_update(self.host,self.directory,self.host.state,
            self.previous,self.entry,self.sync))
        self.assertEqual(actual,self.entry)
        self.assertEqual(read_room_binding(self.directory,'room'),self.entry)

    def test_large_record_commits_and_recovers_a_lost_response_under_host_limit(self):
        from memory_scope_transaction import save_scope_update
        from test_context_binding_notes import large_record
        self.entry = {**large_record(), 'memory_revision_event_id': 'memory-request'}
        self.entry['scope']['room_id'] = 'room'
        self.host.lose_response = True
        actual = asyncio.run(save_scope_update(self.host, self.directory, self.host.state,
            self.previous, self.entry, self.sync))
        self.assertEqual(actual, self.entry)
        self.assertLessEqual(len(self.host.state['context']['notes'].encode()), 4096)
        self.assertEqual(read_context_binding(self.host.state['context']['notes']), self.entry)
        self.assertEqual(read_room_binding(self.directory, 'room'), self.entry)

    def test_notes_capacity_failure_preserves_local_record_and_has_no_journal(self):
        from memory_scope_transaction import save_scope_update
        self.host.state['context']['notes'] = replace_context_binding_notes(
            '人' * 1300, 'Hermes project binding ', self.previous)
        self.entry['scope']['padding'] = '0123456789' * 1000
        with self.assertRaisesRegex(ValueError, '4096'):
            asyncio.run(save_scope_update(self.host, self.directory, self.host.state,
                self.previous, self.entry, self.sync))
        self.assertEqual(read_room_binding(self.directory, 'room'), self.previous)
        self.assertIsNone(read_room_binding(self.directory / 'transactions', 'room'))
        self.assertEqual(self.synced, [(self.entry['scope'], self.previous['scope'])])

    def test_notes_capacity_failure_retains_journal_if_asset_rollback_fails(self):
        from memory_scope_transaction import save_scope_update
        self.host.state['context']['notes'] = replace_context_binding_notes(
            '人' * 1300, 'Hermes project binding ', self.previous)

        async def fail_sync(before, after):
            raise RuntimeError('asset rollback unavailable')

        # The old record fits; the new record needs more space than remains.
        self.entry['scope']['padding'] = '0123456789' * 1000
        with self.assertRaisesRegex(ValueError, '4096'):
            replace_context_binding_notes(self.host.state['context']['notes'],
                'Hermes project binding ', self.entry)
        with self.assertRaisesRegex(RuntimeError, 'asset rollback unavailable'):
            asyncio.run(save_scope_update(self.host, self.directory, self.host.state,
                self.previous, self.entry, fail_sync))
        self.assertEqual(read_room_binding(self.directory, 'room'), self.previous)
        self.assertIsNotNone(read_room_binding(self.directory / 'transactions', 'room'))

    def test_host_refusal_is_reported_after_verified_rollback(self):
        from memory_scope_transaction import save_scope_update
        original_rpc = self.host.rpc

        async def refusing_rpc(method, **params):
            if method == 'groups.context':
                raise ValueError('host context refusal detail')
            return await original_rpc(method, **params)

        self.host.rpc = refusing_rpc
        with self.assertRaisesRegex(ValueError, 'not committed: host context refusal detail'):
            asyncio.run(save_scope_update(self.host, self.directory, self.host.state,
                self.previous, self.entry, self.sync))
        self.assertEqual(read_room_binding(self.directory, 'room'), self.previous)
        self.assertIsNone(read_room_binding(self.directory / 'transactions', 'room'))

    def test_unverifiable_outcome_is_recovered_from_fresh_host_state(self):
        from memory_scope_transaction import save_scope_update, recover_scope_update
        self.host.lose_response=True
        self.host.unreadable=True
        with self.assertRaisesRegex(RuntimeError,'reconciliation pending'):
            asyncio.run(save_scope_update(self.host,self.directory,self.host.state,
                self.previous,self.entry,self.sync))
        self.assertEqual(read_room_binding(self.directory,'room'),self.previous)
        self.host.unreadable=False
        recovered=asyncio.run(recover_scope_update(self.host,self.directory,
            asyncio.run(self.host.rpc('groups.state')),self.sync))
        self.assertEqual(read_context_binding(recovered['context']['notes']),self.entry)
        self.assertEqual(read_room_binding(self.directory,'room'),self.entry)
        self.assertEqual(self.synced[-1],(self.previous['scope'],self.entry['scope']))

    def test_recovery_never_overwrites_a_different_project_confirmation(self):
        from memory_scope_transaction import save_scope_update, recover_scope_update
        self.host.unreadable=True
        with self.assertRaises(RuntimeError):
            asyncio.run(save_scope_update(self.host,self.directory,self.host.state,
                self.previous,self.entry,self.sync))
        other={**self.previous,'event_id':'new-confirmation'}
        self.host.state['context']['notes']=replace_context_binding_notes('', 'Hermes project binding ',other)
        self.host.unreadable=False
        with self.assertRaisesRegex(RuntimeError,'room binding changed'):
            asyncio.run(recover_scope_update(self.host,self.directory,self.host.state,self.sync))
        self.assertEqual(read_context_binding(self.host.state['context']['notes']),other)

    def test_new_write_leaves_existing_journal_and_bindings_untouched(self):
        from memory_scope_transaction import save_scope_update
        self.host.unreadable = True
        with self.assertRaisesRegex(RuntimeError, "reconciliation pending"):
            asyncio.run(save_scope_update(self.host, self.directory, deepcopy(self.host.state),
                self.previous, self.entry, self.sync))
        self.host.unreadable = False
        journal_directory = self.directory / "transactions"
        pending = read_room_binding(journal_directory, "room")
        host_before = deepcopy(self.host.state)
        events_before = deepcopy(self.host.events)
        new_task = {
            **self.previous, "event_id": "new-confirmation",
            "scope": {**self.previous["scope"], "task_id": "new-task"},
        }
        with self.assertRaisesRegex(RuntimeError, "reconciliation pending"):
            asyncio.run(save_scope_update(self.host, self.directory, host_before,
                self.previous, new_task, self.sync))
        self.assertEqual(read_room_binding(journal_directory, "room"), pending)
        self.assertEqual(read_room_binding(self.directory, "room"), self.previous)
        self.assertEqual(self.host.state, host_before)
        self.assertEqual(self.host.events, events_before)

    def test_memory_initialization_rejects_scope_changes_before_persisting(self):
        fake_modules = {}
        for name in ("hermes_cli", "tools"):
            package = types.ModuleType(name)
            package.__path__ = []
            fake_modules[name] = package
        for name, symbols in (
            ("hermes_cli.gateway_client", {"connect_gateway": lambda *_a, **_k: None}),
            ("hermes_cli.gateway_runtime", {"discover_gateway_endpoint": lambda *_a, **_k: None}),
            ("hermes_cli.plugin_session", {"session_key": lambda *_a, **_k: None, "session_surface": lambda *_a, **_k: None}),
            ("tools.approval", {"request_tool_approval": lambda *_a, **_k: None}),
        ):
            module = types.ModuleType(name)
            for symbol, value in symbols.items():
                setattr(module, symbol, value)
            fake_modules[name] = module

        plugin_spec = importlib.util.spec_from_file_location(
            "_shared_memory_scope_test_plugin", Path(__file__).resolve().parents[1] / "__init__.py",
        )
        plugin = importlib.util.module_from_spec(plugin_spec)
        with patch.dict(sys.modules, fake_modules):
            sys.modules[plugin_spec.name] = plugin
            try:
                plugin_spec.loader.exec_module(plugin)
            finally:
                sys.modules.pop(plugin_spec.name, None)

        original_scope = {
            "space_id": "space", "room_id": "room", "authority_epoch": 1,
            "team_id": "team", "task_id": "task",
            "roles": {"member": {"agent_id": "agent", "conversation_id": "conversation"}},
            "shared_memory_bindings": [],
            "shared_memory_policy": {"writer_member_id": "member", "policy_version": 1},
        }
        updated_scope = {
            **original_scope,
            "shared_memory_source": {"asset_id": "chat_memory-team-source", "status": "ready"},
        }
        fresh_scope = {
            **original_scope,
            "shared_memory_policy": {"writer_member_id": None, "policy_version": 2},
        }
        record = {"scope": original_scope, "event_id": "confirmation", "authority_epoch": 1}
        state = {"room": {"room_id": "room", "authority_epoch": 1}}

        class Owner:
            async def rpc(self, method, **_params):
                if method != "groups.state":
                    raise AssertionError(f"unexpected RPC {method}")
                return state

        with (
            patch.object(plugin, "_verify_owner_rpc_context"),
            patch.object(plugin, "_memory_record", return_value=record),
            patch.object(plugin, "_fresh_bound_scope", return_value=fresh_scope),
            patch.object(plugin, "save_scope_update", new_callable=AsyncMock) as save_scope,
            patch.object(plugin, "remember_group_scope") as remember_scope,
        ):
            with self.assertRaisesRegex(ValueError, "project memory scope changed"):
                asyncio.run(plugin._save_memory_scope(
                    Owner(), {"ownerHome": "."}, state, record, updated_scope,
                    "owner", "initialize", "owner-session",
                    expected_scope_digest=plugin.proposal_digest(original_scope),
                ))

        save_scope.assert_not_awaited()
        remember_scope.assert_not_called()
