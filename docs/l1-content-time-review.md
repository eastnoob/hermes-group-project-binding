# L1 content time review

Reviewed on 2026-12-08 against
`aca9158b8d07c4781bd43565f96b6c18ca7bf399`.

The primary agent inspected the complete production diff, the new module,
backend tests, rendered UI tests and deployment scripts. No blocking defect
was found in that review. Separate reviewer attempts could not access their
task payloads because the gateway omitted them; no independent review result
is claimed.

Checks and evidence:

- The new helper starts with the authenticated Hub Team list. Canonical source
  identity is derived only after the selected Team prefix matches. The existing
  metadata client checks exact asset identity and type, and fresh metadata must
  confirm team visibility, Team identity and a nonempty source owner before
  using the existing service credential.
- The L1 query uses the asset owner, source Agent and native aggregate session,
  with one record and no Task filter. The deployed native stores were inspected
  for descending modification-time ordering. Metadata is never a fallback.
- Only the explicit panel action calls enrichment. Ordinary shared-list callers,
  Agent-turn hooks and prompts do not call it. Returned L1 bodies and record
  identities are discarded before the response; exceptions become a fixed
  error status.
- UI time labels remain separate. Loading and failed refresh states are
  explicit, and the existing request epoch guards reject stale responses.
- A fresh full run passed 172 Python tests and 58 rendered UI tests with
  React/react-test-renderer 19.2.0. JavaScript syntax, whitespace and all 23
  manifest hashes passed validation.
- Deployment uses the official immutable-ref installer, an idle-work check,
  backups and exact configuration/binding/external-state preservation checks.
  The subsequent native acceptance also checks the installed Git commit.

Residual limitations: each native source requires a metadata read and a bounded
L1 read on panel refresh. Latency grows with the number of native sources; no
such reads run during ordinary Agent turns. The displayed value describes the
latest remaining L1 record's modification time, not deletions or L2/L3 changes.
