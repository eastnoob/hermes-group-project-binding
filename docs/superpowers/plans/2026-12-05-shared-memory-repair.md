# 群 Agent 管理员写入共享记忆 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 每群配置一位管理员 Agent 写入公共内容，全体群成员通过腾讯读取同一真实来源。

**Architecture:** 每个群／Task 使用独立原生 source Agent；插件模型工具校验当前管理员身份，经腾讯 v3 数据面写 L0。腾讯负责提取、ACL 和借入读取，成员自己的身份与个人记忆保留。

**Tech Stack:** Python Hermes 插件、宿主运行上下文与模型工具、JavaScript 桌面插件、Tencent MemoryCore／Hub／Proxy。

**Spec:** [修订设计](../specs/2026-12-05-shared-memory-repair-design.md)。已获用户批准。当前实现与验收记录见 [发布记录](../../shared-memory-release.md)，以下保留原任务验收条件。

## Global Constraints

- 基线 `fe7f9dd5ad04f462a9fef8f120ea06fd1bcca787`，检查点标签不移动。
- 管理员是可配置的群成员 Agent；人类房主只管理配置，不逐条审批。
- 来源键 (space_id, team_id, room_id, task_id)，不共享现有成员整块历史。
- 沿用 team 授权，标注“团队可读”，不宣称严格的仅本群 ACL。
- 工具不接收身份或目标参数；服务端 runtime 和已确认绑定决定写入权限。
- Bridge 保持只读；不改腾讯内容模型或借入限制。
- 状态 accepted、extracting、content_ready、verified、reconciling、failed。
- 现有个人记忆不自动迁移或删除；状态、正文和凭据不进 GitHub。
- 实际工具 cwd 另行处理。

## Review Focus

- 跨 profile 并发串群：依赖可信调用上下文，不用进程全局身份（Task 2）。
- 管理员或 Task 变更后旧 turn 继续保存：校验 epoch 和策略版本（Task 2）。
- Core 已写但响应丢失：独有 ingestion session 对账，不盲目重发（Task 3）。
- canonical ID 可拼出但资产 ensure 失败：不分配、不声称可读（Task 1、3）。
- 只有部分成员借入成功：不标记 verified，恢复旧分配并保留无关来源（Task 4）。

## Task 1: 证明原生内容链路与宿主调用上下文

**Files:** Create `tests/integration/test_native_shared_memory.py`、`docs/shared-memory-integration.md`。

**Interfaces:** 外部隔离测试配置提供受信服务地址与来源／四个消费者；输出 L0 IDs、真实资产、L1 记录和各消费者来源标识。凭据不落入测试文件。

- [ ] 在隔离 Hermes 注册测试工具，证实宿主可提供唯一 session／turn／tool call／profile 并定位群成员；缺失或多义可拒绝。
- [ ] 创建干净 source Agent，以官方 v3/conversation/add 显式带 Team、来源 owner、Agent、Task 和独有 session 写 user 消息；查询 asset-get 验证 canonical 存在。
- [ ] 编写 `test_four_consumers_read_same_source_record`：仅来源有新事实，四个真实 Bridge 消费者读同一 L1 record_id 和 imported_from。
- [ ] 编写 `test_task_passes_through_ingestion`、`test_private_history_is_not_shared`；按真实 Task 查询验收，记录 L2/L3 原生范围。
- [ ] Run `python -m unittest discover -s tests/integration -p test_native_shared_memory.py -v`，上述验证通过再继续；失败提交证据与最小修正，不扩大 Bridge 权限。
- [ ] 提交脱敏验证和可重跑说明；只清理隔离测试资源。

## Task 2: 管理员策略与可信身份

**Files:** Create `shared_memory_access.py`、`tests/test_shared_memory_access.py`；Modify `binding.py`、`__init__.py`。

**Interfaces:** `resolve_writer_context(config: dict, runtime_context: dict) -> dict` 产出经过验证的 room/member/profile、Team/Task、epoch、policy_version、scope；`configure_shared_memory_admin(config: dict, owner_context: dict, member_id: str, expected_scope_digest: str) -> dict` 保存策略。runtime_context 来自 Task 1 证明的宿主接口。

- [ ] 写测试：选定管理员通过，其他成员拒绝；未配置／移出成员／未确认绑定／缺失上下文／身份伪造拒绝；两群并发不串身份；旧管理员或旧 Task turn 拒绝。
- [ ] Run `python -m unittest discover -s tests -p test_shared_memory_access.py -v`，确认新增行为缺失导致失败。
- [ ] scope 显式规范化持久化 `shared_memory_policy = {writer_member_id, policy_version}` 和 `shared_memory_source`；旧配置兼容为未指定管理员。现有房主 RPC 验证配置人，目标必须为当前成员。
- [ ] 使用宿主运行上下文及 source_turn 定位群；写入与配置共用策略锁，提交前重查 epoch／绑定／管理员。名字、提示词及人类 owner 不能代替 Agent 授权。
- [ ] 定向测试通过后提交角色策略和运行身份。

## Task 3: 独立来源、保存与未知结果对账

**Files:** Create `shared_memory_source.py`、`tests/test_shared_memory_source.py`；Modify `memory_assets.py`，复用 `core_metadata.py`。

