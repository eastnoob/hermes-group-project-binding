# Agent Profile Editor Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** Edit existing Tencent Agent profiles and refresh their native session context from the group plugin.

**Architecture:** A focused profile service exposes read/update/refresh through an owner-gated plugin RPC. Existing Core authentication and native Proxy cache refresh are reused. The React panel reads fresh profile snapshots and never generates another copy of persona instructions.

**Tech Stack:** Python standard library, React/createElement, Tencent Core v3 metadata and MemoryProxy session refresh.

**Spec:** `docs/superpowers/specs/2026-12-06-agent-profile-editor-design.md`

## Global Constraints

- Reuse the existing clean feature checkout and shared owner state. No production prompt edits or group test messages.
- Editable whitelist: `name`, `description`, `prompt`. Preserve Agent IDs, owner, visibility, TaskAgent links, group policy and memory.
- Fresh host authorization precedes receipt reuse; derive Agent identity from the selected live TaskAgent link.
- Profile save and native session refresh are separate outcomes. A failed refresh is retryable without overwriting profile fields.

## Review Focus

- Another Tencent owner: read may work, writes must fail before update.
- Duplicate/lost response: retry must not overwrite a later edit.
- Cross-room or Task reuse: serialize plugin updates and disclose profile scope.
- Cache failure, code-zero without agent_refreshed, or absent session: show the actual state.
- Room/Team/role changes during UI requests: reject stale response application and close obsolete drafts.

### Task 1: Native profile service and RPC

**Files:** `agent_profiles.py`, `core_metadata.py`, `__init__.py`, `tests/test_agent_profiles.py`, native integration probe.

**Interfaces:** RPC `group-binding.agent`; action `get`, `update`, `refresh`. Inputs include room/Team/Task/member/task_link IDs; update additionally includes request ID, expected profile digest and fields. Output includes fresh Agent fields/digest, editability and separate refresh report.

- [x] Write and run failing behavior tests for whitelisted edits/clears, owner/Team/link checks, stale draft rejection, duplicate/unknown writes, and native refresh classification.
- [x] Add Core `update_agent`, profile service and authenticated RPC; validate current host context under the shared lock. Verify native refresh credentials/agent source from real configuration without printing secrets.
- [x] Run the profile tests and all existing Python unit regressions; expected all pass.
- [x] Run isolated real Tencent metadata/update/context-refresh validation and retain sanitized evidence.

### Task 2: Editor UI and release

**Files:** `desktop/plugin.js`, UI tests/probe, `plugin.yaml`, release manifest, README/release evidence.

**Interfaces:** Consume Task 1 RPC and its separate saved/refresh states; no modifications to project binding submission.

- [x] Add editor with fresh read, immutable target snapshot, stale-response epochs, save/cancel and retry refresh. Reuse the current SDK and styling.
- [x] Verify opening, saving, clearing, read-only, errors and changing selection with real rendered UI; confirm existing binding remains selected.
- [ ] Run full Python regressions, JS syntax, host RPC and final independent review; fix important findings and verify them.
- [ ] Version, commit and push the existing feature branch; back up and deploy to current installed profiles with an idle-window host reload and official desktop reconciliation.
- [ ] Verify hashes, registration and service health; report limits of isolated versus user-session validation.
