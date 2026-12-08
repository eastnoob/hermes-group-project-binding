# L1 content update time

The accepted change adds “最近 L1 内容更新” to existing Team memory cards,
separately from the asset metadata update time. It uses Tencent's native
read-only APIs; Tencent Core, Proxy and Hub remain unchanged.

## Contract

- Enrich only the panel's `memory-assets` action. The shared asset-list helper,
  ordinary Agent turns, prompts and extraction remain unchanged.
- Start from the authenticated Hub Team asset list. Verify canonical asset
  metadata and the Team/source identity before using the backend credential.
- Native `atomic/query` is ordered by updated time descending in the deployed
  SQLite, Mongo and TCVDB implementations. Read `limit=1, offset=0` with the
  asset owner's user ID and native aggregate session `default`, without a Task
  filter. Do not scan the history or return content to the browser.
- `l1_content_update`: `updated` with UTC `updated_at`, `empty`, `unavailable`
  with `no_native_source` or `missing_timestamp`, or `error`. Never use the asset
  timestamp as content time. Isolate errors to the affected asset.
- Browser-local time is shown after panel load or explicit refresh. These are
  observations, not continuous live monitoring. Old `mem-*` assets have no
  native content source.

## Implementation and acceptance ledger

1. [x] Inspect deployed API contracts and create an attached isolated worktree.
2. [x] Add failing backend tests for bounded queries, identity checks, status
   distinctions, error isolation and absence of raw content in the response.
3. [x] Implement panel-only enrichment and native timestamp normalization.
4. [x] Add failing rendered UI tests and implement separate content/asset time
   display, missing/error text and refresh behavior.
5. [x] Run Python/UI suites and syntax checks; review the diff and record the
   unavailable independent-review attempts in `docs/l1-content-time-review.md`.
6. [x] Update version/manifest and publish an immutable release to GitHub.
7. [x] Install through Hermes's native CLI across installed profiles, reconcile
   the desktop half, verify external config/bindings/runtime files and health.
8. [x] Read back the real L1 source timestamp and deployed UI hash; save evidence.

No group message, model call, memory write, permission change or Agent profile
change is needed for acceptance.

Accepted release: `22298562c54a3812df0c25e390ebf3c57afa4975` (0.1.24).
See `docs/l1-content-time-deployment.md` and its JSON evidence.
