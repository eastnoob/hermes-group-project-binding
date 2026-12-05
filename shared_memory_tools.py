"""Model-facing schemas and truthful public-memory operation states."""
try:
    from .shared_memory_access import resolve_reader_context, resolve_writer_context
    from .shared_memory_runtime import tool_request_id
    from .shared_memory_source import NativeMemoryClient, save_shared_content, get_request, update_request, reconcile_shared_write
except ImportError:
    from shared_memory_access import resolve_reader_context, resolve_writer_context
    from shared_memory_runtime import tool_request_id
    from shared_memory_source import NativeMemoryClient, save_shared_content, get_request, update_request, reconcile_shared_write


SAVE_SCHEMA = {'name':'group_shared_memory_save',
    'description':'管理员 Agent 明确保存本群公共约定、事实或工作目录。团队可读。仅配置的管理员可调用；普通个人对话不会写入此来源。返回提交状态，提取完成后才能召回。',
    'parameters':{'type':'object','properties':{'content':{'type':'string','minLength':1,'maxLength':8192}},'required':['content'],'additionalProperties':False}}
STATUS_SCHEMA = {'name':'group_shared_memory_status',
    'description':'查询公共提交的腾讯提取和逐成员实际读取验证状态。所有当前群成员可查询。',
    'parameters':{'type':'object','properties':{'request_id':{'type':'string','minLength':1}},'required':['request_id'],'additionalProperties':False}}


MESSAGES = {'accepted':'已提交，等待腾讯提取；尚未确认可召回。',
    'extracting':'腾讯正在提取；尚未确认可召回。',
    'content_ready':'长期记忆已形成，成员共享读取尚待验证。',
    'verified':'长期记忆已形成，全部当前成员共享读取已验证。',
    'reconciling':'写入结果不明，正在按独立会话对账；不会重复提交。',
    'failed':'操作失败，请查看状态；已有公共内容保留。'}


def public_result(row):
    result = {k:row[k] for k in ('request_id','status','accepted_ids','record_ids','member_results','error_code','notice_status','notice_error_code') if k in row}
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


def shared_request_status(config, runtime, request_id, *, read=get_request, probe=None, write=update_request, activate=None, recall=None):
    reader=resolve_reader_context(config,runtime)
    row=read(config,request_id)
    identity=row['identity']
    if row['room_id'] != reader['room_id'] or row.get('space_id') != reader['space_id'] or any(identity[k] != reader[k] for k in ('team_id','task_id')):
        raise ValueError('shared memory request belongs to a different group or project')
    if row['status'] == 'reconciling':
        row=reconcile_shared_write(config,request_id)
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
            # Content is retained; a failed allocation/read never becomes verified.
            row=write(config,request_id,status='content_ready' if row.get('record_ids') else row['status'],error_code='shared_read_verification_pending')
    return public_result(row)
