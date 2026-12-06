# 0.1.15 部署记录

2026-12-06。提交 `94eadbcf2f797951dd33ca3489c9298484614ff2` 已推送并安装到以下 9 个 Hermes profile：default、literature-researcher、literature-review-lead、papercritic、paperwriter、personalassistant-hub、project-memory-test、project-memory-test-2、slave。

每个 profile 的 `plugin.yaml` 为 `0.1.15`。官方桌面同步完成，入口文件 SHA-256 为 `19ca8729190b5cd5d36161f75c8837cef00a25b0d0a1eee774dfb3408c1d44fd`，与发布工作区一致。

Dashboard 重启后通过 Tailscale 地址 `100.126.127.39:9119/api/status` 返回 HTTP 200，状态为 `overall=ok`，Gateway 活动任务数为 0。插件安装过程触发了各 profile 的 Gateway 重载；工具定义仍按 Hermes 规则在新 session 生效。

部署前备份位于 `/srv/agent/backups/binding-state-0.1.15-20261206`，包括 default、各 profile 的插件目录和桌面插件目录。没有修改群绑定、Tencent 资产或记忆内容。
