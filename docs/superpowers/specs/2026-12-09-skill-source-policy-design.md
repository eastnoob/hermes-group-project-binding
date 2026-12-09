# Agent skill source policy

## Intent

Let the room owner choose whether an Agent's native Tencent prompt should guide it to use the Tencent skill library alone or consider both Tencent skills and the local Hermes skill pool. This responds to Agents that do not discover local skills while keeping skill discovery native to the runtime.

## Goals and boundaries

- Store the policy in the Tencent Agent `prompt`, using a versioned managed block that can be read and changed without rewriting surrounding user text.
- Provide the choice when creating an Agent and when editing an existing Agent.
- Refresh known bound session caches through the existing native profile-save flow.
- Explain that the policy follows the Agent across rooms and Tasks, and that prompt text does not mount a skill directory or grant filesystem/tool access.
- Leave Tencent search available when local skills are enabled; ask the Agent to inspect only relevant local skills when needed, not scan or load the whole pool on every turn.

The switch changes Agent guidance only. Local skill access still depends on the Hermes Profile's configured `skills.external_dirs` and available runtime tools such as `skills_list`/`skill_view`. The prompt cannot disable tools or prove that the Agent follows the preference. Existing group context, agent messaging, and other native routing stay untouched.

## Approaches

1. **Managed block in the native Agent prompt (selected).** Reuse the existing Agent create/edit/save and cache-refresh paths. A stable marker bounds only the policy text; parsing derives the UI state and replacement preserves the rest of the prompt. This uses Tencent's existing prompt injection and adds no per-turn work.
2. **Plugin-generated per-request prompt injection.** Could vary by room, but adds plugin runtime behavior and duplicate prompt composition, conflicting with the request to preserve native behavior.
3. **Install, mount, or scan local skill files from the plugin.** This changes Hermes runtime permissions and discovery, which the switch is not intended to control.

## Behavior

- Off: the managed instruction expresses a Tencent-first preference and asks the Agent not to proactively search/load local Hermes skills. It cannot disable local tools exposed by Hermes.
- On: the instruction tells the Agent to consider relevant local Hermes skills and keep Tencent search for gaps; it does not require exhaustive dual searches each turn.
- New Agent forms default off and save an explicit policy block with the prompt.
- Existing Agent forms default off when no recognized block is present. Changing the control adds or replaces its block. Unrelated saves do not silently add one.
- Malformed, duplicated, or unsupported-version markers are preserved as user text; the toggle is disabled until the prompt is manually repaired. The serializer changes only a fully recognized block and is idempotent.
- Saving continues through native `agent/update` and existing known-session cache refresh. A successful save or refresh acknowledgement does not claim the model has obeyed the guidance.

## Verification

Test both policies, unchanged surrounding prompt text, one-block idempotence, malformed marker preservation, create payloads, edit-state round trips, save/refresh behavior, Python regressions, JS syntax, and release manifest integrity. Deploy only an immutable pushed commit via Hermes's official installer and desktop reconciliation, after taking a full backup; preserve unrelated workspace edits and verify every installed copy.