**Interfaces:** `ensure_group_source(config: dict, writer_context: dict) -> dict` 返回来源及创建阶段；`save_shared_content(config: dict, writer_context: dict, content: str, request_id: str) -> dict` 返回 request_id/status/source/accepted_ids；`reconcile_shared_write(config: dict, request_id: str) -> dict` 对账。asset_id 只在实际 get 成功后成为可分配引用。

- [ ] 写测试：同键并发仅建一份、不同群／Task 不复用、创建后重启恢复、Task 透传、资产 ensure 失败；重复调用复用、内容冲突拒绝；写后响应丢失不重复写；无法对账保持 reconciling。
- [ ] Run `python -m unittest discover -s tests -p test_shared_memory_source.py -v`，确认新增行为缺失导致失败。
- [ ] 外置目录保存来源索引和操作记录，原子写入与加锁；保留原管理员／群事件审计，不改普通会话身份。
- [ ] 采用 Task 1 验证的 v3 数据面及原生鉴权，把真实公共提交作为 user 消息归档，显式带 Task 与请求独有 session；查询真实资产与提取结果。
- [ ] 请求摘要持久化；Core 无原生幂等时，未知写入先查询 session L0。未知结果不自动重发，不承诺 exactly-once。
- [ ] 重跑单元及 Task 1 集成验证，通过后提交。

## Task 4: 装配、真实状态与占位迁移

**Files:** Modify `memory_management.py`、`binding.py`、`memory_status.py`、`__init__.py`；Create `tests/test_shared_memory_migration.py`。

**Interfaces:** `activate_group_source(config: dict, writer_context: dict, source: dict, request_id: str) -> dict` 同步成员装配与绑定；`get_shared_memory_status(config: dict, room_id: str, request_id: str) -> dict` 返回配置／内容状态及逐成员结果。

- [ ] 写测试：部分分配失败、借入额度满、占位替换、无关来源保留、成员增减、提交前 epoch 变化、重启、恢复失败可诊断、失败清理不删已有来源。
- [ ] Run `python -m unittest discover -s tests -p test_shared_memory_migration.py -v`，确认失败。
- [ ] 新来源真实存在且有内容后，快照固定资产与群绑定，迁移本插件管理的无来源占位；失败恢复先前分配／绑定，原 mem-* 资产保留。
- [ ] 所有成员包括管理员借入同一公共来源；不全局绕过冲突检查，不为腾额度删其他项目来源。成员变化复用相同同步流程；Agent 级装配的跨群额度冲突明确呈现。
- [ ] 配置、L0 接收、长期记录、真实召回分别记录；未初始化／部分成功／超时显示待验证，全部读取通过才 verified。查询状态不写新内容。
- [ ] 公共来源 clear/archive/delete 检查房主权限与其他引用；定向及集成验证通过后提交。

## Task 5: 模型工具、面板和群内使用

**Files:** Modify `__init__.py`、`desktop/plugin.js`、`README.md`；Create `tests/test_shared_memory_tools.py`、`tests/integration/shared_memory_ui.md`。

**Interfaces:** 模型工具 `group_shared_memory_save(content: str)`、`group_shared_memory_status(request_id: str)`；save 的 request_id 由服务端 session／turn／tool call 派生。房主经现有 memory RPC 的 `configure-shared-memory-admin` 配置。

- [ ] 写测试：管理员调用写入，非管理员没有后端写请求；schema 不接受身份／目标字段；异步状态不伪报完成。Run `python -m unittest discover -s tests -p test_shared_memory_tools.py -v`，确认失败。
- [ ] 通过 ctx.register_tool 注册工具，接入 Task 2／3／4；提供管理员能力说明，使“记为公共记忆”的请求触发实际工具。后端继续验证权限。
- [ ] 两处相关面板入口统一来源和管理员配置，显示“团队可读”、当前管理员和逐成员状态；去掉仅 RPC 成功就报告共享已同步的文案。
- [ ] 人工验证房主配置、群内 @管理员保存、其他成员召回；管理员更换前后权限及公共历史保留；断网、提取为空、部分失败如实呈现。
- [ ] 运行工具测试及 `node --check desktop/plugin.js`，通过后提交实现与使用说明。

## Task 6: 发布、真实群验收与恢复

**Files:** Modify `plugin.yaml`、`RELEASE-MANIFEST.json`、`INSTALL.md`；Create `docs/shared-memory-release.md`。

- [ ] Run `python -m unittest discover -s tests -v`、Task 1 集成验证及 `node --check desktop/plugin.js`；更新新增模块和实际文件 SHA-256 清单。
- [ ] 生产变更前在仓库外备份相关配置、群绑定、来源索引、操作记录和受影响资产元数据；验证恢复步骤，代码标签不能代替数据备份。
- [ ] 测试群先更新参与 profile／桌面插件并热重载，确认工具和配置可用；再按发布流程逐步启用目标群。
- [ ] 管理员写入只存在公共来源的新事实，四个真实成员召回同一来源记录；重进会话复验，个人历史与无关绑定保留，非管理员写入拒绝。
- [ ] 记录代码与状态各自回滚方法；切回旧代码保留新公共内容，不自动删除。验收后提交脱敏报告并推送版本。

## 实施边界

先证明链路，再按依赖顺序实现。隔离验证失败只调整证据指向的缺口，不预设需要改腾讯权限或重造存储。发布记录区分隔离验证、部署与真实群验收；尚未完成的验收条件不以单元测试代替。
