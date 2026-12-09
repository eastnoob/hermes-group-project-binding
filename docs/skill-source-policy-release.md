# Agent skill source policy 0.1.25

The Agent editor and creation form now store a versioned skill-source preference
in Tencent's native Agent `prompt`. The default is Tencent-first; enabling the
option asks the Agent to consider relevant local Hermes skills while keeping
Tencent skills available. The preference follows the Agent across rooms and
Tasks. It does not mount local skills, grant tools, change group routing, or add
per-turn scans.

Existing prompts without a managed block remain unchanged unless the owner
changes the policy. Recognized blocks are replaced in place. Malformed,
duplicate, and unsupported markers remain visible and are preserved; the
control stays disabled until the prompt is repaired.

## Local verification

- Rendered Agent-profile UI suite with the project's React 19 dependencies: 69 tests passed.
- Immutable release commit Python regression suite in an isolated Linux directory: 172 tests passed.
- `node --check desktop/plugin.js` passed.
- `git diff --check` and release manifest hashes passed.

The earlier 183-test workspace result included 11 tests from unrelated,
uncommitted work and is not the release's test count. A fresh Windows run of the
immutable commit encountered two existing `os.replace` / `WinError 5` failures;
the same commit passed all 172 tests in a temporary Linux directory. An initial
UI rerun selected an older React 18 test prefix and failed three existing L1
label assertions; rerunning with the project's React 19 prefix passed 69/69.

## Deployment

Deployed on 2026-12-09 (Europe/Berlin) to VPS `169.58.81.137`, container
`agent-hermes-1`, using Hermes's official installer and immutable commit
`62725675e3ca070fd7dd2e66eb57db211d9237e3`. All nine installed packages pass the
23-file manifest and have matching Git HEAD and official installer revision.
The seven configured profiles have current runtime load traces; the two test
installations remain unconfigured for this plugin.

Official desktop reconciliation completed with no refused packages. The
published JavaScript SHA-256 is
`efb67b400186d6da7790f38344542c5adba024523be1f4968f4f41edde1e0b02`; its source
marker points to `/opt/data/plugins/hermes-group-project-binding/desktop`.
After a fresh idle check, the existing s6 dashboard restart refreshed the
WebApp backend (PID 194026 to 979239). Final health is HTTP 200 / `overall=ok`;
seven native profiles and four sessions were checked with zero active work.

Protected configuration, bindings, external state, native profile files and
plugin state match their pre-deployment snapshots and archives. Existing log
prefixes remain intact. Production policy remains `admin_only`, with
`literature-review-lead` as administrator. Deployment did not save production
Agent prompts, submit group messages, call a model or write Tencent memory.
The owner chooses and saves the new preference in the Agent editor.

The protected `0700` backup directory is
`/srv/agent/backups/skill-source-policy-0.1.25-20261209-62725675e3ca`.
It contains all nine backend packages, nine native configuration/state archives,
the entire desktop plugin directory, snapshots and installation logs.
The adapted deployment scripts passed 20 offline tests before installation.
Machine-readable evidence: `docs/skill-source-policy-deployment.json`.

Previous rollback code: `22298562c54a3812df0c25e390ebf3c57afa4975` (0.1.24).
Rollback must use Hermes's official installer for each installed profile and
the official desktop reconciliation helper. Keep external configuration,
bindings, and state untouched.
