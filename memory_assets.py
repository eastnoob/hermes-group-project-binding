"""Authenticated Tencent Memory Hub Chat Memory operations."""

from __future__ import annotations

from http.client import HTTPConnection
import json
from urllib.parse import urlsplit

try:
    from .core_metadata import post_meta
except ImportError:
    from core_metadata import post_meta


class MemoryAssetError(ValueError):
    """A Memory Hub request failed or returned an invalid response."""

    def __init__(self, message: str, *, kind: str = "request"):
        super().__init__(message)
        self.kind = kind


def _is_self_owned_unbind_error(error: Exception) -> bool:
    return "CANNOT_UNBIND_SELF_CHAT_MEMORY" in str(error)


_LOCAL_PANEL_HOSTS = {"127.0.0.1", "localhost", "::1", "memory-hub", "tdai-memory-hub"}


def _origin(config: dict):
    raw = config.get("memoryHub")
    if not isinstance(raw, str) or not raw.strip():
        raise MemoryAssetError("Memory Hub endpoint is not configured", kind="configuration")
    origin = urlsplit(raw)
    if origin.scheme != "http" or origin.hostname not in _LOCAL_PANEL_HOSTS:
        raise MemoryAssetError("project plugin only connects to a local Memory Hub", kind="configuration")
    if origin.port is None:
        raise MemoryAssetError("Memory Hub endpoint must include a port", kind="configuration")
    base_path = origin.path.rstrip("/")
    return origin, base_path


def _post(config: dict, route: str, payload: dict) -> dict:
    origin, base_path = _origin(config)
    user_key = config.get("userKey")
    service_id = config.get("spaceId")
    if not isinstance(user_key, str) or not user_key.strip():
        raise MemoryAssetError("Memory Hub user key is not configured", kind="authentication")
    if not isinstance(service_id, str) or not service_id.strip():
        raise MemoryAssetError("Memory Hub service ID is not configured", kind="authentication")
    client = HTTPConnection(origin.hostname, origin.port, timeout=5)
    try:
        client.request(
            "POST",
            f"{base_path}/api/v1/chat-memory/{route}",
            body=json.dumps(payload),
            headers={
                "Content-Type": "application/json",
                "x-tdai-user-key": user_key,
                "x-tdai-service-id": service_id,
            },
        )
        response = client.getresponse()
        raw = json.loads(response.read())
        if response.status != 200 or raw.get("code") != 0:
            message = raw.get("message") if isinstance(raw, dict) else None
            kind = "capability" if response.status in {404, 405, 501} else "remote"
            raise MemoryAssetError(message or "Memory Hub request failed", kind=kind)
        data = raw.get("data")
        if not isinstance(data, dict):
            raise MemoryAssetError("Memory Hub response is invalid", kind="response")
        return data
    except MemoryAssetError:
        raise
    except (OSError, TypeError, ValueError) as error:
        if isinstance(error, MemoryAssetError):
            raise
        raise MemoryAssetError("Memory Hub request failed", kind="transport") from error
    finally:
        client.close()


def _items(data: dict) -> list[dict]:
    items = data.get("items")
    if not isinstance(items, list):
        raise MemoryAssetError("Memory Hub asset list is invalid")
    return [item for item in items if isinstance(item, dict) and isinstance(item.get("id"), str)]


def _asset(data: dict) -> dict:
    if not isinstance(data, dict) or not isinstance(data.get("id"), str):
        raise MemoryAssetError("Memory Hub asset response is invalid", kind="response")
    return data


