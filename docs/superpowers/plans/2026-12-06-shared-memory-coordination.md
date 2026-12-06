# Shared Memory Coordination Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** Configurable shared writers, native generic guidance and durable administrator awareness with bounded runtime cost.

**Architecture:** Trusted group policy controls writes. Native Agent prompts hold only stable generic guidance; one bounded runtime hint supplies current identity. Durable write receipts drive administrator review without new model rounds.

**Tech Stack:** Python standard library, Hermes plugin RPC/hooks, native Tencent metadata API, React desktop plugin, unittest/Node test runner.

**Spec:** `docs/superpowers/specs/2026-12-06-shared-memory-coordination-design.md`

## Global Constraints

- No new runtime dependency, no new per-turn network call or LLM round.
- Legacy/missing mode stays `admin_only`; deployment must not widen production permissions.
- Native sync occurs only on explicit owner configuration/retry events.
- Runtime hint including pending reviews: at most 1536 UTF-8 bytes.
- `apply_scope` performs zero filesystem/network I/O.
- Existing private-history isolation, native sources and extraction/read-verification states remain intact.
- Tests must not create production memories or send real group messages.

## Review Focus

1. One native Agent in two groups: generic profile block must not embed either group's policy. Task 2 checks absence of dynamic input and preservation.
2. Admin removed/reassigned between save and review: current valid admin inherits reviews, departed admin cannot acknowledge. Task 3 pins both.
3. Timeout/partial profile sync: saved policy stays truthful and uncertain native edits are not blindly repeated. Tasks 2/4 cover outcomes.
4. Long/untrusted handles and many receipts: budget and oldest-first hints, no raw content promoted to system instructions. Task 3 tests data encoding and caps.
5. Old callers omit mode or sync flag: no migration writes or widening, and no unexpected native profile side effects. Tasks 1/4 check legacy calls.

---

### Task 1: Atomic policy and enforcement

**Files:** Modify `shared_memory_access.py`, `shared_memory_tools.py`, `tests/test_shared_memory_access.py`, `tests/test_shared_memory_tools.py`.

**Interfaces:**
- Consumes: existing authenticated runtime and scope digest.
- Produces: `shared_memory_policy(scope) -> dict` retains optional `mode`; `configure_shared_memory_admin(config, owner_context, member_id, expected_scope_digest, *, mode=None) -> dict`.
- Effective mode uses `policy.get('mode', 'admin_only')`; all-members still requires a current valid admin.

- [x] Write tests: a current non-admin succeeds only in `all_members`; missing/admin-only denies; unknown mode rejects; removed admin denies every writer; mode/admin changes increment version once; identical/legacy unchanged config retains digest.
- [x] Run `python -m unittest discover -s tests -p test_shared_memory_access.py -v`; Expected: new cases FAIL against baseline.
- [x] Implement optional mode normalization and owner mutation; enforce admin validity and version snapshot for both modes; adjust save schema description.
- [x] Run access/tools tests; Expected: PASS. Commit `feat: configure shared memory writer modes`.

### Task 2: Native managed guidance

**Files:** Create `shared_memory_guidance.py`, `tests/test_shared_memory_guidance.py`.

**Interfaces:**
- Consumes: existing `agent_profiles.read_profile/save_profile/refresh_profile_sessions` and `agent_profile_lock`.
- Produces: `sync_group_guidance(config, room, scope, request_id, bindings_dir, *, revalidate=None) -> dict` with `status: complete|partial`, `agents: {agent_id: {status: saved|unchanged|failed, refresh?: dict, error_code?: str}}`.
- Produces generic `MANAGED_GUIDANCE` and `managed_prompt(prompt: str) -> str`; marker version1, no dynamic policy input.

- [x] Write behavioral tests preserving existing name/description/prompt; idempotent replacement; malformed/multiple marker refusal; bound duplicate Agent dedup; native non-owner failure; cache refresh failure remains partial; unchanged block skips native write; timeout receipt reconciliation uses existing save routine.
- [x] Run guidance tests; Expected: FAIL before module implementation.
- [x] Implement profile synchronization under existing locks/receipts with generic bounded block. Distinct per-Agent request IDs derived from owner request ID; never embed current policy.
- [x] Run guidance and profile tests; Expected: PASS. Commit `feat: synchronize native shared memory guidance`.

