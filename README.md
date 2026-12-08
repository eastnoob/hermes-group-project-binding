# Hermes group project binding

## GitHub installation

Publish this package in a GitHub repository, public or private according to
your distribution choice, then install the exact release commit in each Hermes
profile that should load it. The package contains no credentials or profile
data.

```text
hermes plugins install OWNER/REPO --ref <40-character-commit-sha> --enable
```

Use the same immutable commit for `personalassistant-hub` and `slave`. A later
release is an explicit replacement with a new commit SHA; do not run a branch
tip in a profile. Keep the previous installed revision as the rollback target
until the WebApp panel and backend discovery checks pass.

Profile configuration, Tencent credentials, room bindings, memory data, and
runtime logs remain outside the repository.

This plugin dynamically binds a Canonical room to a Tencent Team and Task. The primary interface is the Hermes WebApp. Its supported desktop-plugin half opens the project-binding form, reads the authenticated room roster through Gateway RPC, asks the plugin command bridge for live Core metadata, and submits a versioned proposal. The native room approval remains the final owner confirmation. Ordinary group turns receive Tencent's four official routing headers.

After confirming a project, **已有记忆与项目绑定** lists the current Team's existing
Chat Memory assets with a **绑定到本项目** button on each unbound item. Legacy
`mem-*` assets remain selectable and bindable through Tencent's type, Team and
permission checks. Allocating an old custom asset does not establish that its
content can be recalled. Use a native public source to save and verify shared
content.

Memory cards show **最近 L1 内容更新** separately from **资产更新时间**.
Panel loading and **刷新公共记忆状态** read the latest native L1 modification
time in browser-local time. An empty L1 source, a legacy asset without a native
source, a missing timestamp and a failed query have separate states. This does
not report L2/L3 updates or continuously monitor memory. The backend uses the
existing external Core service credential; it adds no Agent-turn requests,
prompt text or model calls. See `docs/l1-content-time-release.md`.

The WebApp entry is `desktop/plugin.js`, loaded from the host's supported `desktop-plugins/<id>/plugin.js` surface. Native Desktop can load the same package, but it is optional. Project mode stays inactive when the authenticated WebApp loader surface is unavailable.

The dynamic flow does not require a `project-options.json` room or member map. The legacy file remains accepted for compatibility with existing confirmed rooms and the text fallback.

```json
{
  "core": "http://127.0.0.1:8096",
    "memoryHub": "http://memory-hub:8125",
  "spaceId": "default",
  "userKey": "<owner-user-key>",
  "userId": "<owner-user-id>",
  "ownerHome": "<owner-hermes-home>",
  "profile": "default",
  "rooms": ["<room-id>"],
  "projects": {
    "project-a": {
      "space_id": "default",
      "team_id": "<team-id>",
      "task_id": "<task-id>",
      "roles": {
        "<member-id>": {
          "agent_id": "<agent-id>",
          "conversation_id": "{room_id}-{project_id}-{member_id}"
        }
      }
    }
  }
}
```

`memoryHub` enables native Chat Memory assets and allocation. The WebApp can
attach an existing canonical source, or the owner can configure a public-memory
administrator after confirming the project. The plugin archives explicit
public submissions as L0 through Tencent's v3 API; Tencent performs the normal
L1/L2/L3 extraction. It does not create a separate L1 copy for every member.

In a room, send `@slave 初始化 project-a` and approve the native confirmation once. Later ordinary messages use that room's saved project. To switch, send `@slave 切换项目 project-b` and approve the new confirmation once.

The conversation ID template includes the project ID because Tencent MemoryProxy caches session initialization by conversation ID. This keeps a project switch from reusing the previous project's session scope.

Private sessions bypass this room mapping and keep their own Profile configuration.

In a confirmed group, read the current binding without invoking a model by
sending `@personalassistant-hub 当前绑定` (or addressing the other room
member). Use `@personalassistant-hub 绑定校验` to recheck the saved room scope
against the current roster and Core metadata. These replies never expose
credentials or routing headers.

When using the WebApp form, choose the shared Chat Memory before or after the
Task; changing the Task keeps the selected asset in the proposal.

## Edit an existing Agent

In **角色认领**, select a TaskAgent role and click **编辑已有 Agent**. The editor
reads the current Tencent profile and lets its owner change the name,
description and prompt, including clearing optional text. The same Agent ID,
Task links, visibility, memory and project binding are retained. The Hermes
room owner must also own the Tencent Agent to save; otherwise it is read-only.
These are Agent-wide fields and affect other Tasks/rooms using that Agent.

