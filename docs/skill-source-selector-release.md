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
  checkpoint. Not deployed to the VPS.
