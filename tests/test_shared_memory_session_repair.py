"""Regression boundaries for repairing a frozen canonical group tool selection."""
import asyncio
from copy import deepcopy
import importlib
import json
from pathlib import Path
import tempfile
import sys
import types
import unittest
from unittest.mock import patch


class SessionRepairTests(unittest.TestCase):
    def setUp(self):
        self.module = importlib.import_module('shared_memory_session_repair')
        self.old = {'source': 'bot_room', 'platform': 'bot_room', 'toolsets': ['bot_room', 'memory'],
                    'request_json': '{}', 'config_json': '{}', 'safe_mode': False,
                    'ignore_user_config': False, 'editor_mcp_json': None,
                    'credential_ref': 'credential-ref', 'config_secret_ref': 'private-reference',
                    'model': 'retained-model', 'terminal_json': '{"cwd":"/retained"}'}

    def test_only_shared_toolset_changes_and_input_is_retained(self):
        before = deepcopy(self.old)
        changed, reason = self.module.propose_tool_repair(self.old, {'group_shared_memory'}, {})
        self.assertEqual(reason, 'repairable')
        self.assertEqual(changed['toolsets'], ['bot_room', 'memory', 'group_shared_memory'])
        self.assertEqual({k:v for k,v in changed.items() if k != 'toolsets'},
                         {k:v for k,v in before.items() if k != 'toolsets'})
        self.assertEqual(self.old, before)

    def test_selection_and_isolation_boundaries_deny_repair(self):
        cases = [({'source': 'cli'}, {'group_shared_memory'}, {}, 'not_group_session'),
                 ({'request_json': '{"toolsets":[]}'}, {'group_shared_memory'}, {}, 'session_toolsets_pinned'),
                 ({'safe_mode': True}, {'group_shared_memory'}, {}, 'isolated_session'),
                 ({'ignore_user_config': True}, {'group_shared_memory'}, {}, 'isolated_session'),
                 ({'editor_mcp_json': '{}'}, {'group_shared_memory'}, {}, 'session_toolsets_pinned'),
                 ({}, set(), {}, 'profile_toolset_not_enabled'),
                 ({'config_json': '{"agent":{"disabled_toolsets":["group_shared_memory"]}}'},
                  {'group_shared_memory'}, {}, 'session_toolset_disabled'),
                 ({}, {'group_shared_memory'}, {'agent': {'disabled_toolsets': ['group_shared_memory']}},
                  'profile_toolset_disabled')]
        for fields, allowed, config, expected in cases:
            with self.subTest(expected=expected):
                changed, reason = self.module.propose_tool_repair({**self.old, **fields}, allowed, config)
                self.assertIsNone(changed)
                self.assertEqual(reason, expected)

    def test_existing_toolset_is_idempotent(self):
        old = {**self.old, 'toolsets': self.old['toolsets'] + ['group_shared_memory']}
        self.assertEqual(self.module.propose_tool_repair(old, {'group_shared_memory'}, {}),
                         (None, 'already_enabled'))

    def test_rollback_requires_exact_receipt_and_removes_only_added_toolset(self):
        changed, _ = self.module.propose_tool_repair(self.old, {'group_shared_memory'}, {})
        journal = {'before': self.old, 'after': changed}
        self.assertEqual(self.module.propose_tool_rollback(changed, journal), self.old)
        self.assertIsNone(self.module.propose_tool_rollback(self.old, journal))
        for field in ('model', 'credential_ref', 'config_secret_ref'):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.module.propose_tool_rollback({**changed, field: 'concurrent-change'}, journal)

    def test_rollback_retry_recognizes_credentials_rebound_to_original_policy(self):
        changed, _ = self.module.propose_tool_repair(self.old, {'group_shared_memory'}, {})
        journal = {'before': self.old, 'after': changed}
        rebound_original = {**self.old, 'credential_ref': 'new-key-ref',
                            'config_secret_ref': 'upgraded-bound-ref'}
        self.assertIsNone(self.module.propose_tool_rollback(rebound_original, journal))
        with self.assertRaises(ValueError):
            self.module.propose_tool_rollback({**rebound_original, 'model': 'different'}, journal)

    def test_private_journal_is_exclusive_and_never_returned(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'journal.json'
            value = {'before': self.old, 'after': {**self.old, 'toolsets': ['group_shared_memory']}}
            self.module._write_backup(path, value)
            self.assertEqual(json.loads(path.read_text()), value)
            if __import__('os').name != 'nt':
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.module._write_backup(path, deepcopy(value))
            with self.assertRaises(ValueError):
                self.module._write_backup(path, {**value, 'after': {}})
            self.assertEqual(json.loads(path.read_text()), value)

    def test_native_prepare_rebinds_credentials_without_adding_policy_defaults(self):
        with tempfile.TemporaryDirectory() as directory:
            authority = types.SimpleNamespace(profile_id=directory)
            before = deepcopy(self.old)
            receipt = types.SimpleNamespace(policy=before)
            store = types.SimpleNamespace(
                sessions=types.SimpleNamespace(get=lambda sid: types.SimpleNamespace(runtime_generation=7)),
                bindings=types.SimpleNamespace(receipt=lambda sid: receipt),
                scope=types.SimpleNamespace(profile_dir=Path(directory)))
            modules = {name: types.ModuleType(name) for name in (
                'gateway.session_local', 'gateway.session_persistence',
                'gateway.session_policy', 'gateway.session_policy_refresh')}
            modules['gateway.session_local'].load_profile_config = lambda home: {}
            modules['gateway.session_persistence'].authority_persistence = lambda current: store
            def restore(value):
                return types.SimpleNamespace(**value, coding_posture=False, later_default='must-not-persist')
            modules['gateway.session_policy'].restore_policy = restore
            modules['gateway.session_policy']._resolve_toolsets = lambda *args: {'group_shared_memory'}
            rebound = []
            def rebind(current, sid, old, new, fresh, replaced):
                self.assertEqual(old.config_secret_ref, 'private-reference')
                self.assertEqual(new.toolsets, ['bot_room', 'memory', 'group_shared_memory'])
                rebound.append(sid)
                return types.SimpleNamespace(credential_ref='rebound-key', config_secret_ref='rebound-config')
            modules['gateway.session_policy_refresh']._rebind = rebind
            with patch.dict(sys.modules, modules):
                old, new, generation, reason = self.module._prepare(authority, 'authorized', 'apply')
            self.assertEqual(rebound, ['authorized'])
            self.assertEqual(generation, 7)
            self.assertEqual(new['credential_ref'], 'rebound-key')
            self.assertEqual(new['config_secret_ref'], 'rebound-config')
            self.assertNotIn('later_default', new)
            backup = self.module._read_backup(self.module._backup_path(authority, 'authorized'))
            self.assertEqual(backup['before'], before)
            self.assertEqual(backup['after'], new)
            self.assertEqual(self.module.propose_tool_rollback(new, backup), before)

    def test_rpc_requires_host_authorized_identity_and_rejects_external_authority(self):
        call = self.module.group_shared_memory_session_repair_rpc
        for payload, identity in [({}, None), ({'profile': '/other'}, 'safe'),
                                  ({'session_id': 'other'}, 'safe'),
                                  ({'toolsets': ['terminal']}, 'safe'),
                                  ({'action': 'delete'}, 'safe')]:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                call(payload, session_id=identity)


if __name__ == '__main__':
    unittest.main()
