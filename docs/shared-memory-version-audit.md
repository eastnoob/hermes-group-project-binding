# 公共记忆写权限版本审计

审计日期：2026-12-05。只读比较本仓库 Git 对象 `8d516505c8dee32729909a5cd480c1e0b82ef2bf`（0.1.9，2026-12-02 22:51 +01:00）与 `0b9ab67fe61d557e5c8352b174633dd3e5b1adf8`（0.1.10，2026-12-02 23:57 +01:00）。版本号分别见对应提交 `plugin.yaml:2`。未据此推断生产配置或腾讯服务端具有额外权限。

## 结论

两个版本都把所选共享资产分配给群内所选角色 Agent，支持的是共享资产借入与读取装配。两个版本都没有实现让各 Agent 将指定正文提交给独立公共来源的工具或后端写入路径。因此，不能把“每个 Agent 都获得资产”表述为“每个 Agent 都可以写入公共内容”。各 Agent 普通对话的原生自动回流与公共内容写入必须分开验收。

0.1.10 新增房主授权的资产创建、绑定、清空、归档、删除与同步流程，这些资产管理操作仍不等同于写入记忆正文；它也没有配置群内公共记忆管理员 Agent。

## 代码证据

| 提交 | 文件与行号 | 可直接确认的行为 |
| --- | --- | --- |
| `8d51650` | `memory_assets.py:77–84` | 查询 Team 共享资产、Agent 固定资产。 |
| `8d51650` | `memory_assets.py:87–93` | `allocate_asset` 的请求只有 block_id、agent_id、team_id，没有正文、来源会话或写权限字段。 |
| `8d51650` | `memory_assets.py:117–133` | 更换共享资产时，对当前 `roles.values()` 的每个 Agent 调用 allocate；已有资产跳过。 |
| `8d51650` | `__init__.py:579–586` | 房间共享记忆同步只调用上述分配协调器。 |
| `8d51650` | `binding.py:331–340` | 模型请求仍使用当前角色的 team/task/agent/conversation 标识；没有切换到公共来源身份。 |
| `8d51650` | `README.md:55–59` | 文档明确说明资产分配给各 Agent，插件本身不写 L1、不自行 fan-out。 |
| `0b9ab67` | `memory_assets.py:107–124` | Agent 固定资产查询与 allocate 的数据契约保持相同；没有正文写入参数。 |
| `0b9ab67` | `memory_assets.py:113–118` | create 只提交 team_id、title、description，创建资产元数据。 |
| `0b9ab67` | `memory_management.py:101–106` | 目标 Agent 集合来自 scope 中全部角色。 |
| `0b9ab67` | `memory_management.py:180–189`、`233–238` | 创建或绑定启用的公共资产后，调用 `_allocate_missing` 分配给所有角色 Agent。 |
| `0b9ab67` | `memory_management.py:134–145` | `_allocate_missing` 仅查询可见资产并调用 allocate。 |
| `0b9ab67` | `memory_management.py:352–381` | reconcile 把启用资产的目标集合设为当前所有角色 Agent，并记录 bound_agent_ids。 |
| `0b9ab67` | `__init__.py:670–679`、`1764–1797` | 公共资产管理通过当前房主/宿主 owner gate；不是群内 Agent 的正文写授权。 |
| `0b9ab67` | `binding.py:535–544` | 普通模型请求保持各角色自己的身份与 conversation。 |
| 两版 | `README.md:102–106`；`memory_status_source.py` | 状态模块读取生成日志/提取结果；只读观察者不会增加公共内容写能力。 |

行号以表内提交的 Git 对象为准，避免后续实施移动行号。可用 `git show <commit>:<file>` 与 `git grep -n <pattern> <commit> -- <file>` 复核。

## 版本限制与准确表述

1. 0.1.9 的 `reconcile_shared_memory_bindings` 在前后资产 ID 相同即返回（`memory_assets.py:117–120`），因此同一共享资产下的新增角色不一定在这个流程中获得分配。0.1.10 的多资产 reconcile 已按角色集合调整目标，但仍需真实读链路验证。
2. 代码中的 allocate 表示借入资产，不包含内容写权限契约。腾讯端可见、ACL 通过、存在真实内容、消费者已初始化和成功召回，是不同条件。
3. 本次历史检查没有证明所有 Agent 在生产中都成功获得借入资产，也没有证明历史记忆生成会自动写进所借入的公共来源。不能用面板显示已绑定或 HTTP 200 空结果替代内容验证。
4. 0.1.10 的 create 接口只有标题和描述。若其产出资产没有原生内容来源，仅扩大分配范围不能补齐正文写入链路。

## 可执行验证

保持生产绑定不变，在隔离 Team/Task 创建一个干净来源和四个消费者：只向来源用原生数据面写入独有事实，等待 L1，再让四个真实 Bridge 消费者读取并核对相同 record_id、imported_from 与 Task。接着只向某个消费者的普通会话写另一事实，验证它没有因此出现在公共来源。这个对照能区分个人自动回流、资产共享与公共正文提交。

对未来管理员写接口，另测当前管理员成功、普通成员拒绝、管理员更换后旧管理员拒绝，以及调用上下文缺失拒绝；不得借用房主 RPC 成功来证明 Agent 写权限。
