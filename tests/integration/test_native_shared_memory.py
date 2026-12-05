"""Opt-in live Tencent source/consumer acceptance test over the existing SSH host.

Run with HERMES_NATIVE_REMOTE=1. Credentials stay on the remote host. The probe
creates one explicitly isolated Team, Task, source, and four consumer Agents;
it never reads or changes production room bindings or proxy session state.
"""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import subprocess
import unittest


PROBE = r'''
import {readFileSync, writeFileSync, existsSync} from "node:fs";
import {randomUUID, createHash} from "node:crypto";
import {buildConfig} from "/app/src/config.ts";
import {getSessionStore, __resetSessionStoreForTests} from "/app/src/session/store.ts";
import {getSessionRepo, setSessionRepo} from "/app/src/db/sessionRepo.ts";
import {createMemoryBridgeHandler} from "/app/src/memory/memory-bridge.ts";
import {Hono} from "/app/node_modules/hono/dist/index.js";

const input = JSON.parse(readFileSync(0, "utf8"));
// Existing MetadataClient debug logging can contain credential prefixes.
// The test emits only our explicit JSON evidence via process.stdout.write.
console.log = () => {}; console.warn = () => {}; console.error = () => {};
const emit = value => process.stdout.write(JSON.stringify(value) + "\n");
const argv = readFileSync("/proc/1/cmdline", "utf8").split("\0");
const configFile = argv.includes("--config") ? argv[argv.indexOf("--config") + 1] : "/app/config.yaml";
const cfg = buildConfig({configFile}, {strict: true});
const endpoint = cfg.coreSkill.endpoint.replace(/\/$/, "");
const serviceId = input.spaceId;
const nativeToken = cfg.tdai.apiKey || cfg.coreSkill.serviceToken;
if (!nativeToken || !cfg.coreSkill.serviceToken || !input.userKey || !input.userId || !serviceId)
  throw new Error("Required remote native authentication is incomplete");
const metaHeaders = {
  Authorization: `Bearer ${cfg.coreSkill.serviceToken}`,
  "x-tdai-service-id": serviceId, "x-tdai-user-key": input.userKey,
  "Content-Type": "application/json",
};
const nativeHeaders = {
  Authorization: `Bearer ${nativeToken}`, "x-tdai-service-id": serviceId,
  "Content-Type": "application/json",
};
let stage = "start";
async function request(path, body, headers = metaHeaders, base = endpoint) {
  const response = await fetch(base + path, {
    method: "POST", headers, body: JSON.stringify(body), signal: AbortSignal.timeout(45000),
  });
  const envelope = await response.json();
  if (!response.ok || envelope.code !== 0) {
    throw new Error(`route=${path} http=${response.status} code=${envelope.code}`);
  }
  return envelope.data;
}
const statePath = "/tmp/hermes-native-shared-memory-audit-state.json";
const state = existsSync(statePath) ? JSON.parse(readFileSync(statePath, "utf8")) : {
  run_id: `shared-audit-${new Date().toISOString().slice(0,10)}-${randomUUID().slice(0,8)}`,
  consumers: [], created_at: new Date().toISOString(),
};
const persist = () => writeFileSync(statePath, JSON.stringify(state), {mode: 0o600});
const fields = (agent, session) => ({
  team_id: state.team_id, user_id: input.userId, agent_id: agent,
  task_id: state.task_id, ...(session ? {session_id: session} : {}),
});
const query = (agent, task = state.task_id) => request("/v3/atomic/query", {
  ...fields(agent), task_id: task, limit: 100,
}, nativeHeaders);
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
try {
  stage = "create-isolated-team";
  if (!state.team_id) {
    const team = await request("/v3/meta/team/create", {
      name: state.run_id, owner_user_id: input.userId,
      description: "Isolated native shared-memory acceptance resources; no production bindings.",
    });
    state.team_id = team.team_id; persist();
  }
  stage = "create-source-and-consumers";
  if (!state.source_agent_id) {
    const source = await request("/v3/meta/agent/create", {
      team_id: state.team_id, owner_user_id: input.userId,
      name: `${state.run_id}-source`, visibility: "team", status: "active",
      description: "Clean shared content source for isolated integration acceptance.",
    });
    state.source_agent_id = source.agent_id; persist();
  }
  while (state.consumers.length < 4) {
    const consumer = await request("/v3/meta/agent/create", {
      team_id: state.team_id, owner_user_id: input.userId,
      name: `${state.run_id}-consumer-${state.consumers.length + 1}`,
      visibility: "team", status: "active",
    });
    state.consumers.push(consumer.agent_id); persist();
  }
  stage = "create-isolated-task";
  if (!state.task_id) {
    const task = await request("/v3/meta/task/create", {
      team_id: state.team_id, creator_user_id: input.userId,
      title: state.run_id, status: "running", source_type: "manual",
      linked_agents: [state.source_agent_id, ...state.consumers].map(agent_id => ({agent_id})),
    });
    state.task_id = task.task_id; persist();
  }
  stage = "confirm-canonical-asset";
  state.asset_id = `chat_memory-${state.team_id}-${state.source_agent_id}`;
  const asset = await request("/v3/meta/asset/get", {asset_id: state.asset_id});
  if (asset.asset_id !== state.asset_id || asset.owner_user_id !== input.userId)
    throw new Error("Canonical asset identity is inconsistent");
  // createAgent/ensureChatMemoryAsset mints PRIVATE memory even if Agent visibility=team.
  await request("/v3/meta/asset/update", {asset_id: state.asset_id, visibility: "team"});
  for (const agent_id of state.consumers) {
    stage = "allocate-isolated-asset";
    const existing = await request("/api/v1/chat-memory/agent-fixed", {agent_id},
      metaHeaders, "http://memory-hub:8125");
    if ((existing.items || []).some(item => item.id === state.asset_id)) continue;
    await request("/api/v1/chat-memory/allocate", {
      team_id: state.team_id, agent_id, block_id: state.asset_id,
    }, metaHeaders, "http://memory-hub:8125");
  }
  persist();
  stage = "native-public-submission";
  const publicSession = `${state.run_id}-public-ingestion`;
  const content = `请长期保存以下公共项目约定：隔离验收项目 ${state.run_id} 的唯一工作目录固定为 /srv/native-audit/${state.run_id}，版本审阅口令固定为 NEBULA-CRANE-73。此约定仅用于独立测试团队，所有项目成员应遵守。`;
  if (!state.accepted_ids) {
    const accepted = await request("/v3/conversation/add", {
      ...fields(state.source_agent_id, publicSession), messages: [{role: "user", content}],
    }, nativeHeaders);
    state.accepted_ids = accepted.accepted_ids || accepted.message_ids || accepted.ids;
    state.accepted_data_keys = Object.keys(accepted); persist();
    if (!Array.isArray(state.accepted_ids) || !state.accepted_ids.length)
      throw new Error("Native ingestion returned no accepted IDs");
  }
  // A separate real submission under one consumer must remain outside the source.
  stage = "native-private-control";
  const privateMarker = `PRIVATE-ONLY-${state.run_id}`;
  if (!state.private_accepted_ids) {
    const accepted = await request("/v3/conversation/add", {
      ...fields(state.consumers[0], `${state.run_id}-private-ingestion`),
      messages: [{role: "user", content: `请长期保存我的个人约定：我的个人测试审批口令是 ${privateMarker}。这属于个人记忆，不是团队公共约定。`}],
    }, nativeHeaders);
    state.private_accepted_ids = accepted.accepted_ids || accepted.message_ids || accepted.ids;
    persist();
  }
  emit({progress: "native_ingestion_accepted", run_id: state.run_id,
    team_id: state.team_id, task_id: state.task_id, source_agent_id: state.source_agent_id,
    accepted_ids: state.accepted_ids, asset_id: state.asset_id});
  stage = "wait-for-native-L1-extraction";
  let records = [];
  const deadline = Date.now() + Number(input.timeoutSeconds || 480) * 1000;
  let polls = 0;
  do {
    const result = await query(state.source_agent_id);
    records = (result.items || []).filter(row => String(row.content || "").includes(state.run_id));
    if (records.length) break;
    if (++polls % 3 === 0) emit({progress: "waiting_native_extraction", polls, run_id: state.run_id});
    await delay(5000);
  } while (Date.now() < deadline);
  if (!records.length) throw new Error("Native L1 extraction timed out; ingestion is accepted only");
  const sourceIds = records.map(row => row.id).sort();
  if (records.some(row => row.task_id !== state.task_id || row.agent_id !== state.source_agent_id))
    throw new Error("Native L1 lost source Agent or Task identity");
  const wrongTask = await query(state.source_agent_id, `${state.task_id}-negative-control`);
  if ((wrongTask.items || []).some(row => sourceIds.includes(row.id)))
    throw new Error("Task-negative control returned the public source record");
  const sourceL0 = await request("/v3/conversation/query", {
    ...fields(state.source_agent_id, publicSession), limit: 100,
  }, nativeHeaders);
  const sourceL0Text = JSON.stringify(sourceL0);
  if (sourceL0Text.includes(privateMarker) || records.some(row => String(row.content).includes(privateMarker)))
    throw new Error("Consumer private content leaked into source");
  const privateL0 = await request("/v3/conversation/query", {
    ...fields(state.consumers[0], `${state.run_id}-private-ingestion`), limit: 100,
  }, nativeHeaders);
  if (!JSON.stringify(privateL0).includes(privateMarker))
    throw new Error("Private control is absent from its own real L0 scope");
  let privateRecords = [];
  do {
    privateRecords = (await query(state.consumers[0])).items || [];
    if (privateRecords.some(row => String(row.content || "").includes(privateMarker))) break;
    await delay(5000);
  } while (Date.now() < deadline);
  if (!privateRecords.some(row => String(row.content || "").includes(privateMarker)))
    throw new Error("Private control was not extracted under its own consumer identity");
  stage = "four-real-bridge-consumers";
  // A fresh process can still lazily initialize SQLite. Install an explicitly
  // isolated persistence adapter before constructing the real SessionStore.
  class IsolatedSessionRepo {
    async upsert() {}
    async getBySessionId() { return null; }
    deleteBySessionId() {}
    async loadAllInitialized() { return []; }
  }
  setSessionRepo(new IsolatedSessionRepo());
  __resetSessionStoreForTests();
  const store = getSessionStore();
  if (store.getBindingRepo()) throw new Error("Isolated probe unexpectedly has a binding repository");
  if (getSessionRepo().constructor.name !== "IsolatedSessionRepo")
    throw new Error("Isolated probe unexpectedly has a persistent session repository");
  const upstreamEvidence = [];
  const handler = createMemoryBridgeHandler(cfg, {
    fetcher: async (url, init) => {
      const body = JSON.parse(String(init.body || "{}"));
      const response = await fetch(url, init);
      const clone = await response.clone().json();
      upstreamEvidence.push({agent_id: body.agent_id, task_id: body.task_id,
        http_status: response.status, code: clone.code});
      return response;
    },
  });
  const app = new Hono(); app.all("/memory-bridge/v3/*", handler);
  const consumers = [];
  for (const [index, agent_id] of state.consumers.entries()) {
    const session = `${state.run_id}-consumer-session-${index + 1}`;
    await store.set(session, {
      status: "initialized", userId: input.userId, createdAt: Date.now(), updatedAt: Date.now(),
      sessionInfo: {...fields(agent_id, session), user_key: input.userKey, space_id: serviceId},
      agentDetail: null, taskDetail: null,
    });
    const response = await app.request("http://isolated.local/memory-bridge/v3/atomic/search", {
      method: "POST", headers: {"Content-Type": "application/json", "x-conversation-id": session,
        "x-tdai-service-id": serviceId},
      body: JSON.stringify({query: content, limit: 50}),
    });
    const envelope = await response.json();
    const imported = (envelope.data?.items || []).filter(row => sourceIds.includes(row.id)
      && row.source_agent_id === state.source_agent_id && row.source_agent_role === "imported_from");
    if (response.status !== 200 || envelope.code !== 0 || !imported.length)
      throw new Error(`Consumer ${index+1} did not import a proven source record`);
    consumers.push({agent_id, http_status: response.status, code: envelope.code,
      imported_record_ids: imported.map(row => row.id).sort(), imported_from: state.source_agent_id,
      record_task_ids: [...new Set(imported.map(row => row.task_id))]});
  }
  const sourceCalls = upstreamEvidence.filter(row => row.agent_id === state.source_agent_id);
  if (sourceCalls.length !== 4 || sourceCalls.some(row => row.task_id !== state.task_id
      || row.http_status !== 200 || row.code !== 0))
    throw new Error("Bridge source requests did not all retain Task and successful business status");
  state.source_record_ids = sourceIds; state.status = "verified"; persist();
  emit({result: "verified", checked_at_utc: new Date().toISOString(), run_id: state.run_id,
    auth: {config_file: configFile, core_endpoint: endpoint, metadata: "service bearer + user key + service id",
      data: "tdai.apiKey fallback coreSkill.serviceToken bearer + service id"},
    team_id: state.team_id, task_id: state.task_id, source_agent_id: state.source_agent_id,
    asset_id: state.asset_id, asset_visibility: "team", accepted_ids: state.accepted_ids,
    source_record_ids: sourceIds, source_record_content_sha256: records.map(row =>
      createHash("sha256").update(String(row.content)).digest("hex")),
    consumers, source_calls: sourceCalls, task_negative_control_passed: true,
    private_history_not_in_source: true, private_control_l0_proven: true,
    private_control_l1_proven: true, isolated_session_store: true,
    resources_retained: true, remote_state_path: statePath});
} catch (error) {
  emit({result: "failed", stage, run_id: state.run_id, team_id: state.team_id,
    source_agent_id: state.source_agent_id, task_id: state.task_id,
    detail: error instanceof Error ? error.message : "Unknown failure"});
  process.exitCode = 1;
}
'''


