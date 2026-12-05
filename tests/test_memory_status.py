import contextvars
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from memory_status import (
    MemoryObservationKey, MemoryStatusCoordinator, MemoryStatusNotifier,
    MemoryStatusStore, TurnObservationContext,
)
from memory_status_source import MemoryCheckResult


def context():
    return TurnObservationContext(
        'bot_room', 'room', 1, 4, 'revision', ('alice', 'bob'),
        {'alice': {}, 'bob': {}}, observed_after=100,
    )


class Notices:
    def __init__(self):
        self.calls = []

    def begin(self, *_args):
        return None

    def finalize(self, _context, rows, **_kwargs):
        self.calls.append(tuple(sorted(row['key']['member_id'] for row in rows)))
        return {'status': 'sent'}


class ImmediateCoordinator(MemoryStatusCoordinator):
    def _start_poll(self, ctx, member_id, baseline=None):
        self.complete(self._key(ctx, member_id), MemoryCheckResult(
            status='updated', layer='L1', new_ids=(member_id + '-record',),
        ))


class MemoryStatusTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / 'status.jsonl'

    def test_fast_first_member_waits_for_every_expected_member(self):
        notices = Notices()
        coordinator = ImmediateCoordinator(store=MemoryStatusStore(self.path), notifier=notices)
        coordinator.observe(context())
        self.assertEqual(notices.calls, [('alice', 'bob')])

    def test_existing_partial_group_does_not_finalize_before_missing_member(self):
        notices = Notices()
        store = MemoryStatusStore(self.path)
        coordinator = MemoryStatusCoordinator(store=store, notifier=notices)
        ctx = context()
        alice = coordinator._key(ctx, 'alice')
        store.begin(alice)
        coordinator.observe(ctx)
        coordinator.complete(alice, MemoryCheckResult(status='updated', new_ids=('id',)))
        self.assertEqual(notices.calls, [])

    def test_poller_preserves_calling_session_context(self):
        session = contextvars.ContextVar('test_session', default='')
        session.set('bound-group-session')
        finished = threading.Event()
        observed = []

        class Source:
            def snapshot_baseline(self, _observation):
                return frozenset()

            def wait_for_terminal(self, *_args, **_kwargs):
                observed.append(session.get())
                finished.set()
                return MemoryCheckResult(status='no_change')

        coordinator = MemoryStatusCoordinator(store=MemoryStatusStore(self.path), source=Source())
        coordinator.observe(context())
        self.assertTrue(finished.wait(3))
        for thread in list(coordinator._polling.values()):
            thread.join(3)
        self.assertEqual(observed, ['bound-group-session', 'bound-group-session'])

    def test_independent_store_instances_merge_and_refresh(self):
        first, second = MemoryStatusStore(self.path), MemoryStatusStore(self.path)
        ctx = context()
        alice, bob = (MemoryStatusCoordinator._key(ctx, name) for name in ('alice', 'bob'))
        first.begin(alice)
        second.begin(bob)
        first.transition(alice, 'updated', new_ids=['record'])
        self.assertEqual({r['key']['member_id'] for r in second.snapshot()}, {'alice', 'bob'})
        self.assertEqual(second.get(alice)['status'], 'updated')

    def test_temporarily_unreadable_state_is_never_replaced_by_an_empty_cache(self):
        store = MemoryStatusStore(self.path)
        ctx = context()
        alice, bob = (MemoryStatusCoordinator._key(ctx, name) for name in ('alice', 'bob'))
        store.begin(alice)
        with patch.object(Path, 'read_text', side_effect=PermissionError('temporary sharing violation')):
            with self.assertRaises(PermissionError):
                store.begin(bob)
        self.assertEqual({row['key']['member_id'] for row in store.snapshot()}, {'alice'})

    def test_separate_processes_preserve_all_member_rows(self):
        script = '''import sys,time
from memory_status import MemoryObservationKey,MemoryStatusStore
store=MemoryStatusStore(sys.argv[1])
time.sleep(0.15)
for index in range(12):
 key=MemoryObservationKey('room',1,4,'revision',sys.argv[2]+'-'+str(index))
 store.begin(key)
 store.transition(key,'updated',new_ids=[key.member_id+'-record'])
'''
        children = [subprocess.Popen([sys.executable, '-c', script, str(self.path), str(index)],
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                    for index in range(3)]
        results = [(child, child.communicate(timeout=20)) for child in children]
        for child, (_out, err) in results:
            self.assertEqual(child.returncode, 0, err.decode())
        rows = MemoryStatusStore(self.path).snapshot(limit=100)
        self.assertEqual(len(rows), 36)
        self.assertTrue(all(row['status'] == 'updated' for row in rows))

    def test_two_coordinators_send_only_one_persisted_group_notice(self):
        notices = Notices()
        first = ImmediateCoordinator(store=MemoryStatusStore(self.path), notifier=notices)
        second = ImmediateCoordinator(store=MemoryStatusStore(self.path), notifier=notices)
        first.observe(context())
        second.observe(context())
        for member in context().expected_member_ids:
            second.complete(second._key(context(), member), MemoryCheckResult(
                status='updated', layer='L1', new_ids=(member + '-record',),
            ))
        self.assertEqual(notices.calls, [('alice', 'bob')])

    def test_one_failed_send_does_not_disable_future_group_notices(self):
        calls = []

        class Handle:
            ok = True
            message_id = 'sent-message'

        def post(text):
            calls.append(text)
            if len(calls) == 1:
                raise RuntimeError('temporary transport failure')
            return Handle()

        notifier = MemoryStatusNotifier(post, capability={'enabled': True, 'editable': True})
        rows = [{'key': {'member_id': 'alice'}, 'status': 'updated', 'new_ids': ['record']}]
        notifier.finalize(context(), rows)
        notifier.finalize(context(), rows)
        self.assertEqual(len(calls), 2)

    def test_failed_delivery_is_recorded_separately_from_memory_write(self):
        class Handle:
            ok = False
            error = 'no_conversation'

        notifier = MemoryStatusNotifier(lambda text: Handle(),
                                        capability={'enabled': True, 'editable': True})
        coordinator = ImmediateCoordinator(store=MemoryStatusStore(self.path), notifier=notifier)
        coordinator.observe(context())
        rows = coordinator.store.snapshot()
        self.assertTrue(all(row['status'] == 'updated' for row in rows))
        self.assertTrue(all(row.get('notice_status') == 'failed' for row in rows))
        self.assertTrue(all(row.get('notice_error_code') == 'no_conversation' for row in rows))


if __name__ == '__main__':
    unittest.main()
