# 共享记忆修复前的检查点

日期：2026-12-05（Europe/Berlin）。本文件只保存脱敏的部署状态、诊断结论和待讨论方案。

## 回滚标识与代码范围

- 检查点标签：`checkpoint/2026-12-05-before-shared-memory-fix`。
- 已部署插件版本：`0.1.10`。
- 已部署的可执行代码来自提交：`0b9ab67fe61d557e5c8352b174633dd3e5b1adf8`。
- 本检查点只新增说明文档；插件代码和 `RELEASE-MANIFEST.json` 保持上述提交的内容。
- 已核对根安装、八个已安装 profile 的关键 Python 文件以及实际部署的桌面 JavaScript；关键代码一致。根安装的全部发布清单文件另以 SHA-256 核对。
- 不包含生产凭据、profile 配置、群绑定、用户身份、会话内容、记忆数据库或运行日志。

此标签可恢复插件代码，不能单独恢复腾讯服务、数据库或生产配置。后续若迁移记忆资产或绑定，必须另行备份相关状态。

## 已完成的恢复工作

此前六个 profile 保留旧插件，缺少 `group-binding.query` 等新 RPC。已将其代码更新到 0.1.10，保留各自配置和已有运行记录，并完成 gateway 热重载。八个已安装 profile 均已验证能注册 query、submit、setup、memory 四个 RPC。

实际部署的桌面插件包含房主提交入口。完整页面提交、确认和绑定流程尚未端到端验证，不能仅凭注册成功宣称该流程已验收。

## 共享记忆的实测结论

目前有两个独立问题：

1. 会话使用的 Memory Bridge 只开放读取路径。写入路径在会话身份和资产 ACL 解析前就被拒绝，因此“工具只读”的提示不能证明共享资产权限配置错误。
2. 插件创建的 `mem-*` 共享资产只有元数据、成员分配和群绑定，没有接到实际内容来源。当前运行中的 Hub 读取链路只识别 `chat_memory-{team_id}-{source_agent_id}`；不识别的 `mem-*` 会提前返回空，Proxy 的借入链路也跳过它。

插件普通回合仍以各工作 Agent 的身份写入各自记忆，不会因为选择了这个共享资产就自动把内容写进去。

### 对照检查

线上读取检查执行于 2026-12-05 20:42–20:44 UTC（柏林 21:42–21:44）：

| 检查 | 结果 |
| --- | --- |
| owner 查询配置的共享资产 | 存在；team 可见；draft；content_ref 为空 |
| 四个成员的固定资产分配 | 均包含配置的共享资产 |
| 某成员真实 canonical Chat Memory 的 L1 列表和搜索 | 能读到该成员的一条目录记录 |
| 配置的 `mem-*` 共享项的 L1 列表和搜索 | HTTP 200 / code 0 / 空 |
| 不存在的 `mem-*` 控制 ID | 同样 HTTP 200 / code 0 / 空 |
| 不存在但格式正确的 canonical 控制 ID | HTTP 404 / BLOCK_NOT_FOUND |
| Bridge 写入路径，空请求体且无会话头 | HTTP 403 / code 40301；白名单提前拒绝，未转发 |
| 四个真实群成员会话分别搜索目录约定 | 各返回自己的不同记录，来源均为 self，没有 imported_from |

`mem-*` 的成功空结果发生在内容 ACL 检查之前，不能作为“读取权限全部通过”的证据。资产和分配确实存在，由独立的 owner 管理查询确认。

本轮诊断没有创建或更改生产 Agent、资产、绑定或记忆，也没有调用模型生成测试内容。一次空请求体写路由探测已由白名单拒绝。

### 核对过的实现位置

