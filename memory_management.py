"""Transactional project-level management of Team Chat Memory assets."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

try:
    from .binding import (
        normalize_shared_memory_bindings,
        remove_shared_memory_binding,
        validate_shared_memory_metadata,
        with_shared_memory_binding,
    )
    from .memory_assets import MemoryHubClient, _is_self_owned_unbind_error
except ImportError:
    from binding import (
        normalize_shared_memory_bindings,
        remove_shared_memory_binding,
        validate_shared_memory_metadata,
        with_shared_memory_binding,
    )
    from memory_assets import MemoryHubClient, _is_self_owned_unbind_error


def _scope(context: dict) -> dict:
    if not isinstance(context, dict):
        raise ValueError("memory operation context is invalid")
    return context.get("scope", context)


def _client(config: dict, client):
    return client if client is not None else MemoryHubClient(config)


def _operation_cache(config: dict, operation_log):
    if isinstance(operation_log, dict):
        return operation_log
    if isinstance(config, dict):
        return config.setdefault("_memory_operation_cache", {})
    return {}


def load_operation_log(config: dict, room_id: str) -> dict:
    """Load the bounded local idempotency log for one room."""
    owner_home = config.get("ownerHome") if isinstance(config, dict) else None
    if not isinstance(owner_home, str) or not owner_home:
        return {}
    path = Path(owner_home) / "plugins" / "hermes-group-project-binding" / "bindings" / f"{room_id}.memory-operations.jsonl"
    result = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines()[-128:]:
            item = json.loads(line)
            if isinstance(item, dict) and isinstance(item.get("request_id"), str):
                result[item["request_id"]] = item
    except (OSError, TypeError, ValueError, json.JSONDecodeError):
        return {}
    return result


def save_operation_log(config: dict, room_id: str, operation_log: dict) -> None:
    """Persist only bounded operation metadata and results for retry deduplication."""
    owner_home = config.get("ownerHome") if isinstance(config, dict) else None
    if not isinstance(owner_home, str) or not owner_home:
        return
    path = Path(owner_home) / "plugins" / "hermes-group-project-binding" / "bindings" / f"{room_id}.memory-operations.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for request_id, item in list(operation_log.items())[-128:]:
        if not isinstance(item, dict):
            continue
        rows.append(json.dumps({"request_id": request_id, **item}, ensure_ascii=False, sort_keys=True))
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text("\n".join(rows) + ("\n" if rows else ""), encoding="utf-8")
    temporary.replace(path)


def _cached(cache: dict, request_id: str):
    value = cache.get(request_id)
    if isinstance(value, dict) and value.get("terminal_error"):
        raise RuntimeError(value["terminal_error"])
    return value if isinstance(value, dict) and "result" in value else None


def _record(cache: dict, request_id: str, action: str, result: dict, **details):
    previous = cache.get(request_id) if isinstance(cache.get(request_id), dict) else {}
    metadata = {
        key: value for key, value in previous.items()
        if key not in {"result", "action", "status"}
    }
    cache[request_id] = {**metadata, "action": action, "result": result, **details}


def _persist(context: dict, scope: dict) -> None:
    callback = context.get("persist") if isinstance(context, dict) else None
    if callback is not None:
        callback(scope)


def _agent_ids(scope: dict) -> list[str]:
    return sorted({
        role["agent_id"]
        for role in (scope.get("roles") or {}).values()
        if isinstance(role, dict) and isinstance(role.get("agent_id"), str)
    })


def _asset_binding(scope: dict, asset_id: str) -> dict | None:
    normalized = normalize_shared_memory_bindings(scope)
    return next(
        (item for item in normalized["shared_memory_bindings"] if item["memory_id"] == asset_id),
        None,
    )


def _other_project_refs(context: dict, asset_id: str) -> set[str]:
    refs = context.get("other_project_agent_refs", {}) if isinstance(context, dict) else {}
    values = refs.get(asset_id, []) if isinstance(refs, dict) else []
    return {value for value in values if isinstance(value, str)}


def _assert_no_conflicting_asset_refs(context: dict, asset_id: str, agent_ids: list[str]) -> None:
    refs = context.get("other_project_agent_refs", {}) if isinstance(context, dict) else {}
    if not isinstance(refs, dict):
        return
    for other_asset_id, other_agents in refs.items():
        if other_asset_id == asset_id or not isinstance(other_agents, (list, set, tuple)):
            continue
        if set(agent_ids) & set(other_agents):
            raise ValueError("Agent already borrows a different shared memory asset")


def _allocate_missing(hub, scope: dict, asset_id: str, agent_ids: list[str], allocated=None) -> list[str]:
    allocated = allocated if allocated is not None else []
    for agent_id in agent_ids:
        visible = hub.list_agent_assets(agent_id)
        visible_ids = {
            item.get("id") for item in visible
            if isinstance(item, dict) and isinstance(item.get("id"), str)
        }
        if asset_id in visible_ids:
            continue
        hub.allocate(scope["team_id"], agent_id, asset_id)
        allocated.append(agent_id)
    return allocated


def _rollback_allocations(hub, scope: dict, asset_id: str, agent_ids: list[str], cache: dict, request_id: str):
    for agent_id in reversed(agent_ids):
        try:
            hub.unbind(scope["team_id"], agent_id, asset_id)
        except Exception as error:
            cache.setdefault(request_id, {}).setdefault("rollback_errors", []).append(str(error)[:240])


def create_and_bind_memory(
    config: dict,
    context: dict,
    title: str,
    description: str,
    purpose: str,
    priority: int,
    enabled: bool,
    request_id: str,
    *,
    client=None,
    operation_log=None,
) -> dict:
    cache = _operation_cache(config, operation_log)
    previous = _cached(cache, request_id)
    if previous is not None:
        return previous["result"]
    scope = normalize_shared_memory_bindings(_scope(context))
    if not isinstance(title, str) or not title.strip():
        raise ValueError("memory title is required")
    validate_shared_memory_metadata(purpose, priority, enabled)
    _assert_no_conflicting_asset_refs(context, "", _agent_ids(scope))
    hub = _client(config, client)
    created = hub.create_asset(scope["team_id"], title.strip(), str(description or "").strip())
    asset_id = created.get("id") if isinstance(created, dict) else None
    if not isinstance(asset_id, str) or not asset_id:
        raise ValueError("created Memory Hub asset has no ID")
    allocated = []
    try:
        if enabled:
            _allocate_missing(hub, scope, asset_id, _agent_ids(scope), allocated)
        result = with_shared_memory_binding(
            scope, asset_id, purpose, priority, enabled, [created],
        )
        _persist(context, result)
        _record(cache, request_id, "create", result, asset_id=asset_id, status="complete")
        return result
    except Exception as error:
        _rollback_allocations(hub, scope, asset_id, allocated, cache, request_id)
        try:
            hub.delete(asset_id)
            cache[request_id] = {
                "action": "create",
                "status": "failed",
                "terminal_error": str(error)[:240],
                "asset_id": asset_id,
            }
        except Exception as error:
            cache[request_id] = {
                "action": "create",
                "status": "orphaned",
                "orphan_asset_id": asset_id,
                "terminal_error": str(error)[:240],
            }
        raise


def bind_existing_memory(
    config: dict,
    context: dict,
    asset_id: str,
    purpose: str,
    priority: int,
    enabled: bool,
    request_id: str,
    *,
    client=None,
    operation_log=None,
) -> dict:
    cache = _operation_cache(config, operation_log)
    previous = _cached(cache, request_id)
    if previous is not None:
        return previous["result"]
    scope = normalize_shared_memory_bindings(_scope(context))
    hub = _client(config, client)
    _assert_no_conflicting_asset_refs(context, asset_id, _agent_ids(scope))
    asset = hub.get_asset(asset_id)
    result = with_shared_memory_binding(scope, asset_id, purpose, priority, enabled, [asset])
    allocated = []
    try:
        if enabled:
            _allocate_missing(hub, scope, asset_id, _agent_ids(scope), allocated)
        _persist(context, result)
        _record(cache, request_id, "bind", result, asset_id=asset_id, status="complete")
        return result
    except Exception as error:
        cache[request_id] = {
            **cache.get(request_id, {}),
            "action": "bind",
            "status": "failed",
            "terminal_error": str(error)[:240],
        }
        _rollback_allocations(hub, scope, asset_id, allocated, cache, request_id)
        raise


def unbind_project_memory(
    config: dict,
    context: dict,
    asset_id: str,
    request_id: str,
    *,
    client=None,
    operation_log=None,
) -> dict:
    cache = _operation_cache(config, operation_log)
    previous = _cached(cache, request_id)
    if previous is not None:
        return previous["result"]
    scope = normalize_shared_memory_bindings(_scope(context))
    binding = _asset_binding(scope, asset_id)
    if binding is None:
        result = scope
        _record(cache, request_id, "unbind", result, asset_id=asset_id, status="complete")
        return result
    hub = _client(config, client)
    removed = []
    protected = _other_project_refs(context, asset_id)
    try:
        for agent_id in binding["bound_agent_ids"]:
            if agent_id in protected:
                continue
            try:
                hub.unbind(scope["team_id"], agent_id, asset_id)
            except Exception as error:
                if _is_self_owned_unbind_error(error):
                    continue
                raise
            removed.append(agent_id)
        result = remove_shared_memory_binding(scope, asset_id)
        _persist(context, result)
        _record(cache, request_id, "unbind", result, asset_id=asset_id, status="complete")
        return result
    except Exception as error:
        cache[request_id] = {
            **cache.get(request_id, {}),
            "action": "unbind",
            "status": "failed",
            "terminal_error": str(error)[:240],
        }
        for agent_id in reversed(removed):
            try:
                hub.allocate(scope["team_id"], agent_id, asset_id)
            except Exception as error:
                cache.setdefault(request_id, {}).setdefault("rollback_errors", []).append(str(error)[:240])
        raise


def _remote_asset_operation(config, context, asset_id, request_id, action, method, *, client=None, operation_log=None):
    cache = _operation_cache(config, operation_log)
    previous = _cached(cache, request_id)
    if previous is not None:
        return previous["result"]
    scope = normalize_shared_memory_bindings(_scope(context))
    if _asset_binding(scope, asset_id) is None:
        raise ValueError("shared Chat Memory asset is not bound to this project")
    if _other_project_refs(context,asset_id):
        raise ValueError("shared Chat Memory asset is used by another project")
    result = getattr(_client(config, client), method)(asset_id)
    _record(cache, request_id, action, result, asset_id=asset_id, status="complete")
    return result


def clear_memory(config, context, asset_id, request_id, *, client=None, operation_log=None):
    return _remote_asset_operation(config, context, asset_id, request_id, "clear", "clear", client=client, operation_log=operation_log)


def archive_memory(config, context, asset_id, request_id, *, client=None, operation_log=None):
    return _remote_asset_operation(config, context, asset_id, request_id, "archive", "archive", client=client, operation_log=operation_log)


def delete_memory(config, context, asset_id, request_id, *, client=None, operation_log=None):
    if _other_project_refs(context, asset_id):
        raise ValueError("shared Chat Memory asset is used by another project")
    return _remote_asset_operation(config, context, asset_id, request_id, "delete", "delete", client=client, operation_log=operation_log)


def reconcile_project_agents(
    config: dict,
    context: dict,
    request_id: str,
    *,
    client=None,
    operation_log=None,
) -> dict:
    cache = _operation_cache(config, operation_log)
    previous = _cached(cache, request_id)
    if previous is not None:
        return previous["result"]
    current = normalize_shared_memory_bindings(_scope(context))
    old = normalize_shared_memory_bindings(context.get("previous_scope") or {})
    hub = _client(config, client)
    current_by_id = {item["memory_id"]: item for item in current["shared_memory_bindings"]}
    old_by_id = {item["memory_id"]: item for item in old["shared_memory_bindings"]}
    allocated = []
    removed = []
    try:
        for asset_id in sorted(set(current_by_id) | set(old_by_id)):
            current_binding = current_by_id.get(asset_id)
            old_binding = old_by_id.get(asset_id)
            target = set(_agent_ids(current)) if current_binding and current_binding["enabled"] else set()
            _assert_no_conflicting_asset_refs(context, asset_id, sorted(target))
            previous_agents = set(old_binding["bound_agent_ids"] if old_binding else [])
            for agent_id in sorted(target - previous_agents):
                visible = hub.list_agent_assets(agent_id)
                visible_ids = {
                    item.get("id")
                    for item in visible
                    if isinstance(item, dict) and isinstance(item.get("id"), str)
                }
                if asset_id in visible_ids:
                    continue
                hub.allocate(current["team_id"], agent_id, asset_id)
                allocated.append((agent_id, asset_id))
            protected = _other_project_refs(context, asset_id)
            for agent_id in sorted(previous_agents - target):
                if agent_id in protected:
                    continue
                try:
                    hub.unbind(current["team_id"], agent_id, asset_id)
                except Exception as error:
                    if _is_self_owned_unbind_error(error):
                        continue
                    raise
                removed.append((agent_id, asset_id))
            if current_binding is not None:
                current_binding["bound_agent_ids"] = sorted(target)
        _persist(context, current)
        _record(cache, request_id, "reconcile", current, status="complete")
        return current
    except Exception as error:
        cache[request_id] = {
            **cache.get(request_id, {}),
            "action": "reconcile",
            "status": "failed",
            "terminal_error": str(error)[:240],
        }
        for agent_id, asset_id in reversed(allocated):
            try:
                hub.unbind(current["team_id"], agent_id, asset_id)
            except Exception as error:
                cache.setdefault(request_id, {}).setdefault("rollback_errors", []).append(str(error)[:240])
        for agent_id, asset_id in reversed(removed):
            try:
                hub.allocate(current["team_id"], agent_id, asset_id)
            except Exception as error:
                cache.setdefault(request_id, {}).setdefault("rollback_errors", []).append(str(error)[:240])
        raise
