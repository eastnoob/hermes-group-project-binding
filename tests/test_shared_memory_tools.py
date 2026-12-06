import copy
import tempfile
import unittest
import shared_memory_tools
from shared_memory_tools import SAVE_SCHEMA, STATUS_SCHEMA, submit_public_memory, shared_request_status
from shared_memory_access import capture_turn_snapshot


class ToolsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config={'sharedMemoryStateDir':self.tmp.name,'spaceId':'space'}
        member={'member_id':'admin','profile':'alpha','handle':'alpha'}
        scope={'space_id':'space','team_id':'team','task_id':'task','room_id':'room','authority_epoch':1,
               'roles':{'admin':dict(member,agent_id='agt-admin',task_link_id='link')},
               'shared_memory_policy':{'writer_member_id':'admin','policy_version':1}}
        state={'room':{'room_id':'room','authority_epoch':1,'members':[member]}}
        self.runtime=dict(session_id='s',turn_id='t',tool_call_id='c',profile='alpha',binding_confirmed=True,state=state,member=member,scope=scope)
        self.runtime['turn_snapshot']=capture_turn_snapshot(state,member,scope,self.runtime)

    def test_schema_cannot_accept_target_or_identity(self):
        self.assertEqual(set(SAVE_SCHEMA['parameters']['properties']),{'content'})
        self.assertFalse(SAVE_SCHEMA['parameters']['additionalProperties'])
        self.assertEqual(set(STATUS_SCHEMA['parameters']['properties']),{'request_id'})

    def test_administrator_instruction_explains_public_write_and_deferred_tools(self):
        text=shared_memory_tools.shared_memory_instruction(self.runtime['scope'],'admin')
        self.assertIn('你是本群公共记忆管理员',text)
        self.assertIn('group_shared_memory_save',text)
        self.assertIn('tool_search',text)
        self.assertIn('group_shared_memory_status',text)
        self.assertIn('memory',text)
        self.assertIn('verified',text)
        self.assertLess(len(text),800)

    def test_instruction_changes_with_current_group_policy(self):
        scope=copy.deepcopy(self.runtime['scope'])
        scope['roles']['reader']={'profile':'reader','handle':'reader'}
        text=shared_memory_tools.shared_memory_instruction(scope,'reader')
        self.assertNotIn('你是本群公共记忆管理员',text)
        self.assertIn('当前管理员：@alpha',text)
        scope['shared_memory_policy']['writer_member_id']='reader'
        self.assertIn('你是本群公共记忆管理员',
            shared_memory_tools.shared_memory_instruction(scope,'reader'))
        scope.pop('shared_memory_policy')
        self.assertIn('尚未配置',shared_memory_tools.shared_memory_instruction(scope,'reader'))

    def test_disabled_public_source_does_not_advertise_write_permission(self):
        scope=copy.deepcopy(self.runtime['scope'])
        scope['shared_memory_source']={'enabled':False}
        text=shared_memory_tools.shared_memory_instruction(scope,'admin')
        self.assertIn('已停用',text)
        self.assertNotIn('你是本群公共记忆管理员',text)

    def test_nonadmin_never_reaches_backend(self):
        runtime=copy.deepcopy(self.runtime)
        runtime['scope']['shared_memory_policy']['writer_member_id']='other'
        called=[]
        with self.assertRaises(ValueError):
            submit_public_memory(self.config,runtime,'content',save=lambda *a:called.append(a))
        self.assertEqual(called,[])

    def test_accepted_does_not_claim_extraction_or_readability(self):
        called=[]
        def save(*args):
            called.append(args)
            return {'request_id':args[-1],'room_id':'room','identity':{'team_id':'team','task_id':'task'},'status':'accepted'}
        value=submit_public_memory(self.config,self.runtime,'content',save=save)
        self.assertEqual(value['status'],'accepted')
        self.assertNotIn('verified',value['message'])
        self.assertEqual(len(called),1)

    def test_cross_scope_request_status_denied_before_probe(self):
        row={'room_id':'other','space_id':'space','identity':{'team_id':'team','task_id':'task'},'status':'accepted'}
        with self.assertRaises(ValueError):
            shared_request_status(self.config,self.runtime,'request',read=lambda *a:row)

    def test_no_extraction_means_extracting_and_no_allocation(self):
        row={'room_id':'room','space_id':'space','identity':{'team_id':'team','task_id':'task'},'status':'accepted'}
        result=shared_request_status(self.config,self.runtime,'request',read=lambda *a:row,probe=lambda r:[],write=lambda *a,**kw:dict(row,**kw))
        self.assertEqual(result['status'],'extracting')

    def test_restart_resume_includes_pending_and_unsent_verified_requests(self):
        for status in ('accepted','extracting','content_ready','reconciling'):
            self.assertTrue(shared_memory_tools.request_needs_monitor({'status':status}))
        for notice in (None,'failed'):
            self.assertTrue(shared_memory_tools.request_needs_monitor({'status':'verified','notice_status':notice}))
        for notice in ('sent','sending','unknown'):
            self.assertFalse(shared_memory_tools.request_needs_monitor({'status':'verified','notice_status':notice}))
        self.assertFalse(shared_memory_tools.request_needs_monitor({'status':'failed'}))

    def test_successful_verification_clears_previous_pending_error(self):
        row={'room_id':'room','space_id':'space','identity':{'team_id':'team','task_id':'task'},
             'status':'content_ready','record_ids':['record'],'error_code':'shared_read_verification_pending'}
        result=shared_request_status(self.config,self.runtime,'request',read=lambda *a:row,
            write=lambda *a,**kw:dict(row,**kw),activate=lambda *a:None,
            recall=lambda *a:{'admin':{'verified':True,'record_ids':['record']}})
        self.assertEqual(result['status'],'verified')
        self.assertFalse(result.get('error_code'))
