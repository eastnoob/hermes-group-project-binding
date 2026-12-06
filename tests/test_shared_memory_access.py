"""Authorization regressions: model arguments never determine the destination."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import unittest

from binding import proposal_digest

try:
    import shared_memory_access as access
except ModuleNotFoundError:
    access = None


def fixture():
    members = [
        {"member_id": "m-admin", "profile": "admin-profile", "handle": "admin"},
        {"member_id": "m-reader", "profile": "reader-profile", "handle": "reader"},
    ]
    state = {"room": {"room_id": "room-a", "authority_epoch": 7, "members": members}}
    scope = {
        "space_id": "space-a", "team_id": "team-a", "task_id": "task-a",
        "room_id": "room-a", "authority_epoch": 7,
        "roles": {
            member["member_id"]: {
                "profile": member["profile"], "handle": member["handle"],
                "agent_id": "agent-" + member["member_id"], "task_link_id": "link-" + member["member_id"],
            }
            for member in members
        },
        "shared_memory_policy": {"writer_member_id": "m-admin", "policy_version": 3},
        "shared_memory_source": {"agent_id": "source-a", "asset_id": "public-a"},
        "shared_memory_bindings": [],
    }
    runtime = {
        "session_id": "session-a", "turn_id": "turn-a", "tool_call_id": "tool-a",
        "profile": "admin-profile", "state": state, "member": members[0], "scope": scope,
        "binding_confirmed": True,
    }
    return {"spaceId": "space-a", "profile": "WRONG-GLOBAL-PROFILE"}, runtime


class SharedMemoryAccessTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(access, "shared memory authorization API is not implemented")
        self.config, self.runtime = fixture()
        self.runtime["turn_snapshot"] = access.capture_turn_snapshot(
            self.runtime["state"], self.runtime["member"], self.runtime["scope"], self.runtime)

    def resolve(self):
        return access.resolve_writer_context(self.config, self.runtime)

    def test_current_administrator_can_write_derived_target(self):
        result = self.resolve()
        self.assertEqual(
            {key: result[key] for key in ("room_id", "member_id", "agent_id", "team_id", "task_id", "policy_version")},
            {"room_id": "room-a", "member_id": "m-admin", "agent_id": "agent-m-admin",
             "team_id": "team-a", "task_id": "task-a", "policy_version": 3})

    def test_other_member_can_read_but_cannot_write(self):
        self.runtime["member"] = self.runtime["state"]["room"]["members"][1]
        self.runtime["profile"] = "reader-profile"
        self.runtime["turn_snapshot"] = access.capture_turn_snapshot(
            self.runtime["state"], self.runtime["member"], self.runtime["scope"], self.runtime)
        with self.assertRaisesRegex(ValueError, "administrator"):
            self.resolve()
        self.assertEqual(access.resolve_reader_context(self.config, self.runtime)["member_id"], "m-reader")

    def test_unconfigured_administrator_cannot_write(self):
        self.runtime["scope"].pop("shared_memory_policy")
        self.runtime["turn_snapshot"] = access.capture_turn_snapshot(
            self.runtime["state"], self.runtime["member"], self.runtime["scope"], self.runtime)
        with self.assertRaisesRegex(ValueError, "administrator"):
            self.resolve()

    def test_removed_member_cannot_write(self):
        self.runtime["state"]["room"]["members"] = self.runtime["state"]["room"]["members"][1:]
        with self.assertRaises(ValueError):
            self.resolve()

    def test_unconfirmed_binding_cannot_write(self):
        self.runtime["binding_confirmed"] = False
        with self.assertRaisesRegex(ValueError, "confirmed"):
            self.resolve()

    def test_missing_trusted_identifiers_fail_closed(self):
        for key in ("session_id", "turn_id", "tool_call_id", "profile", "turn_snapshot"):
            with self.subTest(key=key):
                runtime = deepcopy(self.runtime)
                runtime.pop(key)
                with self.assertRaises(ValueError):
                    access.resolve_writer_context(self.config, runtime)

    def test_profile_from_configuration_does_not_authorize_writer(self):
        self.runtime["profile"] = "reader-profile"
        self.config["profile"] = "admin-profile"
        with self.assertRaises(ValueError):
            self.resolve()

    def test_forged_member_or_scope_identity_cannot_write(self):
        for target, key, value in (
            ("member", "profile", "forged"), ("scope", "space_id", "other-space"),
            ("scope", "room_id", "other-room"), ("scope", "authority_epoch", 8),
        ):
            with self.subTest(target=target, key=key):
                runtime = deepcopy(self.runtime)
                runtime[target][key] = value
                with self.assertRaises(ValueError):
                    access.resolve_writer_context(self.config, runtime)

    def test_ambiguous_profile_cannot_write(self):
        self.runtime["state"]["room"]["members"].append(
            {"member_id": "m-duplicate", "profile": "admin-profile", "handle": "another"})
        with self.assertRaises(ValueError):
            self.resolve()

    def test_old_turn_is_rejected_after_administrator_change(self):
        self.runtime["scope"]["shared_memory_policy"] = {"writer_member_id": "m-reader", "policy_version": 4}
        with self.assertRaises(ValueError):
            self.resolve()

    def test_old_turn_is_rejected_even_if_same_administrator_reappointed(self):
        self.runtime["scope"]["shared_memory_policy"]["policy_version"] = 4
        with self.assertRaisesRegex(ValueError, "policy"):
            self.resolve()

    def test_reader_may_query_after_policy_change(self):
        self.runtime["scope"]["shared_memory_policy"] = {"writer_member_id": "m-reader", "policy_version": 4}
        self.assertEqual(access.resolve_reader_context(self.config, self.runtime)["room_id"], "room-a")

    def test_old_task_or_epoch_turn_cannot_write(self):
        for field, value in (("task_id", "task-b"), ("team_id", "team-b"), ("authority_epoch", 8)):
            with self.subTest(field=field):
                runtime = deepcopy(self.runtime)
                runtime["scope"][field] = value
                if field == "authority_epoch":
                    runtime["state"]["room"][field] = value
                with self.assertRaises(ValueError):
                    access.resolve_writer_context(self.config, runtime)

    def test_snapshot_is_bound_to_session_turn_and_profile(self):
        for field in ("session_id", "turn_id", "profile"):
            with self.subTest(field=field):
                runtime = deepcopy(self.runtime)
                runtime[field] = "different"
                with self.assertRaises(ValueError):
                    access.resolve_writer_context(self.config, runtime)

    def test_parallel_rooms_do_not_borrow_each_others_identity(self):
        second = deepcopy(self.runtime)
        second["state"]["room"]["room_id"] = "room-b"
        second["scope"]["room_id"] = "room-b"
        second["scope"]["task_id"] = "task-b"
        second["session_id"] = "session-b"
        second["turn_snapshot"] = access.capture_turn_snapshot(
            second["state"], second["member"], second["scope"], second)
        with ThreadPoolExecutor(2) as executor:
            futures = [executor.submit(access.resolve_writer_context, self.config, ctx)
                       for ctx in [self.runtime, second] * 20]
        results = [future.result() for future in futures]
        self.assertEqual([result["room_id"] for result in results], ["room-a", "room-b"] * 20)
        self.assertEqual([result["task_id"] for result in results], ["task-a", "task-b"] * 20)

    def test_snapshot_and_results_are_detached_from_mutable_inputs(self):
        snapshot = deepcopy(self.runtime["turn_snapshot"])
        result = self.resolve()
        result["scope"]["shared_memory_policy"]["writer_member_id"] = "bad"
        self.assertEqual(self.runtime["scope"]["shared_memory_policy"]["writer_member_id"], "m-admin")
        self.runtime["scope"]["shared_memory_policy"]["policy_version"] = 9
        self.assertEqual(self.runtime["turn_snapshot"], snapshot)

    def owner(self):
        return {"owner_verified": True, "state": self.runtime["state"], "scope": self.runtime["scope"]}

    def test_owner_can_change_administrator_without_moving_public_source(self):
        scope = self.runtime["scope"]
        updated = access.configure_shared_memory_admin(
            self.config, self.owner(), "m-reader", proposal_digest(scope))
        self.assertEqual(updated["shared_memory_policy"], {"writer_member_id": "m-reader", "policy_version": 4})
        self.assertEqual(updated["shared_memory_source"], {"agent_id": "source-a", "asset_id": "public-a"})
        self.assertEqual(scope["shared_memory_policy"]["writer_member_id"], "m-admin")

    def test_unverified_owner_cannot_configure(self):
        owner = self.owner()
        owner["owner_verified"] = False
        with self.assertRaises(ValueError):
            access.configure_shared_memory_admin(self.config, owner, "m-reader", proposal_digest(owner["scope"]))

    def test_owner_cannot_select_nonmember_or_stale_scope(self):
        for member, digest in (("absent", proposal_digest(self.runtime["scope"])), ("m-reader", "old-digest")):
            with self.subTest(member=member):
                with self.assertRaises(ValueError):
                    access.configure_shared_memory_admin(self.config, self.owner(), member, digest)

    def test_repeated_same_administrator_preserves_version(self):
        scope = self.runtime["scope"]
        updated = access.configure_shared_memory_admin(
            self.config, self.owner(), "m-admin", proposal_digest(scope))
        self.assertEqual(updated["shared_memory_policy"]["policy_version"], 3)

    def test_all_members_mode_allows_current_reader_and_preserves_identity_checks(self):
        self.runtime['scope']['shared_memory_policy']['mode'] = 'all_members'
        self.runtime['member'] = self.runtime['state']['room']['members'][1]
        self.runtime['profile'] = 'reader-profile'
        self.runtime['turn_snapshot'] = access.capture_turn_snapshot(
            self.runtime['state'], self.runtime['member'], self.runtime['scope'], self.runtime)
        self.assertEqual(self.resolve()['member_id'], 'm-reader')
        self.runtime['turn_snapshot']['room_id'] = 'other-room'
        with self.assertRaises(ValueError):
            self.resolve()

    def test_all_members_mode_requires_current_valid_administrator(self):
        self.runtime['scope']['shared_memory_policy']['mode'] = 'all_members'
        self.runtime['member'] = self.runtime['state']['room']['members'][1]
        self.runtime['profile'] = 'reader-profile'
        self.runtime['turn_snapshot'] = access.capture_turn_snapshot(
            self.runtime['state'], self.runtime['member'], self.runtime['scope'], self.runtime)
        self.runtime['state']['room']['members'] = [self.runtime['member']]
        with self.assertRaisesRegex(ValueError, 'administrator'):
            self.resolve()

    def test_unknown_policy_mode_fails_closed(self):
        self.runtime['scope']['shared_memory_policy']['mode'] = 'everyone'
        with self.assertRaisesRegex(ValueError, 'mode'):
            self.resolve()

    def test_mode_and_administrator_change_increment_version_once(self):
        scope = self.runtime['scope']
        updated = access.configure_shared_memory_admin(self.config, self.owner(),
            'm-reader', proposal_digest(scope), mode='all_members')
        self.assertEqual(updated['shared_memory_policy'], {
            'writer_member_id':'m-reader', 'policy_version':4, 'mode':'all_members'})
        self.assertEqual(scope['shared_memory_policy'], {'writer_member_id':'m-admin','policy_version':3})

    def test_mode_only_change_invalidates_old_writer_snapshot(self):
        scope = self.runtime['scope']
        updated = access.configure_shared_memory_admin(self.config, self.owner(),
            'm-admin', proposal_digest(scope), mode='all_members')
        self.runtime['scope'] = updated
        with self.assertRaisesRegex(ValueError, 'policy'):
            self.resolve()

    def test_explicit_legacy_default_is_noop_and_does_not_change_digest(self):
        scope = self.runtime['scope']
        updated = access.configure_shared_memory_admin(self.config, self.owner(),
            'm-admin', proposal_digest(scope), mode='admin_only')
        self.assertEqual(proposal_digest(updated), proposal_digest(scope))

    def test_configure_rejects_unknown_mode_without_mutating_scope(self):
        scope = self.runtime['scope']
        before = deepcopy(scope)
        with self.assertRaisesRegex(ValueError, 'mode'):
            access.configure_shared_memory_admin(self.config, self.owner(),
                'm-admin', proposal_digest(scope), mode='everyone')
        self.assertEqual(scope, before)


if __name__ == "__main__":
    unittest.main()
