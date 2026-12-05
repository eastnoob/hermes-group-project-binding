# 宿主部署与 groups 契约只读核查

2026-12-05 在运行中的 `agent-hermes-1` 核查。宿主版本 `0.23.3`、源码 SHA `caafe5389ae585ef77387a962aee05b1bcf17029`，容器代码根为 `/opt/hermes`。仅读取磁盘、查询 identify/能力/active-work，并用独有未初始化 conversation 检查 Bridge 门禁；未写生产插件、绑定、配置或群消息，未执行 reload。

脱敏路径、安装字节哈希和配置布尔值见 [shared-memory-deployment-audit.json](shared-memory-deployment-audit.json)，快照时间为 `2026-12-05T22:08:46Z`。

## 安装与外置配置

宿主 `/srv/agent/hermes-data` 映射容器 `/opt/data`。以下9份后端包均为0.1.10，Python文件内容一致：default（根目录）、literature-researcher、literature-review-lead、papercritic、paperwriter、personalassistant-hub、project-memory-test、project-memory-test-2、slave。secondary路径为 `profiles/<profile>/plugins/hermes-group-project-binding`，根目录路径为 `plugins/hermes-group-project-binding`，全部是普通目录。

这些安装的 Python 文件哈希表序列化后的 bundle SHA-256 为 `88e3aabe091a0fc83b98d6149152dc4cb66c77d789b1427016937d182658ea5a`；逐文件值保存在JSON。这里核实的是磁盘安装字节；宿主没有在所查控制接口暴露已加载 Python 模块字节的哈希，不能把它称为内存加载证明。

9份外置 `project-options.json` 的 `memoryStatus.coreServiceToken` 均非空。它们的 `memoryWriter.serviceTokenFile`、`memoryWriter.coreServiceToken`、`memoryWriter.bridgeEndpoint` 均未配置。审计仅输出布尔值。Python原生验收使用远端 Proxy `buildConfig` 取得的真实数据面 token，经内存stdin注入；没有证明现有status token拥有写入权限。

容器 `/opt/hermes/.venv/bin/python` 直连 `http://tdai-proxy:8096/memory-bridge/v3/atomic/search`，独有未初始化 conversation 返回 HTTP401/code40101，证实网络可达和原生会话门禁正常。

桌面/WebApp共享加载入口为宿主 `desktop-plugins/hermes-group-project-binding/plugin.js`，当前 SHA-256 为 `8b63f28d31b2d416c7d8a9e5bd62cfd5ca1284e0ba6ee26c6a00fc512cf6c94e`。各profile包内 `desktop/plugin.js` 有三种不同哈希，详见JSON；部署时需统一。当前共享入口 marker 的source字段指向 `/opt/data/desktop-plugins/hermes-group-project-binding`，应由宿主正式reconcile重建关联，不手工假定它已经跟随新包更新。

`hermes_cli/desktop_plugin_halves.py:292–323` 规定相同包名先取默认home，再取profiles。WebApp正式接口是 `POST /api/desktop-plugins/reconcile`（`hermes_cli/web_routers/desktop_plugins.py:120–125`）；`GET /api/desktop-plugins/root` 也会执行reconcile。实际加载文件由list/read路由提供。

## 热重载接口与限制

正在运行的gateway控制socket实际广告 `reload-plugins`，不是只在源码中发现。精确Python函数为：

```python
reload_gateway_plugins(
    home: Path, *, profile_home: Optional[Path] = None,
    timeout: float = 30.0,
) -> Optional[dict[str, Any]]
```

定义在 `gateway/control_socket.py:595–603`。`home` 是gateway socket所属home；secondary通过 `profile_home` 指定其已服务home。当前gateway实际服务根home和所有已安装secondary。

成功返回 `{reloaded: true, home, plugins: [keys], activations: [...], adapters_rewired: int | None}`。每份activation含 `name`、`key`、`activated_now`、`deferred`，并可能含 `load_error` 或 `missing_dependencies`。未服务home返回 `{reloaded: false, error: "home is not served by this gateway", home}`。没有响应、不支持该动词、协议/传输失败返回None。

