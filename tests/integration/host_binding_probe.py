"""Exercise plugin binding revisions against Hermes' real room store.

Run in a separate process with the installed Hermes Python:
    python -B tests/integration/host_binding_probe.py --hermes-root /opt/hermes

Only disposable host and plugin state is used. The RPC transport and Core role
lookup are substituted, but room reads, context writes and event IDs use the
installed Hermes implementation.
"""

import argparse
import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
import importlib.util
import inspect
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4


def load_plugin(plugin_dir):
    name = "_shared_memory_binding_probe_" + uuid4().hex
    spec = importlib.util.spec_from_file_location(
        name, plugin_dir / "__init__.py", submodule_search_locations=[str(plugin_dir)]
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--hermes-root", default="/opt/hermes")
    parser.add_argument("--plugin-dir", type=Path, default=Path(__file__).resolve().parents[2])
    args = parser.parse_args()
    sys.path.insert(0, args.hermes_root)

    from gateway import hosted_room_context, hosted_rooms
    from hermes_constants import reset_hermes_home_override, set_hermes_home_override

    class BindingProbe(unittest.TestCase):
        def setUp(self):
            work = Path(self.enterContext(TemporaryDirectory(prefix="hermes-binding-probe-")))
            home = work / "home"
            home.mkdir()
            token = set_hermes_home_override(home)
            self.addCleanup(reset_hermes_home_override, token)
            self.plugin = load_plugin(args.plugin_dir)
            self.addCleanup(sys.modules.pop, self.plugin.__name__, None)
            self.config = {"ownerHome": str(home), "spaceId": "probe-space"}
            self.db = work / "state.db"
            self.room_store = self.db
            self.placement = {}
            if "placement" in inspect.signature(hosted_rooms.create_room).parameters:
                from persistence_assembly import open_persistence, profile_scope
                self.room_store = open_persistence(profile_scope(home=home))
                self.addCleanup(self.room_store.close)
                self.placement = {"placement": "profile"}
            self.room_id = "shared-memory-binding-probe"
            self.member_id = "member-build"
            self.owner_subject = "probe-owner"
            self.session_id = "probe-owner-session"
            self.room_call(hosted_rooms.create_room,
                room_id=self.room_id, name="Binding probe",
                members=[{"member_id": self.member_id, "profile": "build", "handle": "build"}],
                authority_gateway_id=hosted_rooms.local_authority_gateway_id(),
            )
            self.scope = {
                "space_id": "probe-space", "room_id": self.room_id, "authority_epoch": 1,
                "team_id": "probe-team", "task_id": "probe-task", "shared_memory_bindings": [],
                "roles": {self.member_id: {
                    "profile": "build", "handle": "build", "agent_id": "probe-agent",
                    "conversation_id": "probe-conversation", "task_link_id": "probe-role",
                }},
            }
            self.confirmation_id = "probe-confirmation"
            self.record = {
                "project": "probe-task", "event_id": self.confirmation_id,
                "owner_subject": self.owner_subject, "scope": deepcopy(self.scope),
                "proposal": self.plugin.build_role_proposal(self.scope),
            }
            self.plugin.write_room_binding(self.plugin.state_dir(self.config), self.room_id, self.record)
            self.room_call(hosted_room_context.set_room_context,
                room_id=self.room_id, event_id=self.confirmation_id, purpose="Binding probe",
                notes=self.plugin.replace_context_binding_notes("Unrelated notes", self.plugin.PREFIX, self.record),
            )

            @asynccontextmanager
            async def attached(_home):
                yield self

            self.plugin.attached = attached
            self.plugin.settings = lambda: dict(self.config)
            self.plugin._host_owner_subject = lambda: self.owner_subject
            self.plugin._fresh_bound_scope = lambda config, state, record: deepcopy(record["scope"])

        def room_call(self, function, **params):
            return function(self.room_store, **self.placement, **params)

        def state(self):
            return {
                "room": self.room_call(hosted_rooms.room_state, room_id=self.room_id),
                "context": self.room_call(hosted_room_context.room_context, room_id=self.room_id),
            }

        async def rpc(self, method, *, _timeout, **params):
            self.assertEqual(params["room_id"], self.room_id)
            if method == "groups.state":
                return self.state()
            if method == "groups.context":
                return self.room_call(hosted_room_context.set_room_context, **params)
            self.fail(f"Unexpected RPC {method}")

        def assert_scope_committed(self):
            state = self.state()
            notes = state["context"]["notes"]
            self.assertIn("Unrelated notes", notes)
            actual = self.plugin.read_room_binding(self.plugin.state_dir(self.config), self.room_id)
            self.assertEqual(actual, self.plugin.read_context_binding(notes))
            self.assertEqual(actual["event_id"], self.confirmation_id)
            events = self.room_call(hosted_rooms.read_events, room_id=self.room_id)["events"]
            context_events = [event for event in events if event["kind"] == "room.context_set"]
            self.assertEqual(len(context_events), 2)
            self.assertEqual(context_events[0]["event_id"], self.confirmation_id)
            self.assertNotEqual(context_events[1]["event_id"], self.confirmation_id)
            return actual["scope"]

        def test_owner_rpc_configures_admin_on_native_state_shape(self):
            state = self.state()
            self.assertNotIn("owner_subject", state["room"])
            self.assertNotIn("authenticated_sessions", state)
            result = self.plugin.group_binding_memory_rpc({
                "room_id": self.room_id, "action": "configure-shared-memory-admin",
                "member_id": self.member_id, "request_id": "probe-configure-admin",
                "expected_scope_digest": self.plugin.proposal_digest(self.scope),
            }, session_id=self.session_id)
            expected_policy = {"writer_member_id": self.member_id, "policy_version": 1}
            self.assertEqual(result["scope"]["shared_memory_policy"], expected_policy)
            self.assertEqual(self.assert_scope_committed()["shared_memory_policy"], expected_policy)

        def test_owner_rpc_edits_existing_native_profile_without_rebinding(self):
            self.config['userId']='probe-owner'
            self.plugin.dynamic_catalog=lambda _config:[{
                'team':{'team_id':'probe-team','status':'active'},
                'tasks':[{'task_id':'probe-task','team_id':'probe-team','status':'running'}],
            }]
            profile_module=importlib.import_module(self.plugin.__name__+'.agent_profiles')
            agent={'agent_id':'probe-agent','team_id':'probe-team','owner_user_id':'probe-owner',
                'status':'active','visibility':'private','name':'Old','description':'Before','prompt':'Before prompt'}
            profile_module.list_task_agents=lambda *a:[{'id':'probe-role','task_id':'probe-task','agent_id':'probe-agent','status':'active'}]
            profile_module.get_agent=lambda *a:deepcopy(agent)
            def update(_config,agent_id,fields):
                self.assertEqual(agent_id,'probe-agent')
                agent.update(fields)
                return deepcopy(agent)
            profile_module.update_agent=update
            target={'room_id':self.room_id,'team_id':'probe-team','task_id':'probe-task',
                'member_id':self.member_id,'task_link_id':'probe-role'}
            before=self.state()
            view=self.plugin.group_binding_agent_rpc({**target,'action':'get'},session_id=self.session_id)
            result=self.plugin.group_binding_agent_rpc({**target,'action':'update','request_id':'probe-edit',
                'expected_digest':view['profile_digest'],'fields':{'name':'Updated','description':'','prompt':'New administrator duties'}},session_id=self.session_id)
            self.assertEqual(result['save_status'],'saved')
            self.assertEqual(result['agent']['prompt'],'New administrator duties')
            self.assertEqual(agent['visibility'],'private')
            self.assertEqual(self.state(),before)
            self.assertEqual(result['refresh']['status'],'pending')

        def test_activation_writes_a_distinct_native_context_event(self):
            activated = deepcopy(self.scope)
            asset_id = "chat_memory-probe-team-probe-source"
            activated["shared_memory_source"] = {
                "key": "probe-key", "agent_id": "probe-source", "asset_id": asset_id, "status": "ready",
            }
            activated["shared_memory_bindings"] = [{
                "memory_id": asset_id, "purpose": "project_context", "priority": 100,
                "enabled": True, "bound_agent_ids": ["probe-agent"],
            }]
            asyncio.run(self.plugin._persist_shared_scope(
                self.config, {"scope": self.scope}, activated, "probe-activate-source",
            ))
            self.assertEqual(self.assert_scope_committed(), activated)

        def test_same_task_confirmation_and_return_restore_public_settings(self):
            policy={'writer_member_id':self.member_id,'policy_version':3}
            old=deepcopy(self.record)
            old['scope']['shared_memory_policy']=policy
            asyncio.run(self.plugin._save_memory_scope(self,self.config,self.state(),
                self.record,old['scope'],self.owner_subject,'setup-policy'))
            async def no_assets(*args):
                return args[-1]
            self.plugin.sync_shared_memory_bindings=no_assets
            async def confirm(scope,nonce):
                return await self.plugin._persist_scope_binding(self,self.config,self.state(),
                    self.room_id,scope['task_id'],deepcopy(scope),self.plugin.build_role_proposal(scope),nonce,
                    owner_subject=self.owner_subject)
            asyncio.run(confirm(self.scope,'same-task'))
            actual=self.plugin.read_room_binding(self.plugin.state_dir(self.config),self.room_id)
            self.assertEqual(actual['scope']['shared_memory_policy'],policy)
            other={**deepcopy(self.scope),'task_id':'other-task'}
            asyncio.run(confirm(other,'switch-other'))
            actual=self.plugin.read_room_binding(self.plugin.state_dir(self.config),self.room_id)
            self.assertNotIn('shared_memory_policy',actual['scope'])
            asyncio.run(confirm(self.scope,'return-original'))
            actual=self.plugin.read_room_binding(self.plugin.state_dir(self.config),self.room_id)
            self.assertEqual(actual['scope']['shared_memory_policy'],policy)
            self.assertEqual(actual,self.plugin.read_context_binding(self.state()['context']['notes']))

        def test_direct_submit_recovers_committed_revision_before_switching_task(self):
            revised = deepcopy(self.scope)
            revised["shared_memory_policy"] = {"writer_member_id": self.member_id, "policy_version": 1}
            original_rpc = self.rpc
            drop_confirmation_read = False

            async def rpc_with_read_loss(method, **params):
                nonlocal drop_confirmation_read
                if method == "groups.state" and drop_confirmation_read:
                    drop_confirmation_read = False
                    raise TimeoutError("confirmation read failed after host commit")
                result = await original_rpc(method, **params)
                if method == "groups.context" and params["event_id"] == "memory-lost-read":
                    drop_confirmation_read = True
                return result

            self.rpc = rpc_with_read_loss
            directory = self.plugin.state_dir(self.config)
            with self.assertRaisesRegex(RuntimeError, "reconciliation pending"):
                asyncio.run(self.plugin._save_memory_scope(
                    self, self.config, self.state(), self.record, revised, self.owner_subject, "lost-read",
                ))
            self.assertEqual(self.plugin.read_room_binding(directory, self.room_id), self.record)
            committed = self.plugin.read_context_binding(self.state()["context"]["notes"])
            self.assertEqual(committed["scope"], revised)

            other = {**deepcopy(self.scope), "task_id": "other-task"}
            self.plugin.resolve_dynamic_scope = lambda *args: deepcopy(other)
            synced = []

            async def sync_assets(config, previous, current):
                synced.append((previous, current))
                return current

            self.plugin.sync_shared_memory_bindings = sync_assets
            original_setup = self.plugin._apply_submission_memory_setup

            def apply_setup(*args):
                self.assertEqual(self.plugin.read_room_binding(directory, self.room_id), committed)
                self.assertEqual(synced, [(self.scope, revised)])
                return original_setup(*args)

            self.plugin._apply_submission_memory_setup = apply_setup
            result = asyncio.run(self.plugin.save_dynamic_binding(
                self.config, self.room_id, self.plugin.build_role_proposal(other), "switch-task",
                session_id=self.session_id, owner_subject=self.owner_subject,
            ))
            self.assertEqual(result, self.plugin.SAVED)
            local = self.plugin.read_room_binding(directory, self.room_id)
            self.assertEqual(local["scope"], other)
            self.assertEqual(local, self.plugin.read_context_binding(self.state()["context"]["notes"]))
            self.assertEqual(synced, [(self.scope, revised), (revised, other)])
            self.assertIsNone(self.plugin.read_room_binding(directory / "transactions", self.room_id))

    suite = unittest.defaultTestLoader.loadTestsFromTestCase(BindingProbe)
    return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
