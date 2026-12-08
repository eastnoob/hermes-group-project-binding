"""Read asset-wide L1 update times only for an explicit Desktop asset refresh."""
from __future__ import annotations

from datetime import datetime, timezone
import re

try:
    from .memory_assets import MemoryHubClient
    from .shared_memory_source import NativeMemoryClient
except ImportError:
    from memory_assets import MemoryHubClient
    from shared_memory_source import NativeMemoryClient


def _latest_l1_update(config: dict, team_id: str, asset_id: str) -> dict:
    if not asset_id.startswith('chat_memory-'):
        return {'status': 'unavailable', 'reason': 'no_native_source'}

    # Match the selected Team before deriving the source Agent. Never accept an
    # arbitrary data-plane identity from the Desktop request or list metadata.
    prefix = 'chat_memory-' + team_id + '-'
    agent_id = asset_id[len(prefix):] if asset_id.startswith(prefix) else ''
    if not re.fullmatch(r'agt-[A-Za-z0-9_-]+', agent_id):
        raise ValueError('invalid canonical Chat Memory source')
    asset = MemoryHubClient(config).get_asset(asset_id)
    # The input list is the authenticated Hub team-assets list (team-shared
    # assets only). Recheck fresh metadata before using the service credential;
    # an asset that became private or moved Teams must not reach atomic/query.
    owner = asset.get('owner_user_id')
    if (asset.get('team_id') != team_id or asset.get('visibility') != 'team'
            or not isinstance(owner, str) or not owner.strip()):
        raise ValueError('Chat Memory source is no longer team-readable')

    # Native queryL1Paginated orders by modification time descending in all
    # supported stores. One row covers the whole asset, across Tasks; default
    # is the same management aggregation session used by Memory Hub's L1 view.
    page = NativeMemoryClient(config).data('atomic/query', {
        'team_id': team_id, 'agent_id': agent_id, 'user_id': owner,
        'session_id': 'default', 'limit': 1, 'offset': 0,
    })
    if not isinstance(page, dict):
        raise ValueError('invalid L1 page')
    items, total = page.get('items'), page.get('total')
    if (not isinstance(items, list) or type(total) is not int or total < 0
            or len(items) != min(total, 1)):
        raise ValueError('invalid L1 page')
    if total == 0:
        return {'status': 'empty'}
    if not isinstance(items[0], dict):
        raise ValueError('invalid L1 record')
    raw = items[0].get('updated_at')
    try:
        if not isinstance(raw, str):
            raise ValueError('missing L1 time')
        updated = datetime.fromisoformat(raw.strip().replace('Z', '+00:00'))
        if updated.tzinfo is None or updated.utcoffset() is None:
            raise ValueError('L1 time is missing its timezone')
        timestamp = updated.astimezone(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
    except (ValueError, OverflowError):
        return {'status': 'unavailable', 'reason': 'missing_timestamp'}
    # Drop the returned content and record identity at this boundary.
    return {'status': 'updated', 'updated_at': timestamp}


def enrich_l1_content_times(config: dict, team_id: str, assets: list[dict]) -> list[dict]:
    """Copy an authenticated Team asset list, adding only L1 time/status data.

    Failures are isolated to each card. Never return upstream exception text,
    record contents, service credentials, or asset metadata as a time fallback.
    This helper belongs only in the explicit ``memory-assets`` panel action.
    """
    enriched = []
    for asset in assets:
        try:
            update = _latest_l1_update(config, team_id, asset['id'])
        except Exception:
            update = {'status': 'error'}
        enriched.append({**asset, 'l1_content_update': update})
    return enriched
