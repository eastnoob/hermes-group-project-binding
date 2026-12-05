# Edit existing Tencent Agent profiles

The user approved the native Tencent profile approach on 2026-12-06 after comparing it with plugin-generated per-request administrator instructions. This records that approved small design; implementation choices below are the builder's calls.

## Intent and approach

Let the authenticated room owner edit an existing selected Tencent Agent's name, description and prompt in the plugin. Tencent MemoryProxy already injects these fields into session context. Keep that native path. Plugin-generated persona injection was considered and declined because it duplicates the existing mechanism; it remains useful only for a separate future requirement for different personas per room.

## Behavior

- An Edit Agent control sits beside each selected TaskAgent role. Opening it reads fresh data. Save edits the same Agent ID; Task links, bindings, memory assets, visibility and ownership are preserved.
- The host owner gate and current room/Team/Task/TaskAgent membership are checked on every action. Tencent only permits the Agent owner to update it; show read-only status for another owner's Agent.
- Only name, description and prompt are editable. Empty description/prompt means clear. A nonempty name is required. A digest of the opened profile prevents stale drafts from replacing newer fields. Serialize plugin edits across profiles/rooms using the shared state lock; external Tencent clients still have no atomic compare-and-swap API.
- Clearly state that a Tencent Agent profile is shared across every Task/room using that Agent. Administrator authorization still comes from the room binding, not profile text. Do not automatically change administrators or rewrite production prompts.
- After save, use Tencent's native `/v3/session/refresh-cache` for known bound conversations using that Agent. Separate profile save success from cache refresh success. Allow retrying refresh without resubmitting profile edits. Uninitialized/new conversations obtain native details at initialization.
- A failure or uncertain refresh is shown as pending, never as proof the model has read the new profile. Do not reset conversations or inject extra prompt copies.

## Verification and delivery

Use failing-then-passing tests for the edit contract, owner/scope checks, clearing fields, stale drafts, duplicate submissions, and refresh result handling. Verify real native metadata update plus cached session refresh on isolated resources, preserving production profiles. Run the regression suite and JavaScript syntax/UI interaction checks. Ship a new plugin version with rollback backup and verify all installed copies and desktop surface.