`gateway/run_plugin_rewire.py:82–124` 实际执行 `discover_plugins(force=True)` 并重接adapter handlers，没有调用runner的turn取消或gateway重启。但它也没有先检查active-work；`hermes_cli/plugins.py:407–414` 会先unload该profile的插件，`plugins_ledger.py:255–285` 明确处理on_unload和supervised tasks。因此不能承诺任意插件在热重载期间完全不受影响。部署者应重新读取active-work，在合适的空闲窗口执行。只读检查时 `active_work` 列表为空，该观察不替代发布瞬间检查。

宿主明确规定：Python tools和system prompt变化从新session生效，热重载主要令handlers及时生效（`gateway/control_socket.py:597–601`、`gateway/run_plugin_rewire.py:9–10`、`hermes_cli/plugins_activation.py:1–10`）。正在运行的turn不应被宣称已经取得新工具定义。

发布瞬间的只读active-work检查可直接执行以下命令，仅输出计数，不输出session或消息内容：

```sh
docker exec -i -w /opt/hermes agent-hermes-1 /opt/hermes/.venv/bin/python - <<'PY'
import json
from pathlib import Path
from gateway.control_socket import query_gateway_control
result = query_gateway_control(Path('/opt/data'), 'active-work', timeout=12)
if result is None:
    raise SystemExit('active-work query failed')
active_agents = result.get('active_agents')
active_agent_count = (active_agents if isinstance(active_agents, int)
                      else len(active_agents) if isinstance(active_agents, (list, tuple, dict))
                      else None)
print(json.dumps({
    'active_agent_count': active_agent_count,
    'active_work_count': len(result.get('active_work') or []),
}))
PY
```

另外，`hermes_cli.plugins_activation.notify_serve_backend(name, home)` 会通过宿主rendezvous在内存中读取会话token，调用 `POST /api/dashboard/agent-plugins/activate`，请求后端执行 `load_and_go_live`；该helper不返回凭据。定义见 `plugins_activation.py:259–279`。CLI install/enable/update使用的 `activate_plugin_now(..., in_process=False)` 同时通知后端与gateway。所查CLI源码未提供单独的 `hermes plugins reload` 命令。

root完成备份、受信写入凭据配置及产品字节替换后，可以在容器内对每个已安装home调用：

```python
from pathlib import Path
from gateway.control_socket import reload_gateway_plugins
from hermes_cli.plugins_activation import notify_serve_backend

backend = notify_serve_backend("hermes-group-project-binding", Path(target_home))
gateway = reload_gateway_plugins(Path("/opt/data"), profile_home=Path(target_home))
```

应逐一检查gateway是否reloaded、目标插件activation有没有load_error/missing_dependencies，以及后端是否响应。随后通过宿主reconcile同步桌面半包，核对加载路径哈希，并在新session验证工具注册。外置project-options、绑定状态和历史内容须按root的部署方案保留，不能用新包目录覆盖这些状态。

## 写入凭据配置程序建议

以下程序是给root部署步骤的建议，审计阶段**没有执行**。它在远端宿主执行，把Proxy的原生数据面token经捕获管道送到独立外置tokenfile；控制台、进程参数和repo不出现token。它保留现有 `memoryStatus` 和已有私有读取token，既有不同内容的writer tokenfile会拒绝覆盖。应先由root完成配置和状态备份，再合并配置。