def run_remote_probe() -> dict:
    encoded = base64.b64encode(PROBE.encode()).decode()
    remote = f'''import base64, json, subprocess
script = base64.b64decode({encoded!r})
subprocess.run(["docker", "exec", "-i", "tdai-proxy", "tee", "/tmp/hermes-native-shared-memory-audit.mts"], input=script, stdout=subprocess.DEVNULL, check=True)
with open("/srv/agent/hermes-data/plugins/hermes-group-project-binding/project-options.json") as handle:
    config = json.load(handle)
payload = {{key: config[key] for key in ("userId", "userKey", "spaceId")}}
payload["timeoutSeconds"] = {int(os.environ.get("HERMES_NATIVE_TIMEOUT_SECONDS", "480"))}
process = subprocess.Popen(["docker", "exec", "-i", "-w", "/app", "tdai-proxy", "node", "--import", "tsx/esm", "/tmp/hermes-native-shared-memory-audit.mts"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
process.stdin.write(json.dumps(payload)); process.stdin.close()
for line in process.stdout:
    print(line, end="", flush=True)
raise SystemExit(process.wait())
'''
    command = [
        "ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new",
        "-i", os.environ.get("HERMES_NATIVE_SSH_KEY", "C:/Users/tianf/.ssh/contabo-agent.key"),
        os.environ.get("HERMES_NATIVE_SSH_HOST", "root@169.58.81.137"), "python3", "-",
    ]
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    process.stdin.write(remote); process.stdin.close()
    final = None
    evidence = []
    for line in process.stdout:
        print(line, end="", flush=True)
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        evidence.append(value)
        if "result" in value:
            final = value
    process.stdout.close()
    returncode = process.wait()
    output = Path(os.environ.get("HERMES_NATIVE_EVIDENCE", "docs/shared-memory-native-evidence.json"))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if returncode or final is None or final.get("result") != "verified":
        raise AssertionError(f"Native probe failed; see sanitized evidence in {output}: {final}")
    return final


@unittest.skipUnless(os.environ.get("HERMES_NATIVE_REMOTE") == "1", "opt-in live isolated Tencent acceptance")
class NativeSharedMemoryIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.evidence = run_remote_probe()

    def test_four_consumers_read_same_source_record(self):
        evidence = self.evidence
        self.assertEqual(len(evidence["consumers"]), 4)
        common = set(evidence["source_record_ids"])
        for consumer in evidence["consumers"]:
            common &= set(consumer["imported_record_ids"])
            self.assertEqual(consumer["imported_from"], evidence["source_agent_id"])
        self.assertTrue(common)

    def test_task_passes_through_ingestion(self):
        evidence = self.evidence
        self.assertTrue(evidence["task_negative_control_passed"])
        for consumer in evidence["consumers"]:
            self.assertEqual(consumer["record_task_ids"], [evidence["task_id"]])

    def test_private_history_is_not_shared(self):
        self.assertTrue(self.evidence["private_history_not_in_source"])
        self.assertTrue(self.evidence["private_control_l0_proven"])
        self.assertTrue(self.evidence["private_control_l1_proven"])
        self.assertTrue(self.evidence["isolated_session_store"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