**插入公共记忆维护说明** adds a conditional administrator instruction to the
draft. Review and save it explicitly. Profile text does not grant write access;
the current room's administrator setting and backend validation remain decisive.

Tencent MemoryProxy injects these native profile fields into model context.
After save, the plugin calls Tencent's native session cache refresh for known
bound conversations, without changing conversation IDs or creating extra prompt
copies. The UI reports profile save separately from cache refresh. Cold/missing
sessions and refresh errors remain pending; **重试会话刷新** retries only refresh.
After reopening the editor, **刷新会话缓存** remains available without another
profile write. Save or discard any draft before refreshing. A refresh response
is a native Proxy acknowledgement, not proof that a model has read the profile.
Other clients' sessions are outside the plugin's binding inventory and may need
their own native sync. This does not change a request already in progress.

Refresh reuses `memoryWriter.bridgeEndpoint` as the Proxy origin and the
`hermes` Agent source. If the deployment uses another origin/source or a Proxy
access gate, configure the optional external settings below; credentials never
go to the browser or the model:

```json
{
  "agentProfiles": {
    "proxyEndpoint": "http://tdai-proxy:8096",
    "agentSource": "hermes",
    "proxyTokenFile": "/run/secrets/optional-proxy-access-token"
  }
}
```

Concurrent plugin edits and their cache refreshes are serialized for the same
Agent across host processes, and edits are checked against the opened profile
digest. Tencent's metadata API has no atomic version precondition, so this is
not a cross-client compare-and-swap guarantee. An unknown update result is read
back and reconciled; retries never blindly reapply an older edit.

## Public memory administrator

In the confirmed room, open **公共记忆管理员**, choose one current group Agent,
choose **公共记忆写入权限**, and click **保存权限并同步 Agent 说明**. This role belongs to the Agent; the human room owner
only configures it. An old binding starts without an administrator.

Every admitted group request receives one short instruction derived from the
current administrator policy. It explains the public save tool, discovery via
`tool_search` when tools are deferred, and the difference between a public save
and Hermes's personal `memory` tool. It applies to the current room and project;
it does not accumulate in conversation history. Editing the native Agent's
prompt is optional and does not grant permission. The backend checks every save.

Then address that Agent in the group, for example:

```text
@管理员，把以下规则记为公共记忆：本项目的工作目录是 /srv/project/example。
```

The configured mode is `admin_only` (the legacy default) or `all_members`.
Changing mode and administrator is one owner-authorized transaction. Installing
an update never changes an existing room's writing permissions. In `all_members`,
every current bound Agent may submit; a current administrator is still required.

An authorized member uses `group_shared_memory_save(content)`; every current
member can use `group_shared_memory_status(request_id)`. The host derives
identity and the destination from the authenticated turn and confirmed room
binding. The tools accept no room, Team, Task, Agent, or source override.
In `admin_only`, other members' save attempts are rejected by the backend.

If an older group reports that these tools are missing, check its canonical
session's `tools.show` on the correct profile authority. Hermes freezes group
toolsets when it creates a session, so registering tools after that date does
not update the existing session. Version 0.1.23 includes a guarded, one-time
management repair that preserves the session and its history; see `INSTALL.md`.
This is separate from selecting the administrator or refreshing Tencent's Agent
profile cache.

Saving permissions can synchronize one generic managed block into the bound
native Agent prompts. It preserves existing profile text and contains no room
administrator identity. Cache refresh and partial failures are reported
separately; use **同步 Agent 协作说明** to retry. Ordinary turns never update native
profiles or write policy into semantic memory.

In `all_members`, non-administrator submissions leave durable pending review
receipts. The administrator's next ordinary group turn includes up to three
oldest receipt IDs; an explicit `group_shared_memory_status` query by the current
administrator confirms the review. Background polling and UI notifications do
not mark anything reviewed. This confirms the actor/submission state was queried,
not content approval or immediate delivery; raw content is not copied into the
receipt. Reassigning the administrator preserves outstanding reviews.

There are no added model rounds or per-turn network calls. The local cost probe
is `tests/integration/shared_memory_cost_probe.py`; measured tokenizer counts and
pure construction p50/p95 are in `docs/shared-memory-coordination-cost.json`.
The single dynamic hint is capped at1536 UTF-8 bytes, and only display labels may
be truncated. Receipts stay in local durable state, outside the4KB host notes.

The first explicit submission establishes a clean native source for the
room and Task. This storage identity is not an extra speaking bot. Every
member, including the administrator, borrows that one source. Changing the
administrator preserves public history; ordinary conversations continue to
use each member's own identity and personal memory.

