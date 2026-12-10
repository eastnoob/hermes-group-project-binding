# Agent skill source selector 0.1.27

The Agent create and edit forms now offer three prompt preferences: local Hermes
skills (default), local plus Memory Hub, or Memory Hub. The combined option asks
the Agent to check relevant local skills first and consult Memory Hub to fill
gaps, without scanning either pool on every ordinary turn.

The selected mode is stored in a versioned managed block in the native Agent
prompt. Existing v1 policies migrate to the matching v2 preference on save.
Malformed, duplicate, and unsupported blocks remain unchanged and disable the
selector. Text around valid managed blocks, including CRLF line endings, is
preserved. If the prompt body is edited while the selector changes, the
managed policy stays between its surrounding sections. Saving continues
through the existing Agent update path and bound session cache refresh.

This is prompt guidance. It does not hide tools, enforce source-level access
control, mount local skill directories, change group context or Agent messaging,
or add model calls or skill-pool scans per turn. No Hermes or Memory Hub source
code is changed.

## Verification

- Agent/profile UI suite: 73 passed, including LF and CRLF prompt-edit placement regressions.
- `node --check desktop/plugin.js`: passed.
- Release manifest hashes and `git diff --check`: passed.
- No Python runtime code changed in this release.
- Pushed as the second independent change after the group-context preservation
  checkpoint. VPS deployment was subsequently authorized and completed below.

## Deployment

Deployed on 2026-12-10 (Europe/Berlin) to VPS `169.58.81.137`, container
`agent-hermes-1`, through Hermes's official installer at immutable commit
`eeaf06e793414981055cdea587cbee2ebbdb5f43`. This includes the context-preservation
fix from `1efa7e046e3670b1bdeb62268879f8d558b20a9d` and the three-choice selector.
All nine installed profiles match the release's 23-file manifest, Git HEAD, and
official installer revision. The seven configured profiles have new runtime
load records for `group-context-preservation-0.1.26-20261210`; that backend build
is unchanged by the desktop-only 0.1.27 selector. Two test installations have no
plugin configuration and are not required to activate.

The installed package passed all 173 Python regression tests on the VPS under
UID 10000. Official desktop reconciliation completed with no refused packages;
the published entry matches SHA-256
`aa1c9a67947459e32168060df3e1b833213d1cbab5a7d80a7ed4e128f0c2fa77`.
Gateway reloads succeeded for all seven configured profiles. Following an idle
check, the dashboard was restarted through s6 (PID 1007 to 87021); its startup
took approximately two minutes. Final `/api/status` returns HTTP 200, Gateway
is running, and the active-work query reports zero active agents and work.

External configuration, binding files, native plugin state, and existing log
prefixes match the pre-install archives. Hermes's official CLI migrated four
older configuration schema stamps from 54 to 57. Its migration also removed
`slave`'s existing `delegation.max_iterations: 250`; that limit was restored,
while keeping schema 57 to prevent repeating the migration. All configuration
values other than the schema stamp now match the backup.

The persistent host backup is
`/srv/agent/backups/skill-source-selector-0.1.27-20261210-eeaf06e79341`, owned by
root with mode `0700`. It contains nine plugin archives, nine native-state
archives, the desktop archive, the remote Python test log, and deployment
evidence. All 19 archive hashes were verified on the host. Rollback code is
`62725675e3ca070fd7dd2e66eb57db211d9237e3` (0.1.25); reinstall that immutable
revision through the official installer for each profile and reconcile the
desktop half, preserving external configuration and bindings.

Deployment did not save native Agent prompts, trigger model turns, send group
messages, or request Tencent memory writes. Existing Agent preferences remain
until an owner selects and saves a mode. Refresh the page, open the Agent editor,
choose `本地技能池`, and save to apply local guidance to an existing Agent.
This remains prompt guidance; live model compliance has not been established
by a production conversation test. New tools follow Hermes's native session
policy and next-session loading rules.

Machine-readable evidence: `docs/skill-source-selector-deployment.json`.
