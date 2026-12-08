# 0.1.24: L1 content update time

The Team memory cards now show “最近 L1 内容更新” separately from asset metadata
time. Loading the panel or clicking “刷新公共记忆状态” reads the latest L1 update;
the browser displays local time. Asset metadata is never a fallback for content
time. Empty L1 sources, unsupported legacy sources, missing native timestamps
and request failures have separate labels. A failed refresh replaces the old
content-time result with a visible error rather than leaving it looking fresh.

Only the explicit `memory-assets` action calls `memory_content_time.py`.
The authenticated Hub Team asset list provides the eligible shared assets;
fresh `asset/get` metadata must confirm the same canonical Chat Memory ID,
Team, team visibility and nonempty owner. The Core query uses the source Agent,
the asset owner's user ID and the native aggregate session `default`, without
a Task filter. `limit=1, offset=0` is sufficient because the deployed native
SQLite, Mongo and TCVDB paginated L1 stores order by modification time descending.
The returned record body and record identity are discarded in the backend.

This requires the existing backend Core data credential. Failures are isolated
per card and do not leak credential or upstream exception text. The change
adds no ordinary Agent-turn network requests, prompt text, model calls or
memory writes. It does not report L2/L3 update times, guarantee recall or change
Tencent Core/Proxy/Hub sources. A source with no remaining L1 records has no
content timestamp; this is not a deletion-history audit.

Validation on 2026-12-08:

- Seven new backend tests cover bounded asset-wide queries, source-owner
  isolation, response shape, missing timestamps, legacy assets, scope changes,
  failure isolation and panel-only wiring. Full Python suite: 172 passing.
- Three new rendered UI tests cover independent asset/content times, status
  distinctions and refresh/loading/failure behavior. Full UI suite: 58 passing
  with React/react-test-renderer 19.2.0. The older local React 18 test prefix
  reproduces three preexisting initial-observation fixture failures on baseline;
  no production code was changed to accommodate that test-runtime difference.
- JavaScript syntax and Git whitespace checks pass.

Deployment and read-only native acceptance passed on 2026-12-08 for immutable
release `22298562c54a3812df0c25e390ebf3c57afa4975`. See
`docs/l1-content-time-deployment.md` and `docs/l1-content-time-deployment.json`.
Rollback code target is
`4ce4350a36baa787a8813e7c82805daacc9a98d2` (0.1.23); preserve the external
configuration, bindings and runtime state when replacing either version.
