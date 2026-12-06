# Shared memory coordination design

Date: 2026-12-06. Baseline: `7fc5f6e` / deployed 0.1.18.

## User outcome

Every admitted group Agent knows its current identity, the administrator, and
whether it may save shared memory. The owner may choose administrator-only or
all-members writing. Saves use Tencent's existing native public source and
retain truthful extraction/read-verification states. Ordinary turns stay cheap.

The user explicitly requested implementation and self-Grill. Decisions below
are engineering rulings under that authorization, not new user approvals.

## Evidence and corrections

- Existing policy has only `writer_member_id` and `policy_version`. Missing mode
  means `admin_only`; merely installing this release must not widen authority.
- Tencent's self-integration guidance describes caller-controlled recall and
  prompt assembly, not guaranteed visibility of anything stored as memory:
  https://cloud.tencent.com/document/product/1813/132103
- Official TencentDB-Agent-Memory source, fixed at
  `b388ad7da4080b0edf1ea26276b0b3727b0ead49`, has `Agent.prompt` injected through
  `MemoryProxy/src/session/context-injector.ts`. This is source evidence, not a
  claim about every hosted Tencent product or the deployed proxy revision.
- The installed proxy path has been inspected: it appends native Agent context
  after this plugin's message isolation. Existing `agent_profiles.py` updates
  native profiles and refreshes proxy session caches. Reuse these APIs.
- Existing group notice sends a host notification after `verified`; neither
  its text nor `post_message.ok` proves the administrator model has read it.
- Semantic L2/L3 memory is unsuitable as an authorization database. An Agent can
  serve multiple groups. Do not persist a group's administrator identity into
  that Agent's global prompt or assume task-isolated L2/L3 storage.

## Authority and compatibility

Persist a bounded policy in the confirmed group scope:

```json
{"writer_member_id":"current-member-id","policy_version":2,"mode":"all_members"}
```

`writer_member_id` remains the administrator in both modes. Accepted mode values
are exactly `admin_only` and `all_members`; reject other values. Preserve the
legacy policy representation when no mode was supplied, so reads and unchanged
legacy writes do not change scope digests. A change of administrator OR effective
mode increments version once; identical configuration is a no-op. Configure both
in one owner-authorized scope transaction, with the existing digest guard.

Writes require a fresh authenticated group member, confirmed binding, current
role/task/epoch, matching admitted-turn snapshot, and enabled source. Both modes
require a valid current administrator. `all_members` permits every current bound
member; it does not grant removed members, personal sessions, or other groups
access. Every native add revalidates current authority. Reads remain available to
current bound members. Model-supplied identity and remembered policy grant nothing.

## Native guidance and dynamic identity

The owner UI offers saving permissions with native guidance synchronization and
a separate retry. Add one replaceable, versioned managed block to each distinct
bound Agent's native `prompt`. The block is generic: follow this turn's plugin
policy, save explicit shared facts through `group_shared_memory_save`, use
`tool_search` when deferred, and distinguish accepted from verified. It contains
no room, task, administrator, member, or permission grant. Preserve all text
outside the managed block and all existing name/description fields. Malformed or
multiple managed blocks fail closed; never guess what user text to remove.

Reuse native ownership checks, per-Agent lock, profile digest and edit receipts.
An unresolved native guidance draft is keyed by Space+Agent, not owner-click ID;
new clicks or a second group cannot evade an uncertain edit and resubmit it.
Rejected preflights and completed old requests discard their temporary draft;
they must not block a later explicit owner sync. Pending or unreadable native
receipts retain the draft until their outcome can be reconciled.
Policy transactions release their global lock before native profile work. Each
Agent revalidates current owner/binding read-only under its own lock; a changing
or unavailable binding fails closed. Slow sync/cache refresh cannot hold ordinary
turns in other groups behind the global policy lock.
One failed/non-owned Agent does not disguise a successful policy save. Return
per-Agent outcomes plus cache-refresh status; allow explicit retry. Do not claim
native profile sync alone proves cached sessions have refreshed. Repeat sync of
an identical block does not update native profile, but may retry cache refresh.

Each admitted LLM request receives one short, current policy message containing
the trusted current identity, administrator, permission and tool entry points.
Replace it on repeated middleware calls; never accumulate it. Existing isolation
of private history and preservation of this turn's tool tail remain intact.
The hint remains sufficient if native sync is pending. No per-turn Tencent
profile update, memory write, model call, or new network request is added.

## Administrator awareness

“知情” means after-save awareness, not pre-save approval. In `all_members`, a
non-administrator save creates an `admin_review: pending` receipt in the same
durable write row before submission. Store only trusted actor ID/profile/handle,
administrator at submission and policy version; do not duplicate raw content or
generate an LLM summary. Accepted, uncertain and failed submissions retain their
actual status. Existing `verified` group notice remains separately controlled.

