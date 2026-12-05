# 原生公共来源与四消费者隔离验证

2026-12-05 已用远端正在运行的 Tencent Core/Hub/Proxy 代码通过真实链路验证。首次运行 11.44 秒形成 L1 并通过 3 个测试；显式隔离会话仓库后的最终复验于 2026-12-05T21:50:28.748Z 通过，个人对照的 L0 与 L1 均实际存在。完整脱敏结果见 [shared-memory-native-evidence.json](shared-memory-native-evidence.json)。

## 结果与范围

| 项目 | 实测证据 |
| --- | --- |
| 隔离 Team | `team-vn2mv2sizi` |
| 隔离 Task | `task-vn2nw3025a` |
| 干净公共 source Agent | `agt-vn2muprf5b` |
| 实际 canonical 资产 | `chat_memory-team-vn2mv2sizi-agt-vn2muprf5b` |
| 单次公共 L0 提交 | `msg-481528a471004bd89909eb9c4be53ff9` |
| 形成的公共 L1 | `m_1796507152779_d20fe441` |
| 四消费者 | `agt-vn2mava67w`、`agt-vn2msyp8br`、`agt-vn2ng09yok`、`agt-vn2nx6m6z0` |
| 共享读取 | 四者均读到同一 L1 ID，`source_agent_role=imported_from`、`source_agent_id=agt-vn2muprf5b` |
| Task 传递 | L1 和四次实际 Bridge 上游 source 请求均保留 `task-vn2nw3025a`；错误 Task 查询没有返回该记录 |
| 公私对照 | 只在 consumer 1 写入另一条独有个人事实，其 L0/L1 已验证存在；公共 source 的 L0/L1 不含它 |

测试只向 source 写一次公共事实，没有向消费者各写一份公共事实。另一个写入只用于 consumer 1 的个人对照。

测试直接导入运行容器 `/app/src/memory/memory-bridge.ts` 的真实 `createMemoryBridgeHandler`，用 Hono 发真实 handler 请求；所有元数据、固定资产、Core 搜索和提取都调用实际服务，没有模拟返回。Bridge 的 fetcher 包装仅记录实际出站请求的 agent/task/status/code，随后原样调用真实 fetch。会话状态在独立 Node 进程中构造；先显式安装无持久化 `IsolatedSessionRepo`，再创建真实内存 SessionStore，并断言没有 BindingRepo，不挂 Redis 或生产绑定。

这证明原生来源写入、提取、固定资产借入和四消费者读取可用。它不替代 Hermes 模型工具注册、可信运行身份、管理员策略、真实群会话初始化或生产发布验收。生产角色若没有初始化 Bridge 会话，状态必须保留为 content_ready/待验证。

## 原生配置与接口契约

配置在远端读取，不复制凭据到测试文件。Proxy 的 `/proc/1/cmdline` 指向 `/data/config.yaml`；用其 `buildConfig({configFile}, {strict:true})` 得到真实配置。用户元数据身份来自外置插件 `project-options.json` 的 `userId`、`userKey`、`spaceId`。测试不打印这些值，也禁止 MetadataClient 的现有调试日志输出凭据前缀。

| 调用 | 端点与鉴权配置键 |
| --- | --- |
| 元数据 | `cfg.coreSkill.endpoint` + `/v3/meta/...`；Bearer `cfg.coreSkill.serviceToken`、`x-tdai-user-key=plugin.userKey`、`x-tdai-service-id=plugin.spaceId` |
| 原生数据面 | `cfg.coreSkill.endpoint` + `/v3/conversation/add` 等；Bearer `(cfg.tdai.apiKey || cfg.coreSkill.serviceToken)`、同一 `x-tdai-service-id` |
| Hub 共享资产分配 | Docker 内 `http://memory-hub:8125/api/v1/chat-memory/allocate`；用户 key 和 service id；请求包含 block_id/agent_id/team_id |
| 真实 Bridge HTTP | 宿主 `http://127.0.0.1:18096/memory-bridge/v3/atomic/search`；同 Docker 网络 `http://tdai-proxy:8096` 或 `http://proxy:8096`；仅需 Content-Type、x-conversation-id、x-tdai-service-id，无 Bearer |

