import asyncio
import json
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from binding import read_room_binding, replace_context_binding_notes, write_room_binding


def read_context_binding(notes):
    return next((json.loads(line[len('Hermes project binding '):])
        for line in reversed(notes.splitlines()) if line.startswith('Hermes project binding ')),None)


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
