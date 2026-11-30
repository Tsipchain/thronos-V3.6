from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "thronos-wallet-app" / "src"


def test_native_signing_and_api_expose_the_shared_artist_service_actions():
    signing = (APP / "services" / "signing.ts").read_text(encoding="utf-8")
    api = (APP / "services" / "api.ts").read_text(encoding="utf-8")

    assert "'music_clip_order'" in signing
    assert "'music_clip_order_status'" in signing
    assert "getMusicArtistPlans" in api
    assert "getMusicArtistServices" in api
    assert "createMusicArtistClipOrder" in api
    assert "getMusicArtistClipOrderStatus" in api
    assert "/api/v1/music/artist/clip-orders" in api
    assert "payment_options" in api
    assert "thc_clip_discount_percent" in api


def test_native_artist_studio_keeps_profile_uploads_free_and_quote_only():
    screen = (APP / "screens" / "MusicScreen.tsx").read_text(encoding="utf-8")

    assert "Profile and song uploads are free" in screen
    assert "Request a videoclip quote" in screen
    assert "No payment was taken" in screen
    assert "does not debit THR" in screen
    assert "dispatch a rig" in screen
    assert "setClipOrders" in screen
    assert "artistTracks" in screen
    assert "formatArtistPlanPayments" in screen
    assert "formatArtistPlanBenefits" in screen
    assert "equivalent cross-chain quote" in screen


def test_native_artist_studio_uses_owner_bound_wallet_v1_signing():
    screen = (APP / "screens" / "MusicScreen.tsx").read_text(encoding="utf-8")

    assert "buildWalletV1SignedRequest('music_clip_order'" in screen
    assert "buildWalletV1SignedRequest('music_clip_order_status'" in screen
    assert "artistAddress: wallet.address" in screen
    assert "idempotencyKey: clipIdempotencyRef.current.key" in screen
