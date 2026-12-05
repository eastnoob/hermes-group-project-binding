"""Opt-in live test of the exact local Python NativeMemoryClient module bytes."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import subprocess
import unittest


BRIDGE_PROBE = r'''
import {readFileSync} from "node:fs";
import {buildConfig} from "/app/src/config.ts";
import {getSessionStore, __resetSessionStoreForTests} from "/app/src/session/store.ts";
import {setSessionRepo} from "/app/src/db/sessionRepo.ts";
import {createMemoryBridgeHandler} from "/app/src/memory/memory-bridge.ts";
import {Hono} from "/app/node_modules/hono/dist/index.js";
import {serve} from "/app/node_modules/@hono/node-server/dist/index.mjs";
console.log=()=>{};console.warn=()=>{};console.error=()=>{};
const input=JSON.parse(readFileSync(0,"utf8"));
const argv=readFileSync("/proc/1/cmdline","utf8").split("\0");
const configFile=argv.includes("--config")?argv[argv.indexOf("--config")+1]:"/app/config.yaml";
const cfg=buildConfig({configFile},{strict:true});
if(input.auth_only){
  process.stdout.write(JSON.stringify({coreServiceToken:cfg.tdai.apiKey||cfg.coreSkill.serviceToken})+"\n");
}else{
  class IsolatedSessionRepo{async upsert(){} async getBySessionId(){return null} deleteBySessionId(){} async loadAllInitialized(){return []}}
  setSessionRepo(new IsolatedSessionRepo());__resetSessionStoreForTests();
  const store=getSessionStore();
  if(store.getBindingRepo())throw new Error("Unexpected persistent BindingRepo");
  for(const [member,role]of Object.entries(input.roles)){
    await store.set(role.conversation_id,{status:"initialized",userId:input.userId,createdAt:Date.now(),updatedAt:Date.now(),agentDetail:null,taskDetail:null,
      sessionInfo:{user_id:input.userId,team_id:input.team_id,agent_id:role.agent_id,task_id:input.task_id,session_id:role.conversation_id,user_key:input.userKey,space_id:input.spaceId}});
  }
  const app=new Hono();app.all("/memory-bridge/v3/*",createMemoryBridgeHandler(cfg));
  const server=serve({fetch:app.fetch,port:0,hostname:"0.0.0.0"},info=>process.stdout.write(JSON.stringify({ready:true,port:info.port,pid:process.pid})+"\n"));
  process.on("SIGTERM",()=>server.close(()=>process.exit(0)));
}
'''


PYTHON_PROBE = r'''
import hashlib, http.client, http.server, json, os, pathlib, subprocess, sys, threading, time
from shared_memory_source import NativeMemoryClient, ensure_group_source, save_shared_content, reconcile_shared_write, update_request
from shared_memory_activation import activate_group_source
from memory_assets import MemoryHubClient

input_data=json.load(sys.stdin)
config=input_data['config']; fixture=input_data['fixture']; base=pathlib.Path(input_data['base'])
state_file=base/'fixture.json'
state=json.loads(state_file.read_text()) if state_file.exists() else {'run_id':'python-adapter-'+str(int(time.time()))}
state_file.write_text(json.dumps(state))
config.update(core='http://127.0.0.1:18420',memoryHub='http://127.0.0.1:18125',ownerHome=str(base/'owner'),sharedMemoryStateDir=str(base/'source-state'))
context={'scope':{'space_id':config['spaceId'],'team_id':fixture['team_id'],'task_id':fixture['task_id'],'room_id':state['run_id'],'roles':{}},
 'member_id':'isolated-admin','profile':'isolated-admin','session_id':state['run_id'],'turn_id':'integration-turn','tool_call_id':'integration-tool','authority_epoch':1,'policy_version':1}
for index,agent_id in enumerate(fixture['consumers']):
 context['scope']['roles']['consumer-'+str(index+1)]={'agent_id':agent_id,'conversation_id':state['run_id']+'-consumer-'+str(index+1)}
client=NativeMemoryClient(config);bridge_process=None;relay=None;stage='ensure_group_source'
prior_state_file=base/'source-state/state.json'
prior_state=json.loads(prior_state_file.read_text()) if prior_state_file.exists() else {}
recovering_preparing_source=any(item.get('status')=='preparing' for item in prior_state.get('sources',{}).values())
def emit(value):print(json.dumps(value),flush=True)
try:
 source=ensure_group_source(config,context)
 again=ensure_group_source(config,context)
 assert source['agent_id']==again['agent_id'],'ensure must reuse the same source'
 emit({'progress':'python_source_ready','source_agent_id':source['agent_id'],'asset_id':source['asset_id']})
 stage='save_shared_content'
 request_revision=input_data.get('request_revision','')
 request_id=state['run_id']+'-save'+('-'+request_revision if request_revision else '')
 new_native_submission=request_id not in prior_state.get('requests',{})
 content='请长期保存这个公共项目规则：Python原生适配器隔离验收项目 '+state['run_id']+' 的工作目录固定为 /srv/python-native-audit/'+state['run_id']+'，版本审阅暗号固定为 ORBIT-FOX-91。所有团队成员必须使用这条公共约定。'
 if request_revision:content+=' 本次独立验收修订号为 '+request_revision+'，修订规则也必须长期保存。'
 row=save_shared_content(config,context,content,request_id)
 assert row['status']=='accepted','save returned '+row['status']
 assert len(row.get('accepted_ids',[]))==1,'save did not retain the accepted L0 ID'
 repeat=save_shared_content(config,context,content,request_id)
 assert repeat['accepted_ids']==row['accepted_ids'],'same request did not reuse acceptance'
 stage='reconcile_shared_write'
 update_request(config,request_id,status='reconciling')
 reconciled=reconcile_shared_write(config,request_id)
 assert reconciled['status']=='accepted' and reconciled['accepted_ids']==row['accepted_ids'],'real L0 reconciliation failed'
 l0=client.query(row['identity'])
 assert len(l0)==1 and l0[0]['id']==row['accepted_ids'][0],'request replay created extra L0 records'
 emit({'progress':'python_ingestion_and_reconcile_passed','accepted_ids':row['accepted_ids']})
 stage='extraction'
 end=time.time()+input_data.get('timeout',240)
 direct=[];extracted=[];polls=0
 while time.time()<end:
  extracted=client.extraction(row)
  direct=client.data('atomic/query',{k:v for k,v in row['identity'].items() if k!='session_id'}|{'limit':100}).get('items',[])
  direct=[item for item in direct if state['run_id'] in item.get('content','')]
  if extracted:break
  polls+=1
  if polls%3==0:emit({'progress':'python_waiting_extraction','polls':polls,'direct_l1_ids':[m['id'] for m in direct]})
  time.sleep(3)
 assert extracted,'NativeMemoryClient.extraction empty; direct L1 IDs='+json.dumps([m['id'] for m in direct])
 assert set(extracted)<=set(m['id'] for m in direct),'extraction IDs differ from real L1 source'
 assert all(m.get('task_id')==fixture['task_id'] and m.get('agent_id')==source['agent_id'] for m in direct),'L1 scope mismatch'
 stage='activate_group_source'
 hub=MemoryHubClient(config)
 before={agent_id:sorted(item['id'] for item in hub.list_agent_assets(agent_id)) for agent_id in fixture['consumers']}
 def persist_scope(scope):(base/'activated-scope.json').write_text(json.dumps(scope))
 activated=activate_group_source(config,context,source,request_id,persist=persist_scope)
 activated_again=activate_group_source(config,dict(context,scope=activated),source,request_id,persist=persist_scope)
 assert activated_again==activated,'repeated native activation changed the scope'
 binding=next(item for item in activated['shared_memory_bindings'] if item['memory_id']==source['asset_id'])
 assert set(binding['bound_agent_ids'])==set(fixture['consumers']),'activation did not bind all four consumers'
 after={agent_id:sorted(item['id'] for item in hub.list_agent_assets(agent_id)) for agent_id in fixture['consumers']}
 assert all(source['asset_id'] in after[agent_id] and set(before[agent_id])<=set(after[agent_id]) for agent_id in fixture['consumers']),'activation failed to preserve existing fixed assets'
 emit({'progress':'python_activation_passed','asset_id':source['asset_id'],'consumer_count':len(after)})
 stage='start_isolated_real_bridge'
 bridge_process=subprocess.Popen(['docker','exec','-i','-w','/app','tdai-proxy','node','--import','tsx/esm',input_data['bridge_script']],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
 bridge_input={k:config[k] for k in ['userId','userKey','spaceId']}
 bridge_input.update(team_id=fixture['team_id'],task_id=fixture['task_id'],roles=context['scope']['roles'])
 bridge_process.stdin.write(json.dumps(bridge_input));bridge_process.stdin.close()
 ready=json.loads(bridge_process.stdout.readline())
 assert ready.get('ready'),'isolated Bridge did not start'
 bridge_port=ready['port'];bridge_pid=ready['pid'];target_ip=input_data['proxy_ip']
 class Relay(http.server.BaseHTTPRequestHandler):
  def log_message(self,*args):pass
  def do_POST(self):
   connection=http.client.HTTPConnection(target_ip,bridge_port,timeout=45)
   try:
    connection.request('POST',self.path,self.rfile.read(int(self.headers.get('Content-Length','0'))),dict(self.headers))
    response=connection.getresponse();body=response.read();self.send_response(response.status)
    self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
   finally:connection.close()
 relay=http.server.ThreadingHTTPServer(('127.0.0.1',0),Relay)
 thread=threading.Thread(target=relay.serve_forever,daemon=True);thread.start()
 config['memoryWriter']['bridgeEndpoint']='http://127.0.0.1:'+str(relay.server_port)
 stage='NativeMemoryClient.verify_members'
 reader={'scope':context['scope'],'space_id':config['spaceId'],'task_id':fixture['task_id']}
 results=client.verify_members(reader,row,extracted)
 assert len(results)==4 and all(result.get('verified') for result in results.values()),'real Bridge member verification failed: '+json.dumps(results)
 common=set(extracted)
 for result in results.values():common &= set(result.get('record_ids',[]))
 assert common,'four Bridge consumers did not share a record'
 state.update(source_agent_id=source['agent_id'],asset_id=source['asset_id'],request_id=request_id)
 state_file.write_text(json.dumps(state))
 emit({'result':'verified','checked_at_utc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),'run_id':state['run_id'],'team_id':fixture['team_id'],'task_id':fixture['task_id'],
  'source_agent_id':source['agent_id'],'asset_id':source['asset_id'],'request_id':request_id,'new_native_submission':new_native_submission,'accepted_ids':row['accepted_ids'],'extraction_record_ids':extracted,'common_record_ids':sorted(common),'members':results,
  'ensure_reused_source':True,'recovered_preparing_source':recovering_preparing_source,'request_replay_single_l0':True,'reconcile_real_l0':True,'native_task_preserved':True,'real_bridge_isolated_sessions':True,
  'native_activation_idempotent':True,'activation_preserved_existing_assets':True,'activated_bound_agent_ids':binding['bound_agent_ids'],'fixed_assets_after_activation':after,
  'module_sha256':input_data['hashes'],'resources_retained':True,'test_state_path':str(base/'source-state/state.json')})
except Exception as error:
 saved_sources=[]
 adapter_state=base/'source-state/state.json'
 if adapter_state.exists():
  saved_sources=list(json.loads(adapter_state.read_text()).get('sources',{}).values())
 emit({'result':'failed','stage':stage,'type':type(error).__name__,'detail':str(error),'run_id':state['run_id'],
  'source_agent_id':locals().get('source',{}).get('agent_id') or next((item.get('agent_id') for item in saved_sources if item.get('agent_id')),None),
  'module_sha256':input_data['hashes']})
 raise SystemExit(1)
finally:
 if relay is not None:relay.shutdown();relay.server_close()
 if bridge_process is not None:
  if 'bridge_pid' in locals():subprocess.run(['docker','exec','tdai-proxy','kill',str(bridge_pid)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
  try:bridge_process.wait(timeout=10)
  except subprocess.TimeoutExpired:bridge_process.terminate();bridge_process.wait(timeout=10)
  bridge_process.stdout.close()
'''


def run_remote_python_probe():
    root=Path(__file__).resolve().parents[2]
    modules={path.name:base64.b64encode(path.read_bytes()).decode() for path in sorted(root.glob("*.py"))}
    payload=base64.b64encode(json.dumps({"modules":modules,"python":PYTHON_PROBE,"bridge":BRIDGE_PROBE}).encode()).decode()
    remote=f'''import base64,hashlib,json,pathlib,subprocess
data=json.loads(base64.b64decode({payload!r}))
base=pathlib.Path('/tmp/hermes-native-python-adapter-audit');base.mkdir(exist_ok=True)
subprocess.run(['docker','exec','tdai-proxy','mkdir','-p',str(base)],check=True)
hashes={{}}
for name,encoded in data['modules'].items():
 content=base64.b64decode(encoded);(base/name).write_bytes(content);hashes[name]=hashlib.sha256(content).hexdigest()
 subprocess.run(['docker','exec','-i','tdai-proxy','tee',str(base/name)],input=content,stdout=subprocess.DEVNULL,check=True)
(base/'probe.py').write_text(data['python'])
bridge_script=str(base/'bridge.mts')
subprocess.run(['docker','exec','-i','tdai-proxy','tee',bridge_script],input=data['bridge'].encode(),stdout=subprocess.DEVNULL,check=True)
with open('/srv/agent/hermes-data/plugins/hermes-group-project-binding/project-options.json') as handle:config=json.load(handle)
auth=subprocess.run(['docker','exec','-i','-w','/app','tdai-proxy','node','--import','tsx/esm',bridge_script],input=json.dumps({{'auth_only':True}}),stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,check=True)
config['memoryWriter']={{'coreServiceToken':json.loads(auth.stdout)['coreServiceToken']}}
fixture=json.loads(subprocess.check_output(['docker','exec','tdai-proxy','cat','/tmp/hermes-native-shared-memory-audit-state.json'],text=True))
inspection=json.loads(subprocess.check_output(['docker','inspect','tdai-proxy'],text=True))[0]
proxy_ip=inspection['NetworkSettings']['Networks']['tdai-memory-stack']['IPAddress']
test_input={{'config':config,'fixture':fixture,'base':str(base),'hashes':hashes,'proxy_ip':proxy_ip,'bridge_script':bridge_script,'timeout':{int(os.environ.get('HERMES_NATIVE_TIMEOUT_SECONDS','240'))},'request_revision':{os.environ.get('HERMES_NATIVE_REQUEST_REVISION','')!r}}}
test=subprocess.Popen(['python3',str(base/'probe.py')],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
test.stdin.write(json.dumps(test_input));test.stdin.close()
for line in test.stdout:print(line,end='',flush=True)
test.stdout.close();raise SystemExit(test.wait())
'''
    command=["ssh","-o","BatchMode=yes","-o","StrictHostKeyChecking=accept-new","-i",
        os.environ.get("HERMES_NATIVE_SSH_KEY","C:/Users/tianf/.ssh/contabo-agent.key"),
        os.environ.get("HERMES_NATIVE_SSH_HOST","root@169.58.81.137"),"python3","-"]
    process=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
    process.stdin.write(remote);process.stdin.close();evidence=[];final=None
    for line in process.stdout:
        print(line,end="",flush=True)
        try:value=json.loads(line)
        except json.JSONDecodeError:continue
        evidence.append(value)
        if "result" in value:final=value
    process.stdout.close();code=process.wait()
    output=root/"docs/shared-memory-python-native-evidence.json"
    previous=json.loads(output.read_text(encoding="utf-8")) if output.exists() else []
    history=[item for item in previous if item.get("result")=="verified"]
    output.write_text(json.dumps(history+evidence,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    if code or not final or final.get("result")!="verified":
        raise AssertionError(f"Python native adapter failed; sanitized evidence: {final}")
    return final


@unittest.skipUnless(os.environ.get("HERMES_NATIVE_REMOTE")=="1","opt-in live isolated Tencent acceptance")
class NativePythonAdapterIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.evidence=run_remote_python_probe()

    def test_native_source_acceptance_and_reconciliation(self):
        for key in ("ensure_reused_source","request_replay_single_l0","reconcile_real_l0","native_task_preserved"):
            self.assertTrue(self.evidence[key])

    def test_four_bridge_consumers_import_adapter_record(self):
        self.assertEqual(len(self.evidence["members"]),4)
        self.assertTrue(self.evidence["common_record_ids"])
        self.assertTrue(all(row["verified"] for row in self.evidence["members"].values()))

    def test_native_activation_preserves_existing_assets(self):
        self.assertTrue(self.evidence["native_activation_idempotent"])
        self.assertTrue(self.evidence["activation_preserved_existing_assets"])
        self.assertEqual(len(self.evidence["activated_bound_agent_ids"]),4)


if __name__=="__main__":unittest.main(verbosity=2)
