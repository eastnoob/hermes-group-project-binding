"""Group policy checks over host-authenticated, task-local call context.

The caller must resolve fresh room state and a confirmed project binding under
the same lock used to change policy or submit content. No model arguments or
process environment are consulted here. These functions perform no I/O.
"""

from __future__ import annotations

from copy import deepcopy

try:
    from .binding import proposal_digest
except ImportError:
    from binding import proposal_digest


def _mapping(value, label: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"shared memory {label} is missing")
    return value


def _text(value, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"shared memory {label} is missing")
    return value.strip()


def _epoch(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("shared memory authority epoch is invalid")
    return value


def shared_memory_policy(scope: dict) -> dict:
    """Legacy bindings have no writer until the owner explicitly chooses one."""
    raw = scope.get("shared_memory_policy")
    if raw is None:
        return {"writer_member_id": "", "policy_version": 0}
    raw = _mapping(raw, "policy")
    writer = raw.get("writer_member_id", "")
    version = raw.get("policy_version", 0)
    if not isinstance(writer, str) or writer != writer.strip():
        raise ValueError("shared memory administrator policy is invalid")
    if isinstance(version, bool) or not isinstance(version, int) or version < (1 if writer else 0):
        raise ValueError("shared memory policy version is invalid")
    result = {"writer_member_id": writer, "policy_version": version}
    if 'mode' in raw:
        if raw['mode'] not in ('admin_only', 'all_members'):
            raise ValueError('shared memory writer mode is invalid')
        result['mode'] = raw['mode']
    return result


def _room_scope(state: dict, scope: dict, config: dict | None = None) -> dict:
    room = _mapping(_mapping(state, "room state").get("room"), "room")
    scope = _mapping(scope, "confirmed scope")
    for field in ("space_id", "team_id", "task_id", "room_id"):
        _text(scope.get(field), field)
    if scope["room_id"] != room.get("room_id"):
        raise ValueError("shared memory room does not match the confirmed binding")
    epoch = _epoch(room.get("authority_epoch"))
    if _epoch(scope.get("authority_epoch")) != epoch:
        raise ValueError("shared memory authority epoch is stale")
    configured_space = (config or {}).get("spaceId")
    if configured_space is not None and configured_space != scope["space_id"]:
        raise ValueError("shared memory space does not match the trusted configuration")
    _mapping(scope.get("roles"), "confirmed roles")
    if not isinstance(room.get("members"), list):
        raise ValueError("shared memory roster is missing")
    return room


def _member(room: dict, scope: dict, supplied: dict, profile: str) -> tuple[dict, dict]:
    supplied = _mapping(supplied, "current member")
    member_id = _text(supplied.get("member_id"), "member_id")
    matches = [member for member in room["members"]
               if isinstance(member, dict) and member.get("member_id") == member_id]
    profiles = [member for member in room["members"]
                if isinstance(member, dict) and member.get("profile") == profile]
    if len(matches) != 1 or len(profiles) != 1 or matches[0] != profiles[0]:
        raise ValueError("shared memory current member is absent or ambiguous")
    member = matches[0]
    role = _mapping(scope["roles"].get(member_id), "member role")
    for field in ("profile", "handle"):
        value = _text(member.get(field), field)
        if supplied.get(field) != value or role.get(field) != value:
            raise ValueError("shared memory member does not match the confirmed role")
    if member["profile"] != profile:
        raise ValueError("shared memory profile does not match the authenticated caller")
    _text(role.get("agent_id"), "agent_id")
    _text(role.get("task_link_id"), "task_link_id")
    return member, role


def _current(config: dict, runtime_context: dict, *, tool_call_required: bool) -> dict:
    runtime = _mapping(runtime_context, "runtime context")
    if runtime.get("binding_confirmed") is not True:
        raise ValueError("shared memory project binding is not confirmed")
    ids = {field: _text(runtime.get(field), field)
           for field in ("session_id", "turn_id", "profile")}
    if tool_call_required:
        ids["tool_call_id"] = _text(runtime.get("tool_call_id"), "tool_call_id")
    scope = _mapping(runtime.get("scope"), "confirmed scope")
    room = _room_scope(runtime.get("state"), scope, config)
    member, role = _member(room, scope, runtime.get("member"), ids["profile"])
    policy = shared_memory_policy(scope)
    return {
        **ids,
        **{field: scope[field] for field in ("space_id", "team_id", "task_id", "room_id", "authority_epoch")},
        "member_id": member["member_id"], "agent_id": role["agent_id"],
        "policy_version": policy["policy_version"], "policy": policy,
        "scope": deepcopy(scope), "member": deepcopy(member),
    }


_SNAPSHOT_FIELDS = (
    "session_id", "turn_id", "profile", "space_id", "team_id", "task_id",
    "room_id", "authority_epoch", "member_id", "agent_id", "policy_version",
)


def capture_turn_snapshot(state: dict, member: dict, scope: dict, runtime: dict) -> dict:
    """Freeze authority before the model runs; tool IDs do not exist at this point."""
    current = _current({}, {**runtime, "state": state, "member": member, "scope": scope},
                       tool_call_required=False)
    return {field: current[field] for field in _SNAPSHOT_FIELDS}


def _resolve(config: dict, runtime_context: dict, *, writer: bool) -> dict:
    current = _current(config, runtime_context, tool_call_required=True)
    snapshot = _mapping(runtime_context.get("turn_snapshot"), "turn snapshot")
    for field in _SNAPSHOT_FIELDS:
        if field == "policy_version" and not writer:
            continue
        if field not in snapshot or snapshot[field] != current[field]:
            label = "policy" if field == "policy_version" else field
            raise ValueError(f"shared memory {label} changed since this turn began")
    if writer:
        administrator = current['policy']['writer_member_id']
        room = runtime_context['state']['room']
        admins = [m for m in room['members'] if isinstance(m, dict) and m.get('member_id') == administrator]
        try:
            if not administrator or len(admins) != 1:
                raise ValueError('absent administrator')
            _member(room, current['scope'], admins[0], admins[0].get('profile'))
        except ValueError:
            raise ValueError('shared memory administrator is not a valid current member') from None
        if current['policy'].get('mode', 'admin_only') == 'admin_only' and administrator != current['member_id']:
            raise ValueError("only the configured shared memory administrator Agent may save public content")
    if writer and (current['scope'].get('shared_memory_source') or {}).get('enabled') is False:
        raise ValueError('public source is disabled by the room owner')
    return current


def resolve_writer_context(config: dict, runtime_context: dict) -> dict:
    """Authorize a save against the current policy and the admitted turn snapshot."""
    return _resolve(config, runtime_context, writer=True)


def resolve_reader_context(config: dict, runtime_context: dict) -> dict:
    """Authorize status reads by current members, including after admin changes."""
    return _resolve(config, runtime_context, writer=False)


def configure_shared_memory_admin(config: dict, owner_context: dict, member_id: str,
                                  expected_scope_digest: str, *, mode=None) -> dict:
    """Return an updated scope after the existing owner RPC has authenticated it.

    The caller persists the result while retaining its policy/write lock. A
    source remains independent of the selected writer, preserving its history.
    """
    owner_context = _mapping(owner_context, "owner context")
    if owner_context.get("owner_verified") is not True:
        raise ValueError("shared memory administrator configuration requires the verified room owner")
    scope = _mapping(owner_context.get("scope"), "confirmed scope")
    room = _room_scope(owner_context.get("state"), scope, config)
    expected = _text(expected_scope_digest, "expected scope digest")
    if proposal_digest(scope) != expected:
        raise ValueError("shared memory scope changed; refresh before selecting an administrator")
    member_id = _text(member_id, "administrator member_id")
    members = [member for member in room["members"]
               if isinstance(member, dict) and member.get("member_id") == member_id]
    if len(members) != 1:
        raise ValueError("shared memory administrator must be a current room member")
    _member(room, scope, members[0], _text(members[0].get("profile"), "profile"))
    policy = shared_memory_policy(scope)
    if mode is not None and mode not in ('admin_only', 'all_members'):
        raise ValueError('shared memory writer mode is invalid')
    effective_mode = policy.get('mode', 'admin_only')
    if policy["writer_member_id"] != member_id or (mode is not None and mode != effective_mode):
        policy = {**policy, "writer_member_id": member_id, "policy_version": policy["policy_version"] + 1}
        if mode is not None:
            policy['mode'] = mode
    result = deepcopy(scope)
    result["shared_memory_policy"] = policy
    return result
