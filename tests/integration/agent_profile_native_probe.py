"""Opt-in verification of profile editing against isolated real Tencent resources.

Run with HERMES_NATIVE_REMOTE=1. Only a new Agent in the existing isolated test
Team/Task is changed. Credentials remain on the SSH host. The native session
handler and refresh HTTP handler run in a separate process with in-memory repos;
the request payload is captured before any LLM transport is called.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import unittest


NATIVE_SERVER = r'''
import {readFileSync, writeFileSync} from "node:fs";
import {createHash} from "node:crypto";
import {buildConfig} from "/app/src/config.ts";
import {getSessionStore, __resetSessionStoreForTests} from "/app/src/session/store.ts";
import {getSessionRepo, setSessionRepo} from "/app/src/db/sessionRepo.ts";
import {setHookCacheRepo} from "/app/src/db/hookCacheRepo.ts";
import {getMetadataClient} from "/app/src/meta/client.ts";
import {handleSessionInit} from "/app/src/session/index.ts";
import {createSessionRefreshHandler} from "/app/src/routes/session-refresh.ts";
import {Hono} from "/app/node_modules/hono/dist/index.js";
import {serve} from "/app/node_modules/@hono/node-server/dist/index.mjs";

// Native metadata debug logs can include credential prefixes. Emit explicit,
// sanitized JSON only, including when a native operation fails.
console.log=()=>{}; console.warn=()=>{}; console.error=()=>{};
const input=JSON.parse(readFileSync(0,"utf8"));
const emit=value=>process.stdout.write(JSON.stringify(value)+"\n");
const sha=value=>createHash("sha256").update(value).digest("hex");
const argv=readFileSync("/proc/1/cmdline","utf8").split("\0");
const configFile=argv.includes("--config")?argv[argv.indexOf("--config")+1]:"/app/config.yaml";
const original=buildConfig({configFile},{strict:true});
// Keep native Agent injection toggles and metadata transport; unrelated asset
// hooks and all production persistence are excluded from this isolated process.
const cfg={...original,
  storage:{...original.storage,enabled:false}, redis:{...original.redis,enabled:false},
  langfuse:{...original.langfuse,enabled:false},
  injection:{...original.injection,enabled:false,injectors:[],assetReflection:{enabled:false,markerOptIn:false}},
  sessionInit:{...original.sessionInit,debugForceIdentity:undefined},
};
class IsolatedSessionRepo {
  rows=new Map(); writes=0;
  key(space,user,source,session){return JSON.stringify([space,user,source,session]);}
  async upsert(space,user,source,session,state){this.writes++;this.rows.set(this.key(space,user,source,session),structuredClone(state));}
  async getBySessionId(space,user,source,session){return this.rows.get(this.key(space,user,source,session))??null;}
  async deleteBySessionId(space,user,source,session){this.rows.delete(this.key(space,user,source,session));}
  async loadAllInitialized(){return [];}
}
class IsolatedBindingRepo {
  rows=new Map();
  async getBinding(space,session){return this.rows.get(JSON.stringify([space,session]))??null;}
  async putBinding(space,session,value){this.rows.set(JSON.stringify([space,session]),structuredClone(value));}
  async deleteBinding(space,session){this.rows.delete(JSON.stringify([space,session]));}
  async touchLastSeen(){}
}
class IsolatedHookCacheRepo {
  async put(){} async putMany(){} async get(){return null;}
  async getAllForSession(){return [];} async clearBySession(){}
}
const repo=new IsolatedSessionRepo();setSessionRepo(repo);setHookCacheRepo(new IsolatedHookCacheRepo());
__resetSessionStoreForTests();const store=getSessionStore();
if(store.getBindingRepo())throw new Error("Unexpected initial production binding repo");
store.setBindingRepo(new IsolatedBindingRepo());
const key=`hermes:${input.conversation_id}`;
store.bind(key,{spaceId:input.spaceId,userId:input.userId,agentSource:"hermes",sessionId:input.conversation_id});
const client=getMetadataClient(cfg.coreSkill,input.spaceId,input.userKey);
const app=new Hono();let captureCount=0;const refreshCalls=[];
const realRefresh=createSessionRefreshHandler(cfg);
app.post("/v3/session/refresh-cache",async c=>{
  const request=await c.req.raw.clone().json();
  if(request.session_key!==input.conversation_id||request.agent_source!=="hermes")
    return c.json({code:40001,message:"isolated session mismatch"},400);
  const response=await realRefresh(c);const result=await response.clone().json();
  refreshCalls.push({path:"/v3/session/refresh-cache",agent_source:request.agent_source,
    session_key:request.session_key,http_status:response.status,code:result.code,
    agent_refreshed:result.data?.agent_refreshed===true,task_refreshed:result.data?.task_refreshed===true});
  return response;
});
app.post("/probe/request",async c=>{
  try{
    const body=await c.req.json();
    const rawMessages=[{role:"system",content:"Isolated native profile acceptance; no LLM transport."},
      {role:"user",content:`Isolated request ${++captureCount}`}];
    const result=await handleSessionInit(input.conversation_id,input.userId,rawMessages,cfg.sessionInit,store,
      {stream:false,modelId:"isolated-no-llm",protocol:"openai"},"hermes",client,input.userKey,input.spaceId,
      {teamId:input.team_id,agentId:input.agent_id,taskId:input.task_id});
    if(result.intercepted||result.bypassed||!result.sessionInfo||result.sessionInfo.agent_id!==input.agent_id)
      throw new Error("Native Hermes session init did not bind isolated Agent");
    const payload={model:"isolated-no-llm",stream:false,messages:result.messages??rawMessages};
    const serialized=JSON.stringify(payload);
    const systemText=payload.messages.filter(message=>message.role==="system").map(message=>
      typeof message.content==="string"?message.content:JSON.stringify(message.content)).join("\n");
    const state=store.get(key);const persisted=await repo.getBySessionId(input.spaceId,input.userId,"hermes",input.conversation_id);
    const snapshot=`${input.base}/request-${captureCount}.json`;
    writeFileSync(snapshot,JSON.stringify(payload,null,2));
    const fieldChecks=Object.fromEntries(Object.entries(body.expected_fields??{}).map(([field,value])=>
      [field,state?.agentDetail?.[field]===value&&systemText.includes(value)]));
    return c.json({http_status:200,native_handler:"session/index.ts::handleSessionInit",
      agent_source:"hermes",agent_id:result.sessionInfo.agent_id,task_id:result.sessionInfo.task_id,
      conversation_id:result.sessionInfo.session_id,capture_number:captureCount,
      payload_sha256:sha(serialized),capture_path:snapshot,
      contains_original_prompt:systemText.includes(input.original_prompt),
      contains_updated_prompt:systemText.includes(input.updated_prompt),
      session_context_blocks:serialized.split("<session_context>").length-1,
      expected_fields:fieldChecks,
      cached_prompt_sha256:sha(state?.agentDetail?.prompt??""),
      persisted_prompt_sha256:sha(persisted?.agentDetail?.prompt??""),
      isolated_repositories:getSessionRepo()===repo&&store.getBindingRepo() instanceof IsolatedBindingRepo,
      isolated_repo_writes:repo.writes,refresh_calls:refreshCalls,
      llm_transport_calls:0,
    });
  }catch(error){return c.json({probe_error:error instanceof Error?error.name:"Error"},500);}
});
const server=serve({fetch:app.fetch,port:0,hostname:"0.0.0.0"},info=>emit({ready:true,port:info.port,pid:process.pid,
  native_inject_agent_context:cfg.sessionInit.injectAgentContext!==false,
  native_session_init_enabled:cfg.sessionInit.enabled,
  source_sha256:Object.fromEntries(["/app/src/routes/session-refresh.ts","/app/src/session/codebuddy/init.ts",
    "/app/src/session/context-injector.ts","/app/src/session/index.ts"].map(path=>[path,sha(readFileSync(path))]))}));
process.on("SIGTERM",()=>server.close(()=>process.exit(0)));
'''


PYTHON_PROBE = r'''
import hashlib,http.client,http.server,json,pathlib,subprocess,sys,threading,time,uuid
from agent_profiles import read_profile,save_profile,refresh_native_session
from core_metadata import create_agent,get_agent,link_task_agent

data=json.load(sys.stdin);config=data['config'];fixture=data['fixture'];base=pathlib.Path(data['base'])
config={**config,'core':'http://127.0.0.1:18420'}
run_id='agent-profile-native-'+uuid.uuid4().hex[:16]
original={'name':'Native profile before '+run_id,'description':'Original isolated description '+run_id,
          'prompt':'ORIGINAL-PROFILE-'+run_id+'\nOnly this original isolated persona is active.'}
updated={'name':'Native profile after '+run_id,'description':'Updated isolated description '+run_id,
         'prompt':'UPDATED-PROFILE-'+run_id+'\nUse the updated isolated persona and discard its earlier revision.'}
stage='create_isolated_agent';server=None;relay=None;events=[]
def emit(value):
 print(json.dumps(value),flush=True);events.append(value)
def digest(value):return hashlib.sha256(value.encode()).hexdigest()
def call(port,path,payload):
 connection=http.client.HTTPConnection('127.0.0.1',port,timeout=50)
 try:
  connection.request('POST',path,json.dumps(payload),{'Content-Type':'application/json'})
  response=connection.getresponse();result=json.loads(response.read())
  assert response.status==200,'isolated HTTP status '+str(response.status)
  return result
 finally:connection.close()
try:
 # Fixture identity was created for native integration tests; never select a
 # production Agent, room, Task or binding as the target of this write.
 assert fixture['run_id'].startswith('shared-audit-'),'fixture is not the isolated native test Team'
 agent=create_agent(config,fixture['team_id'],**original,visibility='team',
   metadata_json=json.dumps({'hermes_agent_profile_native_probe':run_id}))
 assert agent['team_id']==fixture['team_id'] and agent['owner_user_id']==config['userId']
 link=link_task_agent(config,fixture['task_id'],agent['agent_id'],run_id)
 assert link['task_id']==fixture['task_id'] and link['agent_id']==agent['agent_id']
 identity={field:agent.get(field) for field in ('agent_id','team_id','owner_user_id','visibility','status','metadata_json')}
 (base/'fixture.json').write_text(json.dumps({'run_id':run_id,'agent_id':agent['agent_id'],
   'team_id':fixture['team_id'],'task_id':fixture['task_id'],'task_link_id':link['id']}))
 room={'room_id':run_id,'members':[{'member_id':run_id,'handle':run_id,'profile':run_id}]}
 payload={'room_id':run_id,'team_id':fixture['team_id'],'task_id':fixture['task_id'],
   'member_id':run_id,'task_link_id':link['id']}
 emit({'progress':'isolated_agent_created','run_id':run_id,'agent_id':agent['agent_id'],
   'team_id':fixture['team_id'],'task_id':fixture['task_id'],'visibility':agent['visibility']})
 stage='start_native_handler_process'
 node_input={key:config[key] for key in ('userId','userKey','spaceId')}
 node_input.update(base=str(base),team_id=fixture['team_id'],task_id=fixture['task_id'],agent_id=agent['agent_id'],
   conversation_id=run_id,original_prompt=original['prompt'],updated_prompt=updated['prompt'])
 server=subprocess.Popen(['docker','exec','-i','-w','/app','tdai-proxy','node','--import','tsx/esm',str(base/'native-server.mts')],
   stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
 server.stdin.write(json.dumps(node_input));server.stdin.close()
 ready=json.loads(server.stdout.readline());assert ready.get('ready'),'native server did not start'
 assert ready['native_inject_agent_context'] and ready['native_session_init_enabled'],'native Agent injection is disabled'
 server_pid=ready['pid'];native_port=ready['port']
 class Relay(http.server.BaseHTTPRequestHandler):
  def log_message(self,*args):pass
  def do_POST(self):
   connection=http.client.HTTPConnection(data['proxy_ip'],native_port,timeout=50)
   try:
    connection.request('POST',self.path,self.rfile.read(int(self.headers.get('Content-Length','0'))),dict(self.headers))
    response=connection.getresponse();body=response.read();self.send_response(response.status)
    self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
   finally:connection.close()
 relay=http.server.ThreadingHTTPServer(('127.0.0.1',0),Relay)
 threading.Thread(target=relay.serve_forever,daemon=True).start()
 proxy_endpoint='http://127.0.0.1:'+str(relay.server_port)
 config['agentProfiles']={'proxyEndpoint':proxy_endpoint,'agentSource':'hermes'}
 stage='original_native_injection'
 before=call(relay.server_port,'/probe/request',{'expected_fields':original})
 assert before['contains_original_prompt'] and not before['contains_updated_prompt'],'original prompt missing from captured system content'
 assert before['session_context_blocks']==1 and all(before['expected_fields'].values()),'original fields missing or duplicate context'
 assert before['isolated_repositories'] and before['llm_transport_calls']==0,'request isolation guard failed'
 assert before['cached_prompt_sha256']==before['persisted_prompt_sha256']==digest(original['prompt']),'original cached/repo prompt mismatch'
 emit({'progress':'original_native_injection_proven','capture':before})
 stage='product_save_profile'
 view=read_profile(config,room,payload)
 saved=save_profile(config,room,{**payload,'fields':updated,'request_id':run_id+'-save',
   'expected_digest':view['profile_digest']},base/'receipts')
 after=get_agent(config,agent['agent_id'])
 assert saved['save_status']=='saved' and not saved['reused']
 assert all(after.get(field)==value for field,value in updated.items()),'native metadata did not store all profile fields'
 assert all(after.get(field)==value for field,value in identity.items()),'profile save changed immutable identity or visibility'
 save_evidence={'product_entry':'agent_profiles.save_profile','save_status':saved['save_status'],
   'three_fields_match':{key:after.get(key)==value for key,value in updated.items()},
   'preserved_fields':{key:after.get(key)==value for key,value in identity.items()},
   'profile_digest':saved['profile_digest'],'agent_id':after['agent_id'],
   'field_sha256':{key:digest(after[key]) for key in updated}}
 emit({'progress':'native_metadata_saved','save':save_evidence})
 stage='stale_cache_negative_control'
 stale=call(relay.server_port,'/probe/request',{'expected_fields':original})
 assert stale['contains_original_prompt'] and not stale['contains_updated_prompt'],'control cache refreshed without explicit refresh'
 assert not stale['refresh_calls'] and stale['session_context_blocks']==1
 stage='product_native_refresh'
 refresh_status=refresh_native_session(config,run_id)
 assert refresh_status=='refreshed','product native refresh returned '+refresh_status
 stage='new_native_request_payload'
 refreshed=call(relay.server_port,'/probe/request',{'expected_fields':updated})
 assert refreshed['contains_updated_prompt'] and not refreshed['contains_original_prompt'],'assembled payload still contains old prompt'
 assert refreshed['session_context_blocks']==1 and all(refreshed['expected_fields'].values())
 assert refreshed['cached_prompt_sha256']==refreshed['persisted_prompt_sha256']==digest(updated['prompt']), 'native SessionStore or repo retained old prompt'
 assert len(refreshed['refresh_calls'])==1 and refreshed['refresh_calls'][0]['agent_source']=='hermes'
 assert refreshed['refresh_calls'][0]['agent_refreshed'] is True
 assert refreshed['isolated_repositories'] and refreshed['llm_transport_calls']==0
 again=get_agent(config,agent['agent_id'])
 assert all(again.get(field)==value for field,value in identity.items())
 emit({'result':'verified','checked_at_utc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),
   'run_id':run_id,'team_id':fixture['team_id'],'task_id':fixture['task_id'],'agent_id':agent['agent_id'],
   'task_link_id':link['id'],'conversation_id':run_id,'save':save_evidence,
   'native_refresh':{'product_entry':'agent_profiles.refresh_native_session','status':refresh_status,
     'http_calls':refreshed['refresh_calls'],'verified_by_next_request_and_persisted_context':True},
   'captures':{'before_save':before,'after_save_before_refresh':stale,'after_native_refresh':refreshed},
   'module_sha256':data['hashes'],'native_source_sha256':ready['source_sha256'],
   'isolation':{'separate_node_process':True,'isolated_session_repo':True,'isolated_binding_repo':True,
     'isolated_hook_cache_repo':True,'production_agent_modified':False,'production_room_message_sent':False,
     'llm_transport_called':False,'unrelated_asset_injectors_disabled':True},
   'resources_retained':True,'remote_test_directory':str(base),
   'limitations':['Executes the native Hermes session handler and captures its assembled model payload before transport; no paid LLM was called.',
     'Does not execute Hermes RPC dispatch or desktop UI; those are covered separately.',
     'Only isolated Agent metadata and isolated Task-Agent linkage were created or changed.']})
except Exception as error:
 emit({'result':'failed','stage':stage,'exception':type(error).__name__,
   'assertion':str(error) if isinstance(error,AssertionError) else None,
   'run_id':run_id,'agent_id':locals().get('agent',{}).get('agent_id'),'module_sha256':data['hashes']})
 raise SystemExit(1)
finally:
 if relay is not None:relay.shutdown();relay.server_close()
 if server is not None:
  if 'server_pid' in locals():subprocess.run(['docker','exec','tdai-proxy','kill',str(server_pid)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
  try:server.wait(timeout=10)
  except subprocess.TimeoutExpired:server.terminate();server.wait(timeout=10)
  server.stdout.close()
'''


def run_remote_probe():
    root=Path(__file__).resolve().parents[2]
    names=("agent_profiles.py","core_metadata.py")
    modules={name:base64.b64encode((root/name).read_bytes()).decode() for name in names}
    hashes={name:hashlib.sha256(base64.b64decode(content)).hexdigest() for name,content in modules.items()}
    bundle=base64.b64encode(json.dumps({"modules":modules,"python":PYTHON_PROBE,"native":NATIVE_SERVER}).encode()).decode()
    remote=f'''import base64,hashlib,json,pathlib,subprocess,uuid
data=json.loads(base64.b64decode({bundle!r}))
base=pathlib.Path('/tmp/hermes-agent-profile-native-'+uuid.uuid4().hex[:12]);base.mkdir()
subprocess.run(['docker','exec','tdai-proxy','mkdir','-p',str(base)],check=True)
hashes={{}}
for name,encoded in data['modules'].items():
 content=base64.b64decode(encoded);(base/name).write_bytes(content);hashes[name]=hashlib.sha256(content).hexdigest()
(base/'probe.py').write_text(data['python'])
subprocess.run(['docker','exec','-i','tdai-proxy','tee',str(base/'native-server.mts')],input=data['native'].encode(),stdout=subprocess.DEVNULL,check=True)
with open('/srv/agent/hermes-data/plugins/hermes-group-project-binding/project-options.json') as handle:config=json.load(handle)
config={{key:config[key] for key in ('userId','userKey','spaceId')}}
fixture=json.loads(subprocess.check_output(['docker','exec','tdai-proxy','cat','/tmp/hermes-native-shared-memory-audit-state.json'],text=True))
inspection=json.loads(subprocess.check_output(['docker','inspect','tdai-proxy'],text=True))[0]
proxy_ip=inspection['NetworkSettings']['Networks']['tdai-memory-stack']['IPAddress']
payload={{'config':config,'fixture':fixture,'base':str(base),'hashes':hashes,'proxy_ip':proxy_ip}}
process=subprocess.Popen(['python3',str(base/'probe.py')],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
process.stdin.write(json.dumps(payload));process.stdin.close()
for line in process.stdout:print(line,end='',flush=True)
process.stdout.close();raise SystemExit(process.wait())
'''
    command=["ssh","-o","BatchMode=yes","-o","StrictHostKeyChecking=accept-new","-i",
      os.environ.get("HERMES_NATIVE_SSH_KEY","C:/Users/tianf/.ssh/contabo-agent.key"),
      os.environ.get("HERMES_NATIVE_SSH_HOST","root@169.58.81.137"),"python3","-"]
    process=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    stdout,_stderr=process.communicate(remote,timeout=180)
    events=[];final=None
    for line in stdout.splitlines():
        try:value=json.loads(line)
        except json.JSONDecodeError:continue
        events.append(value)
        if "result" in value:final=value
        print(json.dumps(value,ensure_ascii=False),flush=True)
    if final is not None:
        final["copied_modules_match_local_snapshot"]=final.get("module_sha256")==hashes
        final["modules_still_match_worktree"]={name:hashlib.sha256((root/name).read_bytes()).hexdigest()==sha for name,sha in hashes.items()}
    output=root/"docs/agent-profile-native-evidence.json"
    previous=json.loads(output.read_text(encoding="utf-8")) if output.exists() else {"runs":[]}
    history=previous.get("runs",[]) if isinstance(previous,dict) else previous
    evidence={"probe":"tests/integration/agent_profile_native_probe.py","runs":history+[{"events":events,"final":final}]}
    output.write_text(json.dumps(evidence,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    if process.returncode or not final or final.get("result")!="verified":
        raise AssertionError(f"Native Agent profile probe failed (exit {process.returncode}); sanitized result: {final}")
    if not final["copied_modules_match_local_snapshot"] or not all(final["modules_still_match_worktree"].values()):
        raise AssertionError("Product bytes changed during native probe; rerun with the latest snapshot")
    return final


@unittest.skipUnless(os.environ.get("HERMES_NATIVE_REMOTE")=="1","opt-in isolated Tencent native acceptance")
class AgentProfileNativeIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.evidence=run_remote_probe()

    def test_product_save_changes_three_fields_preserving_identity(self):
        self.assertTrue(all(self.evidence["save"]["three_fields_match"].values()))
        self.assertTrue(all(self.evidence["save"]["preserved_fields"].values()))

    def test_native_refresh_replaces_cached_prompt_in_next_payload(self):
        captures=self.evidence["captures"]
        self.assertTrue(captures["before_save"]["contains_original_prompt"])
        self.assertTrue(captures["after_save_before_refresh"]["contains_original_prompt"])
        self.assertTrue(captures["after_native_refresh"]["contains_updated_prompt"])
        self.assertFalse(captures["after_native_refresh"]["contains_original_prompt"])
        self.assertEqual(captures["after_native_refresh"]["session_context_blocks"],1)
        self.assertTrue(self.evidence["native_refresh"]["verified_by_next_request_and_persisted_context"])


if __name__=="__main__":unittest.main(verbosity=2)
