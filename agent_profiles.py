"""Native Tencent Agent profile editing; never generates persona prompts."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import tempfile
from urllib.parse import urlsplit

try:
    from .core_metadata import get_agent, list_task_agents, update_agent, MetadataError
except ImportError:
    from core_metadata import get_agent, list_task_agents, update_agent, MetadataError


PROFILE_FIELDS = ("name", "description", "prompt")


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Agent 编辑缺少 {label}")
    return value.strip()


def _profile(agent):
    return {"agent_id": agent["agent_id"], "team_id": agent["team_id"],
            **{key: agent.get(key) or "" for key in PROFILE_FIELDS}}


def _view(config, agent):
    profile = _profile(agent)
    return {"agent": profile, "profile_digest": _digest(profile),
            "editable": agent.get("owner_user_id") == config.get("userId")}


def read_profile(config, room, payload):
    room_id = _text(payload.get("room_id"), "room_id")
    team_id = _text(payload.get("team_id"), "team_id")
    task_id = _text(payload.get("task_id"), "task_id")
    member_id = _text(payload.get("member_id"), "member_id")
    link_id = _text(payload.get("task_link_id"), "task_link_id")
    if room.get("room_id") != room_id or not any(
        member.get("member_id") == member_id for member in room.get("members", [])
    ):
        raise ValueError("当前群成员已变化，请重新读取")
    links = [link for link in list_task_agents(config, task_id)
             if link.get("id") == link_id and link.get("task_id") == task_id and link.get("status") == "active"]
    if len(links) != 1:
        raise ValueError("当前 Task 角色已变化，请重新读取")
    agent = get_agent(config, links[0].get("agent_id"))
    if agent.get("agent_id") != links[0].get("agent_id") or agent.get("team_id") != team_id or agent.get("status") != "active":
        raise ValueError("所选 Agent 不属于当前 Team 或已停用")
    metadata = agent.get("metadata_json") or "{}"
    try:
        metadata = json.loads(metadata) if isinstance(metadata, str) else metadata
    except (TypeError, ValueError):
        metadata = {}
    if isinstance(metadata, dict) and metadata.get("hermes_shared_source"):
        raise ValueError("公共记忆来源是存储身份，不能作为角色资料编辑")
    return _view(config, agent)


def _write_receipt(path, receipt):
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(receipt, handle, sort_keys=True)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def save_profile(config, room, payload, receipt_dir):
    """Caller holds the shared owner-state lock and verifies the host owner."""
    current = read_profile(config, room, payload)
    if not current["editable"]:
        raise ValueError("只有腾讯 Agent 所有者可以修改资料")
    fields = payload.get("fields")
    if not isinstance(fields, dict) or set(fields) != set(PROFILE_FIELDS):
        raise ValueError("只允许修改名称、说明和提示词")
    if any(not isinstance(value, str) for value in fields.values()):
        raise ValueError("Agent 资料必须是文本")
    if not fields["name"].strip():
        raise ValueError("Agent 名称不能为空")
    if any(len(value) > 65536 for value in fields.values()):
        raise ValueError("单项 Agent 资料不能超过 65536 字符")
    fields = {**fields, "name": fields["name"].strip()}
    request_id = _text(payload.get("request_id"), "request_id")
    expected = _text(payload.get("expected_digest"), "expected_digest")
    identity = {key: payload.get(key) for key in ("room_id", "team_id", "task_id", "member_id", "task_link_id")}
    fingerprint = _digest({**identity, "owner": config["userId"], "fields": fields, "expected": expected})
    agent_id = current["agent"]["agent_id"]
    desired = {**current["agent"], **fields}
    desired_digest = _digest(desired)
    path = Path(receipt_dir) / (_digest([agent_id, request_id]) + ".json")
    if path.exists():
        receipt = json.loads(path.read_text(encoding="utf-8"))
        if receipt.get("fingerprint") != fingerprint:
            raise ValueError("编辑请求 ID 与之前的请求冲突，请重新读取")
        if receipt.get("status") == "complete":
            return {**current, "reused": True, "save_status": "saved" if current["profile_digest"] == desired_digest else "superseded"}
        if current["profile_digest"] != desired_digest:
            raise ValueError("上次写入结果尚未确认；请重新读取资料，不会自动重发")
        _write_receipt(path, {**receipt, "status": "complete"})
        return {**current, "reused": True, "save_status": "saved"}
    if current["profile_digest"] != expected:
        raise ValueError("Agent 资料已变化，请重新读取后再修改")
    receipt = {"fingerprint": fingerprint, "agent_id": agent_id, "status": "pending"}
    _write_receipt(path, receipt)
    try:
        updated = update_agent(config, agent_id, fields)
        if updated.get("owner_user_id") != config["userId"] or updated.get("team_id") != desired["team_id"]:
            raise MetadataError("Agent update scope changed")
        result = _view(config, updated)
        if result["profile_digest"] != desired_digest:
            raise MetadataError("Agent update did not match requested fields")
    except MetadataError:
        # An update may have succeeded even when its response was lost.
        result = read_profile(config, room, payload)
        if not result["editable"] or result["profile_digest"] != desired_digest:
            raise ValueError("资料写入结果尚未确认；请重新读取资料，不会自动重发") from None
    _write_receipt(path, {**receipt, "status": "complete"})
    return {**result, "reused": False, "save_status": "saved"}


def refresh_native_session(config, conversation_id):
    options = config.get("agentProfiles") or {}
    endpoint = options.get("proxyEndpoint") or (config.get("memoryWriter") or {}).get("bridgeEndpoint")
    if not endpoint:
        return "failed"
    origin = urlsplit(endpoint)
    if origin.scheme != "http" or origin.hostname not in {"127.0.0.1", "localhost", "::1", "tdai-proxy", "proxy"}:
        return "failed"
    client = HTTPConnection(origin.hostname, origin.port, timeout=10)
    try:
        headers = {"Content-Type": "application/json", "x-tdai-service-id": config["spaceId"]}
        if options.get("proxyTokenFile"):
            headers["Authorization"] = "Bearer " + Path(options["proxyTokenFile"]).read_text(encoding="utf-8").strip()
        client.request("POST", "/v3/session/refresh-cache", headers=headers, body=json.dumps({
            "session_key": conversation_id, "agent_source": options.get("agentSource", "hermes"),
            "space_id": config["spaceId"], "user_key": config["userKey"],
        }))
        response = client.getresponse()
        body = json.loads(response.read())
        if response.status == 404:
            return "missing"
        if response.status == 200 and body.get("code") == 0 and (body.get("data") or {}).get("agent_refreshed") is True:
            return "refreshed"
    except (OSError, ValueError, TypeError, KeyError):
        pass
    finally:
        client.close()
    return "failed"


def refresh_profile_sessions(config, agent_id, bindings_dir):
    conversations = set()
    unreadable = 0
    for path in Path(bindings_dir).glob("*.json"):
        try:
            scope = json.loads(path.read_text(encoding="utf-8"))["scope"]
            if scope.get("space_id") != config["spaceId"]:
                continue
            for role in scope.get("roles", {}).values():
                if role.get("agent_id") == agent_id and role.get("conversation_id"):
                    conversations.add(role["conversation_id"])
        except (OSError, ValueError, TypeError, KeyError):
            unreadable += 1
    if not conversations:
        return {"status": "pending" if unreadable else "no_sessions", "total": 0,
                "refreshed": 0, "missing": 0, "failed": unreadable}
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda key: refresh_native_session(config, key), sorted(conversations)))
    failed = results.count("failed") + unreadable
    missing = results.count("missing")
    return {"status": "pending" if failed or missing else "refreshed", "total": len(conversations),
            "refreshed": results.count("refreshed"), "missing": missing, "failed": failed}
