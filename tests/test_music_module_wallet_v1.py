"""Static guards for the legacy web Music playlist module.

The server rejects unsigned playlist mutations.  Keep the older modal module
on the same Wallet V1 contract as the native Music screen and the PWA.
"""

from pathlib import Path


MODULE = (Path(__file__).parent.parent / "public" / "static" / "music_module.js").read_text()


def test_music_module_has_a_fail_closed_wallet_v1_signer():
    assert "async function buildSignedPlaylistRequest(action, payload)" in MODULE
    assert "Wallet V1 signing is unavailable" in MODULE
    assert "window.walletV1BuildSignedRequest" in MODULE
    assert "return { ...signed, address: owner };" in MODULE


def test_all_playlist_mutations_use_the_canonical_signed_actions():
    expected_actions = (
        "music_playlist_create",
        "music_playlist_delete",
        "music_playlist_add",
        "music_playlist_remove",
    )
    for action in expected_actions:
        assert f"buildSignedPlaylistRequest('{action}'" in MODULE


def test_legacy_module_does_not_send_unsigned_playlist_writes():
    assert "body: JSON.stringify({ name })" not in MODULE
    assert "body: JSON.stringify({ track_id: trackId })" not in MODULE
    assert "method: 'DELETE'\n        });" not in MODULE

    # Every mutation serializes the returned Wallet V1 envelope and binds the
    # path/body address to the canonical address from that envelope.
    assert MODULE.count("body: JSON.stringify({ ...signed, address: owner") >= 4
