"""Static contract checks for the Wallet PWA Artist Studio."""

from pathlib import Path


def _app() -> str:
    return (Path(__file__).parents[1] / "public" / "wallet-pwa" / "app.js").read_text()


def _studio_code() -> str:
    app = _app()
    start = app.index("function _showArtistStudio")
    end = app.index("\nfunction _showTipModal", start)
    return app[start:end]


def test_wallet_pwa_exposes_artist_studio():
    app = _app()
    studio = _studio_code()

    assert 'id="artistStudioBtn"' in app
    assert "function _showArtistStudio()" in studio
    assert "Artist Studio" in studio
    assert "audio" in studio
    assert "cover" in studio


def test_artist_studio_uses_signed_profile_and_multipart_upload():
    studio = _studio_code()

    assert "_buildMusicSignedRequest('music_artist_profile'" in studio
    assert "/api/v1/music/register_artist" in studio
    assert "_buildMusicSignedRequest('music_upload'" in studio
    assert "const formData = new FormData()" in studio
    assert "/api/v1/music/upload" in studio
    assert "formData.append('audio', audio, audio.name)" in studio
    assert "formData.append('cover', cover, cover.name)" in studio


def test_artist_studio_upload_is_replay_safe_and_bounded():
    studio = _studio_code()

    assert "uploadIdempotencyKey" in studio
    assert "['idempotency_key', uploadIdempotencyKey]" in studio
    assert "50 * 1024 * 1024" in studio
    assert "8 * 1024 * 1024" in studio
    assert "status === 'draft'" in studio


def test_artist_studio_exposes_non_financial_service_status():
    studio = _studio_code()

    assert 'id="artistStudioServiceStatus"' in studio
    assert 'id="artistStudioPlans"' in studio
    assert "/api/v1/music/artist/" in studio
    assert "/services`" in studio
    assert "/api/v1/music/artist/plans" in studio
    assert "Price pending configuration" in studio
    assert "payment_options" in studio
    assert "thc_clip_discount_percent" in studio
    assert "equivalent USDT/USDC cross-chain quote" in studio
    assert "Profile creation and music uploads are free" in studio
    assert "Active subscription and payment" in studio


def test_artist_studio_can_request_and_track_a_videoclip_quote():
    studio = _studio_code()

    assert 'id="artistStudioClipPanel"' in studio
    assert 'id="artistStudioClipTrack"' in studio
    assert 'id="artistStudioClipBrief"' in studio
    assert "_buildMusicSignedRequest('music_clip_order'" in studio
    assert "/api/v1/music/artist/clip-orders" in studio
    assert "music_clip_order_status" in studio
    assert "payment and subscription are checked before execution" in studio
