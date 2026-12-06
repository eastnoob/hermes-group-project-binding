"""Model-facing schemas and truthful public-memory operation states."""
import json
import time

try:
    from .shared_memory_access import resolve_reader_context, resolve_writer_context, shared_memory_policy
    from .shared_memory_runtime import tool_request_id
    from .shared_memory_source import NativeMemoryClient, save_shared_content, get_request, update_request, reconcile_shared_write
except ImportError:
    from shared_memory_access import resolve_reader_context, resolve_writer_context, shared_memory_policy
    from shared_memory_runtime import tool_request_id
    from shared_memory_source import NativeMemoryClient, save_shared_content, get_request, update_request, reconcile_shared_write


SAVE_SCHEMA = {'name':'group_shared_memory_save',
    'description':'按本群当前权限保存明确的公共约定、事实或工作目录。团队可读。支持仅管理员或全员写入，调用时后台校验；个人对话不可用。返回提交状态，提取完成后才能召回。',
    'parameters':{'type':'object','properties':{'content':{'type':'string','minLength':1,'maxLength':8192}},'required':['content'],'additionalProperties':False}}
STATUS_SCHEMA = {'name':'group_shared_memory_status',
    'description':'查询公共提交的腾讯提取和逐成员实际读取验证状态。所有当前群成员可查询。',
    'parameters':{'type':'object','properties':{'request_id':{'type':'string','minLength':1}},'required':['request_id'],'additionalProperties':False}}


def pending_admin_reviews(scope, member_id, rows):
    """Select a bounded oldest-first inbox; this never marks a receipt read."""
    if shared_memory_policy(scope)['writer_member_id'] != member_id:
        return []
    pending = [r for r in rows if r.get('admin_review') == 'pending'
        and r.get('room_id') == scope.get('room_id') and r.get('space_id') == scope.get('space_id')
        and all((r.get('identity') or {}).get(k) == scope.get(k) for k in ('team_id','task_id'))
        and isinstance(r.get('request_id'), str) and 0 < len(r['request_id']) <= 128]
    return [{'request_id':r['request_id'], 'actor':{
        k:str((r.get('actor') or {}).get(k) or '')[:24] for k in ('member_id','handle')}}
        for r in sorted(pending, key=lambda r:r.get('created_at',0))[:3]]


def shared_memory_instruction(scope, member_id, reviews=()):
    """Pure bounded current policy, independent of native prompt synchronization."""
    policy=shared_memory_policy(scope)
    roles=scope.get('roles') or {}
    writer=policy['writer_member_id']
    current=roles.get(member_id) or {}
    admin=roles.get(writer) or {}
    # JSON quoting keeps roster labels as data rather than free-form instructions.
    data={'member':str(member_id)[:32], 'agent':str(current.get('agent_id') or '')[:32],
          'admin':str(admin.get('handle') or admin.get('profile') or writer)[:32]}
    if (scope.get('shared_memory_source') or {}).get('enabled') is False:
        permission='公共来源已停用，不可写'
    elif not writer or not admin:
        permission='尚未配置有效管理员，不可写'
    elif writer == member_id:
        permission='你是本群公共记忆管理员，可写'
    elif policy.get('mode','admin_only') == 'all_members':
        permission='你是群成员，可写；保存后由管理员查询确认'
    else:
        permission='你是读取成员，不可写；请交管理员保存'
    text=('本轮公共记忆：'+permission+'。身份数据'+json.dumps(data,ensure_ascii=False,separators=(',',':'))+
          '。仅明确共享事实用group_shared_memory_save（未显示先tool_search）；'
          '只读召回说明不限制此插件保存。'
          'group_shared_memory_status查状态，仅verified可称全员可读。memory(add)非公共保存。后台逐次校验。')
    inbox=[]
    if writer == member_id:
        for row in reviews[:3]:
            request_id=row.get('request_id')
            if not isinstance(request_id,str) or not 0 < len(request_id) <= 128:
                continue
            entry={'request_id':request_id,'actor':str((row.get('actor') or {}).get('handle') or
                (row.get('actor') or {}).get('member_id') or '')[:12]}
            candidate=inbox+[entry]
            suffix='待阅收据数据（逐项用status查询确认）：'+json.dumps(candidate,ensure_ascii=False,separators=(',',':'))
            if len((text+suffix).encode('utf-8')) > 1536:
                break
            inbox=candidate
    if inbox:
        text+='待阅收据数据（逐项用status查询确认）：'+json.dumps(inbox,ensure_ascii=False,separators=(',',':'))
    return text


MESSAGES = {'accepted':'已提交，等待腾讯提取；尚未确认可召回。',
    'extracting':'腾讯正在提取；尚未确认可召回。',
    'content_ready':'长期记忆已形成，成员共享读取尚待验证。',
    'verified':'长期记忆已形成，全部当前成员共享读取已验证。',
    'reconciling':'写入结果不明，正在按独立会话对账；不会重复提交。',
    'failed':'操作失败，请查看状态；已有公共内容保留。'}


def public_result(row):
    result = {k:row[k] for k in ('request_id','status','accepted_ids','record_ids','member_results','error_code','notice_status','notice_error_code',
        'actor','administrator_at_submit','admin_review','reviewed_by') if k in row}
    result['message'] = MESSAGES.get(row['status'],'状态待核验')
    result['visibility'] = 'team'
    return result


def request_needs_monitor(row):
    if row.get('status') == 'verified':
        return row.get('notice_status') not in {'sending','sent','unknown'}
    return row.get('status') in {'accepted','extracting','content_ready','reconciling'}


def submit_public_memory(config, runtime, content, *, save=save_shared_content):
    context=resolve_writer_context(config,runtime)
    row=save(config,context,content,tool_request_id(context))
    return public_result(row)


def shared_request_status(config, runtime, request_id, *, read=get_request, probe=None, write=update_request, activate=None, recall=None, acknowledge_review=False):
    reader=resolve_reader_context(config,runtime)
    row=read(config,request_id)
    identity=row['identity']
    if row['room_id'] != reader['room_id'] or row.get('space_id') != reader['space_id'] or any(identity[k] != reader[k] for k in ('team_id','task_id')):
        raise ValueError('shared memory request belongs to a different group or project')
    observed=True
    if row['status'] == 'reconciling':
        row=reconcile_shared_write(config,request_id)
        observed=row.get('reconciliation_probe_ok') is True
    if row['status'] in {'accepted','extracting','content_ready','verified'}:
        try:
            ids = row.get('record_ids') or (probe or NativeMemoryClient(config).extraction)(row)
            if not ids:
                row=write(config,request_id,status='extracting')
            else:
                updates={'status':'content_ready','record_ids':sorted(set(ids)),'error_code':None}
                row=write(config,request_id,**updates)
                if activate:
                    activate(reader,row)
                if recall:
                    results=recall(reader,row,ids)
                    updates['member_results']=results
                    if len(results) == len(reader['scope']['roles']) and all(r.get('verified') for r in results.values()):
                        updates['status']='verified'
                row=write(config,request_id,**updates)
        except Exception:
            observed=False
            # Content is retained; a failed allocation/read never becomes verified.
            row=write(config,request_id,status='content_ready' if row.get('record_ids') else row['status'],error_code='shared_read_verification_pending')
    if acknowledge_review and observed and row.get('admin_review') == 'pending' and reader['member_id'] == reader['policy']['writer_member_id']:
        row=write(config,request_id,admin_review='reviewed',reviewed_by=reader['member_id'],
                  reviewed_at=time.time(),reviewed_policy_version=reader['policy_version'])
    return public_result(row)