Bridge 监听来自 `cfg.server.port=8096`，Docker 网络别名是 `tdai-proxy`、`proxy`，没有 `memory-proxy` 别名；宿主映射限定 `127.0.0.1:18096`。因此生产插件可使用外置 `memoryWriter.bridgeEndpoint`，根据执行环境配置，不从 Core 地址猜测 Proxy 地址。

2026-12-05 通过宿主真实 HTTP 端点查询独有未初始化测试 conversation，返回 HTTP401/code40101：`session not initialized; cannot derive identity`。这条只读对照确认真实路由与会话门禁，不触碰生产会话。

原生来源创建最少流程：

1. `/v3/meta/agent/create` 使用可信 `team_id`、`owner_user_id`、名称与 active 状态；关联正确 Task。原生 createAgent 会自动 ensure canonical 资产，随后必须实际 asset/get 确认。
2. **另调 `/v3/meta/asset/update` 将 canonical 资产 visibility 设为 team。** Agent 自身 visibility=team 不会令它的记忆资产自动共享；Core `metadata-service.ts:1473–1481` 在 mint 时固定 private。
3. 向每个消费者分配该 canonical 资产。重复 allocate 实测返回409；重试前查询 agent-fixed 并跳过已有资产，不把409当成写入/提取失败。
4. `/v3/conversation/add` 明确提交 `team_id`、来源 `user_id`、来源 `agent_id`、`task_id`、独有 `session_id`，以及真实 `{role:"user",content:...}`。实际会形成 L0 并通知原生异步提取。
5. 等待带正确身份的 L1，分别让各消费者真实 Bridge 搜索；不带 body.agent_id 的 multi-search 才附带 `imported_from` 注解。验证来源、同一 record ID、Task 和业务状态；RPC成功或空数组不代表共享已验证。

仅创建标题/描述的 `mem-*` 资产不满足上述来源契约。读取状态的只读 service token 配置也不能被假定为写入数据面的 token；生产写 Adapter 应明确配置受信 endpoint/service token，并在部署时验证。

## 重跑

在仓库根目录运行：

```powershell
$env:HERMES_NATIVE_REMOTE = '1'
python -m unittest discover -s tests/integration -p test_native_shared_memory.py -v
```

本机没有 PATH Python 时使用 Codex bundled Python 的绝对路径。可设置 `HERMES_NATIVE_SSH_HOST`、`HERMES_NATIVE_SSH_KEY`、`HERMES_NATIVE_TIMEOUT_SECONDS`（默认480）与 `HERMES_NATIVE_EVIDENCE`。未设置 opt-in 时测试跳过，不进行远端读写。

测试脚本只在容器 `/tmp` 放置无凭据探针；远端 Python 从既有配置读取凭据，通过 stdin 送入 Node。会话仓库仍隔离。测试进度与证据只含隔离资源 ID、状态、来源/Task 和内容 SHA-256，不输出公共事实正文、个人正文或凭据。

已创建的隔离资源暂留供实现阶段复验，状态索引为容器 `/tmp/hermes-native-shared-memory-audit-state.json`，不含凭据。重跑复用同一资源与已接收提交，不重复写入。清理时仅操作该索引列出的隔离 Team/Task/Agents/canonical assets 与其原生数据；不要读取生产群绑定来选择清理目标。代码回滚不自动删除记忆数据。

## Python 产品适配器与激活实测

2026-12-05T22:20:32Z，`tests/integration/test_native_python_adapter.py` 用当时0.1.11候选版本全部15个根目录 Python 模块的原始字节通过真实服务复验，包含新增 `memory_scope_transaction.py`；unittest 输出为 **3 tests / 28.362s / OK，exit 0**。复验结束时再次逐文件比较，模块哈希与测试记录完全一致。完整脱敏结果及逐模块 SHA-256 见 [shared-memory-python-native-evidence.json](shared-memory-python-native-evidence.json)。

最终请求 `python-adapter-1796507664-save-2c5f4060b1de24d7` 使用模块哈希表导出的新修订号；证据的 `new_native_submission=true` 确认最终代码执行了真实原生add。修订号是排序模块哈希表的紧凑JSON（`sort_keys=True,separators=(',',':')`）之SHA-256前16位。复验复用原Team、Task、来源和四消费者，没有新建资产。

后续发布审查继续修改了 `__init__.py`、`memory_scope_transaction.py` 和 `memory_status.py`，这些后续字节没有重新提交新的真实L0；其验证由发布回归及宿主探针记录覆盖。已实测的 `shared_memory_source.py`、`shared_memory_activation.py`、`shared_memory_runtime.py` 字节保持一致。JSON同时保留原生复验哈希与后续发布差异，不能将此原生复验解读为后续三个文件全部字节的端到端执行证明。

