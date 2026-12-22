"""Static contract checks for the three Music clients."""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_pwa_music_session_and_gps_use_signed_context():
    source = (ROOT / "public/wallet-pwa/app.js").read_text(encoding="utf-8")
    for marker in (
        "music_session_start",
        "music_session_end",
        "music_gps_telemetry",
        "tenant_id",
        "app_id",
        "device_id",
        "event_id",
        "idempotency_key",
    ):
        assert marker in source
    assert "api/music/telemetry/route" not in source


def test_global_music_modal_uses_signed_context():
    source = (ROOT / "public/static/music_module.js").read_text(encoding="utf-8")
    for marker in (
        "music_session_start",
        "music_session_end",
        "music_gps_telemetry",
        "walletV1BuildSignedRequest",
        "tenant_id",
        "app_id",
        "device_id",
        "event_id",
    ):
        assert marker in source


def test_native_music_actions_are_explicitly_typed_and_signed():
    signing = (ROOT / "thronos-wallet-app/src/services/signing.ts").read_text(encoding="utf-8")
    screen = (ROOT / "thronos-wallet-app/src/screens/MusicScreen.tsx").read_text(encoding="utf-8")
    for marker in ("music_session_start", "music_session_end", "music_gps_telemetry"):
        assert marker in signing
        assert marker in screen
    for marker in ("tenant_id", "app_id", "device_id", "event_id", "idempotency_key"):
        assert marker in screen
