import unittest

from memory_status import MemoryObservationKey
from memory_status_source import (
    CoreGenerationLogMemoryStatusSource, MemoryObservation, ReadOnlyMemoryStatusSource,
)


class SourceTests(unittest.TestCase):
    def observation(self):
        return MemoryObservation(MemoryObservationKey('room', 1, 4, 'revision', 'alice'),
                                 {'team_id': 'team', 'agent_id': 'agent', 'task_id': 'task',
                                  'conversation_id': 'session'}, observed_after=100)

    def test_idle_pipeline_without_scoped_completion_is_still_processing(self):
        def request(_method, path, **_kwargs):
            return {'data': {'l1': {'idle': True}}} if 'pipeline' in path else {'data': {'items': []}}
        source = CoreGenerationLogMemoryStatusSource(request, clock=lambda: 103)
        self.assertEqual(source.poll(self.observation()).status, 'processing')

    def test_delayed_enqueue_eventually_reports_confirmed_write(self):
        now = [103.0]

        def request(_method, path, **_kwargs):
            if path.endswith('/list'):
                items = [{'log_id': 'generation', 'finished_at_ms': 106000}] if now[0] >= 106 else []
                return {'data': {'items': items}}
            if path.endswith('/get'):
                return {'data': {'team_id': 'team', 'agent_id': 'agent', 'task_id': 'task',
                                 'session_id': 'session', 'output_refs': [{'record_id': 'new-record'}]}}
            return {'data': {'l1': {'idle': True}}}

        def advance(seconds):
            now[0] += seconds

        source = CoreGenerationLogMemoryStatusSource(request, clock=lambda: now[0], sleep=advance)
        result = source.wait_for_terminal(self.observation(), frozenset(), deadline=110, interval=1)
        self.assertEqual(result.status, 'updated')
        self.assertEqual(result.new_ids, ('new-record',))

    def test_existing_matching_record_does_not_report_new_write(self):
        observation = self.observation()
        source = ReadOnlyMemoryStatusSource(lambda _obs: {'complete': True, 'items': [{
            'id': 'old-record', 'source_event_seq': 4, **dict(observation.scope),
        }]})
        self.assertEqual(source.poll(observation, frozenset({'old-record'})).status, 'no_change')

    def test_wait_reuses_unrelated_terminal_log_details_but_checks_new_logs(self):
        now = [100.0]
        details = []

        def request(_method, path, **kwargs):
            if path.endswith('/list'):
                items = [{'log_id': 'other', 'finished_at_ms': 101000}]
                if now[0] >= 710:
                    items.append({'log_id': 'ours', 'finished_at_ms': 710000})
                return {'data': {'items': items}}
            log_id = kwargs['params']['log_id']
            details.append(log_id)
            return {'data': {'team_id': 'team', 'agent_id': 'agent' if log_id == 'ours' else 'other-agent',
                             'task_id': 'task', 'session_id': 'session',
                             'output_refs': [{'record_id': log_id + '-record'}]}}

        def advance(seconds):
            now[0] += seconds

        source = CoreGenerationLogMemoryStatusSource(request, clock=lambda: now[0], sleep=advance)
        result = source.wait_for_terminal(self.observation(), frozenset(), deadline=1000, interval=20)
        self.assertEqual(result.status, 'updated')
        self.assertEqual(result.new_ids, ('ours-record',))
        self.assertEqual(details, ['other', 'ours'])


if __name__ == '__main__':
    unittest.main()
