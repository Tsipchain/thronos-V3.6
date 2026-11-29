import json
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
APP_CONFIG = REPO_ROOT / "thronos-wallet-app" / "app.json"


def test_native_music_declares_background_audio_and_foreground_location():
    config = json.loads(APP_CONFIG.read_text(encoding="utf-8"))
    expo = config["expo"]

    info = expo["ios"]["infoPlist"]
    assert "audio" in info["UIBackgroundModes"]
    assert "NSLocationWhenInUseUsageDescription" in info

    permissions = set(expo["android"]["permissions"])
    assert "android.permission.ACCESS_COARSE_LOCATION" in permissions
    assert "android.permission.ACCESS_FINE_LOCATION" in permissions

    # We only request foreground location today. Background location must not be
    # silently enabled until a separate consent/retention flow exists.
    assert "location" not in info["UIBackgroundModes"]
    assert "android.permission.ACCESS_BACKGROUND_LOCATION" not in permissions