The current administrator's next ordinary admitted group turn includes at most
three oldest pending request IDs and trusted actor identifiers. The fixed prompt
budget truncates display labels; request IDs always remain complete. Treat them as data, never instructions. No proactive
administrator round or polling is added. The administrator calls the existing
`group_shared_memory_status` tool to inspect a receipt; only that authenticated
administrator query marks it reviewed. A failed probe must not falsely mark it
reviewed. Merely inserting a hint or posting a UI toast is not acknowledgement.
The current administrator inherits outstanding reviews after reassignment.
Background polling/resume and owner UI reads never acknowledge. This review means
the administrator queried the actor and submission state, not that the content's
meaning was read or approved; no raw content preview is copied into the receipt.
Reconciliation query success is explicit; a swallowed native query error cannot
count as successful administrator observation.

Owner UI and tool result expose actor and review state independently of content
readability. Show “待管理员查询确认” and “管理员已查询确认”; do not claim immediate
delivery. Old receipts without this field are not retroactively queued.

Use the room-request list already loaded during admission for bounded review
hints. `apply_scope` performs zero filesystem/network I/O. Do not store a growing
receipt list in group notes; existing local write receipts keep their existing
durability/retention semantics. No automatic receipt deletion is introduced.

## Cost and operational limits

- No new runtime dependency, no new per-turn network call or LLM round.
- Native sync occurs only on explicit owner configuration/retry events.
- Ordinary dynamic hint: at most 384 UTF-8 bytes of fixed instructions plus
  bounded identifiers; native managed guidance: at most 768 UTF-8 bytes.
- Runtime hint including pending reviews: at most 1536 UTF-8 bytes. Measure actual
  tokenizer counts for representative Chinese hints, and report the tokenizer.
- Benchmark warm pure hint construction, report sample count/p50/p95 and input
  cases; aim for p95 below 1 ms locally. This is not total turn latency.
- Pending review is visible until a real administrator query. An administrator
  that never gets another turn cannot be promised immediate awareness.
- Hosted native API lacks cross-client compare-and-swap. Existing plugin locks
  serialize this plugin; independent external edits remain an API limitation.

## Self-Grill and repairs

| Challenge | Disposition |
| --- | --- |
| Can a recalled role grant write access? | No: fresh host identity + policy gates every add. |
| Does a toast prove administrator awareness? | No: durable pending receipt, bounded next-turn hint, authenticated status acknowledgement. |
| Can generic Agent guidance leak one group's identity to another? | Block contains no group-specific data; dynamic scope supplies identity. |
| Does upgrading silently allow everyone to write? | Legacy/missing mode stays admin_only; owner chooses changes. |
| What if admin is removed or policy changes mid-turn? | Reject writes; policy version invalidates old writer snapshot. |
| Will role instructions or receipt IDs grow indefinitely in context/notes? | One replaceable hint, fixed byte caps, three oldest receipts; notes contain only fixed policy. |
| What if native profile update times out or cache refresh fails? | Reuse existing receipts, reconcile uncertain write, expose partial/pending refresh and explicit retry. |
| Is storing rules in L3 more native? | It cannot guarantee current authority or visibility. Native Agent.prompt is appropriate for stable generic instructions in this deployed integration. |
| Is zero-token overhead honest? | No. Measure and publish hint+block counts; never call this zero-cost. |
| Does all-members write imply all members can recall immediately? | No: accepted/extracting/content_ready/verified stay distinct. |

Independent whole-branch review found and repaired: cross-click unknown-write
retries, failed reconciliation acknowledgement, no-op configuration writes,
middleware trace I/O, global policy lock held during slow native sync, and UI
availability/transport-timeout truthfulness. Trace recording moves to admitted
turns. Owner transport timeout is an unknown outcome; refresh actual policy and
report native sync uncertainty separately.

## Acceptance

Policy authorization, stale snapshots, missing/removed admin, legacy digest
stability, administrator reassignment and cross-group isolation are tested.
Native sync preserves user text, deduplicates shared Agents, refuses malformed
markers, respects native ownership and exposes refresh failures. Notification
tests cover pending receipt persistence, bounded oldest-first selection and
only-current-admin acknowledgement. UI tests exercise owner mode selection,
atomic payload, effective saved status and partial sync messages.

Run the full Python and React suites, real installed-host synthetic dispatch and
proxy injection fixtures. These fixtures must not send group messages or create
production memories. Release/deploy with backup and hashes, preserve production
policy and bindings, and report loaded configured profiles separately from
installed directories. Real public-memory writes remain a user-driven production
acceptance step and must not be claimed from synthetic tests.