| 检查 | 实测结果 |
| --- | --- |
| source 准备恢复 | 首轮实测将已落盘的 `preparing` 来源 `agt-vogyh560f6` 恢复为 ready；最终复验两次 ensure 均复用同一来源 |
| canonical 资产 | `chat_memory-team-vn2mv2sizi-agt-vogyh560f6`，通过实际 Core metadata 确认 |
| 最终请求 L0 | `msg-9cb584955f8a4c88b194482ff019ba0f`；相同 request 重放后该请求的实际 L0 仍只有一条 |
| 不确定状态核对 | 测试把本地请求设为 reconciling，再由真实 `reconcile_shared_write` 查询原生 L0 恢复 accepted，ID 保持一致 |
| 产品 extraction | `NativeMemoryClient.extraction` 通过原生 generation log 与 atomic/query 找到新形成的 `m_1796509224718_f57dcb86` |
| 产品 activation | 首轮实际 `activate_group_source` 向四消费者分配 canonical 资产；最终复验重复激活结果相同，原有个人资产和两轮隔离来源资产均保留 |
| 四消费者读取 | 真实 `NativeMemoryClient.verify_members` 对四个实际 Bridge handler 发 HTTP 请求，均200并验证同一 L1、正确 imported_from 来源与同一 Task |

首次完整通过发生于2026-12-05T22:01:44Z（3 tests / 25.198s / OK），当时的请求L0为 `msg-e1429a2c5ae645ff9eab651a645d6597`、L1为 `m_1796508097867_bfa0e06e`，成功记录也保留在证据中。该测试首次发现部署 Hub 没有 `/api/v1/chat-memory/asset-get`，原 Python 路径在 source 准备阶段得到404。产品 `MemoryHubClient.get_asset` 改为原生 `/v3/meta/asset/get` 并校验资产 ID/类型后，复用失败前留下的 preparing source 通过完整测试。相同 Task-Agent 关联在真实服务上重复成功，未见409。独立修订请求各有一条L0，因此不把最终source误记为总共只有一条L0。

运行容器没有 Python 解释器，因此 Python 产品模块在同一远端宿主 `/tmp/hermes-native-python-adapter-audit` 执行，通过限定 localhost 的真实发布端口访问 Core/Hub。每次运行先重拷仓库所有根目录 Python 模块到宿主和容器 `/tmp`，并记录原始字节哈希；真实 Bridge handler 仍从容器 `/app` 导入。原生写入凭据在远端通过既有配置取得，经内存 stdin 传递，不写入探针或证据。

激活的 scope 持久化仅写远端 `/tmp/hermes-native-python-adapter-audit/activated-scope.json`；产品请求状态写同目录的 `source-state/state.json`。Bridge 使用前述无持久化隔离 SessionRepo 和四个独有 conversation，临时监听端口经一次性 localhost 转发供原样 Python `verify_members` 访问，结束后关闭。测试没有修改生产群绑定或发布产品代码。

本轮实际执行 source、写入、核对、提取、激活和成员读取；所有产品模块被复制与哈希不等于所有产品入口都被执行。Hermes 真实工具调度、可信宿主身份、owner/admin策略和生产会话初始化仍需各自验收。此 live fixture 没有旧 `mem-*` 占位资产，因此不声称已实测占位资产迁移或清理。

重跑命令：

```powershell
$env:HERMES_NATIVE_REMOTE = '1'
$env:HERMES_NATIVE_REQUEST_REVISION = '2c5f4060b1de24d7'
python -m unittest discover -s tests/integration -p test_native_python_adapter.py -v
```

该测试也接受 `HERMES_NATIVE_SSH_HOST`、`HERMES_NATIVE_SSH_KEY`、`HERMES_NATIVE_TIMEOUT_SECONDS`（提取等待默认240秒）；未 opt-in 时跳过。它复用原隔离 Team/Task/来源/四消费者，状态索引为宿主 `/tmp/hermes-native-python-adapter-audit/fixture.json`。相同 `HERMES_NATIVE_REQUEST_REVISION` 复跑复用已接收提交；明确设置一个新的修订号才会执行新的真实写入。未设置修订号时复用首次请求。