If the Team selector shows `0` existing shared sources, that only means this
Team has no discoverable `chat_memory-*` source for the owner. After the room
project is confirmed, the owner can click **创建并绑定公共记忆来源** in
**公共记忆管理员**. The action creates the canonical native source and binds it
to all current project members; the source is empty until the administrator
submits the first public fact. It reuses a previously created empty source after
a retry and rolls back member allocations if the project cannot be persisted.

The old `mem-*` entries are metadata placeholders. They are not selectable as
public content sources and do not prove that Tencent has any shared memory.

The UI labels this **团队可读**: the source uses Tencent's existing Team
authorization, so other authorized Team readers may also access it. Separate
room sources do not establish a stricter room-only ACL. Tencent's native
L2/L3 scope remains Team + Agent.

Configure the backend writer credential outside this repository, for example
in the external `project-options.json`:

```json
{
  "memoryWriter": {
    "serviceTokenFile": "/run/secrets/memory-core-service-token",
    "bridgeEndpoint": "http://tdai-proxy:8096"
  }
}
```

The existing external `memoryStatus.coreServiceToken` or
`MEMORY_STATUS_CORE_SERVICE_TOKEN` may also supply the service credential.
It is never sent to the model or saved in GitHub.
`bridgeEndpoint` must be the reachable local Proxy origin from the Hermes
backend; member verification uses its existing read-only Memory Bridge.

**配置已保存** only confirms configuration. Save states distinguish accepted
L0 (`accepted`), extraction (`extracting`), available long-term content
(`content_ready`), and verified member reads (`verified`). An ambiguous
response remains `reconciling` until its unique ingestion session is checked;
the plugin does not blindly submit it again. Use the status tool or refresh
the panel to inspect the outcome and individual member results.

After a restart or an expired monitor, the next admitted group turn resumes
pending submissions for that same room and project. A successful status query
also resumes an unsent notice. Failed deliveries can be retried after a fresh
turn; a send with an unknown outcome is retained for review instead of being
blindly repeated.

Legacy `mem-*` objects are metadata placeholders. Their allocation does not
prove any public content was saved. The UI no longer offers empty-placeholder
creation as the default public-memory workflow. Existing assets and their
owner-only lifecycle controls remain under advanced management.

`rooms` is optional. Omit it to let the plugin discover rooms from the owner Gateway. An unlisted or unconfirmed room continues with native Hermes routing until it receives a project initialization command.

Runtime diagnostics are written to `runtime-trace.jsonl` and `runtime-errors.jsonl`. Each file is capped at 256 KiB with three rotated backups, so recent routing and failure evidence remains available without unbounded log or cache growth.

## Memory status panel and group notice

The plugin can keep a bounded, metadata-only status history for asynchronous
Tencent L1 extraction. The optional external `project-options.json` setting is
disabled by default until the current Hermes `bot_room` host passes the real
capability probe:

```json
{
  "memoryStatus": {
    "enabled": false,
    "groupNoticeEnabled": false,
    "coreEndpoint": "http://memory-core:8420",
    "coreServiceToken": "<external-only>"
  }
}
```

When enabled after that probe, the WebApp panel shows `queued`, `processing`,
`updated`, `no_change`, `failed`, and `unknown_timeout` states. A group status
message is used only when the host proves that one message can be posted and
edited; otherwise the panel remains the source of truth. The live source reads
Core's read-only memory-generation log and pipeline status routes, then matches
the frozen Team/Agent/User/Task/Session scope and a pre-turn L1 baseline. If
that source or its external token is unavailable, status remains panel-only.
The plugin never uses `atomic/write`, never sends a second model turn for a
notice, and does not store prompt or memory content in the status file. The
Core token must be supplied outside GitHub (for example through the external
project options file or `MEMORY_STATUS_CORE_SERVICE_TOKEN`).

Group notices follow Hermes' native write-notification behavior: they stay silent
while extraction is running and when a turn adds nothing. After a scoped L1
write is confirmed, one concise notice is shown, for example
`🧠 L1 已写入：hub 2 条`. Unknown, failed, and no-change results remain in the
WebApp status panel and are never rendered as an L1 success. The notice contains
the role and count only; memory content is not copied into the chat.

Extraction and notice delivery have separate states. The panel shows whether
the group notice was sent, failed, or has an unknown outcome; a confirmed
memory write does not by itself prove its notice reached the group. Pollers
preserve the originating host context and wait for every expected member.
An idle global pipeline alone is not proof that this turn added no memory.