class MemoryHubClient:
    """Authenticated client for the local Memory Hub Chat Memory contract."""

    def __init__(self, config: dict):
        self.config = config

    def list_team_assets(self, team_id: str) -> list[dict]:
        items = _items(_post(self.config, "team-assets", {"team_id": team_id}))
        scoped = []
        for item in items:
            item = dict(item)
            if not item.get("team_id") and not item.get("teamId"):
                item["team_id"] = team_id
            scoped.append(item)
        return scoped

    def list_agent_assets(self, agent_id: str) -> list[dict]:
        return _items(_post(self.config, "agent-fixed", {"agent_id": agent_id}))

    def get_asset(self, asset_id: str) -> dict:
        # Hub exposes allocation/lifecycle operations, but no asset-get route.
        # Read the native metadata contract and retain the Hub-shaped ID used
        # by callers without weakening the asset identity/type check.
        data = post_meta(self.config, "asset/get", {"asset_id": asset_id})
        if data.get("asset_id") != asset_id or data.get("asset_type") != "chat_memory":
            raise MemoryAssetError("Core Chat Memory asset response is invalid", kind="response")
        return _asset({**data, "id": data["asset_id"]})

    def create_asset(self, team_id: str, title: str, description: str) -> dict:
        return _asset(_post(
            self.config,
            "create",
            {"team_id": team_id, "title": title, "description": description},
        ))

    def allocate(self, team_id: str, agent_id: str, asset_id: str) -> dict:
        return _post(
            self.config,
            "allocate",
            {"block_id": asset_id, "agent_id": agent_id, "team_id": team_id},
        )

    def unbind(self, team_id: str, agent_id: str, asset_id: str) -> dict:
        return _post(
            self.config,
            "unbind",
            {"block_id": asset_id, "agent_id": agent_id, "team_id": team_id},
        )

    def clear(self, asset_id: str) -> dict:
        return _post(self.config, "clear", {"block_id": asset_id})

    def archive(self, asset_id: str) -> dict:
        return _post(self.config, "archive", {"block_id": asset_id})

    def delete(self, asset_id: str) -> dict:
        return _post(self.config, "delete", {"block_id": asset_id})


def list_shared_assets(config: dict, team_id: str) -> list[dict]:
    """List Chat Memory assets already shared by one Team."""
    return MemoryHubClient(config).list_team_assets(team_id)


def list_agent_assets(config: dict, agent_id: str) -> list[dict]:
    """List the fixed Chat Memory assets visible to one Agent owner."""
    return MemoryHubClient(config).list_agent_assets(agent_id)


def allocate_asset(config: dict, team_id: str, agent_id: str, asset_id: str) -> dict:
    """Borrow one shared Chat Memory asset for an Agent."""
    return MemoryHubClient(config).allocate(team_id, agent_id, asset_id)


def unbind_asset(config: dict, team_id: str, agent_id: str, asset_id: str) -> dict:
    """Remove one borrowed Chat Memory asset from an Agent."""
    return MemoryHubClient(config).unbind(team_id, agent_id, asset_id)


def reconcile_shared_memory_bindings(
    config: dict,
    previous_scope: dict | None,
    current_scope: dict,
    list_assets,
    allocate,
    unbind,
    on_error=None,
) -> None:
    """Reconcile one borrowed asset while preserving atomic room state."""
    previous_scope = previous_scope if isinstance(previous_scope, dict) else {}
    current_scope = current_scope if isinstance(current_scope, dict) else {}
    previous_asset = previous_scope.get("shared_memory_id")
    current_asset = current_scope.get("shared_memory_id")
    if previous_asset == current_asset:
        return
    roles = current_scope.get("roles") or {}
    previous_roles = previous_scope.get("roles") or {}
    newly_allocated = []
    unbound_previous = []
    try:
        if current_asset:
            for role in roles.values():
                agent_id = role.get("agent_id")
                existing_assets = list_assets(config, agent_id)
                if current_asset in {item.get("id") for item in existing_assets}:
                    continue
                allocate(config, current_scope["team_id"], agent_id, current_asset)
                newly_allocated.append(agent_id)
        if previous_asset:
            for role in previous_roles.values():
                agent_id = role["agent_id"]
                try:
                    unbind(config, previous_scope["team_id"], agent_id, previous_asset)
                except Exception as error:
                    if _is_self_owned_unbind_error(error):
                        continue
                    raise
                unbound_previous.append(agent_id)
    except Exception:
        if current_asset:
            for agent_id in reversed(newly_allocated):
                try:
                    unbind(config, current_scope["team_id"], agent_id, current_asset)
                except Exception as rollback_error:
                    if on_error is not None:
                        on_error(rollback_error)
        if previous_asset:
            for agent_id in reversed(unbound_previous):
                try:
                    allocate(config, previous_scope["team_id"], agent_id, previous_asset)
                except Exception as rollback_error:
                    if on_error is not None:
                        on_error(rollback_error)
        raise
