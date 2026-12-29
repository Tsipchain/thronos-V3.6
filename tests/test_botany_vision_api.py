import base64
import io
import json

from flask import Flask
from PIL import Image

from botany_vision_api import register_botany_vision


def test_scope_and_provider_failure(monkeypatch):
    app = Flask(__name__)
    calls = []

    def provider(*args, **kwargs):
        calls.append((args, kwargs))
        return {
            "content": json.dumps(
                {
                    "quality": True,
                    "candidates": [
                        {
                            "species": "Example species",
                            "features": ["leaf_shape"],
                            "toxic_lookalike_possible": False,
                        }
                    ],
                }
            )
        }

    register_botany_vision(app, provider)
    buf = io.BytesIO()
    Image.new("RGB", (200, 200)).save(buf, "JPEG")
    payload = {
        "tenant_id": "botany",
        "app_id": "botany",
        "request_id": "0" * 32,
        "image_b64": base64.b64encode(buf.getvalue()).decode(),
    }
    token = "test-token-" + "x" * 32
    headers = {"Authorization": "Bearer " + token}
    with app.test_client() as c:
        assert (
            c.post("/v1/botany/vision", json=payload, headers=headers).status_code
            == 404
        )
        monkeypatch.setenv("THRONOS_BOTANY_VISION_ENABLED", "1")
        monkeypatch.setenv("THRONOS_BOTANY_VISION_MODEL", "test-model")
        monkeypatch.setenv("THRONOS_BOTANY_VISION_TOKEN", token)
        assert c.post("/v1/botany/vision", json=payload).status_code == 401
        assert (
            c.post(
                "/v1/botany/vision",
                json={**payload, "tenant_id": "admin"},
                headers=headers,
            ).status_code
            == 400
        )
        assert (
            c.post(
                "/v1/botany/vision",
                json={**payload, "image_b64": "bad"},
                headers=headers,
            ).status_code
            == 422
        )
        assert not calls
        r = c.post("/v1/botany/vision", json=payload, headers=headers)
        assert r.status_code == 200 and r.json["request_id"] == "0" * 32
        assert r.json["candidates"][0]["species"] == "Example species"
        assert len(calls) == 1


def test_toxic_or_malformed_provider_abstains(monkeypatch):
    app = Flask(__name__)
    value = {
        "quality": True,
        "candidates": [
            {
                "species": "Example species",
                "features": ["leaf_shape"],
                "toxic_lookalike_possible": True,
            }
        ],
    }
    register_botany_vision(app, lambda *args, **kwargs: {"content": json.dumps(value)})
    token = "test-token-" + "x" * 32
    monkeypatch.setenv("THRONOS_BOTANY_VISION_ENABLED", "1")
    monkeypatch.setenv("THRONOS_BOTANY_VISION_MODEL", "test-model")
    monkeypatch.setenv("THRONOS_BOTANY_VISION_TOKEN", token)
    buf = io.BytesIO()
    Image.new("RGB", (200, 200)).save(buf, "JPEG")
    payload = {
        "tenant_id": "botany",
        "app_id": "botany",
        "request_id": "1" * 32,
        "image_b64": base64.b64encode(buf.getvalue()).decode(),
    }
    headers = {"Authorization": "Bearer " + token}
    with app.test_client() as c:
        r = c.post("/v1/botany/vision", json=payload, headers=headers)
        assert (
            r.status_code == 200
            and r.json["candidates"] == []
            and not r.json["quality"]
        )
        value["extra"] = "untrusted"
        assert (
            c.post("/v1/botany/vision", json=payload, headers=headers).status_code
            == 503
        )
