"""Static contract checks for the Wallet PWA Music tip flow."""

from pathlib import Path


def _tip_modal_code() -> str:
    app = (Path(__file__).parents[1] / "public" / "wallet-pwa" / "app.js").read_text()
    start = app.index("function _showTipModal")
    end = app.index("\nfunction escHtml", start)
    return app[start:end]


def test_wallet_pwa_music_tip_uses_signed_replay_safe_endpoint():
    code = _tip_modal_code()

    assert "_buildMusicSignedRequest('tip'" in code
    assert "/api/v1/music/tip" in code
    assert "from_address: address" in code
    assert "idempotency_key: tipIdempotencyKey" in code
    assert "response.ok" in code
    assert "result.status !== 'success'" in code


def test_wallet_pwa_music_tip_does_not_use_legacy_raw_transfer():
    code = _tip_modal_code()

    assert "sendToken(address, artistAddr, amount, 'THR', privHex)" not in code
    assert "privHex" not in code
    assert "artistAddr" in code
    # The server must resolve the artist from the registered track; the PWA
    # must not send a client-supplied artist as payment authority.
    assert "artist: artistAddr" not in code
    assert "artist_address: artistAddr" not in code


def test_wallet_pwa_music_tip_binds_request_to_current_track():
    code = _tip_modal_code()

    assert "const trackId = _musicSession?.track_id || ''" in code
    assert "track_id: trackId" in code
    assert "Play a track before sending a tip" in code
