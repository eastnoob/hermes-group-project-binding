"""Native room confirmation and official Tencent header routing."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, contextmanager, ExitStack
import hashlib
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import tempfile
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4
import time
import contextvars
import threading

try:
    from .shared_memory_session_repair import group_shared_memory_session_repair_rpc
    from .agent_profiles import read_profile as read_agent_profile, save_profile as save_agent_profile, refresh_profile_sessions
    from .shared_memory_guidance import sync_group_guidance
    from .shared_memory_access import capture_turn_snapshot, configure_shared_memory_admin, resolve_reader_context, resolve_writer_context
    from .shared_memory_runtime import current_host_context
    from .shared_memory_source import shared_policy_lock, agent_profile_lock, NativeMemoryClient, list_room_requests, get_request, update_request, claim_request_notice, save_shared_content, remember_group_scope, restore_group_scope
    from .shared_memory_activation import activate_group_source, initialize_group_source
    from .shared_memory_tools import SAVE_SCHEMA, STATUS_SCHEMA, submit_public_memory, shared_request_status, public_result, request_needs_monitor, shared_memory_instruction, pending_admin_reviews
    from .binding import preserve_shared_memory_settings
    from .memory_scope_transaction import save_scope_update, recover_scope_update
    from .memory_content_time import enrich_l1_content_times
except ImportError:
    from shared_memory_session_repair import group_shared_memory_session_repair_rpc
    from agent_profiles import read_profile as read_agent_profile, save_profile as save_agent_profile, refresh_profile_sessions
    from shared_memory_guidance import sync_group_guidance
    from shared_memory_access import capture_turn_snapshot, configure_shared_memory_admin, resolve_reader_context, resolve_writer_context
    from shared_memory_runtime import current_host_context
    from shared_memory_source import shared_policy_lock, agent_profile_lock, NativeMemoryClient, list_room_requests, get_request, update_request, claim_request_notice, save_shared_content, remember_group_scope, restore_group_scope
    from shared_memory_activation import activate_group_source, initialize_group_source
    from shared_memory_tools import SAVE_SCHEMA, STATUS_SCHEMA, submit_public_memory, shared_request_status, public_result, request_needs_monitor, shared_memory_instruction, pending_admin_reviews
    from binding import preserve_shared_memory_settings
    from memory_scope_transaction import save_scope_update, recover_scope_update
    from memory_content_time import enrich_l1_content_times

try:
    from .binding import (
        binding_headers,
        build_role_proposal,
        build_scope,
        load_projects,
        parse_project_command,
        parse_status_command,
        format_binding_status,
        read_room_binding,
        select_source_event,
        replace_context_binding_notes,
        read_context_binding_notes,
        binding_is_current,
        merge_room_log_events,
        select_discussion_source,
        validate_role_proposal,
        with_shared_memory,
        write_room_binding,
        normalize_shared_memory_bindings,
        proposal_digest,
        shared_memory_binding_ids,
        with_shared_memory_bindings,
        remove_shared_memory_binding,
    )
    from .core_metadata import (
        create_agent,
        create_task,
        get_agent,
        link_task_agent,
        list_task_agents,
        list_tasks,
        list_teams,
    )
    from .memory_assets import (
        MemoryHubClient,
        MemoryAssetError,
        allocate_asset,
        list_agent_assets,
        list_shared_assets,
        reconcile_shared_memory_bindings,
        unbind_asset,
    )
    from .memory_management import (
        archive_memory,
        bind_existing_memory,
        clear_memory,
        create_and_bind_memory,
        delete_memory,
            load_operation_log,
        reconcile_project_agents,
            save_operation_log,
        unbind_project_memory,
    )
    from .owner_auth import require_current_room_owner
    from .runtime_logs import append_json_line
    from .memory_status import (
        MemoryObservationKey, MemoryStatusCoordinator, MemoryStatusStore,
        MemoryStatusNotifier, TurnObservationContext, public_status_rows,
    )
    from .memory_status_source import CoreGenerationLogMemoryStatusSource
except ImportError:
    from binding import (
        binding_headers,
        build_role_proposal,
        build_scope,
        load_projects,
        parse_project_command,
        parse_status_command,
        format_binding_status,
        read_room_binding,
        select_source_event,
        replace_context_binding_notes,
        read_context_binding_notes,
        binding_is_current,
        merge_room_log_events,
        select_discussion_source,
        validate_role_proposal,
        with_shared_memory,
        write_room_binding,
        normalize_shared_memory_bindings,
        proposal_digest,
        shared_memory_binding_ids,
        with_shared_memory_bindings,
        remove_shared_memory_binding,
    )
    from core_metadata import (
        create_agent,
        create_task,
        get_agent,
        link_task_agent,
        list_task_agents,
        list_tasks,
        list_teams,
    )
    from memory_assets import (
        MemoryHubClient,
        MemoryAssetError,
        allocate_asset,
        list_agent_assets,
        list_shared_assets,
        reconcile_shared_memory_bindings,
        unbind_asset,
    )
    from memory_management import (
        archive_memory,
        bind_existing_memory,
        clear_memory,
        create_and_bind_memory,
        delete_memory,
            load_operation_log,
        reconcile_project_agents,
            save_operation_log,
        unbind_project_memory,
    )
    from owner_auth import require_current_room_owner
    from runtime_logs import append_json_line
    from memory_status import (
        MemoryObservationKey, MemoryStatusCoordinator, MemoryStatusStore,
        MemoryStatusNotifier, TurnObservationContext, public_status_rows,
    )
    from memory_status_source import CoreGenerationLogMemoryStatusSource

from hermes_cli.gateway_client import connect_gateway
from hermes_cli.gateway_runtime import discover_gateway_endpoint
from hermes_cli.plugin_session import session_key, session_surface
try:
    from persistence.core.keys import session_key_profile
except ImportError:
    def session_key_profile(value):
        parts = str(value or "").split(":")
        if len(parts) < 3 or parts[0] != "agent" or not parts[1]:
            return None
        return "default" if parts[1] == "main" else ("main" if parts[1] == "main~" else parts[1])
from tools.approval import request_tool_approval


HERE = Path(__file__).resolve().parent
PREFIX = "Hermes project binding "
BUILD_ID = "group-context-preservation-0.1.26-20261210"
RUNTIME_LOG_MAX_BYTES = 256 * 1024
RUNTIME_LOG_BACKUPS = 3
BLOCKED = "本群项目归属无法验证，本回合未发出模型请求"
SAVED = "本群项目已确认，可以正常聊天"
MANAGED_MEMORY_CONTEXT_MARKER = "[managed shared-memory context]\n"
SCOPES = {}
SHARED_TURN_SNAPSHOTS = {}
SHARED_WORKERS = {}
SHARED_WORKERS_LOCK = threading.Lock()
APPROVALS = {}
MEMORY_STATUS_COORDINATORS = {}
MEMORY_STATUS_CONTEXT = None
MEMORY_STATUS_CONTEXTS = {}
MEMORY_STATUS_CONTEXT_MAX = 256
MEMORY_STATUS_CONTEXT_TTL = 86400.0
MEMORY_MANAGEMENT_ACTIONS = {
    "configure-shared-memory-admin",
    "sync-shared-memory-guidance",
    "initialize-shared-memory",
    "memory-create",
    "memory-bind",
    "memory-unbind",
    "memory-clear",
    "memory-archive",
    "memory-delete",
    "memory-reconcile",
}


def _remember_memory_status_context(key, context):
    """Keep pre-turn contexts bounded when a host drops a post-turn callback."""
    now = time.time()
    cutoff = now - MEMORY_STATUS_CONTEXT_TTL
    for old_key, old_context in list(MEMORY_STATUS_CONTEXTS.items()):
        if float(getattr(old_context, "observed_after", 0.0) or 0.0) < cutoff:
            MEMORY_STATUS_CONTEXTS.pop(old_key, None)
    while len(MEMORY_STATUS_CONTEXTS) >= MEMORY_STATUS_CONTEXT_MAX:
        oldest_key = next(iter(MEMORY_STATUS_CONTEXTS), None)
        if oldest_key is None:
            break
        MEMORY_STATUS_CONTEXTS.pop(oldest_key, None)
    MEMORY_STATUS_CONTEXTS[key] = context


def result(message):
    return {"action": "block", "message": message}


def settings():
    return json.loads((HERE / "project-options.json").read_text(encoding="utf-8"))


def note_error(error):
    try:
        append_json_line(
            HERE / "runtime-errors.jsonl",
            {"type": type(error).__name__, "detail": str(error)[:240]},
            max_bytes=RUNTIME_LOG_MAX_BYTES,
            backup_count=RUNTIME_LOG_BACKUPS,
        )
    except Exception:
        pass


def note_trace(phase, **data):
    try:
        append_json_line(
            HERE / "runtime-trace.jsonl",
            {"phase": phase, **data},
            max_bytes=RUNTIME_LOG_MAX_BYTES,
            backup_count=RUNTIME_LOG_BACKUPS,
        )
    except Exception:
        pass


def _memory_status_coordinator(config):
    path = state_dir(config).parent / "memory-status.jsonl"
    key = str(path)
    coordinator = MEMORY_STATUS_COORDINATORS.get(key)
    notice_mode = _memory_status_notice_mode(config)
    if coordinator is not None and getattr(coordinator, "notice_mode", "concise") != notice_mode:
        coordinator = None
        MEMORY_STATUS_COORDINATORS.pop(key, None)
    if coordinator is None:
        status_config = config.get("memoryStatus") or {}
        source = _memory_status_source(config) if status_config.get("enabled") else None
        notifier = None
        if (
            source is not None
            and status_config.get("enabled")
            and status_config.get("groupNoticeEnabled")
            and MEMORY_STATUS_CONTEXT is not None
        ):
            notifier = MemoryStatusNotifier(
                MEMORY_STATUS_CONTEXT.post_message,
                capability={"enabled": True, "editable": True},
                notice_mode=notice_mode,
            )
        coordinator = MemoryStatusCoordinator(
            store=MemoryStatusStore(path),
            source=source,
            notifier=notifier,
            require_prepared_baseline=True,
        )
        coordinator.notice_mode = notice_mode
        MEMORY_STATUS_COORDINATORS[key] = coordinator
    return coordinator


def _memory_status_source(config):
    """Build the optional direct-Core read-only source from external config."""
    status_config = config.get("memoryStatus") or {}
    endpoint = str(
        status_config.get("coreEndpoint")
        or os.environ.get("MEMORY_STATUS_CORE_ENDPOINT", "")
    ).rstrip("/")
    if not endpoint:
        host = os.environ.get("MEMORY_TENCENTDB_GATEWAY_HOST", "")
        port = os.environ.get("MEMORY_TENCENTDB_GATEWAY_PORT", "8420")
        if host:
            endpoint = f"http://{host}:{port}"
    if not endpoint:
        return None
    service_token = str(
        status_config.get("coreServiceToken")
        or os.environ.get("MEMORY_STATUS_CORE_SERVICE_TOKEN", "local-proxy")
    )
    service_id = str(status_config.get("spaceId") or config.get("spaceId") or "default")

    def request(method, path, *, body=None, params=None):
        url = endpoint + path
        if params:
            url += "?" + urlencode(params)
        payload = None if body is None else json.dumps(body).encode("utf-8")
        req = Request(
            url,
            data=payload,
            method=method,
            headers={
                "Authorization": "Bearer " + service_token,
                "x-tdai-service-id": service_id,
                "Content-Type": "application/json",
            },
        )
        try:
            with urlopen(req, timeout=8) as response:
                return json.loads(response.read().decode("utf-8"))
        except HTTPError as error:
            body_text = error.read().decode("utf-8", "replace")
            try:
                return json.loads(body_text)
            except json.JSONDecodeError:
                raise RuntimeError(f"memory core HTTP {error.code}") from error

    return CoreGenerationLogMemoryStatusSource(
        request,
        include_previews=_memory_status_notice_mode(config) == "verbose",
    )


def call_meta(config, route, payload):
    origin = urlsplit(config["core"])
    if origin.hostname not in {"127.0.0.1", "localhost", "::1", "memory-core"}:
        raise ValueError("project plugin only connects to local Core or the official memory-core service")
    client = HTTPConnection(origin.hostname, origin.port, timeout=5)
    try:
        client.request(
            "POST", "/v3/meta/" + route, body=json.dumps(payload),
            headers={"Content-Type": "application/json",
                     "x-tdai-user-key": config["userKey"],
                     "x-tdai-service-id": config["spaceId"]},
        )
        response = client.getresponse()
        payload = json.loads(response.read())
        if response.status != 200 or payload.get("code") != 0:
            raise ValueError("Tencent metadata lookup failed")
        return payload["data"]
    finally:
        client.close()


def projects(config):
    path = HERE / "project-options.json"
    return load_projects(path)


def dynamic_catalog(config):
    """Return active Teams and running Tasks visible to the configured owner."""
    catalog = []
    for team in list_teams(config):
        if team.get("status") != "active":
            continue
        team_id = team.get("team_id")
        if not isinstance(team_id, str) or not team_id:
            continue
        tasks = [
            task for task in list_tasks(config, team_id)
            if task.get("status") == "running" and task.get("team_id") == team_id
        ]
        catalog.append({"team": team, "tasks": tasks})
    return catalog


def dynamic_role_options(config, task_id):
    options = []
    for link in list_task_agents(config, task_id):
        if not isinstance(link, dict) or link.get("status") != "active":
            continue
        agent = get_agent(config, link.get("agent_id"))
        if agent.get("status") != "active":
            continue
        options.append({"task_agent": link, "agent": agent})
    return options


def dynamic_memory_assets(config, team_id):
    """List shared Chat Memory assets available to the selected Team."""
    if not config.get("memoryHub"):
        return []
    return list_shared_assets(config, team_id)


def memory_status_rows(config, room_id, limit=50):
    if not isinstance(room_id, str) or not room_id.strip():
        raise ValueError("memory-status room_id is required")
    try:
        limit = max(1, min(int(limit), 50))
    except (TypeError, ValueError):
        limit = 50
    rows = _memory_status_coordinator(config).store.snapshot(room_id, limit=limit)
    return public_status_rows(
        rows,
        limit=limit,
        include_previews=_memory_status_notice_mode(config) == "verbose",
    )


def _memory_status_notice_mode(config):
    shared_path = state_dir(config).parent / "memory-notice-mode.json"
    try:
        shared = json.loads(shared_path.read_text(encoding="utf-8"))
        value = str(shared.get("notice_mode", "")).lower()
    except (OSError, TypeError, ValueError, json.JSONDecodeError):
        value = ""
    if not value:
        value = str((config.get("memoryStatus") or {}).get("noticeMode", "concise")).lower()
    return value if value in {"concise", "verbose"} else "concise"


def _set_memory_status_notice_mode(config, mode):
    mode = str(mode or "").lower()
    if mode not in {"concise", "verbose"}:
        raise ValueError("memory notice mode must be concise or verbose")
    path = state_dir(config).parent / "memory-notice-mode.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        json.dump({"notice_mode": mode}, handle, ensure_ascii=False)
        handle.write("\n")
        temporary = Path(handle.name)
    os.replace(temporary, path)
    MEMORY_STATUS_COORDINATORS.pop(str(state_dir(config).parent / "memory-status.jsonl"), None)
    return mode


def dynamic_scope(config, room, team, task, assignments):
    """Build a scope from live Core rows and the authenticated room roster."""
    return build_scope(room, {**team, "space_id": config["spaceId"]}, task, assignments)


def resolve_dynamic_scope(
    config,
    room,
    team_id,
    task_id,
    selections,
    shared_memory_id=None,
    shared_memory_bindings=None,
):
    """Reload Core rows for form selections, then build a verified scope."""
    team = next((item for item in list_teams(config)
                 if item.get("team_id") == team_id and item.get("status") == "active"), None)
    if team is None:
        raise ValueError("project Team is unavailable")
    task = next((item for item in list_tasks(config, team_id)
                 if item.get("task_id") == task_id and item.get("status") == "running"
                 and item.get("team_id") == team_id), None)
    if task is None:
        raise ValueError("project Task is unavailable")
    links = {item.get("id"): item for item in list_task_agents(config, task_id)
             if isinstance(item, dict) and item.get("status") == "active"}
    assignments = {}
    for member_id, selection in (selections or {}).items():
        selection = selection if isinstance(selection, dict) else {}
        link = links.get(selection.get("task_link_id"))
        if link is None:
            raise ValueError("task agent selection is invalid")
        agent_id = link.get("agent_id")
        agent = get_agent(config, agent_id)
        assignments[member_id] = {"agent": agent, "task_agent": link}
    scope = dynamic_scope(config, room, team, task, assignments)
    selected = shared_memory_bindings
    if selected is None and shared_memory_id:
        selected = [{
            "memory_id": shared_memory_id,
            "purpose": "project_context",
            "priority": 100,
            "enabled": True,
        }]
    if selected:
        assets = dynamic_memory_assets(config, team_id)
        return with_shared_memory_bindings(scope, selected, assets)
    return normalize_shared_memory_bindings(scope)


async def dynamic_room_state(config, room_id):
    async with attached(Path(config["ownerHome"])) as owner:
        return await owner.rpc("groups.state", room_id=room_id, _timeout=6)


def _memory_record(config, state, room_id):
    record = read_room_binding(state_dir(config), room_id)
    if record is None or read_context_binding(state.get("context", {}).get("notes")) != record:
        raise ValueError("current project binding is unavailable")
    return record


async def _save_memory_scope(owner, config, state, record, scope, owner_subject, request_id,
                             session_id=None, expected_scope_digest=None):
    current_record = record
    if session_id:
        latest = await owner.rpc("groups.state", room_id=state["room"]["room_id"], _timeout=6)
        _verify_owner_rpc_context(latest,state['room']['room_id'],session_id,owner_subject)
        if latest.get("room", {}).get("authority_epoch") != state.get("room", {}).get("authority_epoch"):
            raise ValueError("project authority epoch changed during memory operation")
        if expected_scope_digest is not None:
            current_record = await asyncio.to_thread(
                _memory_record, config, latest, state["room"]["room_id"],
            )
            fresh_scope = await asyncio.to_thread(
                _fresh_bound_scope, config, latest, current_record,
            )
            if proposal_digest(fresh_scope) != expected_scope_digest:
                raise ValueError("project memory scope changed during initialization; refresh before retrying")
        state = latest
    previous = dict(current_record)
    entry = dict(current_record)
    entry["scope"] = normalize_shared_memory_bindings(scope)
    if 'proposal' in entry:
        entry['proposal'] = build_role_proposal(entry['scope'])
    entry["binding_version"] = 2
    entry["proposal_digest"] = proposal_digest(entry["scope"])
    entry["owner_subject"] = owner_subject
    entry["memory_sync_state"] = "confirmed"
    entry["room_id"] = state["room"]["room_id"]
    entry["authority_epoch"] = state.get("room", {}).get("authority_epoch")
    entry["space_id"] = entry["scope"].get("space_id")
    entry["team_id"] = entry["scope"].get("team_id")
    entry["task_id"] = entry["scope"].get("task_id")
    entry["shared_memory_bindings"] = entry["scope"].get("shared_memory_bindings", [])
    entry["confirmation_event_id"] = entry.get("confirmation_event_id") or entry.get("event_id")
    entry["boundary_seq"] = state.get("context", {}).get("boundary_seq")
    entry["memory_revision_event_id"] = "memory-" + request_id
    entry["last_memory_operation"] = {"request_id": request_id, "status": "confirmed"}
    result = await save_scope_update(owner,state_dir(config),state,previous,entry,
        lambda before,after:sync_shared_memory_bindings(config,before,after))
    remember_group_scope(config,result['scope'])
    return result


def _fresh_bound_scope(config, state, record):
    stored = normalize_shared_memory_bindings(record.get("scope") or {})
    if "proposal" in record:
        links = {
            item.get("id"): item
            for item in list_task_agents(config, stored.get("task_id"))
            if isinstance(item, dict) and item.get("status") == "active"
        }
        selections = {}
        stored_roles = stored.get("roles") or {}
        roles_by_handle = {
            role.get("handle"): role
            for role in stored_roles.values()
            if isinstance(role, dict) and role.get("handle")
        }
        for member in state.get("room", {}).get("members", []):
            role = stored_roles.get(member.get("member_id")) or roles_by_handle.get(member.get("handle"))
            link_id = role.get("task_link_id") if isinstance(role, dict) else None
            link = links.get(link_id)
            if link is None:
                candidates = [
                    item for item in links.values()
                    if item.get("role_in_task") in {member.get("handle"), member.get("profile")}
                ]
                if len(candidates) != 1:
                    raise ValueError(f"role for {member.get('handle')} is unavailable")
                link = candidates[0]
            selections[member["member_id"]] = {"task_link_id": link["id"]}
        current = resolve_dynamic_scope(
            config,
            state["room"],
            stored.get("team_id"),
            stored.get("task_id"),
            selections,
            shared_memory_bindings=stored.get("shared_memory_bindings"),
        )
        return preserve_shared_memory_settings(current, stored)
    current = project_scope(config, state["room"], record["project"])
    current['shared_memory_bindings'] = stored.get('shared_memory_bindings',[])
    return preserve_shared_memory_settings(current, stored)


async def reconcile_bound_room_memory(config, state, member, source_seq):
    with shared_policy_lock(config):
        return await _reconcile_bound_room_memory_unlocked(config,state,member,source_seq)


async def _reconcile_bound_room_memory_unlocked(config, state, member, source_seq):
    """Re-read current room roles, reconcile assets, and refresh the room binding."""
    room_id = state["room"]["room_id"]
    async with attached(Path(config['ownerHome'])) as owner:
        state = await recover_scope_update(owner,state_dir(config),state,
            lambda before,after:sync_shared_memory_bindings(config,before,after))
    record = read_room_binding(state_dir(config), room_id)
    displayed = read_context_binding(state.get("context", {}).get("notes"))
    if record is None or displayed != record:
        raise ValueError("room project is not confirmed")
    stored = normalize_shared_memory_bindings(record.get("scope") or {})
    current = _fresh_bound_scope(config, state, record)
    if current.get("authority_epoch") != state.get("room", {}).get("authority_epoch"):
        raise ValueError("project authority epoch is stale")
    if current == stored and record.get("memory_sync_state", "confirmed") == "confirmed":
        return state
    operation_log = load_operation_log(config, room_id)
    context = {
        "scope": current,
        "previous_scope": stored,
        "other_project_agent_refs": _other_project_agent_refs(
            config, room_id, current.get("team_id"), shared_memory_binding_ids(current, enabled_only=False),
        ),
    }
    try:
        reconciled = reconcile_project_agents(
            config,
            context,
            f"turn-{record.get('event_id', 'binding')}-{source_seq}",
            operation_log=operation_log,
        )
        save_operation_log(config, room_id, operation_log)
    except Exception as error:
        note_error(error)
        raise
    entry = dict(record)
    entry["scope"] = normalize_shared_memory_bindings(reconciled)
    if 'proposal' in entry:
        entry['proposal'] = build_role_proposal(entry['scope'])
    entry["shared_memory_bindings"] = entry["scope"].get("shared_memory_bindings", [])
    entry["binding_version"] = 2
    entry["proposal_digest"] = proposal_digest(entry["scope"])
    entry["authority_epoch"] = state["room"].get("authority_epoch")
    entry["owner_subject"] = state.get("room", {}).get("owner_subject") or entry.get("owner_subject")
    entry["room_id"] = room_id
    entry["space_id"] = entry["scope"].get("space_id")
    entry["team_id"] = entry["scope"].get("team_id")
    entry["task_id"] = entry["scope"].get("task_id")
    entry["confirmation_event_id"] = entry.get("confirmation_event_id") or entry.get("event_id")
    entry["boundary_seq"] = state.get("context", {}).get("boundary_seq")
    entry["memory_sync_state"] = "confirmed"
    entry["memory_revision_event_id"] = f"memory-turn-{source_seq}"
    async with attached(Path(config["ownerHome"])) as owner:
        await save_scope_update(owner,state_dir(config),state,record,entry,
            lambda before,after:sync_shared_memory_bindings(config,before,after))
        verified = await owner.rpc("groups.state", room_id=room_id, _timeout=6)
    if read_context_binding(verified["context"].get("notes")) != entry:
        raise ValueError("memory binding confirmation could not be verified")
    return verified


def _other_project_agent_refs(config, room_id, team_id, asset_ids):
    refs = {asset_id: set() for asset_id in asset_ids}
    directory = state_dir(config)
    if not directory.is_dir():
        return refs
    for path in directory.glob("*.json"):
        if path.stem == room_id:
            continue
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            scope = normalize_shared_memory_bindings(record.get("scope") or {})
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            raise ValueError("sibling project binding is unreadable")
        if scope.get("team_id") != team_id:
            continue
        agents = {
            role.get("agent_id")
            for role in (scope.get("roles") or {}).values()
            if isinstance(role, dict) and isinstance(role.get("agent_id"), str)
        }
        for binding in scope.get("shared_memory_bindings", []):
            asset_id = binding.get("memory_id")
            if binding.get("enabled") and isinstance(asset_id, str):
                refs.setdefault(asset_id, set()).update(agents)
    return refs


def _project_identity(scope):
    return {
        key: scope.get(key)
        for key in ("space_id", "room_id", "authority_epoch", "team_id", "task_id", "roles")
    }


async def _memory_management_command(config, room_id, action, payload, session_id="", owner_subject=""):
    request_id = payload.get("request_id")
    if not isinstance(request_id, str) or not request_id.strip():
        raise ValueError("memory operation request_id is required")
    async with attached(Path(config["ownerHome"])) as owner:
        state = await owner.rpc("groups.state", room_id=room_id, _timeout=6)
        state = await recover_scope_update(owner,state_dir(config),state,
            lambda before,after:sync_shared_memory_bindings(config,before,after))
        if owner_subject:
            owner_subject = _verify_owner_rpc_context(state, room_id, session_id, owner_subject)
        else:
            owner_subject = require_current_room_owner(state, session_id)
        record = _memory_record(config, state, room_id)
        stored_scope = normalize_shared_memory_bindings(record.get("scope") or {})
        if stored_scope.get("authority_epoch") != state.get("room", {}).get("authority_epoch"):
            raise ValueError("project authority epoch is stale")
        scope = _fresh_bound_scope(config, state, record)
        if scope.get("authority_epoch") != state.get("room", {}).get("authority_epoch"):
            raise ValueError("project authority epoch is stale")
        if _project_identity(scope) != _project_identity(stored_scope):
            raise ValueError("project membership or role scope changed; refresh before managing memory")
        if action in {'configure-shared-memory-admin','sync-shared-memory-guidance'}:
            sync_guidance=payload.get('sync_agent_guidance',False)
            if not isinstance(sync_guidance,bool):
                raise ValueError('sync_agent_guidance must be boolean')
            if 'mode' in payload and payload['mode'] not in ('admin_only','all_members'):
                raise ValueError('shared memory writer mode is invalid')
            if action == 'configure-shared-memory-admin':
                updated = configure_shared_memory_admin(config, {'owner_verified':True,'state':state,'scope':scope},
                    payload.get('member_id'), payload.get('expected_scope_digest'),mode=payload.get('mode'))
                if updated != scope:
                    await _save_memory_scope(owner,config,state,record,updated,owner_subject,request_id,session_id or None)
            else:
                if payload.get('expected_scope_digest') != proposal_digest(scope):
                    raise ValueError('shared memory scope changed; refresh before synchronizing Agent guidance')
                updated=scope
                sync_guidance=True
            response={'scope':updated,'request_id':request_id,'scope_digest':proposal_digest(updated)}
            if sync_guidance:
                response['_guidance_pending']={'room':state['room']}
            return response
        asset_ids = shared_memory_binding_ids(scope, enabled_only=False)
        operation_log = load_operation_log(config, room_id)
        config["_active_memory_operation_log"] = operation_log
        previous_operation = operation_log.get(request_id)
        if action == "initialize-shared-memory" and isinstance(previous_operation, dict) and previous_operation.get("status") == "complete":
            previous_asset = previous_operation.get("asset_id")
            current_asset = (scope.get("shared_memory_source") or {}).get("asset_id")
            if (
                previous_operation.get("expected_scope_digest") == payload.get("expected_scope_digest")
                and previous_asset
                and current_asset == previous_asset
            ):
                return {"scope": scope, "request_id": request_id, "reused": True}
            raise ValueError("memory operation request ID conflicts with an earlier initialization")
        operation_fingerprint = hashlib.sha256(json.dumps({
            "action": action,
            "payload": {key: value for key, value in payload.items() if key != "request_id"},
            "proposal_digest": proposal_digest(stored_scope),
            "authority_epoch": state.get("room", {}).get("authority_epoch"),
        }, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()
        if isinstance(previous_operation, dict) and previous_operation.get("operation_fingerprint") not in {None, operation_fingerprint}:
            raise ValueError("memory operation request ID conflicts with an earlier operation")
        operation_log[request_id] = {
            **(previous_operation if isinstance(previous_operation, dict) else {}),
            "operation_fingerprint": operation_fingerprint,
            "proposal_digest": proposal_digest(stored_scope),
            "authority_epoch": state.get("room", {}).get("authority_epoch"),
        }
        context = {
            "scope": scope,
            "previous_scope": stored_scope,
            "other_project_agent_refs": _other_project_agent_refs(
                config, room_id, scope.get("team_id"), asset_ids,
            ),
        }
        if action == "initialize-shared-memory":
            expected_digest = payload.get("expected_scope_digest")
            if not isinstance(expected_digest, str) or expected_digest != proposal_digest(scope):
                raise ValueError("project memory scope changed; refresh before initializing shared memory")
            managed = [
                operation.get("asset_id")
                for operation in operation_log.values()
                if isinstance(operation, dict)
                and operation.get("action") == "create"
                and isinstance(operation.get("asset_id"), str)
            ]
            native_context = {**context, "managed_placeholder_ids": managed}
            loop = asyncio.get_running_loop()

            def persist_initialized_scope(updated_scope):
                future = asyncio.run_coroutine_threadsafe(
                    _save_memory_scope(
                        owner, config, state, record, updated_scope,
                        owner_subject, request_id, session_id or None,
                        expected_scope_digest=payload.get("expected_scope_digest"),
                    ),
                    loop,
                )
                future.result()

            try:
                result = await asyncio.to_thread(
                    initialize_group_source,
                    config,
                    native_context,
                    request_id,
                    source_client=NativeMemoryClient(config),
                    client=MemoryHubClient(config),
                    persist=persist_initialized_scope,
                )
            except Exception:
                save_operation_log(config, room_id, operation_log)
                raise
            operation_log[request_id] = {
                **operation_log.get(request_id, {}),
                "action": action,
                "status": "complete",
                "asset_id": (result.get("shared_memory_source") or {}).get("asset_id"),
                "expected_scope_digest": payload.get("expected_scope_digest"),
            }
            save_operation_log(config, room_id, operation_log)
            return {"scope": result, "request_id": request_id, "reused": False}
        if action == "memory-create":
            try:
                result = create_and_bind_memory(
                    config, context, payload.get("title", ""), payload.get("description", ""),
                    payload.get("purpose", "project_context"), payload.get("priority", 100),
                    payload.get("enabled", True), request_id, operation_log=operation_log,
                )
            except Exception:
                save_operation_log(config, room_id, operation_log)
                raise
            await _save_memory_scope(owner, config, state, record, result, owner_subject, request_id, session_id or None)
            save_operation_log(config, room_id, operation_log)
            return {"scope": result, "request_id": request_id}
        if action == "memory-bind":
            try:
                result = bind_existing_memory(
                    config, context, payload.get("asset_id", ""), payload.get("purpose", "project_context"),
                    payload.get("priority", 100), payload.get("enabled", True), request_id, operation_log=operation_log,
                )
            except Exception:
                save_operation_log(config, room_id, operation_log)
                raise
            if (result.get('shared_memory_source') or {}).get('asset_id')==payload.get('asset_id'):
                result['shared_memory_source']={**result['shared_memory_source'],'enabled':bool(payload.get('enabled',True))}
            await _save_memory_scope(owner, config, state, record, result, owner_subject, request_id, session_id or None)
            save_operation_log(config, room_id, operation_log)
            return {"scope": result, "request_id": request_id}
        if action == "memory-unbind":
            try:
                result = unbind_project_memory(config, context, payload.get("asset_id", ""), request_id, operation_log=operation_log)
            except Exception:
                save_operation_log(config, room_id, operation_log)
                raise
            if (result.get('shared_memory_source') or {}).get('asset_id')==payload.get('asset_id'):
                result['shared_memory_source']={**result['shared_memory_source'],'enabled':False}
            await _save_memory_scope(owner, config, state, record, result, owner_subject, request_id, session_id or None)
            save_operation_log(config, room_id, operation_log)
            return {"scope": result, "request_id": request_id}
        if action == "memory-reconcile":
            try:
                result = reconcile_project_agents(config, context, request_id, operation_log=operation_log)
            except Exception:
                save_operation_log(config, room_id, operation_log)
                raise
            await _save_memory_scope(owner, config, state, record, result, owner_subject, request_id, session_id or None)
            save_operation_log(config, room_id, operation_log)
            return {"scope": result, "request_id": request_id}
        asset_id = payload.get("asset_id", "")
        try:
            if action == "memory-clear":
                result = clear_memory(config, context, asset_id, request_id, operation_log=operation_log)
            elif action == "memory-archive":
                result = archive_memory(config, context, asset_id, request_id, operation_log=operation_log)
                result_scope = {
                **scope,
                "shared_memory_bindings": [
                    {**item, "enabled": False}
                    if item.get("memory_id") == asset_id else item
                    for item in scope.get("shared_memory_bindings", [])
                ],
                }
                if (result_scope.get('shared_memory_source') or {}).get('asset_id')==asset_id:
                    result_scope['shared_memory_source']={**result_scope['shared_memory_source'],'enabled':False}
                await _save_memory_scope(owner, config, state, record, result_scope, owner_subject, request_id, session_id or None)
            elif action == "memory-delete":
                result = delete_memory(config, context, asset_id, request_id, operation_log=operation_log)
                result_scope = remove_shared_memory_binding(scope, asset_id)
                if (result_scope.get('shared_memory_source') or {}).get('asset_id')==asset_id:
                    result_scope['shared_memory_source']={**result_scope['shared_memory_source'],'enabled':False}
                await _save_memory_scope(owner, config, state, record, result_scope, owner_subject, request_id, session_id or None)
            else:
                raise ValueError("unknown memory management action")
        except Exception:
            save_operation_log(config, room_id, operation_log)
            raise
        save_operation_log(config, room_id, operation_log)
        return {"result": result, "request_id": request_id}


def _command_payload(raw_args):
    try:
        payload = json.loads(str(raw_args or ""))
    except (TypeError, ValueError) as error:
        raise ValueError("group binding command payload is invalid") from error
    if not isinstance(payload, dict):
        raise ValueError("group binding command payload is invalid")
    return payload


def group_binding_command(raw_args, session_id="", source=None, **_):
    """Authenticated Desktop bridge for catalog reads and proposal submission."""
    payload = _command_payload(raw_args)
    action = payload.get("action")
    room_id = payload.get("room_id")
    if not isinstance(room_id, str) or not room_id.strip():
        raise ValueError("group binding room_id is required")
    if action not in {"catalog", "roles", "memory-assets", "memory-binding", "memory-status", "memory-status-mode", "prepare", "submit"} | MEMORY_MANAGEMENT_ACTIONS:
        raise ValueError("unknown group binding action")
    config = settings()
    if action == "memory-binding":
        state = asyncio.run(dynamic_room_state(config, room_id))
        record = read_room_binding(state_dir(config), room_id)
        if record is None or read_context_binding(state.get("context", {}).get("notes")) != record:
            return json.dumps({"confirmed": False, "can_manage": False}, ensure_ascii=False)
        try:
            require_current_room_owner(state, session_id)
            can_manage = True
        except ValueError:
            can_manage = False
        if can_manage:
            try:
                members = state.get("room", {}).get("members") or []
                state = asyncio.run(
                    reconcile_bound_room_memory(config, state, members[0] if members else {}, 0)
                )
                record = read_room_binding(state_dir(config), room_id)
            except Exception as error:
                note_error(error)
        return json.dumps({
            "confirmed": True,
            "can_manage": can_manage,
            "scope": normalize_shared_memory_bindings(record.get("scope") or {}),
            "scope_digest": proposal_digest(record.get('scope') or {}),
            "shared_requests": [public_result(row) for row in list_room_requests(config,record['scope'])],
            "memory_sync_state": record.get("memory_sync_state", "confirmed"),
        }, ensure_ascii=False)
    if action in MEMORY_MANAGEMENT_ACTIONS:
        with shared_policy_lock(config):
            response=asyncio.run(_memory_management_command(config, room_id, action, payload, session_id))
        return json.dumps(_finish_memory_guidance(config,room_id,payload,response,session_id),ensure_ascii=False)
    if action == "catalog":
        state = asyncio.run(dynamic_room_state(config, room_id))
        return json.dumps({"room": state["room"], "catalog": dynamic_catalog(config)}, ensure_ascii=False)
    if action == "roles":
        task_id = payload.get("task_id")
        if not isinstance(task_id, str) or not task_id.strip():
            raise ValueError("group binding task_id is required")
        state = asyncio.run(dynamic_room_state(config, room_id))
        return json.dumps({"room": state["room"], "options": dynamic_role_options(config, task_id)}, ensure_ascii=False)
    if action == "memory-assets":
        team_id = payload.get("team_id")
        if not isinstance(team_id, str) or not team_id.strip():
            raise ValueError("group binding team_id is required")
        state = asyncio.run(dynamic_room_state(config, room_id))
        record = read_room_binding(state_dir(config), room_id)
        if record is not None and read_context_binding(state.get("context", {}).get("notes")) == record:
            bound_team_id = normalize_shared_memory_bindings(record.get("scope") or {}).get("team_id")
            if bound_team_id != team_id:
                raise ValueError("memory assets must belong to the confirmed project Team")
        assets = enrich_l1_content_times(config, team_id, dynamic_memory_assets(config, team_id))
        note_trace("memory-assets", room=room_id, team=team_id, count=len(assets))
        return json.dumps({"assets": assets}, ensure_ascii=False)
    if action == "memory-status":
        rows = memory_status_rows(config, room_id, payload.get("limit", 50))
        return json.dumps({"statuses": rows, "notice_mode": _memory_status_notice_mode(config)}, ensure_ascii=False)
    if action == "memory-status-mode":
        return json.dumps({"notice_mode": _set_memory_status_notice_mode(config, payload.get("mode"))}, ensure_ascii=False)
    if action == "prepare":
        team_id = payload.get("team_id")
        task_id = payload.get("task_id")
        selections = payload.get("selections")
        if not isinstance(team_id, str) or not isinstance(task_id, str) or not isinstance(selections, dict):
            raise ValueError("group binding proposal fields are required")
        state = asyncio.run(dynamic_room_state(config, room_id))
        scope = resolve_dynamic_scope(
            config, state["room"], team_id, task_id, selections,
            payload.get("shared_memory_id"),
            payload.get("shared_memory_bindings"),
        )
        return json.dumps({"room": state["room"], "proposal": build_role_proposal(scope)}, ensure_ascii=False)
    proposal = payload.get("proposal")
    if not isinstance(proposal, dict):
        raise ValueError("group binding proposal is required")
    scope = proposal.get("scope") or {}
    nonce = uuid4().hex
    state = asyncio.run(dynamic_room_state(config, room_id))
    try:
        owner_subject = require_current_room_owner(state, session_id)
    except ValueError:
        return "无法验证当前 WebApp 会话属于所选群房主，本回合未写入绑定"
    note_trace(
        "approval",
        room=room_id,
        task=scope.get("task_id"),
        approved=True,
        owner_subject=owner_subject,
        callback_choice="webapp-owner-submit",
        approval_message="authenticated room-owner submission",
    )
    return asyncio.run(save_dynamic_binding(
        config, room_id, proposal, nonce, event_prefix="webapp-owner-approved", session_id=session_id,
    ))


def project_scope(config, room, project_id):
    project = projects(config).get(project_id)
    if project is None:
        raise ValueError("unknown project")
    task = call_meta(config, "task/get", {"task_id": project["task_id"]})
    if task.get("status") != "running" or task.get("team_id") != project["team_id"]:
        raise ValueError("project Task is unavailable")
    teams = call_meta(config, "team/list", {"user_id": config["userId"]})["items"]
    if not any(item.get("team_id") == project["team_id"] and item.get("status") == "active"
               for item in teams):
        raise ValueError("project Team is unavailable")
    links = call_meta(config, "task-agent/list", {"task_id": project["task_id"]})
    if links.get("total") != len(links.get("items", [])):
        raise ValueError("project role catalog is incomplete")
    roles = {}
    for member in room["members"]:
        configured = project["roles"].get(member["member_id"]) or project["roles"].get(member["handle"])
        if configured is None:
            raise ValueError(f"role is not configured for {member['handle']}")
        matching = [
            link for link in links["items"]
            if link.get("role_in_task") == member["handle"]
            and link.get("agent_id") == configured["agent_id"]
            and link.get("status") == "active"
        ]
        if len(matching) != 1:
            raise ValueError(f"active role claim is missing for {member['handle']}")
        agent = call_meta(config, "agent/get", {"agent_id": configured["agent_id"]})
        if agent.get("status") != "active" or agent.get("team_id") != project["team_id"]:
            raise ValueError(f"agent is unavailable for {member['handle']}")
        roles[member["member_id"]] = {
            "profile": member["profile"],
            "handle": member["handle"],
            "agent_id": configured["agent_id"],
            "task_link_id": matching[0].get("id"),
            "conversation_id": configured["conversation_id"].replace(
                "{room_id}", room["room_id"]).replace("{project_id}", project_id).replace(
                "{member_id}", member["member_id"]),
        }
    scope = {
        "space_id": project["space_id"],
        "room_id": room["room_id"],
        "authority_epoch": room["authority_epoch"],
        "team_id": project["team_id"],
        "task_id": project["task_id"],
        "roles": roles,
    }
    if project.get("shared_memory_bindings"):
        scope = with_shared_memory_bindings(
            scope,
            project["shared_memory_bindings"],
            dynamic_memory_assets(config, project["team_id"]),
        )
    elif project.get("shared_memory_id"):
        scope = with_shared_memory(
            scope,
            project["shared_memory_id"],
            dynamic_memory_assets(config, project["team_id"]),
        )
    scope = normalize_shared_memory_bindings(scope)
    build_role_proposal(scope)
    return scope


@asynccontextmanager
async def attached(home):
    ready = discover_gateway_endpoint(home)
    if ready.state != "ready" or ready.endpoint is None:
        raise ValueError("local Gateway is unavailable")
    host = urlsplit(ready.endpoint.api_origin).hostname
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("project plugin only connects to a local Gateway")
    from dataclasses import replace
    endpoint = replace(ready.endpoint, control_home=ready.endpoint.control_home or str(home))
    async with connect_gateway(endpoint=endpoint) as client:
        yield client


def state_dir(config):
    return Path(config["ownerHome"]) / "plugins" / "hermes-group-project-binding" / "bindings"


SETUP_ACTIONS = {
    "task-create",
    "agent-create-and-link",
    "task-agent-link",
    "memory-create-draft",
    "setup-preview",
}


def _setup_receipt_path(config, room_id, request_id):
    token = hashlib.sha256(
        f"{room_id}\0{request_id}".encode("utf-8")
    ).hexdigest()
    return state_dir(config) / "setup" / f"{token}.json"


def _setup_request_fingerprint(payload):
    comparable = {
        key: value
        for key, value in payload.items()
        if key not in {"request_id", "session_id", "owner_subject"}
    }
    return hashlib.sha256(
        json.dumps(comparable, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def _load_setup_receipt(config, room_id, request_id):
    path = _setup_receipt_path(config, room_id, request_id)
    if not path.is_file():
        return None
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as error:
        raise ValueError("project setup receipt is unreadable") from error
    if not isinstance(receipt, dict):
        raise ValueError("project setup receipt is invalid")
    return receipt


def _write_setup_receipt(config, room_id, request_id, receipt):
    path = _setup_receipt_path(config, room_id, request_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(receipt, ensure_ascii=False, sort_keys=True),
        encoding="utf-8",
    )
    os.replace(temporary, path)


def _setup_lock_path(config, room_id, request_id):
    return _setup_receipt_path(config, room_id, request_id).with_suffix(".lock")


@contextmanager
def _setup_request_lock(config, room_id, request_id):
    path = _setup_lock_path(config, room_id, request_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(descriptor)
    except FileExistsError as error:
        raise ValueError("project setup request is already in progress") from error
    try:
        yield
    finally:
        try:
            path.unlink()
        except FileNotFoundError:
            pass


def _verify_owner_rpc_context(state, room_id, session_id, owner_subject):
    room = state.get("room") if isinstance(state, dict) else None
    if not isinstance(room, dict) or room.get("room_id") != room_id:
        raise ValueError("setup room does not match the current room")
    has_state_identity = bool(room.get("owner_subject")) or isinstance(
        state.get("authenticated_sessions"), dict
    )
    if has_state_identity:
        verified = require_current_room_owner(state, session_id)
        if verified != owner_subject:
            raise ValueError("host owner identity does not match the room owner")
        return verified
    if not isinstance(owner_subject, str) or not owner_subject.strip():
        raise ValueError("host owner identity is unavailable")
    return owner_subject


def _room_member_identity(state):
    room = state.get("room") if isinstance(state, dict) else {}
    members = room.get("members") if isinstance(room, dict) else []
    return tuple(sorted(
        (
            member.get("member_id"),
            member.get("profile"),
            member.get("handle"),
        )
        for member in members
        if isinstance(member, dict)
    ))


def _setup_context(config, room_id, team_id, task_id=None, *, session_id="", owner_subject=""):
    state = asyncio.run(dynamic_room_state(config, room_id))
    room = state.get("room") or {}
    if owner_subject:
        _verify_owner_rpc_context(state, room_id, session_id, owner_subject)
    team_entry = next(
        (
            item for item in dynamic_catalog(config)
            if item.get("team", {}).get("team_id") == team_id
            and item.get("team", {}).get("status") == "active"
        ),
        None,
    )
    if team_entry is None:
        raise ValueError("selected Team is unavailable")
    task = None
    if task_id:
        task = next(
            (
                item for item in team_entry.get("tasks", [])
                if item.get("task_id") == task_id
                and item.get("team_id") == team_id
                and item.get("status") in {"running", "active"}
            ),
            None,
        )
        if task is None:
            raise ValueError("selected Task is unavailable")
    return state, team_entry.get("team") or {}, task


def read_context_binding(notes):
    return read_context_binding_notes(notes, PREFIX)


async def room_ids(config):
    async with attached(Path(config["ownerHome"])) as owner:
        response = await owner.rpc("groups.list", limit=100, _timeout=6)
    rows = response.get("rooms", response.get("items", []))
    discovered = [row["room_id"] for row in rows if isinstance(row, dict) and row.get("room_id")]
    configured = [room_id for room_id in config.get("rooms", []) if isinstance(room_id, str)]
    return list(dict.fromkeys(discovered + configured))


LOG_PAGE_LIMIT = 500


async def _load_room_events(owner, room_id, required_event_id=None):
    """Load both the binding boundary and the current tail of a paged room log."""
    first = await owner.rpc("groups.log", room_id=room_id, limit=LOG_PAGE_LIMIT, _timeout=6)
    responses = [first]
    if first.get("has_more"):
        latest_seq = first.get("latest_seq")
        if isinstance(latest_seq, int):
            since_seq = max(0, latest_seq - LOG_PAGE_LIMIT + 1)
        else:
            since_seq = first.get("cursor", 0)
        tail = await owner.rpc(
            "groups.log", room_id=room_id, since_seq=since_seq,
            limit=LOG_PAGE_LIMIT, _timeout=6,
        )
        responses.append(tail)

        if required_event_id and not any(
            event.get("event_id") == required_event_id
            for event in merge_room_log_events(*responses)
        ):
            cursor = first.get("cursor")
            seen_cursors = set()
            while isinstance(cursor, int) and cursor not in seen_cursors:
                seen_cursors.add(cursor)
                page = await owner.rpc(
                    "groups.log", room_id=room_id, since_seq=cursor,
                    limit=LOG_PAGE_LIMIT, _timeout=6,
                )
                responses.append(page)
                if any(
                    event.get("event_id") == required_event_id
                    for event in merge_room_log_events(*responses)
                ):
                    break
                next_cursor = page.get("cursor")
                if not isinstance(next_cursor, int) or next_cursor <= cursor:
                    break
                cursor = next_cursor
    return merge_room_log_events(*responses)


async def source_turn(config, session_id, user_message, turn_id="", task_id=""):
    async with attached(HERE.parents[1]) as member_client:
        matches = []
        for room_id in await room_ids(config):
            title = "Group: " + room_id
            listing = await member_client.rpc(
                "session.list", title=title, include_hidden=True, _timeout=6
            )
            if any(
                item.get("session_id") == session_id
                and item.get("source") == "bot_room"
                and item.get("title") == title
                for item in listing.get("sessions", [])
            ):
                matches.append(room_id)
    if not matches:
        return None
    if len(matches) != 1:
        raise ValueError("room session could not be identified")
    room_id = matches[0]

    async with attached(Path(config["ownerHome"])) as owner:
        state = await owner.rpc("groups.state", room_id=room_id, _timeout=6)
        members = state["room"]["members"]
        active_profile = session_key_profile(session_key()) or config.get("profile")
        member = next((item for item in members if item["profile"] == active_profile), None)
        if member is None:
            raise ValueError(f"plugin profile {active_profile} is not a member of room {room_id}")
        binding = read_room_binding(state_dir(config), room_id)
        required_event_id = binding.get("event_id") if isinstance(binding, dict) else None
        events = await _load_room_events(owner, room_id, required_event_id)
    source = select_discussion_source(state, member, events, user_message)
    return state, member, source, events


async def _persist_scope_binding(owner, config, state, room_id, project_id, current, proposal, nonce,
                                 event_prefix="native-approved", owner_subject=""):
    state = await recover_scope_update(owner, state_dir(config), state,
        lambda before, after: sync_shared_memory_bindings(config, before, after))
    existing = read_room_binding(state_dir(config), room_id)
    displayed = read_context_binding(state["context"].get("notes"))
    if isinstance(existing,dict):
        remember_group_scope(config,existing['scope'])
    current = restore_group_scope(config,current)
    proposal = build_role_proposal(current)
    current = normalize_shared_memory_bindings(current)
    if binding_is_current(existing, current, displayed):
        return SAVED
    try:
        current = await sync_shared_memory_bindings(
            config,
            existing.get("scope") if isinstance(existing, dict) else None,
            current,
        )
    except Exception as error:
        note_error(error)
        raise
    owner_subject = (
        owner_subject
        or state.get("room", {}).get("owner_subject")
        or (existing or {}).get("owner_subject")
    )
    entry = {
        "project": project_id,
        "scope": current,
        "proposal": proposal,
        "event_id": event_prefix + "-" + nonce,
        "binding_version": 2,
        "proposal_digest": proposal_digest(current),
        "owner_subject": owner_subject,
        "room_id": room_id,
        "authority_epoch": state.get("room", {}).get("authority_epoch"),
        "space_id": current.get("space_id"),
        "team_id": current.get("team_id"),
        "task_id": current.get("task_id"),
        "shared_memory_bindings": current.get("shared_memory_bindings", []),
        "confirmation_event_id": event_prefix + "-" + nonce,
        "boundary_seq": state.get("context", {}).get("boundary_seq"),
        "memory_sync_state": "confirmed",
    }
    try:
        await save_scope_update(owner,state_dir(config),state,existing,entry,
            lambda before,after:sync_shared_memory_bindings(config,before,after))
    except Exception:
        operation_log = config.get("_active_memory_operation_log")
        operation_id = config.get("_active_memory_operation_id")
        if isinstance(operation_log, dict) and isinstance(operation_id, str):
            operation = operation_log.get(operation_id)
            if isinstance(operation, dict) and operation.get("action") == "create":
                operation["status"] = "orphaned"
                operation["terminal_error"] = "room binding persistence failed after memory creation"
                save_operation_log(config, room_id, operation_log)
        raise
    note_trace("saved", room=room_id, project=project_id, task=current["task_id"])
    remember_group_scope(config,current)
    return SAVED


async def sync_shared_memory_bindings(config, previous_scope, current_scope):
    """Reconcile all enabled project assets before room persistence."""
    previous_scope = normalize_shared_memory_bindings(previous_scope or {})
    current_scope = normalize_shared_memory_bindings(current_scope or {})
    if not shared_memory_binding_ids(previous_scope, enabled_only=False) and not shared_memory_binding_ids(current_scope, enabled_only=False):
        return current_scope
    return reconcile_project_agents(
        config,
        {"scope": current_scope, "previous_scope": previous_scope,
         "other_project_agent_refs":_other_project_agent_refs(config,
             current_scope.get('room_id') or previous_scope.get('room_id'),
             current_scope.get('team_id') or previous_scope.get('team_id'),
             set(shared_memory_binding_ids(current_scope,enabled_only=False)) | set(shared_memory_binding_ids(previous_scope,enabled_only=False)))},
        "persist-" + uuid4().hex,
    )


def _apply_submission_memory_setup(config, room_id, scope, memory_setup, request_id, operation_log):
    if memory_setup is None:
        return normalize_shared_memory_bindings(scope)
    if not isinstance(memory_setup, dict):
        raise ValueError("memory setup draft is invalid")
    mode = memory_setup.get("mode", "private")
    if mode == "private":
        return normalize_shared_memory_bindings(scope)
    if mode == "existing":
        asset_id = memory_setup.get("asset_id")
        if not isinstance(asset_id, str) or not asset_id.strip():
            raise ValueError("shared memory asset_id is required")
        assets = dynamic_memory_assets(config, scope.get("team_id"))
        return with_shared_memory_bindings(scope, [{
            "memory_id": asset_id,
            "purpose": memory_setup.get("purpose", "project_context"),
            "priority": memory_setup.get("priority", 100),
            "enabled": memory_setup.get("enabled", True),
        }], assets)
    if mode != "create":
        raise ValueError("unknown shared memory setup mode")
    context = {
        "scope": normalize_shared_memory_bindings(scope),
        "previous_scope": {},
        "other_project_agent_refs": _other_project_agent_refs(
            config, room_id, scope.get("team_id"), set(),
        ),
        "persist": lambda _scope: None,
    }
    return create_and_bind_memory(
        config,
        context,
        memory_setup.get("title", ""),
        memory_setup.get("description", ""),
        memory_setup.get("purpose", "project_context"),
        memory_setup.get("priority", 100),
        memory_setup.get("enabled", True),
        request_id,
        operation_log=operation_log,
    )


async def save_binding(config, room_id, project_id, initial, proposal, nonce):
    with shared_policy_lock(config):
        return await _save_binding_unlocked(config,room_id,project_id,initial,proposal,nonce)


async def _save_binding_unlocked(config, room_id, project_id, initial, proposal, nonce):
    async with attached(Path(config["ownerHome"])) as owner:
        state = await owner.rpc("groups.state", room_id=room_id, _timeout=6)
        current = project_scope(config, state["room"], project_id)
        try:
            validate_role_proposal(proposal, current)
        except ValueError:
            return "project changed while approval was pending"
        if current != initial:
            return "project changed while approval was pending"
        return await _persist_scope_binding(owner, config, state, room_id, project_id, current, proposal, nonce)


async def save_dynamic_binding(
    config, room_id, proposal, nonce, event_prefix='native-approved', session_id='',
    owner_subject='', request_id='', memory_setup=None,
):
    with shared_policy_lock(config):
        return await _save_dynamic_binding_unlocked(config,room_id,proposal,nonce,event_prefix,session_id,owner_subject,request_id,memory_setup)


async def _save_dynamic_binding_unlocked(
    config,
    room_id,
    proposal,
    nonce,
    event_prefix="native-approved",
    session_id="",
    owner_subject="",
    request_id="",
    memory_setup=None,
):
    """Persist a proposal after re-reading the room and selected Core rows."""
    proposal = dict(proposal)
    scope = proposal.get("scope") or {}
    selections = {
        member_id: {"task_link_id": role.get("task_link_id")}
        for member_id, role in (scope.get("roles") or {}).items()
    }
    async with attached(Path(config["ownerHome"])) as owner:
        state = await owner.rpc("groups.state", room_id=room_id, _timeout=6)
        if session_id:
            owner_subject = _verify_owner_rpc_context(state, room_id, session_id, owner_subject)
        state = await recover_scope_update(owner, state_dir(config), state,
            lambda before, after: sync_shared_memory_bindings(config, before, after))
        current = resolve_dynamic_scope(
            config, state["room"], scope.get("team_id"), scope.get("task_id"), selections,
            scope.get("shared_memory_id"),
            scope.get("shared_memory_bindings"),
        )
        try:
            validate_role_proposal(proposal, current)
        except ValueError:
            return "project changed while approval was pending"
        operation_log = load_operation_log(config, room_id)
        config["_active_memory_operation_log"] = operation_log
        config["_active_memory_operation_id"] = request_id or nonce
        try:
            current = _apply_submission_memory_setup(
                config,
                room_id,
                current,
                memory_setup,
                request_id or nonce,
                operation_log,
            )
            proposal = build_role_proposal(current)
        except Exception:
            save_operation_log(config, room_id, operation_log)
            raise
        save_operation_log(config, room_id, operation_log)
        latest_state = await owner.rpc("groups.state", room_id=room_id, _timeout=6)
        if (
            latest_state.get("room", {}).get("authority_epoch")
            != state.get("room", {}).get("authority_epoch")
            or _room_member_identity(latest_state) != _room_member_identity(state)
        ):
            raise ValueError("project authority or membership changed; refresh before binding")
        _verify_owner_rpc_context(latest_state, room_id, session_id, owner_subject)
        state = latest_state
        return await _persist_scope_binding(
            owner,
            config,
            state,
            room_id,
            scope.get("task_id"),
            current,
            proposal,
            nonce,
            event_prefix,
            owner_subject=owner_subject,
        )


def _host_owner_subject():
    """Return the host identity recorded for an owner-gated plugin RPC."""
    try:
        from gateway.owner_identity import host_owner_subject
        return str(host_owner_subject() or "").strip()
    except Exception:
        return ""


def group_binding_submit_rpc(params, *, session_id=None, **_):
    """Submit through Hermes' owner-gated plugin RPC surface.

    ``session_plugin_rpc`` performs the authenticated ``session:control`` and
    session-owner checks before invoking this handler. The handler therefore
    does not attempt to reconstruct browser identity from ``groups.state``.
    """
    if not isinstance(session_id, str) or not session_id.strip():
        raise ValueError("owner session_id is required")
    payload = _command_payload(json.dumps(params or {}, ensure_ascii=False))
    if payload.get("action") != "submit":
        raise ValueError("group binding RPC only accepts submit")
    room_id = payload.get("room_id")
    proposal = payload.get("proposal")
    request_id = payload.get("request_id")
    if not isinstance(room_id, str) or not room_id.strip():
        raise ValueError("group binding room_id is required")
    if not isinstance(request_id, str) or not request_id.strip():
        raise ValueError("submit request_id is required")
    if not isinstance(proposal, dict):
        raise ValueError("group binding proposal is required")
    owner_subject = _host_owner_subject()
    if not owner_subject:
        raise ValueError("host owner identity is unavailable")
    return asyncio.run(save_dynamic_binding(
        settings(),
        room_id,
        proposal,
        uuid4().hex,
        event_prefix="webapp-owner-approved",
        session_id=session_id,
        owner_subject=owner_subject,
        request_id=request_id,
        memory_setup=payload.get("memory_setup"),
    ))


GROUP_BINDING_QUERY_ACTIONS = {
    "catalog",
    "roles",
    "memory-assets",
    "memory-status",
    "memory-status-mode",
    "prepare",
}


def group_binding_query_rpc(params, *, session_id=None, **_):
    """Read binding-page data through the host-gated plugin RPC path.

    The WebApp cannot rely on ``slash.exec`` being exposed by every Hermes
    desktop host. Keep the existing command handler for native/text clients,
    but give the authenticated panel a direct RPC for its read and prepare
    actions.
    """
    if not isinstance(session_id, str) or not session_id.strip():
        raise ValueError("owner session_id is required")
    payload = _command_payload(json.dumps(params or {}, ensure_ascii=False))
    action = payload.get("action")
    room_id = payload.get("room_id")
    if action not in GROUP_BINDING_QUERY_ACTIONS:
        raise ValueError("unknown group binding query action")
    if not isinstance(room_id, str) or not room_id.strip():
        raise ValueError("group binding room_id is required")
    owner_subject = _host_owner_subject()
    if not owner_subject:
        raise ValueError("host owner identity is unavailable")
    config = settings()
    state = asyncio.run(dynamic_room_state(config, room_id))
    _verify_owner_rpc_context(state, room_id, session_id, owner_subject)
    result = group_binding_command(
        json.dumps(payload, ensure_ascii=False),
        session_id=session_id,
    )
    return _command_payload(result)


def group_binding_setup_rpc(params, *, session_id=None, **_):
    if not isinstance(session_id, str) or not session_id.strip():
        raise ValueError("owner session_id is required")
    payload = _command_payload(json.dumps(params or {}, ensure_ascii=False))
    room_id = payload.get("room_id")
    request_id = payload.get("request_id")
    if not isinstance(room_id, str) or not room_id.strip():
        raise ValueError("group binding room_id is required")
    if not isinstance(request_id, str) or not request_id.strip():
        raise ValueError("project setup request_id is required")
    if not _host_owner_subject():
        raise ValueError("host owner identity is unavailable")
    config = settings()
    with _setup_request_lock(config, room_id, request_id):
        return _group_binding_setup_rpc_unlocked(payload, session_id=session_id)


def _group_binding_setup_rpc_unlocked(params, *, session_id=None, **_):
    """Create or link project metadata after the host owner gate succeeds."""
    if not isinstance(session_id, str) or not session_id.strip():
        raise ValueError("owner session_id is required")
    payload = _command_payload(json.dumps(params or {}, ensure_ascii=False))
    action = payload.get("action")
    if action not in SETUP_ACTIONS:
        raise ValueError("unknown project setup action")
    room_id = payload.get("room_id")
    request_id = payload.get("request_id")
    if not isinstance(room_id, str) or not room_id.strip():
        raise ValueError("group binding room_id is required")
    if not isinstance(request_id, str) or not request_id.strip():
        raise ValueError("project setup request_id is required")
    owner_subject = _host_owner_subject()
    if not owner_subject:
        raise ValueError("host owner identity is unavailable")
    config = settings()
    fingerprint = _setup_request_fingerprint(payload)
    existing = _load_setup_receipt(config, room_id, request_id)
    if existing is not None:
        if existing.get("fingerprint") != fingerprint:
            raise ValueError("project setup request ID conflicts with an earlier operation")
        if existing.get("status") == "agent-created-link-failed" and action == "agent-create-and-link":
            team_id = existing.get("team_id") or payload.get("team_id")
            task_id = existing.get("task_id") or payload.get("task_id")
            state, _team, _task = _setup_context(
                config,
                room_id,
                team_id,
                task_id,
                session_id=session_id,
                owner_subject=owner_subject,
            )
            agent = existing.get("agent")
            role_in_task = payload.get("role_in_task")
            if not isinstance(agent, dict) or not isinstance(role_in_task, str) or not role_in_task.strip():
                raise ValueError("project setup retry receipt is invalid")
            linked = link_task_agent(config, task_id, agent.get("agent_id"), role_in_task.strip())
            if linked.get("task_id") != task_id or linked.get("agent_id") != agent.get("agent_id"):
                raise ValueError("Task-Agent link does not match the selected project")
            result = {
                "action": action,
                "request_id": request_id,
                "reused": False,
                "agent": agent,
                "task_agent": linked,
            }
            _write_setup_receipt(config, room_id, request_id, {
                **existing,
                "status": "complete",
                "result": result,
            })
            return result
        result = existing.get("result")
        if not isinstance(result, dict):
            raise ValueError("project setup receipt is invalid")
        return {**result, "reused": True}

    team_id = payload.get("team_id")
    if not isinstance(team_id, str) or not team_id.strip():
        raise ValueError("project setup team_id is required")
    state, team, task = _setup_context(
        config,
        room_id,
        team_id,
        payload.get("task_id"),
        session_id=session_id,
        owner_subject=owner_subject,
    )
    room = state.get("room") or {}
    base_receipt = {
        "fingerprint": fingerprint,
        "action": action,
        "request_id": request_id,
        "owner_subject": owner_subject,
        "room_id": room_id,
        "authority_epoch": room.get("authority_epoch"),
        "team_id": team_id,
    }

    if action == "setup-preview":
        result = {
            "action": action,
            "request_id": request_id,
            "reused": False,
            "team": team,
            "task": task,
        }
        _write_setup_receipt(config, room_id, request_id, {**base_receipt, "result": result})
        return result

    if action == "memory-create-draft":
        title = payload.get("title")
        if not isinstance(title, str) or not title.strip():
            raise ValueError("shared memory title is required")
        created = MemoryHubClient(config).create_asset(
            team_id,
            title.strip(),
            str(payload.get("description") or "").strip(),
        )
        if created.get("team_id") != team_id or not isinstance(created.get("id"), str) or not created["id"].strip():
            raise ValueError("created shared memory asset is outside the selected Team")
        result = {
            "action": action,
            "request_id": request_id,
            "reused": False,
            "memory_asset": created,
        }
        _write_setup_receipt(config, room_id, request_id, {**base_receipt, "result": result})
        return result

    if action == "task-create":
        title = payload.get("title")
        if not isinstance(title, str) or not title.strip():
            raise ValueError("project setup Task title is required")
        created = create_task(
            config,
            team_id,
            title.strip(),
            description=str(payload.get("description") or ""),
            source_type=str(payload.get("source_type") or ""),
            source_url=str(payload.get("source_url") or ""),
            risk_level=str(payload.get("risk_level") or ""),
            metadata_json=json.dumps(
                {"hermes_plugin": "hermes-group-project-binding", "request_id": request_id},
                ensure_ascii=False,
                sort_keys=True,
            ),
        )
        if created.get("team_id") != team_id:
            raise ValueError("created Task is outside the selected Team")
        result = {
            "action": action,
            "request_id": request_id,
            "reused": False,
            "task": created,
        }
        _write_setup_receipt(config, room_id, request_id, {**base_receipt, "result": result})
        return result

    task_id = payload.get("task_id")
    if not isinstance(task_id, str) or not task_id.strip():
        raise ValueError("project setup task_id is required")
    if task is None:
        raise ValueError("selected Task is unavailable")
    role_in_task = payload.get("role_in_task")
    if not isinstance(role_in_task, str) or not role_in_task.strip():
        raise ValueError("project setup role_in_task is required")
    members = room.get("members") or []
    if not any(
        role_in_task in {member.get("member_id"), member.get("handle")}
        for member in members
    ):
        raise ValueError("project setup role is not a current room member")

    if action == "agent-create-and-link":
        name = payload.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("project setup Agent name is required")
        created_agent = create_agent(
            config,
            team_id,
            name.strip(),
            description=str(payload.get("description") or ""),
            prompt=str(payload.get("prompt") or ""),
            visibility=str(payload.get("visibility") or "private"),
            metadata_json=json.dumps(
                {"hermes_plugin": "hermes-group-project-binding", "request_id": request_id},
                ensure_ascii=False,
                sort_keys=True,
            ),
        )
        if created_agent.get("team_id") != team_id:
            raise ValueError("created Agent is outside the selected Team")
        try:
            linked = link_task_agent(config, task_id, created_agent["agent_id"], role_in_task.strip())
        except Exception:
            _write_setup_receipt(config, room_id, request_id, {
                **base_receipt,
                "task_id": task_id,
                "agent": created_agent,
                "status": "agent-created-link-failed",
            })
            raise
        if linked.get("task_id") != task_id or linked.get("agent_id") != created_agent["agent_id"]:
            raise ValueError("created Task-Agent link does not match the selected project")
        result = {
            "action": action,
            "request_id": request_id,
            "reused": False,
            "agent": created_agent,
            "task_agent": linked,
        }
        _write_setup_receipt(config, room_id, request_id, {
            **base_receipt, "task_id": task_id, "result": result,
        })
        return result

    agent_id = payload.get("agent_id")
    if not isinstance(agent_id, str) or not agent_id.strip():
        raise ValueError("project setup agent_id is required")
    agent = get_agent(config, agent_id)
    if agent.get("team_id") != team_id or agent.get("status") not in {"active", "running"}:
        raise ValueError("selected Agent is unavailable")
    linked = link_task_agent(config, task_id, agent_id, role_in_task.strip())
    if linked.get("task_id") != task_id or linked.get("agent_id") != agent_id:
        raise ValueError("Task-Agent link does not match the selected project")
    result = {
        "action": action,
        "request_id": request_id,
        "reused": False,
        "agent": agent,
        "task_agent": linked,
    }
    _write_setup_receipt(config, room_id, request_id, {
        **base_receipt, "task_id": task_id, "result": result,
    })
    return result


def group_binding_agent_rpc(params, *, session_id=None, **_):
    """Edit existing native profiles through the authenticated host owner gate."""
    if not isinstance(session_id, str) or not session_id.strip():
        raise ValueError("owner session_id is required")
    owner_subject = _host_owner_subject()
    if not owner_subject:
        raise ValueError("host owner identity is unavailable")
    payload = _command_payload(json.dumps(params or {}, ensure_ascii=False))
    action = payload.get("action")
    if action not in {"get", "update", "refresh"}:
        raise ValueError("unknown Agent profile action")
    room_id = payload.get("room_id")
    if not isinstance(room_id, str) or not room_id.strip():
        raise ValueError("group binding room_id is required")
    if not payload.get("task_id"):
        raise ValueError("Agent profile task_id is required")
    config = settings()
    with ExitStack() as operation:
        with shared_policy_lock(config):
            state, _team, _task = _setup_context(
                config, room_id, payload.get("team_id"), payload.get("task_id"),
                session_id=session_id, owner_subject=owner_subject,
            )
            result = read_agent_profile(config, state["room"], payload)
            if action == "get":
                return result
            if not result["editable"]:
                raise ValueError("只有腾讯 Agent 所有者可以修改或刷新其资料")
            # A slow old refresh must finish before the next edit can begin.
            operation.enter_context(agent_profile_lock(config, result["agent"]["agent_id"]))
            if action == "update":
                result = save_agent_profile(config, state["room"], payload, state_dir(config) / "agent-edits")
        # Refresh is outside the policy lock, but retains the same-Agent lock.
        try:
            result["refresh"] = refresh_profile_sessions(config, result["agent"]["agent_id"], state_dir(config))
        except Exception:
            # Saving is already complete. A cache/config failure must not disguise it.
            result["refresh"] = {"status": "pending", "total": 0, "refreshed": 0, "missing": 0, "failed": 1}
    return result


async def _current_guidance_room(config,room_id,scope,session_id,owner_subject):
    """Read fresh authority without holding a global lock during native I/O.

    A concurrent binding transaction is rejected as unavailable; reconciliation
    belongs to the normal locked owner path, never this read-only check.
    """
    async with attached(Path(config['ownerHome'])) as owner:
        state=await owner.rpc('groups.state',room_id=room_id,_timeout=6)
    if owner_subject:
        _verify_owner_rpc_context(state,room_id,session_id,owner_subject)
    else:
        require_current_room_owner(state,session_id)
    record=_memory_record(config,state,room_id)
    current=_fresh_bound_scope(config,state,record)
    if current != record['scope'] or proposal_digest(current) != proposal_digest(scope):
        raise ValueError('project authority changed before Agent guidance synchronization')
    return state['room']


def _finish_memory_guidance(config,room_id,payload,response,session_id,owner_subject=''):
    pending=response.pop('_guidance_pending',None)
    if pending is not None:
        try:
            response['guidance_sync']=sync_group_guidance(config,pending['room'],response['scope'],
                payload['request_id'],state_dir(config),revalidate=lambda:asyncio.run(
                    _current_guidance_room(config,room_id,response['scope'],session_id,owner_subject)))
        except Exception:
            response['guidance_sync']={'status':'partial','agents':{},'error_code':'native_guidance_sync_failed'}
    return response


def group_binding_memory_rpc(params, *, session_id=None, **_):
    """Read or mutate project memory through the host owner gate."""
    if not isinstance(session_id, str) or not session_id.strip():
        raise ValueError("owner session_id is required")
    payload = _command_payload(json.dumps(params or {}, ensure_ascii=False))
    action = payload.get("action")
    room_id = payload.get("room_id")
    if not isinstance(room_id, str) or not room_id.strip():
        raise ValueError("group binding room_id is required")
    config = settings()
    owner_subject = _host_owner_subject()
    if not owner_subject:
        raise ValueError("host owner identity is unavailable")
    if action == "memory-binding":
        state = asyncio.run(dynamic_room_state(config, room_id))
        record = read_room_binding(state_dir(config), room_id)
        if record is None or read_context_binding(state.get("context", {}).get("notes")) != record:
            return {"confirmed": False, "can_manage": False}
        _verify_owner_rpc_context(state, room_id, session_id, owner_subject)
        return {
            "confirmed": True,
            "can_manage": True,
            "scope": normalize_shared_memory_bindings(record.get("scope") or {}),
            "scope_digest": proposal_digest(record.get('scope') or {}),
            "shared_requests": [public_result(row) for row in list_room_requests(config,record['scope'])],
            "memory_sync_state": record.get("memory_sync_state", "confirmed"),
        }
    if action not in MEMORY_MANAGEMENT_ACTIONS:
        raise ValueError("unknown memory management action")
    with shared_policy_lock(config):
        response=asyncio.run(_memory_management_command(
            config, room_id, action, payload, session_id=session_id, owner_subject=owner_subject,
        ))
    return _finish_memory_guidance(config,room_id,payload,response,session_id,owner_subject)


def approval_answer(pattern_key="", choice="", **_):
    if pattern_key in APPROVALS:
        APPROVALS[pattern_key] = choice


def _binding_for_turn(config, state, member, source, events):
    room_id = state["room"]["room_id"]
    record = read_room_binding(state_dir(config), room_id)
    displayed = read_context_binding(state["context"].get("notes"))
    if record is None or displayed != record:
        note_error(ValueError(
            "room binding mismatch "
            f"record={record is not None} displayed={displayed is not None} "
            f"equal={displayed == record} room={room_id}"
        ))
        raise ValueError("room project is not confirmed")
    if record.get("memory_sync_state") == "failed":
        raise ValueError("shared memory synchronization is unavailable")
    boundary = next(event for event in events if event["event_id"] == record["event_id"])
    if source["seq"] <= boundary["seq"]:
        raise ValueError("message belongs before the project confirmation")
    if "proposal" in record:
        stored_scope = record["scope"]
        selections = {
            member_id: {"task_link_id": role.get("task_link_id")}
            for member_id, role in stored_scope.get("roles", {}).items()
        }
        current = resolve_dynamic_scope(
            config, state["room"], stored_scope.get("team_id"), stored_scope.get("task_id"), selections,
            stored_scope.get("shared_memory_id"),
            stored_scope.get("shared_memory_bindings"),
        )
    else:
        current = project_scope(config, state["room"], record["project"])
    current = preserve_shared_memory_settings(current,record['scope'])
    current['shared_memory_bindings'] = record['scope'].get('shared_memory_bindings',[])
    if current != record["scope"]:
        raise ValueError("room project scope changed")
    if "proposal" in record:
        validate_role_proposal(record["proposal"], current)
    if member["member_id"] not in current["roles"]:
        raise ValueError("member is absent from the confirmed project")
    note_trace("routed", room=room_id, project=record["project"], task=current["task_id"],
               member=member["member_id"])
    return {"project": record["project"], "scope": current,
            "source_text": source["payload"]["text"]}


def _memory_observation_context(config, session_id, user_message, task_id=""):
    """Resolve a bound bot-room turn into a metadata-only memory observation."""
    if session_surface() != "bot_room" or not isinstance(user_message, str):
        return None
    current = asyncio.run(source_turn(config, session_id, user_message, task_id=task_id))
    if current is None:
        return None
    state, member, source, events = current
    binding = _binding_for_turn(config, state, member, source, events)
    record = read_room_binding(state_dir(config), state["room"]["room_id"])
    if not isinstance(record, dict) or not record.get("event_id"):
        return None
    scope = binding["scope"]
    scopes = {}
    expected = []
    for member_id, role in (scope.get("roles") or {}).items():
        expected.append(member_id)
        scopes[member_id] = {
            "team_id": scope["team_id"],
            "agent_id": role["agent_id"],
            "user_id": config.get("userId", ""),
            "task_id": scope["task_id"],
            "conversation_id": role["conversation_id"],
            "binding_revision": record["event_id"],
        }
    return TurnObservationContext(
        surface="bot_room",
        room_id=state["room"]["room_id"],
        authority_epoch=int(state["room"]["authority_epoch"]),
        source_event_seq=int(source["seq"]),
        binding_revision=str(record["event_id"]),
        expected_member_ids=tuple(expected),
        scopes=scopes,
        observed_after=time.time(),
    )


def observe_memory_before_turn(session_id="", turn_id="", user_message=None, **kwargs):
    """Capture read-only L1 baselines before the turn can be extracted."""
    try:
        config = settings()
        if not bool((config.get("memoryStatus") or {}).get("enabled", False)):
            return None
        context = _memory_observation_context(
            config, session_id, user_message, task_id=kwargs.get("task_id", "")
        )
        if context is None:
            return None
        _remember_memory_status_context((session_id, turn_id), context)
        _memory_status_coordinator(config).prepare(context)
    except Exception as error:
        note_error(error)
    return None


def observe_memory_after_turn(session_id="", turn_id="", user_message=None, **kwargs):
    """Observe a completed bound room turn without modifying model input or L1."""
    try:
        config = settings()
        if not bool((config.get("memoryStatus") or {}).get("enabled", False)):
            return None
        context = MEMORY_STATUS_CONTEXTS.pop((session_id, turn_id), None)
        if context is None:
            context = _memory_observation_context(
                config, session_id, user_message, task_id=kwargs.get("task_id", "")
            )
        if context is None:
            return None
        _memory_status_coordinator(config).observe(context)
    except Exception as error:
        note_error(error)
    return None


def _status_for_room(config, state, member, source, events):
    """Read and validate the current room binding without routing a model turn."""
    room_id = state["room"]["room_id"]
    record = read_room_binding(state_dir(config), room_id)
    displayed = read_context_binding(state["context"].get("notes"))
    if record is None:
        return result(format_binding_status("unbound", None, None,
                                            "当前房间没有持久化绑定"))
    if displayed != record:
        return result(format_binding_status(
            "stale", record.get("project"), record.get("scope"),
            "房间上下文与持久化绑定不一致"))
    if record.get("memory_sync_state") == "failed":
        return result(format_binding_status(
            "stale", record.get("project"), record.get("scope"),
            "共享记忆同步失败，项目记忆已关闭"))
    try:
        boundary = next(event for event in events if event["event_id"] == record["event_id"])
        if source["seq"] <= boundary["seq"]:
            raise ValueError("当前消息早于绑定确认")
        if "proposal" in record:
            stored_scope = record["scope"]
            selections = {
                member_id: {"task_link_id": role.get("task_link_id")}
                for member_id, role in stored_scope.get("roles", {}).items()
            }
            current = resolve_dynamic_scope(
                config, state["room"], stored_scope.get("team_id"), stored_scope.get("task_id"), selections,
                stored_scope.get("shared_memory_id"),
                stored_scope.get("shared_memory_bindings"),
            )
        else:
            current = project_scope(config, state["room"], record["project"])
        current = preserve_shared_memory_settings(current,record['scope'])
        current['shared_memory_bindings'] = record['scope'].get('shared_memory_bindings',[])
        if current != record["scope"]:
            raise ValueError("项目范围已变化")
        if "proposal" in record:
            validate_role_proposal(record["proposal"], current)
        if member["member_id"] not in current["roles"]:
            raise ValueError("当前成员不在绑定角色中")
    except (KeyError, StopIteration, TypeError, ValueError):
        return result(format_binding_status(
            "stale", record.get("project"), record.get("scope"),
            "当前绑定与房间或 Core 元数据不一致"))
    return result(format_binding_status("confirmed", record["project"], current))


def confirm_or_route(session_id, turn_id, user_message=None, **_):
    if session_surface() != "bot_room" or not isinstance(user_message, str):
        return None
    task_id = _.get('task_id', '')
    SCOPES.pop(session_id, None)
    try:
        try:
            config = settings()
        except FileNotFoundError:
            return None
        current = asyncio.run(source_turn(config, session_id, user_message, turn_id, task_id))
        if current is None:
            return None
        state, member, source, events = current
        existing_record = read_room_binding(state_dir(config), state["room"]["room_id"])
        if existing_record is not None and parse_project_command(source["payload"]["text"]) is None:
            state = asyncio.run(
                reconcile_bound_room_memory(config, state, member, source["seq"])
            )
        status_command = parse_status_command(source["payload"]["text"])
        if status_command is not None:
            _mode, handle = status_command
            if handle != member["handle"]:
                return None
            return _status_for_room(config, state, member, source, events)
        command = parse_project_command(source["payload"]["text"])
        if command is None:
            record = read_room_binding(state_dir(config), state["room"]["room_id"])
            if record is None and read_context_binding(state["context"].get("notes")) is None:
                return None
            scope = _binding_for_turn(config, state, member, source, events)
            SCOPES[session_id] = (turn_id, member["member_id"], scope)
            note_trace('headers',room=scope['scope'].get('room_id'),project=scope.get('project'),
                task=scope['scope'].get('task_id'),member=member['member_id'],turn_id=turn_id,
                **binding_headers(scope,member['member_id']))
            from gateway.session_context import bound_session_key
            profile = session_key_profile(bound_session_key())
            snapshot_key = (profile, session_id, turn_id)
            snapshot = capture_turn_snapshot(state, member, scope['scope'], {
                'profile':profile,'session_id':session_id,'turn_id':turn_id,'binding_confirmed':True,
            })
            snapshot['confirmation_event_id'] = read_room_binding(state_dir(config),state['room']['room_id'])['event_id']
            SHARED_TURN_SNAPSHOTS.setdefault(snapshot_key,snapshot)
            if len(SHARED_TURN_SNAPSHOTS) > 1024:
                SHARED_TURN_SNAPSHOTS.pop(next(iter(SHARED_TURN_SNAPSHOTS)))
            shared_rows = _resume_shared_requests(config, {
                'profile':profile,'session_id':session_id,'turn_id':turn_id,
                'session_key':bound_session_key(),
                # Internal observation only: recovery never invokes the writer.
                'tool_call_id':'shared-memory-resume',
            },scope['scope'])
            scope['admin_reviews'] = pending_admin_reviews(scope['scope'],member['member_id'],shared_rows)
            observe_memory_before_turn(
                session_id=session_id,
                turn_id=turn_id,
                user_message=user_message,
                task_id=task_id,
            )
            return None
        mode, project_id, handle = command
        if handle != member["handle"]:
            return result("本回合不是当前成员的项目确认")
        project = projects(config).get(project_id)
        if project is None:
            return result("项目不存在，本回合未发出模型请求")
        initial = project_scope(config, state["room"], project_id)
        proposal = build_role_proposal(initial)
        nonce = uuid4().hex
        key = "hermes-project-binding:" + state["room"]["room_id"] + ":" + project_id + ":" + nonce
        pattern = "plugin_rule:" + key
        APPROVALS[pattern] = None
        summary = f"确认群项目 {project_id} · Team {initial['team_id']} · Task {initial['task_id']} · 提案 {proposal['digest'][:12]}"
        for role in initial["roles"].values():
            summary += f" · {role['handle']} {role['agent_id']}"
        try:
            request_tool_approval("group_project_binding", summary, rule_key=key)
        finally:
            choice = APPROVALS.pop(pattern, None)
        if choice != "once":
            return result("没有收到本次房主确认，本回合未发出模型请求")
        message = asyncio.run(save_binding(config, state["room"]["room_id"], project_id, initial, proposal, nonce))
        return result(message)
    except Exception as error:
        note_error(error)
        return result(BLOCKED)


def apply_scope(request, session_id, turn_id, **_):
    active = SCOPES.get(session_id)
    if active is None or active[0] != turn_id:
        return None
    _, member_id, binding = active
    headers = dict(request.get("extra_headers") or {})
    headers.update(binding_headers(binding, member_id))
    messages = list(request.get('messages') or ())
    instruction = MANAGED_MEMORY_CONTEXT_MARKER + shared_memory_instruction(
        binding['scope'], member_id, binding.get('admin_reviews',())
    )
    managed_indices = [
        index for index, item in enumerate(messages)
        if isinstance(item, dict) and item.get('role') == 'system'
        and isinstance(item.get('content'), str)
        and item['content'].startswith(MANAGED_MEMORY_CONTEXT_MARKER)
    ]
    if managed_indices:
        first = managed_indices[0]
        updated = []
        for index, item in enumerate(messages):
            if index == first:
                updated.append({**item, 'content':instruction})
            elif index not in managed_indices:
                updated.append(item)
        messages = updated
    else:
        insert_at = next((index for index, item in enumerate(messages)
                          if not (isinstance(item, dict) and item.get('role') == 'system')),
                         len(messages))
        messages.insert(insert_at, {'role':'system', 'content':instruction})
    return {"request": {**request, "messages":messages, "extra_headers":headers}}


async def _shared_runtime(config, host):
    snapshot = SHARED_TURN_SNAPSHOTS.get((host['profile'],host['session_id'],host['turn_id']))
    if snapshot is None:
        raise ValueError('当前回合没有已确认的群项目身份，请在群内新回合调用')
    async with attached(Path(config['ownerHome'])) as owner:
        state = await owner.rpc('groups.state',room_id=snapshot['room_id'],_timeout=6)
        state = await recover_scope_update(owner,state_dir(config),state,
            lambda before,after:sync_shared_memory_bindings(config,before,after))
    record = _memory_record(config,state,snapshot['room_id'])
    if snapshot.get('confirmation_event_id') != record.get('event_id'):
        raise ValueError('group project was confirmed again since this turn began')
    scope = _fresh_bound_scope(config,state,record)
    if scope != record['scope']:
        raise ValueError('群项目绑定已变化，请刷新后在新回合调用')
    matches = [m for m in state['room']['members'] if m.get('member_id') == snapshot['member_id']]
    if len(matches) != 1:
        raise ValueError('当前成员已不在群内')
    return {**host,'state':state,'member':matches[0],'scope':scope,
            'turn_snapshot':snapshot,'binding_confirmed':True,'record':record}


async def _persist_shared_scope(config, runtime, scope, request_id):
    async with attached(Path(config['ownerHome'])) as owner:
        latest = await owner.rpc('groups.state',room_id=runtime['scope']['room_id'],_timeout=6)
        current = _memory_record(config,latest,runtime['scope']['room_id'])
        if current['scope'] != runtime['scope'] or latest['room'].get('authority_epoch') != runtime['scope']['authority_epoch']:
            raise ValueError('group binding changed before public source activation')
        return await _save_memory_scope(owner,config,latest,current,scope,current.get('owner_subject',''),request_id)


def _activate_shared_request(config, runtime, reader, row):
    operations = load_operation_log(config,reader['room_id'])
    managed = [op['asset_id'] for op in operations.values() if op.get('action') == 'create' and op.get('asset_id')]
    context = {**reader,'managed_placeholder_ids':managed,
        'other_project_agent_refs':_other_project_agent_refs(config,reader['room_id'],reader['team_id'],shared_memory_binding_ids(reader['scope'],enabled_only=False))}
    def persist(scope):
        if scope != runtime['scope']:
            asyncio.run(_persist_shared_scope(config,runtime,scope,row['request_id']))
            runtime['scope'] = scope
    activate_group_source(config,context,row['source'],row['request_id'],persist=persist)


def _shared_status_for_runtime(config, runtime, request_id, *, acknowledge_review=False):
    client = NativeMemoryClient(config)
    return shared_request_status(config,runtime,request_id,
        activate=lambda reader,row:_activate_shared_request(config,runtime,reader,row),
        recall=client.verify_members,acknowledge_review=acknowledge_review)


def _resume_shared_requests(config, host, scope):
    rows=list_room_requests(config,scope,limit=None)
    for row in rows:
        if request_needs_monitor(row):
            _start_shared_monitor(config,host,row['request_id'])
    return rows


def _poll_shared_request(config, host, request_id):
    with shared_policy_lock(config):
        runtime = asyncio.run(_shared_runtime(config,host))
        result = _shared_status_for_runtime(config,runtime,request_id)
    if result['status'] == 'verified':
        if (config.get('memoryStatus') or {}).get('groupNoticeEnabled') and MEMORY_STATUS_CONTEXT is not None and claim_request_notice(config,request_id):
            try:
                handle = MEMORY_STATUS_CONTEXT.post_message('🧠 L1 已写入：公共记忆；全部群成员共享读取已验证。')
                pending = bool(getattr(handle,'pending',False))
                update_request(config,request_id,notice_status='unknown' if pending else ('sent' if getattr(handle,'ok',False) else 'failed'),
                    notice_error_code=getattr(handle,'error',None),notice_message_id=getattr(handle,'message_id',None))
            except Exception:
                update_request(config,request_id,notice_status='unknown',notice_error_code='delivery_outcome_unknown')
        return True
    return result['status'] == 'failed'


def _start_shared_monitor(config, host, request_id):
    with SHARED_WORKERS_LOCK:
        running = request_id in SHARED_WORKERS
        SHARED_WORKERS[request_id] = (dict(host),contextvars.copy_context())
        if running:
            return
    def monitor():
        try:
            for _ in range(90):
                time.sleep(2)
                with SHARED_WORKERS_LOCK:
                    active_host, context = SHARED_WORKERS[request_id]
                try:
                    if context.run(_poll_shared_request,config,active_host,request_id):
                        return
                except Exception as error:
                    # A newer admitted turn can replace a stale context on the
                    # next round; it never inherits the earlier writer grant.
                    note_error(error)
        finally:
            with SHARED_WORKERS_LOCK:
                SHARED_WORKERS.pop(request_id,None)
    threading.Thread(target=monitor,daemon=True,name='group-shared-memory').start()


def group_shared_memory_save(args, session_id='', **_):
    try:
        if not isinstance(args,dict) or set(args) != {'content'}:
            raise ValueError('only content is accepted')
        host = current_host_context(session_id)
        config = settings()
        with shared_policy_lock(config):
            runtime = asyncio.run(_shared_runtime(config,host))
            def revalidate():
                resolve_writer_context(config,asyncio.run(_shared_runtime(config,host)))
            result = submit_public_memory(config,runtime,args['content'],save=lambda c,w,text,rid:save_shared_content(c,w,text,rid,revalidate=revalidate))
        _start_shared_monitor(config,host,result['request_id'])
        return json.dumps(result,ensure_ascii=False)
    except Exception as error:
        return json.dumps({'error':str(error)[:240]},ensure_ascii=False)


def group_shared_memory_status(args, session_id='', **_):
    try:
        if not isinstance(args,dict) or set(args) != {'request_id'} or not isinstance(args['request_id'],str):
            raise ValueError('only request_id is accepted')
        host = current_host_context(session_id)
        config = settings()
        with shared_policy_lock(config):
            runtime = asyncio.run(_shared_runtime(config,host))
            result = _shared_status_for_runtime(config,runtime,args['request_id'],acknowledge_review=True)
        active=SCOPES.get(host['session_id'])
        if result.get('admin_review') == 'reviewed' and active and active[0] == host['turn_id'] and active[1] == result.get('reviewed_by'):
            active[2]['admin_reviews']=[r for r in active[2].get('admin_reviews',()) if r.get('request_id') != args['request_id']]
        if request_needs_monitor(result):
            _start_shared_monitor(config,host,args['request_id'])
        return json.dumps(result,ensure_ascii=False)
    except Exception as error:
        return json.dumps({'error':str(error)[:240]},ensure_ascii=False)


def register(ctx):
    global MEMORY_STATUS_CONTEXT
    MEMORY_STATUS_CONTEXT = ctx
    note_trace("loaded", build=BUILD_ID, profile=settings().get("profile"))
    ctx.register_tool(name='group_shared_memory_save',toolset='group_shared_memory',schema=SAVE_SCHEMA,handler=group_shared_memory_save)
    ctx.register_tool(name='group_shared_memory_status',toolset='group_shared_memory',schema=STATUS_SCHEMA,handler=group_shared_memory_status)
    ctx.register_rpc("group-binding.submit", group_binding_submit_rpc)
    ctx.register_rpc("group-binding.query", group_binding_query_rpc)
    ctx.register_rpc("group-binding.setup", group_binding_setup_rpc)
    ctx.register_rpc("group-binding.agent", group_binding_agent_rpc)
    ctx.register_rpc("group-binding.memory", group_binding_memory_rpc)
    ctx.register_rpc("group-binding.repair-tools", group_shared_memory_session_repair_rpc)
    ctx.register_command(
        "group-binding",
        group_binding_command,
        description="Open the dynamic Canonical group project binding flow",
        args_hint="<json>",
    )
    ctx.register_hook("pre_llm_call", confirm_or_route)
    ctx.register_hook("pre_llm_call", observe_memory_before_turn)
    ctx.register_hook("post_llm_call", observe_memory_after_turn)
    ctx.register_hook("post_approval_response", approval_answer)
    ctx.register_middleware("llm_request", apply_scope)

