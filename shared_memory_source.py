"""Explicit public submissions through Tencent's native L0 ingestion adapter.

State contains source identities and request digests, never service credentials.
An ambiguous send is reconciled against its unique L0 session and never resent.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
from copy import deepcopy
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import tempfile
import time
from urllib.parse import urlsplit, urlencode
from datetime import datetime, timezone

try:
    from .core_metadata import post_meta, _paged
    from .memory_assets import MemoryHubClient
except ImportError:
    from core_metadata import post_meta, _paged
    from memory_assets import MemoryHubClient


def state_path(config):
    explicit = config.get('sharedMemoryStateDir')
    base = Path(explicit) if explicit else Path(config['ownerHome']) / 'plugins/hermes-group-project-binding/bindings/shared-memory'
    return base / 'state.json'


@contextmanager
def _file_lock(path):
    """OS lock releases on crashes; shared by all profiles and processes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as handle:
        if os.name == 'nt':
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == 'nt':
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)


def shared_memory_lock(config):
    return _file_lock(state_path(config).with_suffix('.lock'))


def shared_policy_lock(config):
    return _file_lock(state_path(config).with_suffix('.policy.lock'))


def agent_profile_lock(config, agent_id):
    """Hold across profile update and native refresh in every host process."""
    key = hashlib.sha256(json.dumps([config['spaceId'], agent_id]).encode()).hexdigest()
    return _file_lock(state_path(config).parent / 'agent-profile-locks' / (key + '.lock'))


def _load(config):
    path = state_path(config)
    if not path.exists():
        return {'version': 1, 'sources': {}, 'requests': {}}
    data = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data.get('sources'), dict) or not isinstance(data.get('requests'), dict):
        raise ValueError('shared memory state is invalid')
    return data


