"""Pure state and request shaping for the group project plugin."""

from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import zlib
from copy import deepcopy
from typing import Any


REQUIRED_SCOPE_FIELDS = ("space_id", "team_id", "task_id")
ROLE_PROPOSAL_VERSION = 1
SHARED_MEMORY_PURPOSES = frozenset({"project_context", "evidence", "decisions", "drafting"})
SHARED_MEMORY_DEFAULT_PRIORITY = 100
SHARED_MEMORY_MAX_PRIORITY = 1000
COMMAND = re.compile(r"@([A-Za-z0-9_.-]+)\s+(初始化|切换项目)\s+([A-Za-z0-9_.-]+)")
STATUS_COMMAND = re.compile(r"@([A-Za-z0-9_.-]+)\s+(当前绑定|绑定校验)")
TURN_ID = re.compile(
    r"^d(?P<source>[1-9][0-9]*)\.r(?P<round>0|[1-9][0-9]*)\."
    r"p(?P<position>[0-5])\.s(?P<seen>[1-9][0-9]*)\.m(?P<member>[0-9a-f]{24})$"
)


def preserve_shared_memory_settings(current: dict, stored: dict) -> dict:
    result = dict(current)
    if all(current.get(k) == stored.get(k) for k in ('space_id','team_id','room_id','task_id')):
        for field in ('shared_memory_policy','shared_memory_source'):
            if field in stored:
                result[field] = deepcopy(stored[field])
    return result


def parse_turn_id(value: Any) -> dict[str, int | str]:
    """Decode the Canonical hosted-room turn coordinates supplied to pre_llm_call."""
    match = TURN_ID.fullmatch(str(value or ""))
    if match is None:
        raise ValueError("room turn_id is invalid")
    return {
        "source_seq": int(match.group("source")),
        "round_index": int(match.group("round")),
        "member_index": int(match.group("position")),
        "seen_through_seq": int(match.group("seen")),
        "member_digest": match.group("member"),
    }


def member_digest(member: dict) -> str:
    """Match the hosted-room member digest used in Canonical turn IDs."""
    member = _mapping(member, "room member")
    member_id = _text(member.get("member_id"), "member_id")
    profile = _text(member.get("profile"), "profile")
    handle = _text(member.get("handle"), "handle")
    target = member.get("target") or {"kind": "local", "profile": profile}
    encoded_target = json.dumps(target, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    value = f"{member_id}\0{profile}\0{handle}\0{encoded_target}"
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:24]


def select_source_event(events: list[dict], turn_id: str, user_message: str, member: dict) -> dict:
    """Select and verify the user event named by a hosted-room turn coordinate."""
    try:
        coordinates = parse_turn_id(turn_id)
    except ValueError:
        matches = [
            event for event in events
            if event.get("kind") == "message.user"
            and isinstance(event.get("payload"), dict)
            and event["payload"].get("text") == user_message
        ]
        if matches:
            return matches[-1]
        latest = [event for event in events if event.get("kind") == "message.user"]
        if latest:
            return latest[-1]
        raise ValueError("current room source event is missing")
    if coordinates["member_digest"] != member_digest(member):
        raise ValueError("room turn member does not match the authenticated profile")
    source = next(
        (event for event in events
         if event.get("seq") == coordinates["source_seq"] and event.get("kind") == "message.user"),
        None,
    )
    if source is None:
        raise ValueError("current room source event is missing")
    payload = source.get("payload")
    if not isinstance(payload, dict) or payload.get("text") != user_message:
        raise ValueError("current prompt does not match the authenticated room source")
    return source


MAX_CONTEXT_NOTES_BYTES = 4096
MAX_CONTEXT_BINDING_BYTES = 256 * 1024
BINDING_ENCODING = 'zlib-base64-v1'


