"""Small authenticated client for the Tencent MemoryCore metadata surface."""

from __future__ import annotations

from http.client import HTTPConnection
import json
from urllib.parse import urlsplit


class MetadataError(ValueError):
    """A metadata request failed or returned an invalid list shape."""


def post_meta(config: dict, route: str, payload: dict) -> dict:
    origin = urlsplit(config["core"])
    if origin.hostname not in {"127.0.0.1", "localhost", "::1", "memory-core"}:
        raise MetadataError("project plugin only connects to local Core or the official memory-core service")
    client = HTTPConnection(origin.hostname, origin.port, timeout=5)
    try:
        client.request(
            "POST",
            "/v3/meta/" + route,
            body=json.dumps(payload),
            headers={
                "Content-Type": "application/json",
                "x-tdai-user-key": config["userKey"],
                "x-tdai-service-id": config["spaceId"],
            },
        )
        response = client.getresponse()
        body = json.loads(response.read())
        if response.status != 200 or body.get("code") != 0:
            raise MetadataError("Core metadata lookup failed")
        data = body.get("data")
        if not isinstance(data, dict):
            raise MetadataError("Core metadata response is invalid")
        return data
    except MetadataError:
        raise
    except (OSError, ValueError, TypeError) as error:
        raise MetadataError("Core metadata lookup failed") from error
    finally:
        client.close()


def _paged(config: dict, route: str, base: dict) -> list[dict]:
    items: list[dict] = []
    offset = 0
    while True:
        page = post_meta(config, route, {**base, "limit": 100, "offset": offset})
        page_items = page.get("items")
        total = page.get("total")
        if not isinstance(page_items, list) or not isinstance(total, int) or total < 0:
            raise MetadataError(f"{route} pagination is invalid")
        items.extend(item for item in page_items if isinstance(item, dict))
        if len(items) >= total:
            return items[:total]
        if not page_items:
            raise ValueError("pagination did not advance")
        response_offset = page.get("offset")
        next_offset = response_offset + len(page_items) if isinstance(response_offset, int) else offset + len(page_items)
        if next_offset <= offset:
            raise ValueError("pagination did not advance")
        offset = next_offset


def list_teams(config: dict) -> list[dict]:
    return _paged(config, "team/list", {"user_id": config["userId"]})


def list_tasks(config: dict, team_id: str) -> list[dict]:
    return _paged(config, "task/list", {"team_id": team_id})


def list_task_agents(config: dict, task_id: str) -> list[dict]:
    return _paged(config, "task-agent/list", {"task_id": task_id})


def get_agent(config: dict, agent_id: str) -> dict:
    return post_meta(config, "agent/get", {"agent_id": agent_id})


def update_agent(config: dict, agent_id: str, fields: dict) -> dict:
    if not isinstance(fields, dict) or not fields or set(fields) - {"name", "description", "prompt"}:
        raise ValueError("only Agent profile fields can be edited")
    if any(not isinstance(value, str) for value in fields.values()):
        raise ValueError("Agent profile fields must be strings")
    if "name" in fields and not fields["name"].strip():
        raise ValueError("Agent name is required")
    result = post_meta(config, "agent/update", {"agent_id": agent_id, **fields})
    if result.get("agent_id") != agent_id:
        raise MetadataError("Agent update returned a different identity")
    return result


def _require_stable_id(data: dict, keys: tuple[str, ...], object_name: str) -> dict:
    if not isinstance(data, dict) or not any(
        isinstance(data.get(key), str) and data[key].strip()
        for key in keys
    ):
        raise MetadataError(f"{object_name} response is missing a stable ID")
    return data


def create_task(
    config: dict,
    team_id: str,
    title: str,
    description: str = "",
    source_type: str = "",
    source_url: str = "",
    risk_level: str = "",
    metadata_json: str | None = None,
) -> dict:
    payload = {
        "team_id": team_id,
        "creator_user_id": config["userId"],
        "title": title,
        "description": description,
        "source_type": source_type,
        "source_url": source_url,
        "risk_level": risk_level,
    }
    if metadata_json is not None:
        payload["metadata_json"] = metadata_json
    return _require_stable_id(post_meta(config, "task/create", payload), ("task_id",), "Task")


def create_agent(
    config: dict,
    team_id: str,
    name: str,
    description: str = "",
    prompt: str = "",
    visibility: str = "private",
    metadata_json: str | None = None,
) -> dict:
    payload = {
        "team_id": team_id,
        "owner_user_id": config["userId"],
        "name": name,
        "description": description,
        "prompt": prompt,
        "visibility": visibility,
    }
    if metadata_json is not None:
        payload["metadata_json"] = metadata_json
    return _require_stable_id(post_meta(config, "agent/create", payload), ("agent_id",), "Agent")


def link_task_agent(config: dict, task_id: str, agent_id: str, role_in_task: str) -> dict:
    result = post_meta(
        config,
        "task-agent/link",
        {"task_id": task_id, "agent_id": agent_id, "role_in_task": role_in_task},
    )
    result = _require_stable_id(result, ("id", "task_agent_id"), "Task-Agent link")
    if not result.get("id") and result.get("task_agent_id"):
        result = {**result, "id": result["task_agent_id"]}
    return result

