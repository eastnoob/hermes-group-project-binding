# Install

Install the immutable GitHub commit with Hermes's supported plugin installer:

```text
hermes plugins install eastnoob/hermes-group-project-binding --ref <40-character-commit-sha> --enable
```

Install the same commit into every profile that participates in the Canonical
group. Keep the previous commit as the rollback target. Do not copy profile
configuration, room bindings, runtime logs, databases, or credentials into the
plugin package.

Version 0.1.24 adds panel-only **最近 L1 内容更新** alongside the asset metadata
time. It reads one native atomic record per canonical Team-shared source using
the backend's existing Core service credential (configured below). Missing
credentials produce a per-card query failure; legacy `mem-*` assets have no
native content source. No Tencent source or Agent configuration is changed.
Install and reconcile both plugin halves from the same immutable release.

Version 0.1.26 preserves Hermes' original group conversation in the project
memory middleware. It adds a marked shared-memory system instruction without
replacing earlier system prompts, user/assistant history, or tool results.
Repeated middleware application updates the managed instruction in place.
Validation on 2026-12-10: all 6 focused shared-memory glue tests and all 173
Python tests pass; Python compilation, release-manifest hashes, and Git
whitespace checks pass. This release has not been deployed.

Version 0.1.25 adds an Agent prompt preference for considering relevant local
Hermes skills alongside Tencent skills. The setting is stored in the native
Agent prompt and follows that Agent across rooms and Tasks. It does not install
or expose local skill directories; local access still depends on the selected
Hermes Profile and its runtime tools.

Version 0.1.23 adds a one-time native migration for group sessions created before
the shared-memory toolset was installed. An authenticated owner can audit/apply
it through `plugin.hermes-group-project-binding.group-binding.repair-tools`
with the existing canonical `session_id` and `action` (`audit`, `apply`, or
`rollback`). Attach to that session's own profile authority. The migration adds
only `group_shared_memory`, preserves chat history and other session policy,
and refuses explicit tool selections/disables or busy sessions. It stores a
private rollback receipt and publishes the change into the existing Gateway;
no model turn or per-turn refresh is added. See
`docs/shared-tools-repair-release.md` for the verified scope and evidence.

Version 0.1.20 aligns automatic L1 observation with the deployed native
ten-minute idle trigger: observe for fifteen minutes, polling every twenty
seconds, at most 45 polls. Historical unknown outcomes remain unknown; the
panel distinguishes them from read errors and from public save receipts.
Refreshing this panel reads local history and does not restart extraction.

Version 0.1.19 adds owner-selectable `admin_only` / `all_members` writing,
native generic Agent guidance synchronization on explicit owner actions, and
durable review receipts for non-administrator submissions. Upgrading preserves
existing administrator-only policy; choose all-members mode in the panel.
**保存权限并同步 Agent 说明** saves permissions first, then reports profile/cache
outcomes separately. **同步 Agent 协作说明** retries guidance/cache refresh.
No new model turn or per-turn network call is added. Native profile changes
can affect the same Agent in other rooms, so managed text contains only generic
tool instructions, never a room's administrator identity.

Version 0.1.18 supplied the current group administrator instruction on each
admitted request, including requests from existing group sessions. Version
0.1.17 displays native asset update timestamps; 0.1.16 handles the host's 4 KiB
room notes limit with a compatible compressed binding snapshot.
Version 0.1.15 keeps the action result visible immediately after binding, shows
per-asset project state and preserves the current asset list while it refreshes.
Version 0.1.14 restores visible, per-asset project binding controls for existing
Team Chat Memory assets, including legacy `mem-*` records. Binding an old custom
asset does not create a native content source or prove recall is available.
Version 0.1.13 adds an owner-only action that creates and binds a real native
`chat_memory-*` source to every Agent in the confirmed project. Version 0.1.12
adds editing of existing Tencent Agent profiles and native session cache refresh.
Version 0.1.11 added administrator Agent saves and repaired memory notices. Also
update the supported `desktop-plugins/hermes-group-project-binding/plugin.js`
surface from the same commit. Restart or use the host's supported plugin reload
after replacing the backend. Verify `group_shared_memory_save` and
`group_shared_memory_status` are available in participating profiles; Hermes
enables new plugin toolsets by default, unless the owner explicitly disables
them. The toolset is named `group_shared_memory`. Profile registration alone
does not prove an existing group's frozen session policy includes that toolset:
verify `tools.show` using the group's actual canonical session and profile.
Older frozen policies require the 0.1.23 migration even after a plugin reload.

Public saves require the backend's existing Core service credential and a
reachable read-only Bridge endpoint. Configure these outside GitHub:

```json
{
  "memoryWriter": {
    "serviceTokenFile": "/run/secrets/memory-core-service-token",
    "bridgeEndpoint": "http://tdai-proxy:8096"
  }
}
```

The external `memoryStatus.coreServiceToken` or
`MEMORY_STATUS_CORE_SERVICE_TOKEN` can also supply the native data credential.
Do not copy it into the plugin source or expose it to the model. Changing this
configuration alone does not select an administrator: the room owner selects
one current Agent in the confirmed project's **公共记忆管理员** panel.

The optional memory-status source is configured outside this repository through
the external project options file or environment:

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

Enable group notices only after the Hermes `bot_room` post capability probe
passes. Notices are write-triggered: no-change, processing, unknown, and failed
turns stay silent in chat while remaining visible in the WebApp panel. If the
Core source or post capability is unavailable, the WebApp panel remains the
source of truth.

Back up external configuration and bindings before replacing the plugin. The
rollback checkpoint is `checkpoint/2026-12-05-before-shared-memory-fix`
(`fe7f9dd5ad04f462a9fef8f120ea06fd1bcca787`). Code rollback preserves newly
created public content; use a separate configuration/binding backup to undo
asset allocation. See `docs/shared-memory-release.md` for scope and recovery.
