"""Panel-only L1 timestamps must retain native scope and truthfully report gaps."""
import ast
import asyncio
from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from memory_content_time import enrich_l1_content_times


ASSET_ID = 'chat_memory-team-fixture-agt-source'
ASSET = {'asset_id': ASSET_ID, 'asset_type': 'chat_memory',
         'team_id': 'team-fixture', 'owner_user_id': 'usr-source-owner',
         'visibility': 'team', 'updated_at': '2026-12-06T20:00:00.000Z'}
CONFIG = {'userId': 'usr-current', 'spaceId': 'default'}
LISTED = {'id': ASSET_ID, 'title': 'Shared source', 'team_id': 'team-fixture',
          'updated_at_ms': 1796587200000}
PAGE = {'items': [{'id': 'l1-newest', 'content': 'private record body',
                   'created_at': '2026-12-01T00:00:00.000Z',
                   'updated_at': '2026-12-07T23:32:23.565+01:00'}], 'total': 25}


def deployed_function(name, namespace):
    source = ast.parse((Path(__file__).resolve().parents[1] / '__init__.py').read_text(encoding='utf-8'))
    definition = next(node for node in source.body if isinstance(node, ast.FunctionDef) and node.name == name)
    exec(compile(ast.Module(body=[definition], type_ignores=[]), '__init__.py', 'exec'), namespace)
    return namespace[name]


