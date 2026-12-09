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

- Rendered Agent-profile UI suite: 69 tests passed.
- Python regression suite: 183 tests passed.
- `node --check desktop/plugin.js` passed.
- `git diff --check` and release manifest hashes passed.

## Deployment

Deployment evidence and the immutable release commit will be recorded here
after the official Hermes installer and desktop reconciliation complete.

Previous rollback code: `4ce4350a36baa787a8813e7c82805daacc9a98d2` (0.1.23).
Rollback must use Hermes's official installer for each installed profile and
the official desktop reconciliation helper. Keep external configuration,
bindings, and state untouched.
