# 0.1.24 deployment and acceptance

Deployed on 2026-12-08 using Hermes's official plugin installer at immutable
commit `22298562c54a3812df0c25e390ebf3c57afa4975`, published on
`feat/l1-content-time-20261207`.

All nine installed profile directories pass the 23-file release manifest and
match that Git commit and the official install metadata revision. All seven
configured profiles have the current runtime load trace. The two unconfigured
test profiles remain unconfigured. The official desktop reconciliation passed;
its JavaScript SHA-256 is
`5078df86de08179d34567796ccacb70ac4f972d8b149082adf1ec095b974bb9a`.

The read-only audit compares against the original deployment snapshot and
tar archives: configuration, binding and external-state bytes are unchanged,
and previous append-log prefixes are preserved. Production policy remains
`admin_only` with `literature-review-lead` as administrator. Final health is
HTTP 200 / `overall=ok`; the idle gate checked seven native profiles and four
sessions, with zero active work. No model turn, group message, memory write,
Agent profile update or Tencent source edit was needed.

Native acceptance invoked the installed `memory-assets` action and passed at
2026-12-08 20:11:50 Europe/Berlin. The action completed in 0.334 seconds and
returned only timestamp/status evidence in the acceptance report:

- Canonical public source `chat_memory-team-ivfyfdygx9-agt-xl0v24ghan`:
  L1 `updated_at=2026-12-08T18:04:12.743Z`, corresponding to 19:04:12.743
  Europe/Berlin. Its asset metadata remains independently reported as
  `updated_at_ms=1796597805353`.
- Legacy `mem-082wtm8b3gj3` and `mem-94h84xhvxtsy`:
  `unavailable/no_native_source`. Their metadata timestamps are not used as L1
  update times.

The UI was verified with rendered tests; browser-local formatting determines
the displayed timezone. This acceptance directly exercised the installed panel
command, rather than submitting an Agent message.

## Installer recovery

The first default-profile install published the new commit but could not
finish deleting its previous directory: a root-owned `__pycache__` directory
prevented the runtime user from removing it. The exact temporary cache directory
and `.pyc` file were checked and their ownership restored to UID/GID 10000.
Hermes's existing `runtime_lock` and `recover_publication` then completed the
committed transaction. No Hermes source was modified.

A subsequent idle-gate call exited once; a fresh diagnostic probe passed. The
resume procedure reused the original protected snapshot and backups, checked
already-installed commits/manifests before skipping them, and completed all
remaining native installs. Two focused resume tests passed; after adding the
verified-skip path, its complete backup/snapshot/skip test passed again.

Backup and rollback:

- Original backup:
  `/srv/agent/backups/l1-content-time-0.1.24-20261208-22298562c54a`.
- Previous code: `4ce4350a36baa787a8813e7c82805daacc9a98d2` (0.1.23).
- To replace code, use the official installer with the immutable ref for each
  profile and reconcile the desktop half; preserve external configuration,
  bindings and state. The backup also retains per-profile installer logs.

Machine-readable evidence: `docs/l1-content-time-deployment.json`.
Local validation before release: 172 Python tests, 58 rendered UI tests,
JavaScript syntax, whitespace and 23 release hashes passed.
