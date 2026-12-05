import unittest
from unittest.mock import patch

from memory_assets import MemoryHubClient, MemoryAssetError


class AssetLookupTests(unittest.TestCase):
    def test_lookup_uses_native_metadata_and_normalizes_hub_identity(self):
        config = {'core': 'http://memory-core:8420'}
        asset = {'asset_id': 'chat_memory-team-source', 'asset_type': 'chat_memory',
                 'team_id': 'team', 'name': 'Public source', 'visibility': 'team'}
        with patch('memory_assets.post_meta', return_value=asset, create=True) as core:
            with patch('memory_assets._post', side_effect=AssertionError('Hub has no asset-get route')):
                actual = MemoryHubClient(config).get_asset(asset['asset_id'])
        core.assert_called_once_with(config, 'asset/get', {'asset_id': asset['asset_id']})
        self.assertEqual(actual['id'], asset['asset_id'])
        self.assertEqual(actual['team_id'], 'team')
        self.assertEqual(actual['visibility'], 'team')

    def test_lookup_rejects_wrong_identity_or_asset_type(self):
        for asset in ({'asset_id': 'other', 'asset_type': 'chat_memory'},
                      {'asset_id': 'wanted', 'asset_type': 'skill'}):
            with self.subTest(asset=asset), patch('memory_assets.post_meta', return_value=asset, create=True):
                with self.assertRaises(MemoryAssetError):
                    MemoryHubClient({}).get_asset('wanted')
