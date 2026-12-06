# 0.1.18 deployment

2026-12-06, Europe/Berlin. Code commit
`260aa89607dd4239952c8f1282c7f5dd96b79f51` was pushed to GitHub and installed
with the official Hermes CLI into all 9 plugin directories. Every directory
matched all 20 release file hashes. The 7 configured production profiles each
recorded the new `admin-turn-instruction-0.1.18-20261206` runtime load. The 2
test profiles that already lacked configuration remain unconfigured.

An independent post-installation read compared each external
`project-options.json` byte for byte against the pre-installation archive;
all 9 configurations or absences were preserved. Production binding hashes
also matched. The production room's selected writer remains
`literature-review-lead`. No public content, native Agent profile, or group
message was written as part of validation.

The official desktop reconcile completed. Its unchanged JavaScript SHA-256 is
`7ded8ca988a89b5880ef18258e8a5302fc6304c1fac33580af4fa96d19e0b407`.
Health returned HTTP 200 and `overall=ok`; active agents and work were both 0.

Rollback archives and the machine-readable result are under
`/srv/agent/backups/admin-turn-instruction-0.1.18-20261206`. The previously
installed code commit was `0f84959d83c7c1d122527125b63532a613f049fe` (0.1.17).

Validation before release: 107 Python tests, 18 UI tests, release hash checks,
and `git diff --check` passed. The installed-host dispatch probe used an
in-memory backend in a disposable profile; the proxy preservation probe used
synthetic messages and schemas. Both passed without production network writes.
The existing group's next user-directed save is still the real production
behavior acceptance; no new group or Tencent cache reset is required for the
per-request instruction.
