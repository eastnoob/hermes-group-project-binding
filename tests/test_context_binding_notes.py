import base64
from copy import deepcopy
import json
import unittest
import zlib

from binding import replace_context_binding_notes


PREFIX = 'Hermes project binding '


def large_record():
    scope = {
        'room_id': 'room-fixture', 'team_id': 'team-fixture', 'task_id': 'task-fixture',
        'roles': {
            f'member-{i}': {
                'profile': f'literature-researcher-{i}', 'handle': f'researcher-{i}',
                'agent_id': f'agt-{i:032d}', 'task_link_id': f'link-{i:032d}',
                'conversation_id': f'room-fixture-task-fixture-member-{i}',
            } for i in range(4)
        },
        'shared_memory_bindings': [
            {'memory_id': f'mem-{i}', 'purpose': 'project_context', 'priority': 100,
             'enabled': True, 'bound_agent_ids': [f'agt-{j:032d}' for j in range(4)]}
            for i in range(3)
        ],
    }
    return {'scope': scope, 'proposal': {'scope': deepcopy(scope)},
            'shared_memory_bindings': deepcopy(scope['shared_memory_bindings']),
            'event_id': 'initial', 'authority_epoch': 1}


class ContextBindingNotesTests(unittest.TestCase):
    def test_large_binding_fits_host_limit_and_round_trips_without_losing_room_notes(self):
        entry = large_record()
        self.assertGreater(len((PREFIX + json.dumps(entry)).encode()), 4096)
        notes = replace_context_binding_notes('项目资料请存入工作目录', PREFIX, entry)
        self.assertLessEqual(len(notes.encode('utf-8')), 4096)
        from binding import read_context_binding_notes
        self.assertEqual(read_context_binding_notes(notes, PREFIX), entry)
        self.assertEqual(notes.splitlines()[0], '项目资料请存入工作目录')
        self.assertEqual(read_context_binding_notes(
            replace_context_binding_notes(notes, PREFIX, {'scope': {}}), PREFIX), {'scope': {}})

    def test_legacy_plain_record_remains_readable(self):
        from binding import read_context_binding_notes
        entry = {'scope': {'team_id': 'team'}, 'event_id': 'initial'}
        notes = replace_context_binding_notes('Human notes', PREFIX, entry)
        self.assertEqual(json.loads(notes.splitlines()[-1][len(PREFIX):]), entry)
        self.assertEqual(read_context_binding_notes(notes, PREFIX), entry)

    def test_oversized_human_notes_fail_before_any_write(self):
        with self.assertRaisesRegex(ValueError, '4096'):
            replace_context_binding_notes('人' * 1400, PREFIX, large_record())

    def test_invalid_or_oversized_encoded_records_are_rejected(self):
        from binding import read_context_binding_notes
        for value in (
            {'binding_encoding': 'zlib-base64-v2', 'data': 'unknown'},
            {'binding_encoding': 'zlib-base64-v1', 'data': 'invalid!'},
            {'binding_encoding': 'zlib-base64-v1', 'data': base64.b64encode(zlib.compress(b'[]')).decode()},
            {'binding_encoding': 'zlib-base64-v1', 'data': base64.b64encode(zlib.compress(b' ' * 262145)).decode()},
        ):
            with self.subTest(value=value['binding_encoding']):
                with self.assertRaises(ValueError):
                    read_context_binding_notes(PREFIX + json.dumps(value), PREFIX)