### Task 3: Durable administrator review and bounded runtime hints

**Files:** Modify `shared_memory_source.py`, `shared_memory_tools.py`, `__init__.py`, source/tools/glue tests. Add cost probe under `tests/integration/`.

**Interfaces:**
- Consumes: optional policy mode from Task 1.
- Produces: row `actor` (trusted ID/profile/handle), `admin_review` (`pending|reviewed`), `administrator_at_submit`; no content copy.
- Produces: `pending_admin_reviews(scope, member_id, rows) -> list` (max3, oldest first); `shared_memory_instruction(scope, member_id, reviews=()) -> str` capped1536 bytes.
- `shared_request_status` acknowledges a pending receipt only after successful current-admin status lookup; ordinary reader queries never acknowledge.
- Admission reuses `_resume_shared_requests` loaded rows and attaches review hints to the admitted binding. Middleware remains I/O-free.

- [x] Write source/tools/glue tests for persistent pending rows, real current-admin status acknowledgement, read failure leaving pending, reassignment and no cross-room leakage, disabled/admin-only/all-members hints, bounded JSON-encoded identifiers and repeated middleware application.
- [x] Run affected tests; Expected: new cases FAIL.
- [x] Add audit fields before native submission, independently expose review state; compute pending list from existing admission row scan; construct bounded current identity/tool hint; preserve existing verified group notices.
- [x] Measure tokenizer counts (development-only environment) and warm p50/p95 for 10,000 calls; assert byte caps and I/O-free middleware. Run affected tests; Expected: PASS and measured p95 under1ms. Commit `feat: track administrator review of member saves`.

### Task 4: Owner RPC, UI, release and verification

**Files:** Modify `__init__.py`, `desktop/plugin.js`, `tests/agent_profile_ui.test.cjs`, hook RPC tests, README/INSTALL, plugin.yaml and release manifest.

**Interfaces:**
- Consumes Task 1 optional `mode`, Task 2 `sync_group_guidance`, Task 3 public review metadata.
- Configure RPC accepts mode and boolean `sync_agent_guidance`; legacy omission does not sync.
- New owner action `sync-shared-memory-guidance` checks existing owner/binding/digest gates; returns guidance result without altering policy.
- Save policy before optional sync; return separate `guidance_sync` including partial outcomes. UI reflects saved effective mode, pending reviews and partial refresh truthfully.

- [x] Write RPC/UI tests for atomic owner payload, legacy flag omission, bad flag validation before policy side effect, native sync failure after successful policy save, retry digest guard, confirmed mode display, pending/reviewed receipt display.
- [x] Run affected suites; Expected: new cases FAIL.
- [x] Implement owner orchestration and mode UI plus separate sync retry. Native synchronization runs after releasing the global policy lock, revalidates current owner/binding per Agent, and reconciles cross-click uncertain drafts. Skip identical scope writes. Update copy and documentation; bump release to0.1.19 and rebuild manifest from exact bytes.
- [x] Run full Python/UI suites, Node syntax, git diff check, real-host synthetic dispatch and proxy fixtures. Expected: all PASS, no external memory/group writes.
- [x] Commit `feat: expose shared memory coordination controls`; independent whole-branch review against spec, fix important defects with RED/GREEN tests.
- [x] Push current dedicated feature branch, deploy immutable SHA with existing official CLI and backups while profiles idle. Verify manifest hashes, external config/binding preservation, production mode unchanged, and configured-profile load traces. Record evidence and commit docs.

## Plan self-review

Coverage: authority→Task1; native profile lifecycle→Task2; truthful awareness,
scope isolation and bounded cost→Task3; owner UX, compatibility and release→Task4.
All public interfaces above have consistent names and optional defaults. Existing
native source creation/allocation/notes codec are reused. Runtime token counts
include both native block and dynamic hint; benchmarks exclude existing network
verification. Self-Grill decisions and production acceptance limits remain in
the spec. Execute within the existing dedicated clean feature checkout; user
already authorized implementation, push and VPS deployment.