class ContentTimeTests(unittest.TestCase):
    def read(self, page=PAGE, asset=ASSET, listed=LISTED):
        with patch('memory_assets.post_meta', return_value=deepcopy(asset)) as metadata, \
                patch('memory_content_time.NativeMemoryClient.data', return_value=deepcopy(page)) as data:
            result = enrich_l1_content_times(CONFIG, 'team-fixture', [deepcopy(listed)])
        return result[0]['l1_content_update'], metadata, data

    def test_latest_l1_uses_asset_owner_and_bounded_asset_wide_query(self):
        original = deepcopy(LISTED)
        with patch('memory_assets.post_meta', return_value=deepcopy(ASSET)) as metadata, \
                patch('memory_content_time.NativeMemoryClient.data', return_value=deepcopy(PAGE)) as data:
            result = enrich_l1_content_times(CONFIG, 'team-fixture', [original])
        self.assertEqual(result[0]['l1_content_update'],
                         {'status': 'updated', 'updated_at': '2026-12-07T22:32:23.565Z'})
        metadata.assert_called_once_with(CONFIG, 'asset/get', {'asset_id': ASSET_ID})
        data.assert_called_once_with('atomic/query', {
            'team_id': 'team-fixture', 'agent_id': 'agt-source',
            'user_id': 'usr-source-owner', 'session_id': 'default', 'limit': 1, 'offset': 0})
        self.assertEqual(original, LISTED, 'The shared list must not be mutated')
        self.assertNotIn('private record body', json.dumps(result))
        self.assertNotIn('l1-newest', json.dumps(result))
        self.assertEqual(result[0]['updated_at_ms'], 1796587200000)

    def test_zero_total_is_empty_only_when_records_are_empty(self):
        update, _, _ = self.read({'items': [], 'total': 0})
        self.assertEqual(update, {'status': 'empty'})
        for page in ({'items': [], 'total': 1}, {'items': PAGE['items'], 'total': 0},
                     {'items': PAGE['items'] * 2, 'total': 2},
                     {'items': PAGE['items'], 'total': True},
                     {'items': PAGE['items'], 'total': -1},
                     {'items': None, 'total': 1}, {'items': [None], 'total': 1}):
            with self.subTest(page=page):
                update, _, _ = self.read(page)
                self.assertEqual(update, {'status': 'error'})

    def test_missing_or_invalid_l1_time_never_falls_back_to_asset_or_creation_time(self):
        for timestamp in (None, '', 'unknown', '2026-12-07T22:32:23.565', 1796682743565):
            with self.subTest(timestamp=timestamp):
                record = {**PAGE['items'][0], 'updated_at': timestamp}
                update, _, _ = self.read({'items': [record], 'total': 1})
                self.assertEqual(update, {'status': 'unavailable', 'reason': 'missing_timestamp'})

    def test_legacy_assets_have_no_native_source_and_make_no_data_requests(self):
        with patch('memory_assets.post_meta', side_effect=AssertionError('legacy metadata is unnecessary')), \
                patch('memory_content_time.NativeMemoryClient.data', side_effect=AssertionError('legacy has no native identity')):
            result = enrich_l1_content_times(CONFIG, 'team-fixture', [{'id': 'mem-legacy'}])
        self.assertEqual(result, [{'id': 'mem-legacy', 'l1_content_update': {
            'status': 'unavailable', 'reason': 'no_native_source'}}])

    def test_changed_or_inaccessible_asset_cannot_reach_service_credential_query(self):
        for field, value in [('asset_id', 'different'), ('asset_type', 'skill'),
                             ('team_id', 'team-other'), ('visibility', 'private'),
                             ('owner_user_id', ''), ('owner_user_id', None)]:
            with self.subTest(field=field, value=value):
                update, _, data = self.read(asset={**ASSET, field: value})
                self.assertEqual(update, {'status': 'error'})
                data.assert_not_called()
        for asset_id in ('chat_memory-team-other-agt-source', 'chat_memory-team-fixture-not-an-agent'):
            with self.subTest(asset_id=asset_id):
                update, _, data = self.read(listed={**LISTED, 'id': asset_id})
                self.assertEqual(update, {'status': 'error'})
                data.assert_not_called()

    def test_one_failure_does_not_hide_other_asset_times_or_expose_exception(self):
        second_id = 'chat_memory-team-fixture-agt-second'
        def metadata(config, route, payload):
            if payload['asset_id'] == ASSET_ID:
                raise OSError('Bearer secret must not escape')
            return {**ASSET, 'asset_id': second_id}
        with patch('memory_assets.post_meta', side_effect=metadata), \
                patch('memory_content_time.NativeMemoryClient.data', return_value=deepcopy(PAGE)):
            result = enrich_l1_content_times(CONFIG, 'team-fixture', [LISTED, {'id': second_id}])
        self.assertEqual(result[0]['l1_content_update'], {'status': 'error'})
        self.assertEqual(result[1]['l1_content_update']['status'], 'updated')
        self.assertNotIn('secret', json.dumps(result))
        with patch('memory_assets.post_meta', return_value=deepcopy(ASSET)), \
                patch('memory_content_time.NativeMemoryClient.data', side_effect=ValueError('sensitive error')):
            result = enrich_l1_content_times(CONFIG, 'team-fixture', [LISTED])
        self.assertEqual(result[0]['l1_content_update'], {'status': 'error'})

    def test_only_explicit_panel_action_enriches_memory_list(self):
        calls = []
        async def room_state(config, room_id):
            return {'room': {'room_id': room_id}, 'context': {}}
        namespace = {
            '_command_payload': lambda value: value, 'settings': lambda: CONFIG,
            'MEMORY_MANAGEMENT_ACTIONS': set(), 'asyncio': asyncio, 'json': json,
            'dynamic_room_state': room_state, 'read_room_binding': lambda *args: None,
            'state_dir': lambda config: '.', 'dynamic_memory_assets': lambda *args: [LISTED],
            'enrich_l1_content_times': lambda config, team, assets: calls.append((team, assets)) or
                [{**assets[0], 'l1_content_update': {'status': 'empty'}}],
            'note_trace': lambda *args, **kwargs: None,
        }
        result = json.loads(deployed_function('group_binding_command', namespace)({
            'action': 'memory-assets', 'room_id': 'room', 'team_id': 'team-fixture'}))
        self.assertEqual(result['assets'][0]['l1_content_update'], {'status': 'empty'})
        self.assertEqual(calls, [('team-fixture', [LISTED])])
        runtime_list = deployed_function('dynamic_memory_assets', {
            'list_shared_assets': lambda config, team: [LISTED],
            'enrich_l1_content_times': lambda *args: self.fail('ordinary shared helper queried L1')})
        self.assertEqual(runtime_list({'memoryHub': 'http://localhost:9119'}, 'team-fixture'), [LISTED])


if __name__ == '__main__':
    unittest.main()
