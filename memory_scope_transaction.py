"""Recoverable local/host binding updates; the host event is the commit record.

Callers hold the shared policy lock. The journal contains configuration only,
not memory content or credentials. Unknown outcomes are reconciled on a fresh
room read before either binding is trusted again.
"""
import json
from pathlib import Path

try:
    from .binding import read_room_binding, write_room_binding, replace_context_binding_notes
except ImportError:
    from binding import read_room_binding, write_room_binding, replace_context_binding_notes


PREFIX='Hermes project binding '


def _displayed(state):
    for line in reversed(str(state.get('context',{}).get('notes') or '').splitlines()):
        if line.startswith(PREFIX):
            return json.loads(line[len(PREFIX):])
    return None


async def recover_scope_update(owner, directory, state, sync_assets):
    room=state['room']['room_id']
    journal_dir=Path(directory)/'transactions'
    journal=read_room_binding(journal_dir,room)
    if journal is None:
        return state
    previous,entry=journal['previous'],journal['entry']
    actual=_displayed(state)
    if state['room'].get('authority_epoch') != entry.get('authority_epoch') or actual not in (previous,entry):
        raise RuntimeError('memory scope reconciliation pending: room binding changed')
    target=entry if actual==entry else previous
    other=previous if target==entry else entry
    await sync_assets((other or {}).get('scope') or {},(target or {}).get('scope') or {})
    if target is None:
        (Path(directory)/(room+'.json')).unlink(missing_ok=True)
    else:
        write_room_binding(directory,room,target)
    (journal_dir/(room+'.json')).unlink(missing_ok=True)
    return state


async def save_scope_update(owner, directory, state, previous, entry, sync_assets):
    room=state['room']['room_id']
    revision=entry.get('memory_revision_event_id') or entry.get('event_id')
    if not revision or (previous and previous.get('event_id')==entry.get('event_id') and revision==entry.get('event_id')):
        raise ValueError('a separate memory revision event is required')
    journal_dir=Path(directory)/'transactions'
    if (journal_dir / (room + '.json')).exists():
        raise RuntimeError('memory scope reconciliation pending; recover the existing update before saving')
    write_room_binding(journal_dir,room,{'previous':previous,'entry':entry})
    write_room_binding(directory,room,entry)
    try:
        await owner.rpc('groups.context',room_id=room,event_id=revision,
            purpose=state['context'].get('purpose',''),
            notes=replace_context_binding_notes(state['context'].get('notes'),PREFIX,entry),_timeout=6)
    except Exception:
        # A lost RPC response can follow an actual host commit. Read it before
        # deciding whether to roll back the local file or asset allocation.
        pass
    try:
        fresh=await owner.rpc('groups.state',room_id=room,_timeout=6)
        actual=_displayed(fresh)
        if actual==entry and fresh['room'].get('authority_epoch')==entry.get('authority_epoch'):
            write_room_binding(directory,room,entry)
            (journal_dir/(room+'.json')).unlink(missing_ok=True)
            return entry
        if actual==previous:
            await recover_scope_update(owner,directory,fresh,sync_assets)
            raise ValueError('memory binding update was not committed')
    except ValueError:
        raise
    except Exception:
        pass
    # The activation caller also compensates its allocations on failure. Keep
    # a durable journal so the next admitted turn can reconcile that rollback
    # with whichever record the host actually committed.
    if previous is None:
        (Path(directory)/(room+'.json')).unlink(missing_ok=True)
    else:
        write_room_binding(directory,room,previous)
    raise RuntimeError('memory scope reconciliation pending; retry after a fresh room read')
