# 记忆完成汇报与宿主工具核验

2026-12-05，在本机 Windows 与实际安装的 Hermes Linux 容器完成检查。原版本已有“提取完成后汇报”的代码，但后台线程会丢失宿主会话身份；因此不能仅凭存在 `post_message` 调用就认定群汇报可用。修复后的真实宿主本地通知路径已通过，真实群界面验收尚未执行。

部署前的源码 SHA-256、宿主探针输出与存储接口验证记录于 `shared-memory-host-final-evidence.json`；该记录仅适用于文件中标记的源码版本。

## 原有缺陷与修复

| 原有行为 | 修复后的行为与证据 |
| --- | --- |
| 后台原生线程没有调用者 ContextVars，实际宿主无法定位会话 | 复制并恢复调用上下文。相同宿主探针对 `f36dbd1` 基线失败，修复版 alpha/beta 两个 profile 均正确路由。 |
| 快速成员先完成时，可能在其他成员记录建立前结束整群观察 | 先建立全部预期成员；只有预期成员全部存在且终态时才汇总。 |
| 不同 profile/进程的缓存可能覆盖同一状态文件，重复汇报 | 文件事务使用跨进程锁、锁内重读与原子替换；通知先持久化领取，再发送与记录结果。 |
| 一次通知失败可能永久关闭后续通知 | 每次投递单独记录结果；后续新观察仍可发送。记忆写入状态与通知投递状态分开显示。 |
| 全局提取队列短暂空闲就判为本轮没有变化 | 无本轮作用域的完成证据时继续等待；到期显示 `unknown_timeout`，不把旧记录或全局空闲当成新写入/没有变化。 |
| 公共提交的后台验证与通知缺少重启续跑入口 | 新的可信群回合枚举本群本项目请求并恢复观察；已验证但尚未汇报的请求也进入通知流程。恢复不沿用旧回合写权限。 |

无明确作用域完成凭据时，某成员的自动观察可能等待约 90 秒后显示未知；腾讯现有提取器在零条结果时不写 generation log，不能由“没看到日志”推断本轮确定没有变化。

## 实际 Hermes 通知链路

`tests/integration/host_notice_probe.py` 在独立 Python 进程运行。它使用已安装宿主的真实 `PluginContext.post_message`、`gateway.plugin_messages`、`GatewayPluginInjectionMixin`、profile 会话授权、`LiveSession` 和 `SessionEvents`。测试仅提供临时会话注册表与本地事件订阅者，没有启动生产 Gateway，没有挂接消息适配器。

个人记忆观察使用确定返回“已有新 L1”的来源 fixture；公共记忆观察仅替代 `_shared_runtime` 与 `_shared_status_for_runtime` 两个提取/身份状态入口。公共链路中的 `_start_shared_monitor`、`_poll_shared_request`、ContextVars 恢复、文件锁、通知领取与结果保存、宿主投递及路由均执行当前产品代码。所有状态文件位于临时目录。

最终输出：

```json
{
  "host_notice_pipeline": "passed",
  "parallel_profiles": 2,
  "observed_notifications": 4,
  "personal_notifications": 2,
  "shared_notifications": 2,
  "shared_product_worker": "passed",
  "persisted_shared_notice_deduplication": "passed",
  "persisted_delivery_states": ["sent", "sent", "sent", "sent"],
  "unbound_thread": "denied",
  "cross_profile": "denied",
  "external_messages_sent": 0,
  "live_gateway_modified": false
}
```

相同探针对 `f36dbd1` 的 `memory_status.py`/`memory_status_source.py` 基线退出码为 1，失败证据为 `AssertionError: ('alpha', {'alpha': '', 'beta': ''})`：两个后台线程都丢失会话路由。修复版收到的公共通知原文为“🧠 L1 已写入：公共记忆；全部群成员共享读取已验证。”，且再次查询同一已汇报请求不会重复发送。

这些结果证明真实宿主本地通知与 profile 边界可用，不等价于真实群 UI 已显示，也不替代腾讯真实提取和所有生产消费者读取验收；数据面验证另见 `shared-memory-integration.md`。

## 模型工具注册与工具集

`tests/integration/host_plugin_probe.py` 先设置临时 Hermes home，再导入宿主插件系统，复制当前 Python 源文件并写入合成配置，不复制现有配置或凭据。使用真实 `PluginManager`/`PluginContext` 调用插件 `register`，并由真实 `get_tool_definitions` 发现两个工具与严格参数 schema。

真实 `_execute_tool` 具有宿主绑定的 session/turn/tool-call 身份，但没有本回合群项目快照时，`group_shared_memory_save` 返回“当前回合没有已确认的群项目身份，请在群内新回合调用”。Python socket 审计钩子覆盖该调用，观察到零次连接，含 Unix Socket/Gateway/Core；没有启动公共写入监控。

实际宿主的 `api_server` 工具集解析也已验证：新 `group_shared_memory` 默认自动启用；显式 `agent.disabled_toolsets`，或已认识该插件工具集却未选择它的配置，均被尊重。RoomLink 的目标执行策略使用目标 profile 的 `api_server` 工具集。

对生产配置的只读核查仅输出工具集字段：当前配置群的 `personalassistant-hub` 与 `slave` 两个 profile 均有插件源文件，二者未设置 `api_server` 工具集覆盖、已知插件工具集排除、全局禁用或该插件的关闭项。因此新工具集按宿主默认规则纳入，不需要额外编辑这两个 profile 的工具集列表。此项是在部署前检查配置与默认规则，不声称生产会话已加载新版本。

## 回归与重跑

Windows 与 Linux 均通过 `test_memory_status*.py` 的 12 个回归，覆盖全部成员汇总、上下文继承、多实例/多进程状态合并、临时读取失败、原子通知去重、投递失败后恢复与旧记录对照。

```text
python -m unittest discover -s tests -p "test_memory_status*.py" -v
python tests/integration/host_plugin_probe.py --hermes-root /opt/hermes --plugin-dir .
python tests/integration/host_notice_probe.py --hermes-root /opt/hermes --plugin-dir .
```

后两项须在已安装 Hermes 依赖的独立 Python 进程执行；不要嵌入正在运行的 Gateway。脚本拒绝已注册 Gateway runner 的进程。通知恢复依赖下一次可信群回合；处于 `sending`/`unknown` 的不确定投递不盲目重发，以避免重复消息。
