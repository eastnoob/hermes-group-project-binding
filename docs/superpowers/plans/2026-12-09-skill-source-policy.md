# Agent Skill Source Policy Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an Agent-level choice that stores local-Hermes-plus-Tencent or Tencent-first skill guidance in the native Agent prompt.

**Architecture:** A versioned managed block in `desktop/plugin.js` is parsed and replaced without changing surrounding prompt text. The existing Agent create/update RPCs remain the persistence path; existing profile updates continue to refresh bound session caches.

**Tech Stack:** JavaScript ES modules, React/createElement, Node's built-in test runner, Python unittest regression suite.

**Spec:** `docs/superpowers/specs/2026-12-09-skill-source-policy-design.md`

## Global Constraints

- Prompt text controls preference only; it does not grant local file or runtime tool access.
- The policy is Agent-wide across rooms and Tasks.
- Keep Tencent skill search available when local skills are enabled.
- Do not add per-turn scans, load entire skill pools, alter group-context routing, or add runtime hooks.
- Preserve malformed/unknown managed prompt text and existing user prompt content.
- Release only an immutable pushed commit through Hermes's official installer and desktop reconciliation.
- Keep unrelated pre-existing working-tree edits out of the feature commit and deployment manifest.

## Review Focus

- Existing prompt without a policy: unchecked is the safe inferred state, unrelated edits do not append instructions, and new creations do save an explicit Tencent-first block.
- Existing managed block: toggle changes only that block and makes repeated changes idempotent.
- Damaged, duplicated, or unknown-version markers: show the original text and disable policy editing until manual repair.
- Local policy wording: use relevant local skills when runtime exposes them, retain Tencent search for gaps, and avoid exhaustive per-turn scans.
- Save and refresh: retain current native update/refresh outcomes and do not report model compliance.

## File Map

- `desktop/plugin.js`: policy block parser/serializer, Agent editor toggle/help copy, and new Agent form toggle/prompt composition.
- `tests/agent_profile_ui.test.cjs`: rendered UI tests for create/edit, idempotence, malformed markers, and save/refresh.
- `plugin.yaml`, `RELEASE-MANIFEST.json`: increment the patch release and regenerate source hashes.
- `docs/superpowers/specs/2026-12-09-skill-source-policy-design.md`: approved design and boundaries.
- `docs/skill-source-policy-release.md`: test evidence, deployment evidence, and rollback reference.

## Task 1: Prompt policy behavior and existing-Agent editor

**Files:** `desktop/plugin.js`, `tests/agent_profile_ui.test.cjs`

**Interfaces:** Local helpers parse policy from a prompt, strip a recognized managed block for display, and set a policy while preserving all other prompt text. Existing `groupOwnerAgent` update/refresh contracts remain unchanged.

- [x] Add failing UI tests for the unchecked default, toggling both policies, preservation/idempotence, malformed markers, native update payloads, and cache refresh.
- [x] Run the focused test and confirm it fails because the control/behavior is absent.
- [x] Implement recognized-marker parsing and replacement, keeping malformed or unsupported text unchanged and disabling the toggle for it.
- [x] Add the editor control and copy explaining Agent-wide scope and local access prerequisites.
- [x] Run focused UI tests and confirm old editing flows still work.

## Task 2: New-Agent flow and release preparation

**Files:** `desktop/plugin.js`, `tests/agent_profile_ui.test.cjs`, `plugin.yaml`, `RELEASE-MANIFEST.json`, `docs/skill-source-policy-release.md`

**Interfaces:** New-Agent form stores an `include_local_skills` boolean and composes exactly one explicit policy block into the existing `prompt` argument to `group-binding.setup`.

- [x] Add a failing create-flow test verifying default Tencent-first guidance and local-plus-Tencent guidance when selected.
- [x] Implement the form control and prompt composition using the same serializer as the existing-Agent editor.
- [x] Run focused UI tests, complete Python unit tests, JS syntax checks, `git diff --check`, and manifest verification.
- [x] Increment version to `0.1.25`, regenerate only manifest entries for changed shipped files, and record test evidence.
- [x] Commit only this feature's files; verify no unrelated staged or committed changes are included.

## Task 3: VPS deployment and rollback evidence

**Files:** feature commit and `docs/skill-source-policy-release.md`

**Interfaces:** Official Hermes plugin installer consumes the immutable 40-character Git commit; official desktop reconciliation publishes the matching `desktop/plugin.js`.

- [x] Confirm the exact VPS, all current install destinations, active work count, backup location, installer revision, and current version before mutation.
- [x] Push the immutable feature commit, create a full protected backup, and install the same commit into the default plugin plus each installed profile.
- [x] Reconcile the desktop plugin through the supported helper; do not manually copy files or edit live Tencent Agent prompts.
- [x] Read back manifests/hashes, runtime load traces, desktop hash, service health, and unchanged binding/config state; retain rollback ref and backup path.

Deployment evidence: `docs/skill-source-policy-release.md` and
`docs/skill-source-policy-deployment.json`. The immutable release's own Python
suite has 172 tests; the earlier 183-test workspace run included 11 unrelated
uncommitted tests. All 172 passed in an isolated Linux directory; the project's
React 19 UI suite passed 69/69. Deployment-script offline checks passed 20/20.