- 插件 `memory_management.py` 创建资产、分配成员、保存绑定；`memory_assets.py` 的 create_asset 只调用 `chat-memory/create`。
- 插件 `__init__.py` 和 `binding.py` 保留普通回合的成员自身身份。
- 运行中的 Hub `panel/http/routes/chat-memory.js`：canonical ID 解析、无法解析时的提前空返回，以及 import 参数。
- 运行中的 Proxy `injection/injectors/tdai-fixed-asset.ts` 和 `memory/memory-bridge.ts`：跳过无法解析的资产、只读白名单和 Task 传递。
- 运行中的 Core `core/store/sqlite/memory-store.ts`：L1 查询的精确 Task 过滤。

这些结论针对本次核对的运行版本，不表示所有腾讯版本都有相同行为。将 draft 改成 active 或重新设置 team 可见，均不能补上当前的内容来源缺口。

## 待讨论的处理方向：尚未实施

若目标只是让四个成员使用同一工作目录，优先在群／任务的执行配置里保存目录，并由 Hermes 实际应用到工具环境。记忆负责记住目录约定；检索到路径本身不会切换工具 cwd。

若目标是支持通用的“把这条保存为共享记忆”，建议补齐共享内容保存和读取：

1. 为任务建立或复用专用的腾讯记忆来源，使用其真实 canonical Chat Memory。按当前 API 可用专用 source Agent 承载；它只作存储来源，无需成为群里发言的成员。
2. 在房主授权的管理链路增加保存入口，只保存明确要求共享的内容。后端从已确认的群绑定取得 Team、Task 和来源身份，保持幂等，不能让调用者任意指定身份。
3. 通过官方 conversation ingestion 和正常提取生成长期记忆，再分配给工作成员，更新经房主确认的共享绑定。保留成员原有个人记忆和其他资产绑定。
4. 分别报告内容已接收、提取中、长期记忆已形成和成员读取已验证，避免把资产创建成功当作共享内容保存成功。

专用 source Agent 是复用当前接口的一个实现选择，并非唯一方案。直接共享某个工作成员的整个记忆资产会扩大共享范围；让现有 `mem-*` 独立存储内容则需要更大范围修改腾讯内容链路。

### 必须处理的 Task 传递问题

当前 Hub 的 `chat-memory/import` 转发 Team、User、Agent、Session 和 messages，但没有转发 `task_id`。实际 Bridge 对自身和借入内容查询都会携带当前 Task，Core 又精确匹配 Task。

因此不能直接照搬该 import 流程。实现时必须通过受控后端将已校验的 Task 传入 Core conversation/add，或补齐受控 import 的 Task 透传，否则会出现“内容已保存，当前任务仍查不到”。

### 验收要求

- 保存一条只存在于共享来源的新测试事实，不能用四个成员已有个人副本的目录约定验证共享。
- 四个真实成员会话都能检索到同一个来源 record_id，且 source_agent_role 为 imported_from，Team 和 Task 正确。
- 验证重复提交、提取失败和等待状态，以及重新进入会话后的持久性。
- 现有个人记忆和无关资产绑定继续可用；迁移前核对借入资产额度。
- team 可见代表 Team 范围，不能宣称只对本群成员可见；如需仅本群可见，须另行设计和验证 ACL。
- 单独验证工作目录实际应用，不能用“记忆能检索”代替执行环境检查。

## 代码回滚方法

需要恢复到本检查点的可执行代码时，使用不可变提交并对所有参与 profile 安装同一版本：

```text
hermes plugins install eastnoob/hermes-group-project-binding --ref 0b9ab67fe61d557e5c8352b174633dd3e5b1adf8 --enable
```

在相应 profile 的 Hermes 环境执行支持的安装流程，保留外置配置和群绑定，按已有机制重载 gateway，并核对桌面插件一致性。回滚后对照 `RELEASE-MANIFEST.json` 核验发布文件，再做 RPC 加载和必要的页面检查。

若后续实现已经迁移记忆内容、资产或群绑定，仅回滚代码不足以撤销迁移；须使用迁移前单独保存的状态备份。此检查点时尚未执行该迁移。