def _write(config, state):
    path = state_path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix='.shared-', suffix='.json')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            json.dump(state, out, ensure_ascii=False, sort_keys=True)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _hash(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def source_key(scope):
    values = [scope.get(k) for k in ('space_id', 'team_id', 'room_id', 'task_id')]
    if not all(isinstance(v, str) and v.strip() for v in values):
        raise ValueError('shared source scope is incomplete')
    return _hash(json.dumps(values, ensure_ascii=False, separators=(',', ':')))


def remember_group_scope(config, scope):
    with shared_memory_lock(config):
        state=_load(config)
        state.setdefault('scopes',{})[source_key(scope)]=deepcopy(scope)
        _write(config,state)


def restore_group_scope(config, scope):
    with shared_memory_lock(config):
        saved=_load(config).get('scopes',{}).get(source_key(scope))
    if not saved:
        return scope
    result=deepcopy(scope)
    for field in ('shared_memory_policy','shared_memory_source'):
        if field in saved:
            result[field]=deepcopy(saved[field])
    asset=(saved.get('shared_memory_source') or {}).get('asset_id')
    for binding in saved.get('shared_memory_bindings',[]):
        if binding.get('memory_id')==asset and not any(b.get('memory_id')==asset for b in result.get('shared_memory_bindings',[])):
            restored=deepcopy(binding)
            restored['bound_agent_ids']=sorted({r['agent_id'] for r in result['roles'].values()})
            result.setdefault('shared_memory_bindings',[]).append(restored)
    return result


class NativeMemoryClient:
    def __init__(self, config):
        self.config = config

    def find_sources(self, name):
        return [a for a in _paged(self.config, 'agent/list', {'team_id': self.team_id, 'name': name}) if a.get('name') == name]

    def create_source(self, scope, name, metadata):
        return post_meta(self.config, 'agent/create', {
            'team_id': scope['team_id'], 'owner_user_id': self.config['userId'],
            'name': name, 'visibility': 'team', 'metadata_json': metadata,
            'description': 'Explicit group public submissions; storage identity only',
        })

    def prepare_source(self, source, scope):
        post_meta(self.config, 'task-agent/link', {
            'task_id': scope['task_id'], 'agent_id': source['agent_id'], 'role_in_task': 'shared-memory-source',
        })
        asset_id = 'chat_memory-' + scope['team_id'] + '-' + source['agent_id']
        actual = post_meta(self.config, 'asset/get', {'asset_id': asset_id})
        if actual.get('asset_id') != asset_id or actual.get('asset_type') != 'chat_memory':
            raise ValueError('native source asset is not available')
        post_meta(self.config, 'asset/update', {'asset_id': asset_id, 'visibility': 'team'})
        return MemoryHubClient(self.config).get_asset(asset_id)

    def request(self, method, route, payload=None, params=None):
        origin = urlsplit(self.config['core'])
        if origin.scheme != 'http' or origin.hostname not in {'127.0.0.1', 'localhost', '::1', 'memory-core'}:
            raise ValueError('shared memory adapter requires the trusted local Core')
        options = self.config.get('memoryWriter') or {}
        token_file = options.get('serviceTokenFile')
        token = Path(token_file).read_text(encoding='utf-8').strip() if token_file else options.get('coreServiceToken')
        if not token:
            # Existing backend status credentials may also grant native ingestion.
            token = (self.config.get('memoryStatus') or {}).get('coreServiceToken') or os.environ.get('MEMORY_STATUS_CORE_SERVICE_TOKEN')
        if not token:
            raise ValueError('native memory writer service credential is not configured')
        conn = HTTPConnection(origin.hostname, origin.port, timeout=15)
        try:
            path = '/v3/' + route + ('?' + urlencode(params) if params else '')
            conn.request(method, path, json.dumps(payload) if payload is not None else None, {
                'Content-Type': 'application/json', 'Authorization': 'Bearer ' + token,
                'x-tdai-service-id': self.config['spaceId'],
            })
            response = conn.getresponse()
            data = json.loads(response.read())
            if response.status != 200 or data.get('code') != 0 or not isinstance(data.get('data'), dict):
                raise ValueError('native Core request failed (HTTP '+str(response.status)+')')
            return data['data']
        finally:
            conn.close()

    def data(self, route, payload):
        return self.request('POST', route, payload)

    def add(self, identity, content):
        return self.data('conversation/add', {**identity, 'messages': [{'role': 'user', 'content': content}]})

    def query(self, identity):
        return self.data('conversation/query', {**identity, 'limit': 100})['messages']

    def extraction(self, row):
        identity=row['identity']
        started=datetime.fromtimestamp(max(0,row['created_at']-2),timezone.utc).isoformat()
        ended=datetime.fromtimestamp(min(time.time(),row['created_at']-2+90*86400),timezone.utc).isoformat()
        params={'layer':'l1','status':'succeeded','start_time':started,'end_time':ended,'limit':100}
        items=[]
        seen=set()
        while True:
            logs=self.request('GET','memory-generation-log/list',params=params)
            items.extend(logs.get('items',[]))
            cursor=logs.get('next_cursor')
            if not cursor:
                break
            if cursor in seen:
                raise ValueError('generation log pagination did not advance')
            seen.add(cursor)
            params['cursor']=cursor
        ids=set()
        for item in items:
            if not item.get('log_id'):
                continue
            detail=self.request('GET','memory-generation-log/get',params={'log_id':item['log_id']})
            if any(str(detail.get(k,'')) != str(v) for k,v in identity.items()):
                continue
            if float(detail.get('finished_at_ms',0))/1000 < row['created_at']:
                continue
            for ref in detail.get('output_refs') or []:
                value=(ref.get('record_id') or ref.get('id')) if isinstance(ref,dict) else ref
                if value:
                    ids.add(str(value))
        if not ids:
            return []
        existing=self.atomics(identity)
        return sorted(ids & {m['id'] for m in existing if m.get('id')})

    def atomics(self, identity):
        scope={k:v for k,v in identity.items() if k != 'session_id'}
        items=[]
        while True:
            page=self.data('atomic/query',scope | {'limit':100,'offset':len(items)})
            rows=page.get('items',[])
            items.extend(rows)
            if len(items) >= page.get('total',len(items)):
                return items
            if not rows:
                raise ValueError('atomic pagination did not advance')

    def verify_members(self, reader, row, ids):
        raw=(self.config.get('memoryWriter') or {}).get('bridgeEndpoint','')
        origin=urlsplit(raw)
        if origin.scheme != 'http' or origin.hostname not in {'localhost','127.0.0.1','::1','proxy','tdai-proxy'}:
            raise ValueError('trusted Memory Bridge endpoint is not configured')
        # Query a real source record as semantic text; never guess IDs into a search.
        identity=row['identity']
        records=self.atomics(identity)
        query=next((str(r.get('content','')).encode('utf-16-le')[:4096].decode('utf-16-le','ignore') for r in records if r.get('id') in ids),'')
        if not query:
            return {}
        results={}
        for member_id,role in reader['scope']['roles'].items():
            conn=HTTPConnection(origin.hostname,origin.port,timeout=15)
            try:
                conn.request('POST',origin.path.rstrip('/')+'/memory-bridge/v3/atomic/search',json.dumps({'query':query,'limit':50}),
                             {'Content-Type':'application/json','x-conversation-id':role['conversation_id'],'x-tdai-service-id':reader['space_id']})
                response=conn.getresponse()
                body=json.loads(response.read())
                matches=[r['id'] for r in (body.get('data') or {}).get('items',[])
                         if r.get('id') in ids and r.get('source_agent_role') == 'imported_from'
                         and r.get('source_agent_id') == row['source']['agent_id'] and r.get('task_id') == reader['task_id']]
                results[member_id]={'verified':response.status == 200 and body.get('code') == 0 and bool(matches),'record_ids':sorted(matches),'http_status':response.status}
            except Exception:
                results[member_id]={'verified':False,'error_code':'bridge_unavailable'}
            finally:
                conn.close()
        common=set(ids)
        for result in results.values():
            common &= set(result.get('record_ids',[]))
        if not common:
            for result in results.values():
                result['verified']=False
        return results


def _ensure(config, context, client, state):
    scope = context['scope']
    key = source_key(scope)
    name = 'hermes-shared-' + key[:24]
    metadata = json.dumps({'hermes_shared_source': key}, sort_keys=True)
    entry = state['sources'].get(key)
    if entry and entry.get('status') == 'ready':
        return dict(entry)
    client.team_id = scope['team_id']
    if entry is None or not entry.get('agent_id'):
        found = client.find_sources(name)
        found = [a for a in found if a.get('team_id') == scope['team_id'] and a.get('metadata_json') == metadata]
        if len(found) > 1:
            raise ValueError('multiple native sources found; reconciliation required')
        if found:
            source = found[0]
        else:
            if entry and entry.get('status') == 'creating':
                raise ValueError('source creation outcome unknown; reconcile before retrying')
            state['sources'][key] = {'key': key, 'status': 'creating', 'name': name}
            _write(config, state)
            source = client.create_source(scope, name, metadata)
        if not source.get('agent_id') or not source.get('owner_user_id'):
            raise ValueError('source creation did not return a real identity')
        entry = dict(source, key=key, status='preparing')
        state['sources'][key] = entry
        _write(config, state)
    asset = client.prepare_source(entry, scope)
    expected = 'chat_memory-' + scope['team_id'] + '-' + entry['agent_id']
    if asset.get('id') != expected:
        raise ValueError('canonical source asset could not be verified')
    entry.update(asset_id=expected, status='ready')
    state['sources'][key] = entry
    _write(config, state)
    return dict(entry)


def ensure_group_source(config, writer_context, *, client=None):
    with shared_memory_lock(config):
        return _ensure(config, writer_context, client or NativeMemoryClient(config), _load(config))


def save_shared_content(config, writer_context, content, request_id, *, client=None, revalidate=None):
    if not isinstance(content, str) or not content.strip() or len(content.encode('utf-16-le')) // 2 > 8192:
        raise ValueError('public content must contain 1–8192 UTF-16 characters')
    if not isinstance(request_id, str) or not request_id:
        raise ValueError('trusted request ID is required')
    key = source_key(writer_context['scope'])
    digest = _hash(content)
    client = client or NativeMemoryClient(config)
    with shared_memory_lock(config):
        state = _load(config)
        previous = state['requests'].get(request_id)
        if previous:
            if previous['source_key'] != key or previous['content_digest'] != digest:
                raise ValueError('request ID conflicts with earlier content or scope')
            return dict(previous)
        source = _ensure(config, writer_context, client, state)
        if revalidate:
            revalidate()
        scope = writer_context['scope']
        identity = {k: scope[k] for k in ('team_id', 'task_id')}
        identity.update(agent_id=source['agent_id'], user_id=source['owner_user_id'], session_id='hermes-public-'+_hash(request_id))
        row = {'request_id':request_id, 'source_key':key, 'source':source, 'identity':identity,
               'room_id':scope['room_id'], 'space_id':scope['space_id'], 'content_digest':digest,
               'status':'reconciling', 'created_at':time.time(),
               'audit':{k:writer_context.get(k) for k in ('member_id','profile','session_id','turn_id','tool_call_id','authority_epoch','policy_version')}}
        policy=writer_context.get('policy') or {}
        row['actor']={k:writer_context.get('member',{}).get(k) or writer_context.get(k) or ''
                      for k in ('member_id','profile','handle')}
        if policy.get('mode') == 'all_members' and policy.get('writer_member_id') != writer_context['member_id']:
            row.update(admin_review='pending',administrator_at_submit=policy['writer_member_id'])
        state['requests'][request_id] = row
        _write(config, state)
        try:
            result = client.add(identity, content)
            ids = result.get('accepted_ids')
            if not isinstance(ids, list) or len(ids) != 1 or not all(isinstance(x, str) and x for x in ids):
                raise ValueError('Core acceptance is incomplete; reconcile before retrying')
            row.update(status='accepted', accepted_ids=ids)
        except Exception:
            # Even non-2xx may follow a server-side commit. Preserve uncertainty.
            row['error_code'] = 'ingestion_outcome_unknown'
        _write(config, state)
        return dict(row)


def reconcile_shared_write(config, request_id, *, client=None):
    client = client or NativeMemoryClient(config)
    with shared_memory_lock(config):
        state = _load(config)
        row = state['requests'].get(request_id)
        if not row:
            raise ValueError('shared memory request was not found')
        probe_ok=False
        if row['status'] == 'reconciling':
            try:
                messages = client.query(row['identity'])
                if not isinstance(messages,list):
                    raise ValueError('native reconciliation response is invalid')
                probe_ok=True
                matches = [m for m in messages if m.get('role') == 'user' and _hash(m.get('content','')) == row['content_digest']]
                if len(messages) == len(matches) == 1 and matches[0].get('id'):
                    row.update(status='accepted', accepted_ids=[matches[0]['id']])
                    row.pop('error_code', None)
            except Exception:
                pass
            _write(config, state)
        return dict(row,reconciliation_probe_ok=probe_ok)


def get_request(config, request_id):
    with shared_memory_lock(config):
        row = _load(config)['requests'].get(request_id)
        if row is None:
            raise ValueError('shared memory request was not found')
        return dict(row)


def update_request(config, request_id, **updates):
    with shared_memory_lock(config):
        state = _load(config)
        state['requests'][request_id].update(updates)
        _write(config, state)
        return dict(state['requests'][request_id])


def list_room_requests(config, scope, *, limit=20):
    with shared_memory_lock(config):
        rows=[r for r in _load(config)['requests'].values() if r['room_id'] == scope['room_id']
              and r.get('space_id') == scope['space_id'] and r['identity']['team_id'] == scope['team_id'] and r['identity']['task_id'] == scope['task_id']]
        ordered=sorted(rows,key=lambda r:r['created_at'],reverse=True)
        return ordered if limit is None else ordered[:limit]


def claim_request_notice(config, request_id):
    with shared_memory_lock(config):
        state=_load(config)
        row=state['requests'][request_id]
        if row.get('notice_status') in {'sending','sent','unknown'}:
            return False
        row['notice_status']='sending'
        _write(config,state)
        return True
