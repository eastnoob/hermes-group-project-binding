# Existing group session tool repair

An administrator in a group created on December 1, 2026 could not discover
`group_shared_memory_save` or `group_shared_memory_status`, although both tools
were installed and the group's administrator policy was correct. The canonical
Gateway persisted that group's original toolsets before this plugin added
`group_shared_memory`. Group sessions freeze their tool policy; ordinary
resume, model cache refresh, and plugin reload do not add newly installed tools.

Version 0.1.23 provides a management RPC for a one-time repair of an existing,
authorized canonical group session. The host checks `session:control`, profile,
and local-session ownership before dispatching it. The handler never accepts a
profile or a caller-selected toolset. It adds only `group_shared_memory` when
the owning profile currently enables it and the session has no explicit tool
selection or disable. Safe-mode launches and other session sources are refused.

The repair uses the current authority epoch, exact stored-policy comparison,
runtime generation, and Hermes's idle fence. The commit and live publication
use the native tracked mutation path, including cached Agent eviction. A private
receipt permits a guarded rollback. Chat history, session IDs, room bindings,
administrator selection, and all unrelated policy fields are preserved.

The RPC is not a model tool. It adds no recurring prompt text, model request,
memory write, or per-turn network access. Administrator authorization for actual
shared-memory saves remains in the existing save handler.

Validation before release on December 6, 2026:

- 165 Python tests passed, including explicit selection/disable, exact policy
  preservation, private receipts, credential rebinding, and rollback boundaries.
- The installed Hermes runtime passed the disposable canonical-store probe:
  missing tools before migration, both tools searchable after native commit and
  publication, and no transcript/routing/approval changes.
- The product async repair passed audit, apply, repeated apply, rollback, and
  repeated rollback with both modern and legacy frozen config credentials.
  Recovery still succeeded after clearing the credential cache. The probe used
  a synthetic session-info projection, so it does not prove browser rendering.
- Stale authority epochs, policy/generation conflicts, queued turns, running
  turns, and unknown executions refused writes without changing the store.
- Eleven isolated deployment-script checks passed. JavaScript syntax and
  `git diff --check` passed; the browser code is unchanged in this release.

Deployment and actual target-session evidence are recorded after acceptance.
