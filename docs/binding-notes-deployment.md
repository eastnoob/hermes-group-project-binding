# 0.1.16 部署记录

2026-12-06。修复提交 `0b221ae528ab04215d935d8930cd3e910bf7a4dc` 已推送 GitHub，使用 Hermes 官方插件安装命令按完整提交安装。

9 个插件目录均为 0.1.16：default、literature-researcher、literature-review-lead、papercritic、paperwriter、personalassistant-hub、project-memory-test、project-memory-test-2、slave。每个目录的 20 个发布文件与清单逐项校验相符。官方桌面同步完成，入口 SHA-256 为 `bd814ae9b08b926a44fed22d6f59ee0d3d1b578c6c0434f6e913b3b93014c28b`。运行中配置的 trace 显示 `binding-notes-0.1.16-20261206`，安装工具使用官方热重载路径。

独立运行态审计：7 个实际使用的配置在 `plugins.list` 中启用且无错误，记忆管理 RPC 已注册；2 个测试配置 `project-memory-test` 和 `project-memory-test-2` 缺少 `project-options.json`，插件未加载，文件安装成功不代表这两个测试配置可运行。实际生产绑定记录仍与宿主备注精确一致，无待恢复事务。

部署前备份：`/srv/agent/backups/binding-notes-0.1.16-20261206`。包括 9 个插件目录、桌面插件目录、生产绑定文件哈希和每个配置的安装日志。生产绑定目录前后哈希完全相同，未自动替用户选择资产或调用腾讯分配。

部署后 `100.126.127.39:9119/api/status` 返回 HTTP 200、`overall=ok`，Gateway 活动工作数和 Agent 数均为 0。桌面服务未重启。SSH 输出流随后断开，重新连接后读取已持久化的 `deployment-result.json`，确认全部安装及检查已完成。

验证范围：103 项 Python 测试、16 项 UI 测试通过；真实宿主隔离存储中的提交和读回见 `binding-notes-native-evidence.json`。生产群仍保持原有未绑定状态，需用户刷新页面后重新执行所需资产的绑定；此次发布未宣称已完成生产资产绑定。
