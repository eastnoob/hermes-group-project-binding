import unittest
from binding import preserve_shared_memory_settings


class BindingTests(unittest.TestCase):
    def test_fresh_role_resolution_keeps_public_policy_and_source(self):
        fresh=dict(space_id='s',room_id='r',team_id='t',task_id='k',roles={})
        stored=dict(fresh, shared_memory_policy={'writer_member_id':'admin','policy_version':3},shared_memory_source={'asset_id':'chat_memory-t-agt-source'})
        result=preserve_shared_memory_settings(fresh,stored)
        self.assertEqual(result['shared_memory_policy'],stored['shared_memory_policy'])
        self.assertEqual(result['shared_memory_source'],stored['shared_memory_source'])

    def test_different_task_does_not_inherit_public_source(self):
        stored=dict(space_id='s',room_id='r',team_id='t',task_id='old',shared_memory_source={'asset_id':'old'})
        fresh=dict(stored,task_id='new')
        fresh.pop('shared_memory_source')
        self.assertNotIn('shared_memory_source',preserve_shared_memory_settings(fresh,stored))
