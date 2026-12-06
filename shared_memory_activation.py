"""Reversible fixed-asset activation. No source or historical content is deleted."""
from copy import deepcopy
try:
    from .binding import normalize_shared_memory_bindings
    from .memory_assets import MemoryHubClient
    from .shared_memory_source import ensure_group_source
except ImportError:
    from binding import normalize_shared_memory_bindings
    from memory_assets import MemoryHubClient
    from shared_memory_source import ensure_group_source


def activate_group_source(config, writer_context, source, request_id, *, client=None, persist=None):
    scope = normalize_shared_memory_bindings(writer_context['scope'])
    if source.get('status') != 'ready':
        raise ValueError('native public source is not ready')
    hub = client or MemoryHubClient(config)
    asset_id = source['asset_id']
    configured=scope.get('shared_memory_source') or {}
    if configured.get('asset_id')==asset_id and configured.get('enabled') is False:
        raise ValueError('public source is disabled by the room owner')
    if hub.get_asset(asset_id).get('id') != asset_id:
        raise ValueError('native public source asset is missing')
    agents = sorted({r['agent_id'] for r in scope['roles'].values()})
    refs = writer_context.get('other_project_agent_refs',{})
    for other, borrowers in refs.items():
        if other != asset_id and set(agents) & set(borrowers):
            raise ValueError('Agent borrows a different asset in another project')
    # Only assets with creation receipts from this plugin qualify for migration.
    managed = set(writer_context.get('managed_placeholder_ids',[]))
    removable = {b['memory_id'] for b in scope['shared_memory_bindings']
                 if b['memory_id'].startswith('mem-') and b['memory_id'] in managed
                 and not refs.get(b['memory_id'])}
    before = {a:[x['id'] for x in hub.list_agent_assets(a)] for a in agents}
    for a, assets in before.items():
        imports = {x for x in assets if x.startswith('chat_memory-') and x != 'chat_memory-'+scope['team_id']+'-'+a}
        if asset_id not in imports and len(imports) >= 2:
            raise ValueError('Tencent imported Chat Memory limit reached')
    result = deepcopy(scope)
    result['shared_memory_bindings'] = [b for b in result['shared_memory_bindings'] if b['memory_id'] not in removable | {asset_id}]
    result['shared_memory_bindings'].append({'memory_id':asset_id,'purpose':'project_context','priority':100,'enabled':True,'bound_agent_ids':agents})
    result['shared_memory_source'] = {k:source[k] for k in ('key','agent_id','asset_id','status') if k in source}
    changed = []
    try:
        for agent in agents:
            for old in removable & set(before[agent]):
                changed.append(('removed',agent,old))
                hub.unbind(scope['team_id'],agent,old)
            if asset_id not in before[agent]:
                # Record intention first: an HTTP error may follow a real mutation.
                changed.append(('added',agent,asset_id))
                hub.allocate(scope['team_id'],agent,asset_id)
            actual = {x['id'] for x in hub.list_agent_assets(agent)}
            if asset_id not in actual or not (set(before[agent])-removable).issubset(actual):
                raise ValueError('fixed-asset allocation verification failed')
        if persist:
            persist(result)
        return result
    except Exception as original:
        errors=[]
        for action,agent,asset in reversed(changed):
            try:
                actual = {x['id'] for x in hub.list_agent_assets(agent)}
                if action == 'added' and asset in actual and asset not in before[agent]:
                    hub.unbind(scope['team_id'],agent,asset)
                elif action == 'removed' and asset not in actual:
                    hub.allocate(scope['team_id'],agent,asset)
            except Exception:
                errors.append(agent)
        if errors:
            raise RuntimeError('allocation rollback incomplete for '+','.join(sorted(set(errors)))) from original
        raise


def initialize_group_source(config, writer_context, request_id, *, source_client=None,
                            client=None, persist=None):
    """Create or reuse a canonical native source, then bind it to this project.

    The source client owns the native Agent/Task and canonical Chat Memory
    creation path. ``activate_group_source`` keeps the existing quota,
    cross-project, placeholder-migration, and rollback checks for member
    allocations.
    """
    source = ensure_group_source(config, writer_context, client=source_client)
    return activate_group_source(
        config,
        writer_context,
        source,
        request_id,
        client=client,
        persist=persist,
    )