```python
import hmac
import json
import os
from pathlib import Path
import subprocess
import tempfile

node_source = r'''
console.log = () => {}; console.warn = () => {}; console.error = () => {};
const {readFileSync} = await import('node:fs');
const {buildConfig} = await import('/app/src/config.ts');
const argv = readFileSync('/proc/1/cmdline', 'utf8').split('\0');
const configFile = argv.includes('--config') ? argv[argv.indexOf('--config')+1] : '/app/config.yaml';
const cfg = buildConfig({configFile}, {strict:true});
const token = cfg.tdai.apiKey || cfg.coreSkill.serviceToken;
if (!token) process.exit(2);
process.stdout.write(token);
'''
captured = subprocess.run(
    ['docker', 'exec', '-w', '/app', 'tdai-proxy', 'node',
     '--import', 'tsx/esm', '--input-type=module', '-e', node_source],
    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True,
)
token = captured.stdout.strip()
if not token:
    raise RuntimeError('native writer credential unavailable')
token_dir = Path('/srv/agent/hermes-data/plugin-secrets/hermes-group-project-binding')
token_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
os.chmod(token_dir, 0o700)
token_path = token_dir / 'native-writer.token'
if token_path.exists():
    if not hmac.compare_digest(token_path.read_bytes().strip(), token):
        raise RuntimeError('existing writer tokenfile differs; explicit rotation required')
else:
    descriptor = os.open(token_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'wb') as target:
        target.write(token + b'\n')
        target.flush()
        os.fsync(target.fileno())
os.chmod(token_path, 0o600)

base = Path('/srv/agent/hermes-data')
homes = [base] + sorted(p for p in (base / 'profiles').iterdir() if p.is_dir() and not p.name.startswith('.'))
for home in homes:
    options_path = home / 'plugins/hermes-group-project-binding/project-options.json'
    if not options_path.exists():
        continue
    options = json.loads(options_path.read_text())
    writer = dict(options.get('memoryWriter') or {})
    writer.update(serviceTokenFile='/opt/data/plugin-secrets/hermes-group-project-binding/native-writer.token',
                  bridgeEndpoint='http://tdai-proxy:8096')
    options['memoryWriter'] = writer
    descriptor, temporary = tempfile.mkstemp(dir=options_path.parent, prefix='.writer-options-')
    try:
        with os.fdopen(descriptor, 'w') as target:
            json.dump(options, target, ensure_ascii=False, indent=2)
            target.write('\n')
            target.flush()
            os.fsync(target.fileno())
        os.replace(temporary, options_path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
print(json.dumps({'writer_tokenfile_configured': True, 'credential_value_logged': False}))
```

tokenfile路径使用容器实际可见的 `/opt/data`。测试宿主只读/写入凭据仍各有自己的配置来源，不能把writer token覆盖到 `memoryStatus.coreServiceToken`，也不能把捕获的字节打印到审计输出。上述配置合并应由root统一执行，并在容器内验证tokenfile可读；此文档不声明已配置生产writer。

## groups.state 与 groups.context 的实际宿主契约

远端实际源码的逐行摘录和文件SHA-256另存于 [shared-memory-host-context-source-evidence.json](shared-memory-host-context-source-evidence.json)。

`groups.state` 没有提供 `authenticated_sessions` 或owner身份字段：

- `gateway/hosted_room_context.py:52–63` 的实际response只构造room/change_events/context/driver_status。
- `persistence/sqlite/gateway/hosted_rooms.py:105–114` 的真实 `_room_from_row` 只序列化room ID/name/members/authority/revision/timestamps等。
- `tui_gateway/contracts/groups_bot_relay.py:58–76` 的Room契约和`:278–284`的GroupsStateResult也没有这些身份字段。
- 对远端 gateway/hermes_cli/tui_gateway/hermes_agent Python源码检索 `authenticated_sessions`，匹配数为0。

owner权限在已认证RPC边界处理，不由上述state推断。`gateway/session_group_controls.py:62–80` 校验actor capability和profile，`:143–152` 对已有room调用 `room_authorizer(actor.subject, room_id)`。profile版groups.state/context在`:249–260`调用同一宿主实现；WebApp/TUI版在 `tui_gateway/methods_groups.py:464–472`、`:633–636`转发到同一实现。

`groups.context.event_id` 是绑定不可变事件内容的幂等键：

1. `gateway/hosted_room_context.py:66–81` 把event_id和purpose/notes交给 `save_room_settings`；其`:70–74`说明相同event_id用于同一次save的重试。
2. `persistence/sqlite/gateway/hosted_rooms.py:702–726` 在同一写事务中按event_id读取已有payload，解析省略的routing，再调用 `_append_locked`。
3. 同文件`:141–143`定义不可变 `(kind, actor_json, authority_epoch, payload_json)`；`:160–170`在event_id已有而内容不同时抛 `EventConflictError("event_id already exists with different content")`。
4. `session_rules/hosted_rooms.py:271–275` 的retry_fields只兼容旧事件缺失的默认字段，不允许更改notes。

因此更改notes必须使用新的、稳定代表该次memory revision的event_id；继续使用最初binding的entry.event_id会冲突。这里的核查是实际宿主源码证据；尚未把生产room用于写入试验。发布前应在独有临时store/room运行真实宿主context实现，验证相同内容重试返回幂等、同ID改内容被拒绝、新revision ID能够提交。
