# Skill Source Selector and Context Preservation Plan

## Recommendation

Deliver these as two independently reviewable commits and push them in sequence:

1. Push the group-context preservation fix first as a small corrective checkpoint.
2. Implement and push the three-choice skill-source selector in a second commit.

The fixes address separate behavior and should be independently reviewable and revertible. The selector work should not delay the existing context fix. Do not deploy either change as part of this plan; deployment needs its own explicit decision after review.

## Goal

Preserve Hermes' original group conversation when the shared-memory plugin adds project-scoped context, then replace the existing skill-source checkbox with an Agent-level selector for local Hermes skills, both sources, or Memory Hub.

## Source documents

- Design: `docs/superpowers/specs/2026-12-10-skill-source-selector-design.md`
- Existing two-state implementation history: `docs/superpowers/plans/2026-12-09-skill-source-policy.md`

## Execution state

- Task 1 is complete: commit `1efa7e046e3670b1bdeb62268879f8d558b20a9d` is pushed to `origin/feat/l1-content-time-20261207`. The VPS was not deployed.
- Task 2 is complete as an independent `0.1.27` commit based on the context-fix checkpoint. It is pushed to the same feature branch; the VPS was not deployed.
- Earlier deployment records identify `0.1.25` as the installed VPS version. No deployment or live Agent prompt edit is authorized by this plan.
- The prior two-state selector remains documented in its historical plan; this three-state design replaces its UI and managed prompt block.

## Global constraints

- Do not modify Hermes or Memory Hub source code.
- Do not change group routing, message history, agent-to-agent communication, Memory Hub permissions, or skill tool availability as part of the selector.
- Treat the selector as prompt guidance, not hard source isolation. Make that boundary clear in the UI.
- Add no per-turn model calls, full skill-pool scans, or new runtime routing middleware.
- Preserve user prompt text outside the managed policy block, including line endings. Preserve malformed or unsupported blocks and disable editing when safe parsing is not possible.
- Keep all pre-existing worktree edits intact and out of the two feature commits unless an individual hunk is explicitly verified as required for that commit.
- This plan covers implementation and GitHub pushes only. Do not deploy to the VPS or modify live Agents without a separate user request.

## Task 1: Isolate, validate, package, and push context preservation

### 1. Establish a safe baseline

- [x] Read repository instructions and record the base commit, target branch, release version, and working-tree status.
- [x] Review the candidate diff and isolate only the context-preservation change.
- [x] Build the fix in a clean managed worktree; leave the source checkout untouched.
- [x] Keep unrelated documentation and hunks out of the fix commit.

### 2. Verify behavior

- [x] Confirm `apply_scope` retains all incoming Hermes messages and adds or updates only the plugin-managed shared-memory system note.
- [x] Confirm repeated application does not duplicate the managed note and does not remove or reorder unrelated system messages.
- [x] Verify the no-binding path and applicable non-room/API-mode paths continue through the native Hermes request unchanged.
- [x] Run focused shared-memory glue tests: 6 passed.
- [x] Run the full Python regression suite (173 passed), compile checks, release manifest validation, and whitespace checks.
- [x] Inspect the staged diff and confirm it contains only the context-preservation fix and focused regression coverage.

### 3. Create the checkpoint

- [x] Commit the context fix alone as `1efa7e046e3670b1bdeb62268879f8d558b20a9d`.
- [x] Push it to `origin/feat/l1-content-time-20261207`.
- [x] Record test results and push state in the execution ledger. The VPS was not deployed.
- [x] Release the context fix separately as `0.1.26`, with only its changed shipped-file hashes. The skill selector is excluded.

## Task 2: Replace the checkbox with a three-choice selector

### 1. Implement the prompt policy

- [x] In `desktop/plugin.js`, add the managed-block parser and serializer for v2 values `local`, `both`, and `hub`.
- [x] Migrate recognized v1 `tencent` to `hub` and `local+tencent` to `both` on Agent-profile save. Default an Agent without a saved policy to `local`.
- [x] Preserve surrounding prompt bytes and line endings during policy changes. Preserve malformed, duplicated, or unsupported blocks and disable policy editing for them.
- [x] Keep a valid policy block between its original prompt sections when the user edits prompt text while changing the source preference.
- [x] Persist through the existing native Agent create/update flow and retain its bound-session cache refresh path.

### 2. Update Agent creation and editing UI

- [x] Replace the checkbox in both the existing-Agent editor and new-Agent form with one dropdown containing:
  - `本地技能池` (`local`, default)
  - `本地 + Memory Hub` (`both`)
  - `Memory Hub` (`hub`)
- [x] Explain that this is a source preference: it guides skill discovery but does not hide tools or enforce access control.
- [x] For `both`, instruct the Agent to check relevant local skills first and consult Memory Hub only to fill gaps; do not require scanning both sources on every ordinary turn.
- [x] Keep this setting independent of group-context preservation and Agent-to-Agent communication.

### 3. Test, package, and push separately

- [x] Add UI tests for all three values, local default, v1 migration, prompt preservation, malformed blocks, native save payloads, and cache refresh.
- [x] Run the UI suite (73 passed, including LF and CRLF prompt-edit placement regressions), JavaScript syntax checks, manifest/hash verification, and `git diff --check`. Python code is unchanged in this task.
- [x] Confirm all focused checks pass and every release-manifest hash matches its shipped file.
- [x] Review the staged diff to ensure the context-fix commit and unrelated files are absent.
- [x] Increment the plugin patch version to `0.1.27`, update only changed shipped-file hashes, and add release evidence.
- [x] Commit the selector as a second independent commit and push it to `origin/feat/l1-content-time-20261207`.

## Completion evidence

The work is ready for review when the branch has two separate pushed commits, each with its own focused test evidence. Keep unrelated source-checkout state untouched. Report the two commit SHAs and explicitly distinguish “pushed” from “deployed.”

## Subsequent deployment authorization and completion

After both independent commits were pushed, the owner explicitly authorized
deployment of the combined release on 2026-12-10. This separate request
supersedes the earlier implementation-only deployment boundary for release
`eeaf06e793414981055cdea587cbee2ebbdb5f43` (0.1.27).

- [x] Verify the VPS baseline (0.1.25), nine install destinations, manifest integrity, and idle Gateway.
- [x] Back up all nine plugin packages, native configuration/plugin state, and the desktop directory; persist and hash-check all 19 archives on the VPS host.
- [x] Install the immutable release through the official Hermes CLI and reconcile the desktop plugin.
- [x] Verify all nine Git/installer revisions and 23-file manifests, plus fresh load traces in all seven configured profiles.
- [x] Run the installed Python regression suite on the VPS as UID 10000: 173 tests passed.
- [x] Check protected configuration and binding state; preserve the existing slave delegation limit after an official CLI schema migration.
- [x] Refresh the dashboard through s6 during an idle window and verify HTTP 200 and running Gateway.
- [x] Record rollback revision, persistent backup path, limitations, and machine-readable evidence in `docs/skill-source-selector-release.md` and `docs/skill-source-selector-deployment.json`.

No production Agent preference was changed by deployment. The owner must save
`本地技能池` in each existing Agent's editor to select that guidance. No live
model or production conversation acceptance test was triggered.
