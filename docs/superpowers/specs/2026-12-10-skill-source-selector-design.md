# Agent Skill Source Selector Design

This design supersedes the two-state checkbox described in `2026-12-09-skill-source-policy-design.md`. It preserves the existing native Agent-prompt storage and changes the policy to three selectable preferences.

## Goal

Let an Agent owner choose which skill source the Agent should prefer: the Hermes local skill pool, both local and Memory Hub skills, or Memory Hub skills. Local Hermes is the default because it is the user's primary source.

## Policy values and wording

Store one value in a versioned managed block inside the Tencent Agent prompt:

- `local` — **本地技能池**: use relevant Hermes local skills and do not proactively search Memory Hub skills.
- `both` — **本地 + Memory Hub**: check relevant local skills first, then use Memory Hub to fill gaps. Do not scan or load either whole pool on every turn.
- `hub` — **Memory Hub**: prefer Memory Hub skills and do not proactively search the local pool.

The UI calls this a **来源偏好** and explains that the setting guides Agent behavior. It does not revoke tools, hide a skill source, or guarantee hard isolation. Hermes local tools may remain exposed, and the Memory Hub proxy may append cloud-skill guidance independently of this managed block.

## Persistence and migration

- Store the selected value in a `v2` managed prompt block, preserving all text outside the recognized block.
- New Agents default to `local` and save that choice explicitly.
- Existing Agents with no policy show `local` as the default and clearly indicate that saving will add the explicit policy.
- Migrate recognized `v1:tencent` blocks to `v2:hub` and `v1:local+tencent` blocks to `v2:both` when the owner next saves the Agent profile.
- Preserve surrounding prompt bytes and line endings. Keep malformed, duplicated, and unsupported blocks visible and unchanged; disable source-policy editing until repaired.
- Save through the existing native Agent create/update flow and refresh known bound session caches using the existing path.

## Runtime and boundaries

- The setting is Agent-wide across rooms and Tasks.
- The policy is prompt guidance only; it does not alter `skills.external_dirs`, tool schemas, Memory Hub permissions, or Hermes/Hub source code.
- Do not add per-turn model calls, full-pool scans, or new runtime middleware for skill routing.
- Keep group-context handling and Agent-to-Agent messaging independent of this preference.
- Both-source mode means both sources are available for relevant skill work, with local-first lookup; it does not require searching both libraries on every ordinary turn.

## Acceptance criteria

The editor and creation flow expose all three values; a new Agent selects local by default; old managed values migrate as specified; prompt text outside the managed block remains byte-for-byte unchanged; malformed blocks are preserved; a successful save reports the native save/cache-refresh outcome without claiming the Agent obeyed the preference.
