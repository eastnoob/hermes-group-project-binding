"""Generic native guidance through real profile edits and fake native I/O."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import importlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

import agent_profiles
import core_metadata


START = '<!-- hermes-shared-memory-guidance:v1 -->'
END = '<!-- /hermes-shared-memory-guidance -->'


class ManagedPromptTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('shared_memory_guidance'),
                             'native shared-memory guidance is not implemented')
        self.guidance = importlib.import_module('shared_memory_guidance')

    def test_appends_bounded_generic_instructions_preserving_user_text(self):
        original = '  User persona\nKeep these instructions.\n  '
        prompt = self.guidance.managed_prompt(original)
        self.assertTrue(prompt.startswith(original))
        self.assertEqual(prompt.count(START), 1)
        self.assertEqual(prompt.count(END), 1)
        self.assertIn('group_shared_memory_save', prompt)
        self.assertIn('tool_search', prompt)
        self.assertIn('group_shared_memory_status', prompt)
        self.assertLessEqual(len(self.guidance.MANAGED_GUIDANCE.encode('utf-8')), 768)

    def test_replaces_only_one_versioned_block_and_is_idempotent(self):
        before, after = 'Persona\n \n', '\n\nAdditional user rules  '
        original = before + START + '\nOld generic rules\n' + END + after
        replacement = self.guidance.managed_prompt(original)
        self.assertEqual(replacement, before + self.guidance.MANAGED_GUIDANCE + after)
        self.assertEqual(self.guidance.managed_prompt(replacement), replacement)

    def test_empty_prompt_has_one_block_without_extra_user_text(self):
        self.assertEqual(self.guidance.managed_prompt(''), self.guidance.MANAGED_GUIDANCE)

    def test_malformed_duplicate_nested_or_unknown_markers_refuse_replacement(self):
        examples = [START, END, END + START, START + 'missing end',
                    START + END + START + END, START + START + END + END,
                    '<!-- hermes-shared-memory-guidance:v2 -->x' + END,
                    '<!-- hermes-shared-memory-guidance:v1 -- >x' + END,
                    START + 'x<!-- /hermes-shared-memory-guidance -- >']
        for prompt in examples:
            with self.subTest(prompt=prompt), self.assertRaises(ValueError):
                self.guidance.managed_prompt(prompt)


class GuidanceSyncTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('shared_memory_guidance'),
                             'native shared-memory guidance is not implemented')
        self.guidance = importlib.import_module('shared_memory_guidance')
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.bindings = self.root / 'bindings'
        self.bindings.mkdir()
        self.config = {'userId': 'native-owner', 'spaceId': 'space-secret',
                       'sharedMemoryStateDir': str(self.root / 'shared-state')}
        self.room = {'room_id': 'room-secret', 'members': [
            {'member_id': 'admin-secret'}, {'member_id': 'member-secret'},
            {'member_id': 'duplicate-secret'}]}
        self.scope = {'space_id': 'space-secret', 'team_id': 'team-secret',
                      'task_id': 'task-secret', 'room_id': 'room-secret',
                      'shared_memory_policy': {'writer_member_id': 'admin-secret',
                                               'mode': 'all_members', 'policy_version': 9},
                      'roles': {
                          'admin-secret': {'agent_id': 'agent-a', 'task_link_id': 'link-a',
                                           'conversation_id': 'conversation-a'},
                          'member-secret': {'agent_id': 'agent-b', 'task_link_id': 'link-b',
                                            'conversation_id': 'conversation-b'}}}
        self.agents = {
            key: {'agent_id': key, 'team_id': 'team-secret', 'owner_user_id': 'native-owner',
                  'status': 'active', 'name': 'Native ' + key, 'description': 'User description',
                  'prompt': '  User persona ' + key + '\n', 'visibility': 'private'}
            for key in ['agent-a', 'agent-b']}
        self.links = [{'id': 'link-a', 'task_id': 'task-secret', 'agent_id': 'agent-a', 'status': 'active'},
                      {'id': 'link-b', 'task_id': 'task-secret', 'agent_id': 'agent-b', 'status': 'active'}]
        self.updates = []
        self.refreshed = []
        self.refresh_result = {}
        self.before_native_update = None
        self.enterContext(patch.object(agent_profiles, 'get_agent', self.get_native))
        self.enterContext(patch.object(agent_profiles, 'list_task_agents', lambda *a: deepcopy(self.links)))
        self.enterContext(patch.object(agent_profiles, 'update_agent', self.update_native))
        self.enterContext(patch.object(agent_profiles, 'refresh_native_session', self.refresh_native))
        self.write_binding()

    def write_binding(self):
        (self.bindings / 'room.json').write_text(json.dumps({'scope': self.scope}), encoding='utf-8')

    def get_native(self, config, agent_id):
        return deepcopy(self.agents[agent_id])

    def update_native(self, config, agent_id, fields):
        if self.before_native_update:
            self.before_native_update(config, agent_id, fields)
        self.updates.append((agent_id, deepcopy(fields)))
        self.agents[agent_id].update(fields)
        return deepcopy(self.agents[agent_id])

    def refresh_native(self, config, conversation_id):
        self.refreshed.append(conversation_id)
        return self.refresh_result.get(conversation_id, 'refreshed')

    def sync(self, request='owner-request', scope=None, room=None):
        return self.guidance.sync_group_guidance(self.config, room or self.room,
                                                scope or self.scope, request, self.bindings)

    def only_a(self):
        self.scope['roles'].pop('member-secret')
        self.write_binding()

    def test_saves_each_agent_preserving_native_fields_and_excluding_group_policy(self):
        original = deepcopy(self.agents)
        result = self.sync()
        self.assertEqual(result['status'], 'complete')
        self.assertEqual({key: value['status'] for key, value in result['agents'].items()},
                         {'agent-a': 'saved', 'agent-b': 'saved'})
        self.assertEqual(set(self.refreshed), {'conversation-a', 'conversation-b'})
        for agent_id, agent in self.agents.items():
            with self.subTest(agent_id=agent_id):
                self.assertEqual(agent['name'], original[agent_id]['name'])
                self.assertEqual(agent['description'], original[agent_id]['description'])
                self.assertEqual(agent['visibility'], 'private')
                self.assertTrue(agent['prompt'].startswith(original[agent_id]['prompt']))
                for private in ['room-secret', 'task-secret', 'team-secret', 'admin-secret',
                                'member-secret', 'all_members', 'policy_version']:
                    self.assertNotIn(private, agent['prompt'])
        receipts = list((self.bindings / 'agent-edits').glob('*.json'))
        self.assertEqual(len(receipts), 2)
        self.assertEqual({json.loads(path.read_text())['status'] for path in receipts}, {'complete'})

    def test_two_rooms_share_the_same_generic_block_without_policy_leakage(self):
        self.only_a()
        first = self.sync()
        other_scope = deepcopy(self.scope)
        other_scope.update(room_id='other-room', task_id='other-task')
        other_scope['shared_memory_policy'] = {'writer_member_id': 'other-admin', 'mode': 'admin_only'}
        other_scope['roles'] = {'other-admin': {'agent_id': 'agent-a', 'task_link_id': 'other-link',
                                               'conversation_id': 'other-conversation'}}
        self.links.append({'id': 'other-link', 'task_id': 'other-task', 'agent_id': 'agent-a', 'status': 'active'})
        other_room = {'room_id': 'other-room', 'members': [{'member_id': 'other-admin'}]}
        second = self.sync('another-request', other_scope, other_room)
        self.assertEqual(first['agents']['agent-a']['status'], 'saved')
        self.assertEqual(second['agents']['agent-a']['status'], 'unchanged')
        self.assertEqual(len(self.updates), 1)
        self.assertNotIn('other-admin', self.agents['agent-a']['prompt'])

    def test_duplicate_bound_agents_update_and_refresh_once(self):
        self.scope['roles']['duplicate-secret'] = {**self.scope['roles']['admin-secret'],
                                                   'conversation_id': 'duplicate-conversation'}
        self.write_binding()
        result = self.sync()
        self.assertEqual(set(result['agents']), {'agent-a', 'agent-b'})
        self.assertEqual([key for key, fields in self.updates].count('agent-a'), 1)
        self.assertEqual(sorted(self.refreshed), ['conversation-a', 'conversation-b', 'duplicate-conversation'])

    def test_non_native_owner_is_partial_and_does_not_block_other_agents(self):
        self.agents['agent-a']['owner_user_id'] = 'another-owner'
        result = self.sync()
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['agents']['agent-a']['status'], 'failed')
        self.assertTrue(result['agents']['agent-a']['error_code'])
        self.assertEqual(result['agents']['agent-b']['status'], 'saved')
        self.assertEqual([key for key, fields in self.updates], ['agent-b'])
        self.assertEqual(self.refreshed, ['conversation-b'])

    def test_malformed_prompt_is_failed_without_overwriting_user_text(self):
        original = 'User rules\n' + START + '\nUnfinished'
        self.agents['agent-a']['prompt'] = original
        result = self.sync()
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['agents']['agent-a']['status'], 'failed')
        self.assertEqual(self.agents['agent-a']['prompt'], original)
        self.assertEqual([key for key, fields in self.updates], ['agent-b'])

    def test_current_task_link_must_still_point_to_bound_agent(self):
        self.links[0]['agent_id'] = 'agent-b'
        result = self.sync()
        self.assertEqual(result['agents']['agent-a']['status'], 'failed')
        self.assertEqual([key for key, fields in self.updates], ['agent-b'])

    def test_unchanged_block_skips_native_write_but_retries_refresh(self):
        self.only_a()
        self.refresh_result['conversation-a'] = 'failed'
        first = self.sync()
        self.assertEqual(first['status'], 'partial')
        self.assertEqual(first['agents']['agent-a']['status'], 'saved')
        self.assertEqual(first['agents']['agent-a']['refresh']['status'], 'pending')
        self.refresh_result.clear()
        self.refreshed.clear()
        second = self.sync()
        self.assertEqual(second['status'], 'complete')
        self.assertEqual(second['agents']['agent-a']['status'], 'unchanged')
        self.assertEqual(self.refreshed, ['conversation-a'])
        self.assertEqual(len(self.updates), 1)

    def test_retry_preserves_later_user_edits_when_generic_block_is_already_current(self):
        self.only_a()
        self.sync()
        self.agents['agent-a']['name'] = 'Later user name'
        self.agents['agent-a']['description'] = 'Later user description'
        self.agents['agent-a']['prompt'] += '\nLater user prompt rules'
        original = deepcopy(self.agents['agent-a'])
        result = self.sync()
        self.assertEqual(result['status'], 'complete')
        self.assertEqual(result['agents']['agent-a']['status'], 'unchanged')
        self.assertEqual(self.agents['agent-a'], original)
        self.assertEqual(len(self.updates), 1)

    def test_native_name_requiring_normalization_is_not_silently_changed(self):
        self.only_a()
        self.agents['agent-a']['name'] = '  Native user name  '
        result = self.sync()
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['agents']['agent-a']['status'], 'failed')
        self.assertEqual(self.agents['agent-a']['name'], '  Native user name  ')
        self.assertEqual(self.updates, [])

    def test_refresh_exception_keeps_saved_metadata_and_reports_partial(self):
        self.only_a()
        with patch.object(self.guidance, 'refresh_profile_sessions', side_effect=OSError('unavailable')):
            result = self.sync()
        outcome = result['agents']['agent-a']
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(outcome['status'], 'saved')
        self.assertEqual(outcome['refresh']['status'], 'pending')
        self.assertEqual(len(self.updates), 1)
        self.assertIn(START, self.agents['agent-a']['prompt'])

    def test_no_sessions_is_complete_without_claiming_cache_refreshed(self):
        self.only_a()
        (self.bindings / 'room.json').unlink()
        result = self.sync()
        self.assertEqual(result['status'], 'complete')
        self.assertEqual(result['agents']['agent-a']['refresh']['status'], 'no_sessions')

    def test_lost_update_response_is_reconciled_without_duplicate_native_write(self):
        self.only_a()
        def lost_response(config, agent_id, fields):
            self.update_native(config, agent_id, fields)
            raise core_metadata.MetadataError('response lost')
        with patch.object(agent_profiles, 'update_agent', lost_response):
            first = self.sync()
        second = self.sync()
        self.assertEqual(first['agents']['agent-a']['status'], 'saved')
        self.assertEqual(second['agents']['agent-a']['status'], 'unchanged')
        self.assertEqual(len(self.updates), 1)

    def test_unknown_write_receipt_prevents_blind_retry(self):
        self.only_a()
        with patch.object(agent_profiles, 'update_agent', side_effect=core_metadata.MetadataError('timeout')) as native:
            first = self.sync()
            second = self.sync()
        self.assertEqual(first['agents']['agent-a']['status'], 'failed')
        self.assertEqual(second['agents']['agent-a']['status'], 'failed')
        self.assertEqual(native.call_count, 1)
        self.assertEqual(self.refreshed, [])
        receipts = list((self.bindings / 'agent-edits').glob('*.json'))
        self.assertEqual(len(receipts), 1)
        self.assertEqual(json.loads(receipts[0].read_text())['status'], 'pending')

    def test_unknown_write_later_visible_reconciles_existing_receipt_without_resend(self):
        self.only_a()
        delayed = {}
        def timeout(config, agent_id, fields):
            delayed.update(fields)
            raise core_metadata.MetadataError('timeout')
        with patch.object(agent_profiles, 'update_agent', timeout):
            first = self.sync()
        self.assertEqual(first['agents']['agent-a']['status'], 'failed')
        self.agents['agent-a'].update(delayed)
        second = self.sync()
        self.assertEqual(second['status'], 'complete')
        self.assertEqual(second['agents']['agent-a']['status'], 'unchanged')
        receipts = list((self.bindings / 'agent-edits').glob('*.json'))
        self.assertEqual(json.loads(receipts[0].read_text())['status'], 'complete')
        self.assertEqual(self.updates, [])

    def test_new_owner_request_id_cannot_blindly_retry_unknown_native_update(self):
        self.only_a()
        attempts=[]
        def lost(config,agent_id,fields):
            attempts.append(deepcopy(fields))
            raise core_metadata.MetadataError('timeout before visible outcome')
        with patch.object(agent_profiles,'update_agent',lost):
            self.assertEqual(self.sync('first-owner-click')['status'],'partial')
            self.assertEqual(self.sync('new-owner-click')['status'],'partial')
        self.assertEqual(len(attempts),1)

    def test_fresh_owner_scope_is_revalidated_before_agent_native_io(self):
        def stale():
            raise ValueError('scope changed')
        result=self.guidance.sync_group_guidance(self.config,self.room,self.scope,
            'owner-request',self.bindings,revalidate=stale)
        self.assertEqual(result['status'],'partial')
        self.assertEqual(self.updates,[])

    def test_replayed_request_cannot_restore_guidance_over_a_later_user_edit(self):
        self.only_a()
        self.sync()
        self.agents['agent-a']['prompt'] = 'A later user edit'
        second = self.sync()
        self.assertEqual(second['status'], 'partial')
        self.assertEqual(second['agents']['agent-a']['status'], 'failed')
        self.assertEqual(self.agents['agent-a']['prompt'], 'A later user edit')
        self.assertEqual(len(self.updates), 1)

    def test_rejected_old_request_does_not_block_a_fresh_explicit_sync(self):
        self.only_a()
        self.assertEqual(self.sync()['status'], 'complete')
        self.agents['agent-a']['prompt'] = 'A later user edit'
        self.assertEqual(self.sync()['status'], 'partial')
        self.assertEqual(self.agents['agent-a']['prompt'], 'A later user edit')
        result = self.sync('fresh-owner-request')
        self.assertEqual(result['status'], 'complete')
        self.assertEqual(result['agents']['agent-a']['status'], 'saved')
        self.assertTrue(self.agents['agent-a']['prompt'].startswith('A later user edit'))
        self.assertEqual(len(self.updates), 2)

    def test_native_change_between_read_and_save_is_not_overwritten(self):
        self.only_a()
        reads = 0
        def changed_native(config, agent_id):
            nonlocal reads
            reads += 1
            if reads == 2:
                self.agents[agent_id]['description'] = 'External edit'
            return deepcopy(self.agents[agent_id])
        with patch.object(agent_profiles, 'get_agent', changed_native):
            result = self.sync()
        self.assertEqual(result['agents']['agent-a']['status'], 'failed')
        self.assertEqual(self.agents['agent-a']['description'], 'External edit')
        self.assertEqual(self.updates, [])

    def test_agent_lock_covers_native_read_write_and_cache_refresh(self):
        self.only_a()
        lock = threading.Lock()
        entered = threading.Event()
        release = threading.Event()
        second_started = threading.Event()
        reads = []
        def read(config, agent_id):
            self.assertTrue(lock.locked(), 'native read escaped the Agent lock')
            reads.append(agent_id)
            return deepcopy(self.agents[agent_id])
        def update(config, agent_id, fields):
            self.assertTrue(lock.locked(), 'native write escaped the Agent lock')
            return self.update_native(config, agent_id, fields)
        def refresh(config, agent_id, bindings_dir):
            self.assertTrue(lock.locked(), 'cache refresh escaped the Agent lock')
            if not entered.is_set():
                entered.set()
                if not release.wait(3):
                    raise RuntimeError('test refresh was not released')
            return {'status': 'refreshed', 'total': 1, 'refreshed': 1, 'missing': 0, 'failed': 0}
        def second():
            second_started.set()
            return self.sync('second-request')
        with patch.object(self.guidance, 'agent_profile_lock', lambda *a: lock), \
                patch.object(agent_profiles, 'get_agent', read), \
                patch.object(agent_profiles, 'update_agent', update), \
                patch.object(self.guidance, 'refresh_profile_sessions', refresh), \
                ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.sync)
            self.assertTrue(entered.wait(3))
            reads_at_refresh = len(reads)
            later = pool.submit(second)
            try:
                self.assertTrue(second_started.wait(3))
                self.assertFalse(later.done(), 'a later sync bypassed the held Agent lock')
                self.assertEqual(len(reads), reads_at_refresh)
            finally:
                release.set()
            self.assertEqual(first.result(timeout=3)['status'], 'complete')
            self.assertEqual(later.result(timeout=3)['status'], 'complete')
        self.assertEqual(len(self.updates), 1)


if __name__ == '__main__':
    unittest.main()
