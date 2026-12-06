# Current group administrator instruction, 0.1.18

Date: 2026-12-06 (Europe/Berlin).

The configured public-memory administrator answered that it could only read
memory. Read-only production checks found the selected writer was correctly
`literature-review-lead` (policy version 1), and the host room notes matched
the durable binding. Its Tencent Agent prompt was empty. Its last assistant
message matched the reported refusal and had no tool calls. A preceding turn
used Hermes's personal `memory` tool and incorrectly described that result as
shared-memory success. These observations do not prove any public save.

The installed host advertised both `group_shared_memory_save` and
`group_shared_memory_status`. They were deferred by tool search, whose catalog
listed them. No toolset was disabled. The Tencent proxy retained these schemas,
but injected its separate read-only Bridge-tool explanation in the screenshot's
2026-12-06 11:11 UTC request (12:11 Europe/Berlin). The plugin only set scope
headers and isolated the latest user message; it never supplied the current
administrator identity or an instruction to discover the public save tool.

0.1.18 inserts one system instruction after that existing isolation step. It is
derived from the admitted member and current room scope, explains deferred tool
discovery and the plugin's authorized write path, distinguishes personal memory
from team sharing, and requires actual operation states before claiming success.
Ordinary members, missing administrators and disabled sources receive the
corresponding status. Reapplying middleware replaces the old instruction, so
there is exactly one copy. No global Agent profile, role or storage permission
is changed. Existing backend authorization and stale-turn checks remain active.

Validation:

- Four new regression cases first failed, then passed: current-request
  instruction, deferred discovery and truthful state guidance, policy changes,
  and disabled-source behavior. Full suite: 107 Python tests, 18 UI tests.
- Real installed Hermes plugin/registry integration in a disposable profile:
  missing group identity denied; admitted administrator reached an in-memory
  save backend; nonadministrator reached it zero times. Socket audit recorded
  zero network attempts and no external group messages.
- Synthetic fixture through production Tencent `injectSessionContext`,
  `InjectionPipeline` and `OpenAIAdapter`: administrator instruction, Bridge
  read-only explanation and both original save/status schemas all survived;
  exactly one system message. This fixture made no network requests or
  production writes. It does not demonstrate model tool selection.
- Independent patch review found no blocking defect. If an operator explicitly
  disables the entire toolset in future, model guidance may still suggest
  searching for it; host dispatch remains authoritative. Current production
  toolsets were checked as enabled.

No real group message or public memory was submitted during this fix. The next
user-directed save in the existing group is the production behavior acceptance;
do not present installation or synthetic probes as that acceptance.