def read_context_binding_notes(notes: str, prefix: str = 'Hermes project binding ') -> dict | None:
    """Read legacy JSON or a bounded, lossless encoded host commit record."""
    for line in reversed(str(notes or '').splitlines()):
        if not line.startswith(prefix):
            continue
        value = json.loads(line[len(prefix):])
        if isinstance(value, dict) and 'binding_encoding' in value:
            if value['binding_encoding'] != BINDING_ENCODING:
                raise ValueError('unsupported project binding encoding')
            try:
                compressed = base64.b64decode(value['data'], validate=True)
                decoder = zlib.decompressobj()
                raw = decoder.decompress(compressed, MAX_CONTEXT_BINDING_BYTES + 1)
                if len(raw) > MAX_CONTEXT_BINDING_BYTES or not decoder.eof or decoder.unused_data:
                    raise ValueError('invalid or oversized project binding record')
                value = json.loads(raw.decode('utf-8'))
            except (KeyError, TypeError, ValueError, zlib.error) as error:
                raise ValueError('invalid encoded project binding record') from error
        if not isinstance(value, dict):
            raise ValueError('project binding record must be an object')
        return value
    return None


def replace_context_binding_notes(notes: str, prefix: str, entry: dict) -> str:
    """Preserve room notes and fit the complete commit record in the host's 4 KiB limit."""
    kept = [line for line in str(notes or '').splitlines() if not line.startswith(prefix)]
    raw = json.dumps(entry, sort_keys=True, ensure_ascii=False).encode('utf-8')
    if len(raw) > MAX_CONTEXT_BINDING_BYTES:
        raise ValueError('project binding record is too large')
    result = '\n'.join([*kept, prefix + raw.decode('utf-8')])
    if len(result.encode('utf-8')) > MAX_CONTEXT_NOTES_BYTES:
        compact = json.dumps(entry, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        encoded = {'binding_encoding': BINDING_ENCODING,
                   'data': base64.b64encode(zlib.compress(compact)).decode('ascii')}
        result = '\n'.join([*kept, prefix + json.dumps(encoded, separators=(',', ':'))])
    if len(result.encode('utf-8')) > MAX_CONTEXT_NOTES_BYTES:
        raise ValueError('project binding and room notes exceed the host limit of 4096 bytes')
    return result


def binding_is_current(existing: dict | None, current_scope: dict, displayed: dict | None) -> bool:
    return (
        isinstance(existing, dict)
        and existing.get("scope") == current_scope
        and displayed == existing
    )


def merge_room_log_events(*responses: dict) -> list[dict]:
    """Merge paged ``groups.log`` responses without losing old or new events."""
    events = {}
    for response in responses:
        if not isinstance(response, dict):
            continue
        for event in response.get("events", []):
            if not isinstance(event, dict):
                continue
            sequence = event.get("seq")
            key = ("seq", sequence) if isinstance(sequence, int) else ("id", event.get("event_id"))
            events[key] = event
    return sorted(
        events.values(),
        key=lambda event: (
            event.get("seq") if isinstance(event.get("seq"), int) else float("inf"),
            str(event.get("event_id", "")),
        ),
    )


def select_discussion_source(state: dict, member: dict, events: list[dict], user_message: str) -> dict:
    """Select the source event for the member's active discussion round."""
    activities = [
        item for item in (state.get("driver_status", {}).get("member_activity") or [])
        if item.get("member_id") == member.get("member_id")
        and item.get("status") == "running"
    ]
    if len(activities) != 1:
        raise ValueError("room turn is not a single running member task")
    activity = activities[0]
    thread_id = activity.get("thread_id")
    sources = [
        event for event in events
        if event.get("kind") == "message.user"
        and isinstance(event.get("payload"), dict)
        and event["payload"].get("thread_id") == thread_id
    ]
    if not sources:
        raise ValueError("current room source event is missing")
    source = sources[-1]
    text = source["payload"].get("text")
    round_index = activity.get("round_index")
    if (
        round_index == 0
        and (not isinstance(text, str) or f"User (user): {text}" not in str(user_message))
    ):
        raise ValueError("current prompt does not match the authenticated room source")
    return source


def parse_project_command(text):
    match = COMMAND.search(str(text or ""))
    if match is None:
        return None
    return ("confirm" if match.group(2) == "初始化" else "switch", match.group(3), match.group(1))


def parse_status_command(text):
    match = STATUS_COMMAND.search(str(text or ""))
    if match is None:
        return None
    return ("summary" if match.group(2) == "当前绑定" else "validate", match.group(1))


def format_binding_status(status: str, project: str | None, scope: dict | None, reason: str | None = None) -> str:
    """Format a room binding summary without exposing credentials or agent IDs."""
    labels = {
        "confirmed": "已确认",
        "unbound": "未确认",
        "stale": "已失效",
    }
    lines = [f"当前群绑定：{labels.get(status, status)}"]
    if project:
        lines.append(f"项目：{project}")
    if isinstance(scope, dict):
        if scope.get("team_id"):
            lines.append(f"Team：{scope['team_id']}")
        if scope.get("task_id"):
            lines.append(f"Task：{scope['task_id']}")
        roles = scope.get("roles") or {}
        role_lines = []
        for role in roles.values():
            if not isinstance(role, dict):
                continue
            handle = role.get("handle") or role.get("profile")
            role_name = role.get("role_in_task") or "已认领角色"
            if handle:
                role_lines.append(f"{handle} → {role_name}")
        if role_lines:
            lines.append("成员角色：" + "；".join(role_lines))
        bindings = normalize_shared_memory_bindings(scope).get("shared_memory_bindings", [])
        enabled = [item for item in bindings if item.get("enabled")]
        lines.append("共享 Chat Memory：已配置" if enabled else "记忆：仅角色私有记忆")
        if enabled:
            lines.append(f"共享 Chat Memory 数量：{len(enabled)} 项")
        for item in bindings:
            lines.append(
                "资产：{memory_id} · 用途：{purpose} · 优先级：{priority} · {state} · Agent：{agents}".format(
                    memory_id=item["memory_id"],
                    purpose=item["purpose"],
                    priority=item["priority"],
                    state="启用" if item["enabled"] else "停用",
                    agents=", ".join(item.get("bound_agent_ids", [])) or "无",
                )
            )
    if reason:
        lines.append(f"原因：{reason}")
    return "\n".join(lines)


def _mapping(value: Any, label: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    return value


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    return value.strip()


def build_scope(room: dict, team: dict, task: dict, assignments: dict) -> dict:
    """Build a verified project scope from the authenticated roster and Core rows."""
    room = _mapping(room, "room")
    team = _mapping(team, "team")
    task = _mapping(task, "task")
    assignments = _mapping(assignments, "role assignments")
    if team.get("status") != "active":
        raise ValueError("project Team is unavailable")
    if task.get("status") != "running" or task.get("team_id") != team.get("team_id"):
        raise ValueError("project Task is unavailable")
    room_id = _text(room.get("room_id"), "room_id")
    team_id = _text(team.get("team_id"), "team_id")
    task_id = _text(task.get("task_id"), "task_id")
    space_id = _text(team.get("space_id"), "space_id")
    roles = {}
    seen_agents = set()
    for member in room.get("members", []):
        member = _mapping(member, "room member")
        member_id = _text(member.get("member_id"), "member_id")
        handle = _text(member.get("handle"), "handle")
        assignment = assignments.get(member_id)
        if assignment is None:
            raise ValueError(f"role claim is missing for {handle}")
        assignment = _mapping(assignment, f"role assignment {member_id}")
        agent = _mapping(assignment.get("agent"), f"agent {member_id}")
        task_agent = _mapping(assignment.get("task_agent"), f"task agent {member_id}")
        agent_id = _text(agent.get("agent_id"), "agent_id")
        if agent_id in seen_agents:
            raise ValueError("agent claim is duplicated")
        seen_agents.add(agent_id)
        if agent.get("status") != "active" or agent.get("team_id") != team_id:
            raise ValueError(f"agent is unavailable for {handle}")
        if task_agent.get("status") != "active" or task_agent.get("task_id") != task_id:
            raise ValueError(f"task agent is unavailable for {handle}")
        if task_agent.get("agent_id") != agent_id:
            raise ValueError(f"task agent does not match agent for {handle}")
        task_link_id = _text(task_agent.get("id") or task_agent.get("task_link_id"), "task_link_id")
        conversation_id = str(assignment.get("conversation_id") or f"{room_id}-{task_id}-{member_id}")
        roles[member_id] = {
            "profile": _text(member.get("profile"), "profile"),
            "handle": handle,
            "agent_id": agent_id,
            "task_link_id": task_link_id,
            "role_in_task": str(task_agent.get("role_in_task") or handle),
            "conversation_id": _text(conversation_id, "conversation_id"),
        }
    if not roles:
        raise ValueError("room has no members")
    return {
        "space_id": space_id,
        "room_id": room_id,
        "authority_epoch": room.get("authority_epoch"),
        "team_id": team_id,
        "task_id": task_id,
        "roles": roles,
    }


def _scope_agent_ids(scope: dict) -> list[str]:
    roles = scope.get("roles") or {}
    agent_ids = []
    for role in roles.values():
        if not isinstance(role, dict):
            continue
        agent_id = role.get("agent_id")
        if isinstance(agent_id, str) and agent_id.strip():
            agent_ids.append(agent_id.strip())
    return sorted(set(agent_ids))


def _validate_memory_binding(raw: dict, default_agent_ids: list[str]) -> dict:
    raw = _mapping(raw, "shared memory binding")
    memory_id = _text(raw.get("memory_id"), "memory_id")
    purpose = raw.get("purpose", "project_context")
    if purpose not in SHARED_MEMORY_PURPOSES:
        raise ValueError("shared memory purpose is invalid")
    priority = raw.get("priority", SHARED_MEMORY_DEFAULT_PRIORITY)
    if isinstance(priority, bool) or not isinstance(priority, int) or not 0 <= priority <= SHARED_MEMORY_MAX_PRIORITY:
        raise ValueError("shared memory priority is invalid")
    enabled = raw.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ValueError("shared memory enabled flag is invalid")
    supplied_agents = raw.get("bound_agent_ids", default_agent_ids)
    if not isinstance(supplied_agents, list):
        raise ValueError("shared memory bound_agent_ids is invalid")
    agent_ids = []
    for agent_id in supplied_agents:
        agent_ids.append(_text(agent_id, "bound_agent_id"))
    if len(agent_ids) != len(set(agent_ids)):
        raise ValueError("shared memory bound_agent_ids are duplicated")
    return {
        "memory_id": memory_id,
        "purpose": purpose,
        "priority": priority,
        "enabled": enabled,
        "bound_agent_ids": sorted(agent_ids),
    }


def normalize_shared_memory_bindings(scope: dict) -> dict:
    """Normalize legacy and multi-asset memory fields to one array shape."""
    scope = _mapping(scope, "role scope")
    result = dict(scope)
    default_agent_ids = _scope_agent_ids(scope)
    legacy_id = scope.get("shared_memory_id")
    raw_bindings = scope.get("shared_memory_bindings")
    if raw_bindings is None:
        raw_bindings = []
        if legacy_id:
            raw_bindings.append({"memory_id": legacy_id})
    elif not isinstance(raw_bindings, list):
        raise ValueError("shared memory bindings are invalid")
    bindings = [_validate_memory_binding(item, default_agent_ids) for item in raw_bindings]
    if legacy_id and legacy_id not in {item["memory_id"] for item in bindings}:
        raise ValueError("legacy shared memory ID conflicts with bindings")
    memory_ids = [item["memory_id"] for item in bindings]
    if len(memory_ids) != len(set(memory_ids)):
        raise ValueError("shared memory binding is duplicated")
    result.pop("shared_memory_id", None)
    result["shared_memory_bindings"] = bindings
    return result


def validate_shared_memory_metadata(purpose: str, priority: int, enabled: bool) -> dict:
    """Validate project-local memory metadata before any remote side effect."""
    return _validate_memory_binding({
        "memory_id": "metadata-validation",
        "purpose": purpose,
        "priority": priority,
        "enabled": enabled,
        "bound_agent_ids": [],
    }, [])


def _asset_belongs_to_team(asset: dict, team_id: str) -> bool:
    asset_team_id = asset.get("team_id") or asset.get("teamId")
    if not isinstance(asset_team_id, str) or not asset_team_id.strip():
        raise ValueError("shared Chat Memory asset Team is missing")
    return asset_team_id == team_id


def with_shared_memory_binding(
    scope: dict,
    asset_id: str,
    purpose: str,
    priority: int,
    enabled: bool,
    assets: list[dict],
) -> dict:
    """Attach or update one explicitly selected Team Chat Memory asset."""
    scope = _mapping(scope, "role scope")
    asset_id = _text(asset_id, "shared_memory_id")
    asset = next(
        (item for item in assets if isinstance(item, dict) and item.get("id") == asset_id),
        None,
    )
    if asset is None:
        raise ValueError("shared Chat Memory asset is unavailable")
    if not _asset_belongs_to_team(asset, _text(scope.get("team_id"), "team_id")):
        raise ValueError("shared Chat Memory asset belongs to another Team")
    normalized = normalize_shared_memory_bindings(scope)
    next_binding = _validate_memory_binding({
        "memory_id": asset_id,
        "purpose": purpose,
        "priority": priority,
        "enabled": enabled,
        "bound_agent_ids": _scope_agent_ids(scope),
    }, _scope_agent_ids(scope))
    bindings = [
        next_binding if item["memory_id"] == asset_id else item
        for item in normalized["shared_memory_bindings"]
    ]
    if asset_id not in {item["memory_id"] for item in bindings}:
        bindings.append(next_binding)
    return {**normalized, "shared_memory_bindings": bindings}


def with_shared_memory_bindings(scope: dict, bindings: list[dict], assets: list[dict]) -> dict:
    """Attach all explicitly selected Team assets using project-local metadata."""
    normalized = normalize_shared_memory_bindings(scope)
    result = {**normalized, "shared_memory_bindings": []}
    for item in bindings:
        item = _mapping(item, "shared memory binding")
        result = with_shared_memory_binding(
            result,
            _text(item.get("memory_id"), "memory_id"),
            item.get("purpose", "project_context"),
            item.get("priority", SHARED_MEMORY_DEFAULT_PRIORITY),
            item.get("enabled", True),
            assets,
        )
    return result


def remove_shared_memory_binding(scope: dict, asset_id: str) -> dict:
    """Remove one project-local binding without changing the Team asset."""
    asset_id = _text(asset_id, "shared_memory_id")
    normalized = normalize_shared_memory_bindings(scope)
    return {
        **normalized,
        "shared_memory_bindings": [
            item for item in normalized["shared_memory_bindings"]
            if item["memory_id"] != asset_id
        ],
    }


def shared_memory_binding_ids(scope: dict, enabled_only: bool = True) -> tuple[str, ...]:
    """Return stable project binding IDs for reconciliation and status."""
    normalized = normalize_shared_memory_bindings(scope)
    return tuple(sorted(
        item["memory_id"]
        for item in normalized["shared_memory_bindings"]
        if not enabled_only or item["enabled"]
    ))


def with_shared_memory(scope: dict, asset_id: str | None, assets: list[dict]) -> dict:
    """Compatibility wrapper for the legacy single-asset selector."""
    scope = _mapping(scope, "role scope")
    if not asset_id:
        return dict(scope)
    return with_shared_memory_binding(
        scope,
        asset_id,
        "project_context",
        SHARED_MEMORY_DEFAULT_PRIORITY,
        True,
        assets,
    )


def proposal_digest(scope: dict) -> str:
    """Return the stable identity of one verified room role scope."""
    canonical = json.dumps(normalize_shared_memory_bindings(scope), ensure_ascii=False,
                           sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_role_proposal(scope: dict) -> dict:
    """Build a versioned role claim proposal from a verified scope."""
    scope = normalize_shared_memory_bindings(scope)
    roles = _mapping(scope.get("roles"), "role scope.roles")
    seen_agents = set()
    for role in roles.values():
        agent_id = _text(_mapping(role, "role claim").get("agent_id"), "agent_id")
        if agent_id in seen_agents:
            raise ValueError("agent claim is duplicated")
        seen_agents.add(agent_id)
    return {
        "version": ROLE_PROPOSAL_VERSION,
        "scope": scope,
        "digest": proposal_digest(scope),
    }


def validate_role_proposal(proposal: dict, current_scope: dict) -> bool:
    """Ensure a proposal still describes the freshly verified room scope."""
    proposal = _mapping(proposal, "role proposal")
    if proposal.get("version") != ROLE_PROPOSAL_VERSION:
        raise ValueError("unsupported role proposal version")
    scope = _mapping(proposal.get("scope"), "role proposal.scope")
    digest = _text(proposal.get("digest"), "role proposal.digest")
    build_role_proposal(scope)
    build_role_proposal(current_scope)
    if digest != proposal_digest(scope) or digest != proposal_digest(current_scope):
        raise ValueError("proposal is stale")
    return True


def load_projects(path: str | Path) -> dict[str, dict]:
    source = _mapping(json.loads(Path(path).read_text(encoding="utf-8")), "project config")
    projects = _mapping(source.get("projects"), "projects")
    result = {}
    for project_id, raw in projects.items():
        project_id = _text(project_id, "project id")
        project = _mapping(raw, f"project {project_id}")
        for field in REQUIRED_SCOPE_FIELDS:
            _text(project.get(field), f"project {project_id}.{field}")
        roles = _mapping(project.get("roles"), f"project {project_id}.roles")
        normalized_roles = {}
        for member_id, role_raw in roles.items():
            role = _mapping(role_raw, f"project {project_id}.roles.{member_id}")
            normalized_roles[_text(member_id, "member id")] = {
                "agent_id": _text(role.get("agent_id"), "agent_id"),
                "conversation_id": _text(role.get("conversation_id"), "conversation_id"),
                **({"handle": _text(role["handle"], "handle")} if "handle" in role else {}),
            }
        if not normalized_roles:
            raise ValueError(f"project {project_id}.roles must not be empty")
        result[project_id] = {
            "space_id": _text(project["space_id"], "space_id"),
            "team_id": _text(project["team_id"], "team_id"),
            "task_id": _text(project["task_id"], "task_id"),
            "roles": normalized_roles,
        }
        if project.get("shared_memory_id"):
            result[project_id]["shared_memory_id"] = _text(
                project["shared_memory_id"], f"project {project_id}.shared_memory_id"
            )
        if project.get("shared_memory_bindings") is not None:
            normalized = normalize_shared_memory_bindings({
                "team_id": result[project_id]["team_id"],
                "roles": normalized_roles,
                "shared_memory_bindings": project["shared_memory_bindings"],
            })
            result[project_id]["shared_memory_bindings"] = normalized["shared_memory_bindings"]
    if not result:
        raise ValueError("projects must not be empty")
    return result


def binding_headers(binding: dict, role_member_id: str) -> dict[str, str]:
    scope = _mapping(binding.get("scope", binding), "binding.scope")
    roles = _mapping(scope.get("roles"), "binding.scope.roles")
    role = _mapping(roles.get(role_member_id), f"binding role {role_member_id}")
    return {
        "x-team-id": _text(scope.get("team_id"), "team_id"),
        "x-task-id": _text(scope.get("task_id"), "task_id"),
        "x-agent-id": _text(role.get("agent_id"), "agent_id"),
        "x-conversation-id": _text(role.get("conversation_id"), "conversation_id"),
    }


def replace_current_turn(request: dict, source_text: str) -> dict:
    messages = list(request.get("messages") or ())
    user_indices = [index for index, item in enumerate(messages) if item.get("role") == "user"]
    if not user_indices:
        raise ValueError("request has no user message")
    last_user = user_indices[-1]
    messages = [{"role": "user", "content": source_text}] + messages[last_user + 1:]
    return {**request, "messages": messages}


def _room_file(state_dir: str | Path, room_id: str) -> Path:
    return Path(state_dir) / f"{_text(room_id, 'room_id')}.json"


def read_room_binding(state_dir: str | Path, room_id: str) -> dict | None:
    path = _room_file(state_dir, room_id)
    if not path.is_file():
        return None
    return _mapping(json.loads(path.read_text(encoding="utf-8")), "room binding")


def write_room_binding(state_dir: str | Path, room_id: str, binding: dict) -> None:
    directory = Path(state_dir)
    directory.mkdir(parents=True, exist_ok=True)
    target = _room_file(directory, room_id)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            json.dump(binding, output, ensure_ascii=False, sort_keys=True)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)

