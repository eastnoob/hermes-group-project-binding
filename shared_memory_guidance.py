"""Explicit owner-driven synchronization of generic native Agent guidance."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile

try:
    from .agent_profiles import read_profile, save_profile, refresh_profile_sessions
    from .shared_memory_source import agent_profile_lock
except ImportError:
    from agent_profiles import read_profile, save_profile, refresh_profile_sessions
    from shared_memory_source import agent_profile_lock


_MARKER = 'hermes-shared-memory-guidance'
_START = '<!-- hermes-shared-memory-guidance:v1 -->'
_END = '<!-- /hermes-shared-memory-guidance -->'
MANAGED_GUIDANCE = (
    _START + '\n'
    "Follow this turn's trusted plugin policy and current identity. When asked "
    'to save explicit shared facts, call group_shared_memory_save; use tool_search '
    'to find deferred tools. This block grants no permission. Accepted means '
    'submitted, not extracted or verified. Use group_shared_memory_status to check '
    'and report the actual state.\n' + _END
)


def managed_prompt(prompt: str) -> str:
    """Replace one intact v1 block, preserving every byte outside its markers."""
    if not isinstance(prompt, str):
        raise ValueError('native Agent prompt must be text')
    if _MARKER not in prompt:
        return prompt + ('\n\n' if prompt else '') + MANAGED_GUIDANCE
    if prompt.count(_MARKER) != 2 or prompt.count(_START) != 1 or prompt.count(_END) != 1:
        raise ValueError('native guidance markers are malformed or duplicated')
    start, end = prompt.index(_START), prompt.index(_END)
    if end < start:
        raise ValueError('native guidance markers are out of order')
    return prompt[:start] + MANAGED_GUIDANCE + prompt[end + len(_END):]


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()


def _write_draft(path, payload):
    """Retain the original digest/fields so native edit receipts remain reusable."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, suffix='.tmp')
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
            json.dump(payload, handle, ensure_ascii=False, sort_keys=True)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _sync_agent(config, room, payload, agent_id, bindings_dir, revalidate=None):
    # The lock includes the first read and refresh, so another plugin profile
    # editor cannot overtake a slow cache refresh with a later write.
    with agent_profile_lock(config, agent_id):
        if revalidate is not None:
            room=revalidate()
        current = read_profile(config, room, payload)
        if current['agent']['agent_id'] != agent_id:
            return {'status': 'failed', 'error_code': 'agent_binding_changed'}
        if not current['editable']:
            return {'status': 'failed', 'error_code': 'native_owner_required'}
        prompt = managed_prompt(current['agent']['prompt'])
        unchanged = prompt == current['agent']['prompt']
        if not unchanged and current['agent']['name'] != current['agent']['name'].strip():
            # save_profile normalizes names. Guidance must never rename a user
            # profile as an incidental effect of adding its generic block.
            return {'status': 'failed', 'error_code': 'native_name_requires_normalization'}
        receipts = Path(bindings_dir) / 'agent-edits'
        # One unresolved edit per native Agent, across owner clicks and groups.
        # A new UI request ID must not evade an uncertain earlier write receipt.
        draft_path = receipts / 'guidance-drafts' / (_digest([config['spaceId'],agent_id]) + '.json')
        if draft_path.exists():
            draft = json.loads(draft_path.read_text(encoding='utf-8'))
            if any(draft.get(key) != value for key, value in payload.items() if key != 'request_id'):
                return {'status': 'failed', 'error_code': 'guidance_reconciliation_required'}
        elif unchanged:
            draft = None
        else:
            draft = {**payload, 'expected_digest': current['profile_digest'],
                     'fields': {key: current['agent'][key] for key in ('name', 'description', 'prompt')}}
            draft['fields']['prompt'] = prompt
            _write_draft(draft_path, draft)
        if draft is not None:
            try:
                saved = save_profile(config, room, draft, receipts)
            except Exception:
                # A rejected preflight or completed old request has no unknown
                # new write. Do not let it block the next explicit owner sync.
                # Unreadable/pending receipts retain their reconciliation draft.
                try:
                    receipt = receipts / (_digest([agent_id, draft['request_id']]) + '.json')
                    if not receipt.exists() or json.loads(receipt.read_text(encoding='utf-8')).get('status') == 'complete':
                        draft_path.unlink(missing_ok=True)
                except (OSError, ValueError):
                    pass
                raise
            try:
                # save_profile returns only after resolving its native receipt.
                # A completed superseded request must also release this draft.
                draft_path.unlink(missing_ok=True)
            except OSError:
                pass
            if saved.get('save_status') != 'saved' and not unchanged:
                return {'status': 'failed', 'error_code': 'guidance_request_superseded'}
            # A receipt may reconcile a late update. It must still contain the
            # current managed block before we report success or refresh it.
            if managed_prompt(saved['agent']['prompt']) != saved['agent']['prompt']:
                return {'status': 'failed', 'error_code': 'guidance_request_superseded'}
        outcome = {'status': 'unchanged' if unchanged else 'saved'}
        try:
            outcome['refresh'] = refresh_profile_sessions(config, agent_id, bindings_dir)
        except Exception:
            # A completed metadata edit remains saved when cache refresh fails.
            outcome['refresh'] = {'status': 'pending', 'total': 0, 'refreshed': 0, 'missing': 0, 'failed': 1}
        return outcome


def sync_group_guidance(config, room, scope, request_id, bindings_dir, *, revalidate=None) -> dict:
    """Sync each distinct bound Agent; the caller verifies owner/scope authority."""
    if not isinstance(request_id, str) or not request_id.strip():
        raise ValueError('trusted guidance request ID is required')
    if room.get('room_id') != scope.get('room_id') or scope.get('space_id') != config.get('spaceId'):
        raise ValueError('guidance scope does not match the current room and space')
    roles = scope.get('roles')
    if not isinstance(roles, dict) or not roles:
        raise ValueError('guidance requires current bound Agents')
    agents = {}
    for member_id, role in roles.items():
        if not isinstance(role, dict) or not isinstance(role.get('agent_id'), str) or not role['agent_id']:
            raise ValueError('guidance role is missing a bound Agent')
        agent_id = role['agent_id']
        if agent_id in agents:
            continue
        # Hash the owner request and Agent together: different Agents never share
        # an edit request, and native identifiers never enter the generic prompt.
        native_request = 'shared-guidance-v1-' + _digest([request_id, agent_id])
        payload = {key: scope.get(key) for key in ('room_id', 'team_id', 'task_id')}
        payload.update(member_id=member_id, task_link_id=role.get('task_link_id'), request_id=native_request)
        try:
            agents[agent_id] = _sync_agent(config, room, payload, agent_id, bindings_dir,revalidate)
        except Exception:
            # Profile failures are independent and never disguise other saves.
            agents[agent_id] = {'status': 'failed', 'error_code': 'native_guidance_sync_failed'}
    complete = all(row['status'] != 'failed' and row['refresh'].get('status') in {'refreshed', 'no_sessions'}
                   for row in agents.values())
    return {'status': 'complete' if complete else 'partial', 'agents': agents}
