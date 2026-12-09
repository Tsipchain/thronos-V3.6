Warning: truncated output (original token count: 37363)
Total output lines: 3077

"""
Integration tests for the account-first Earn beta.

Covers:
  1. Registration / login / session security
  2. Server-side CPX identity (never browser-supplied)
  3. Postback idempotency and concurrent delivery
  4. Reversal handling (CPX status=2 reverses THC entry)
  5. No wallet required
  6. No THC credit until verified callback
  7. History isolation between two Earn Accounts
  8. Rate limiting on login
  9. Balance excludes pending entries
 10. CPX MD5 signature compatibility with known fixtures
 11. Decimal precision (no float)
"""
import hashlib
import os
import secrets
import sqlite3
import sys
import threading
import time
from datetime import datetime, timezone
from decimal import Decimal, ROUND_DOWN
from pathlib import Path
from unittest.mock import patch

import pytest
from flask import Flask

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.earn_account import (
    _stake_unlock_at,
    _SESSION_COOKIE,
    _SESSION_TTL,
    EarnAccountStore,
    EarnError,
    build_cpx_offerwall_url,
    cpx_postback_hash,
    cpx_postback_ip_allowed,
    register_earn_account_routes,
    verify_cpx_postback_signature,
)

_TEST_KEY = "test-earn-identity-key-e2e"

_CPX_ENV = {
    "CPX_APP_ID": "test-app",
    "CPX_APP_SECURE_HASH": "test-secret",
    "CPX_POSTBACK_LIVE": "1",
    "CPX_SURVEYS_BETA_ENABLED": "1",
}


@pytest.fixture()
def store(tmp_path):
    return EarnAccountStore(str(tmp_path / "earn.db"), _TEST_KEY)


@pytest.fixture()
def user_a(store):
    return store.register("alice@example.com", "password123")


@pytest.fixture()
def user_b(store):
    return store.register("bob@example.com", "password456")


@pytest.fixture()
def app(store):
    flask_app = Flask(__name__)
    flask_app.config["TESTING"] = True
    register_earn_account_routes(flask_app, store)
    return flask_app


@pytest.fixture()
def client(app):
    return app.test_client()


def _login(client, email="alice@example.com", password="password123"):
    resp = client.post("/api/earn/login", json={"email": email, "password": password})
    return resp.get_json()["access_token"]


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


# ══════════════════════════════════════════════════════════════════════════
# 1. REGISTRATION
# ══════════════════════════════════════════════════════════════════════════


class TestRegistration:
    def test_register_success(self, client):
        resp = client.post("/api/earn/register", json={
            "email": "new@example.com", "password": "secure123",
        })
        assert resp.status_code == 201
        body = resp.get_json()
        assert body["ok"] is True
        assert body["earn_user_id"].startswith("earn_")
        assert body["email"] == "new@example.com"
        assert body["email_verified"] is False

    def test_duplicate_email_rejected(self, client, user_a):
        resp = client.post("/api/earn/register", json={
            "email": "alice@example.com", "password": "another123",
        })
        assert resp.status_code == 400
        assert "already_registered" in resp.get_json()["error"]

    def test_case_insensitive_email(self, client, user_a):
        resp = client.post("/api/earn/register", json={
            "email": "ALICE@EXAMPLE.COM", "password": "another123",
        })
        assert resp.status_code == 400

    def test_invalid_email_rejected(self, client):
        resp = client.post("/api/earn/register", json={
            "email": "not-an-email", "password": "secure123",
        })
        assert resp.status_code == 400
        assert "invalid_email" in resp.get_json()["error"]

    def test_short_password_rejected(self, client):
        resp = client.post("/api/earn/register", json={
            "email": "x@example.com", "password": "short",
        })
        assert resp.status_code == 400
        assert "password_too_short" in resp.get_json()["error"]

    def test_no_wallet_required(self, client):
        resp = client.post("/api/earn/register", json={
            "email": "walletless@example.com", "password": "password123",
        })
        assert resp.status_code == 201
        body = resp.get_json()
        assert "wallet" not in body
        assert "wallet_address" not in body


# ══════════════════════════════════════════════════════════════════════════
# 2. LOGIN + SESSION SECURITY
# ══════════════════════════════════════════════════════════════════════════


class TestLoginSession:
    def test_login_returns_token(self, client, user_a):
        resp = client.post("/api/earn/login", json={
            "email": "alice@example.com", "password": "password123",
        })
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["ok"] is True
        assert "access_token" in body
        assert body["expires_in"] == _SESSION_TTL
        assert _SESSION_TTL == 30 * 24 * 60 * 60
        cookie = resp.headers.get("Set-Cookie", "")
        assert f"{_SESSION_COOKIE}=" in cookie
        assert "HttpOnly" in cookie
        assert "Secure" in cookie
        assert "SameSite=Lax" in cookie

    def test_cookie_session_authenticates_without_bearer_header(self, client, user_a):
        login = client.post("/api/earn/login", json={
            "email": "alice@example.com", "password": "password123",
        }, base_url="https://api.thronoschain.org")
        assert login.status_code == 200
        # Flask's test client retains the secure same-origin cookie.
        me = client.get("/api/earn/me", base_url="https://api.thronoschain.org")
        assert me.status_code == 200
        assert me.get_json()["earn_user_id"] == user_a["earn_user_id"]

    def test_wrong_password_rejected(self, client, user_a):
        resp = client.post("/api/earn/login", json={
            "email": "alice@example.com", "password": "wrong",
        })
        assert resp.status_code == 401
        assert "invalid_credentials" in resp.get_json()["error"]

    def test_generic_error_for_unknown_email(self, client):
        resp = client.post("/api/earn/login", json={
            "email": "nobody@example.com", "password": "anything123",
        })
        assert resp.status_code == 401
        assert resp.get_json()["error"] == "invalid_credentials"

    def test_me_endpoint_requires_auth(self, client):
        resp = client.get("/api/earn/me")
        assert resp.status_code == 401

    def test_me_returns_user_info(self, client, user_a):
        token = _login(client)
        resp = client.get("/api/earn/me", headers=_auth(token))
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["earn_user_id"] == user_a["earn_user_id"]
        assert body["email"] == "alice@example.com"
        assert "password" not in str(body)


class TestEarnCoursesSafetyContract:
    def test_courses_use_stable_earn_identity_and_do_not_forge_card_payment(self):
        root = Path(__file__).parent.parent
        courses = (root / "templates" / "courses.html").read_text()
        server = (root / "server.py").read_text()
        assert "activeLearnerId()" in courses
        assert "restoreEarnAccount()" in courses
        assert "pi_demo_" not in courses
        assert "course_stripe_checkout_not_enabled" in server

    def test_logout_invalidates_session(self, client, user_a):
        token = _login(client)
        client.post("/api/earn/logout", headers=_auth(token))
        resp = client.get("/api/earn/me", headers=_auth(token))
        assert resp.status_code == 401

    def test_session_rotation(self, client, user_a):
        old_token = _login(client)
        resp = client.post("/api/earn/session/rotate", headers=_auth(old_token))
        assert resp.status_code == 200
        new_token = resp.get_json()["access_token"]
        assert new_token != old_token
        assert client.get("/api/earn/me", headers=_auth(old_token)).status_code == 401
        assert client.get("/api/earn/me", headers=_auth(new_token)).status_code == 200


# ══════════════════════════════════════════════════════════════════════════
# 3. RATE LIMITING
# ══════════════════════════════════════════════════════════════════════════


class TestRateLimiting:
    def test_lockout_after_max_failures(self, client, user_a):
        for _ in range(5):
            client.post("/api/earn/login", json={
                "email": "alice@example.com", "password": "wrong",
            })
        resp = client.post("/api/earn/login", json={
            "email": "alice@example.com", "password": "password123",
        })
        assert resp.status_code == 429
        assert "locked" in resp.get_json()["error"]

    def test_successful_login_clears_attempts(self, client, user_a):
        for _ in range(3):
            client.post("/api/earn/login", json={
                "email": "alice@example.com", "password": "wrong",
            })
        resp = client.post("/api/earn/login", json={
            "email": "alice@example.com", "password": "password123",
        })
        assert resp.status_code == 200
        resp2 = client.post("/api/earn/login", json={
            "email": "alice@example.com", "password": "wrong",
        })
        assert resp2.status_code == 401


# ══════════════════════════════════════════════════════════════════════════
# 4. SERVER-SIDE CPX IDENTITY
# ══════════════════════════════════════════════════════════════════════════


class TestCPXIdentity:
    def test_cpx_id_is_server_generated(self, store, user_a):
        user, _ = store.login("alice@example.com", "password123")
        session_user = store.user_for_session(_)
        assert session_user["cpx_ext_user_id"].startswith("thr_")
        assert session_user["cpx_ext_user_id"] != user_a["earn_user_id"]

    def test_cpx_id_is_deterministic(self, store, user_a):
        _, t1 = store.login("alice@example.com", "password123")
        _, t2 = store.login("alice@example.com", "password123")
        u1 = store.user_for_session(t1)
        u2 = store.user_for_session(t2)
        assert u1["cpx_ext_user_id"] == u2["cpx_ext_user_id"]

    def test_different_users_get_different_cpx_ids(self, store, user_a, user_b):
        _, ta = store.login("alice@example.com", "password123")
        _, tb = store.login("bob@example.com", "password456")
        ua = store.user_for_session(ta)
        ub = store.user_for_session(tb)
        assert ua["cpx_ext_user_id"] != ub["cpx_ext_user_id"]

    def test_offerwall_requires_auth(self, client):
        resp = client.get("/api/earn/cpx/offerwall")
        assert resp.status_code == 401

    @patch.dict(os.environ, _CPX_ENV, clear=False)
    def test_offerwall_url_uses_server_cpx_id(self, client, user_a):
        token = _login(client)
        resp = client.get("/api/earn/cpx/offerwall", headers=_auth(token))
        assert resp.status_code == 200
        url = resp.get_json()["url"]
        assert "ext_user_id=thr_" in url
        assert "test-secret" not in url

    def test_no_browser_supplied_ext_user_id_in_source(self):
        """The route code must not read ext_user_id from the request."""
        source = (Path(__file__).parent.parent / "services" / "earn_account.py").read_text()
        for line in source.split("\n"):
            if "ext_user_id" in line and "request" in line:
                pytest.fail(f"Browser-supplied ext_user_id found: {line.strip()}")


class TestProviderAvailability:
    # --- Test 1: GET /api/earn/providers requires authenticated Earn session ---

    def test_provider_listing_requires_an_authenticated_earn_account(self, client):
        assert client.get("/api/earn/providers").status_code == 401

    def test_provider_listing_rejects_invalid_bearer_token(self, client, user_a):
        resp = client.get("/api/earn/providers", headers=_auth("bad-token-xxx"))
        assert resp.status_code == 401
        assert resp.get_json()["error"] == "earn_auth_required"

    # --- Test 2: Response exposes only provider availability, never keys/secrets/URLs ---

    @patch.dict(os.environ, {"CPX_SURVEYS_BETA_ENABLED": "1", "BITCOTASKS_ENABLED": "0"}, clear=False)
    def test_provider_listing_exposes_feature_state_not_credentials(self, client, user_a):
        token = _login(client)
        response = client.get("/api/earn/providers", headers=_auth(token))
        assert response.status_code == 200
        body = response.get_json()
        assert body["ok"] is True
        providers = {item["id"]: item for item in body["providers"]}
        assert providers["cpx"]["enabled"] is True
        assert providers["bitcotasks"]["enabled"] is False
        assert "api_key" not in str(body).lower()
        assert "secret" not in str(body).lower()

    @patch.dict(os.environ, {
        "CPX_SURVEYS_BETA_ENABLED": "1", "BITCOTASKS_ENABLED": "1",
        "CPX_APP_SECURE_HASH": "super-secret-cpx", "BITCOTASKS_SECRET": "super-secret-bt",
    }, clear=False)
    def test_provider_response_never_leaks_env_secrets(self, client, user_a):
        token = _login(client)
        resp = client.get("/api/earn/providers", headers=_auth(token))
        raw = resp.get_data(as_text=True).lower()
        for forbidden in ["super-secret-cpx", "super-secret-bt", "api_key", "secret_key",
                          "private_key", "password", "token", "hash"]:
            assert forbidden not in raw, f"Forbidden value '{forbidden}' leaked in provider response"
        body = resp.get_json()
        for p in body["providers"]:
            allowed_keys = {"id", "label", "kind", "enabled"}
            assert set(p.keys()) == allowed_keys, f"Provider {p['id']} exposes extra keys: {set(p.keys()) - allowed_keys}"

    # --- Test 3: CPX enabled/disabled state is correct ---

    @patch.dict(os.environ, {"CPX_SURVEYS_BETA_ENABLED": "0"}, clear=False)
    def test_cpx_disabled_when_env_is_zero(self, client, user_a):
        token = _login(client)
        resp = client.get("/api/earn/providers", headers=_auth(token))
        providers = {p["id"]: p for p in resp.get_json()["providers"]}
        assert providers["cpx"]["enabled"] is False

    @patch.dict(os.environ, {"CPX_SURVEYS_BETA_ENABLED": "1"}, clear=False)
    def test_cpx_enabled_when_env_is_one(self, client, user_a):
        token = _login(client)
        resp = client.get("/api/earn/providers", headers=_auth(token))
        providers = {p["id"]: p for p in resp.get_json()["providers"]}
        assert providers["cpx"]["enabled"] is True

    # --- Test 4: BitcoTasks remains disabled unless BITCOTASKS_ENABLED=1 ---

    @patch.dict(os.environ, {"BITCOTASKS_ENABLED": "0"}, clear=False)
    def test_bitcotasks_disabled_by_default(self, client, user_a):
        token = _login(client)
        resp = client.get("/api/earn/providers", headers=_auth(token))
        providers = {p["id"]: p for p in resp.get_json()["providers"]}
        assert providers["bitcotasks"]["enabled"] is False

    @patch.dict(os.environ, {"BITCOTASKS_ENABLED": "1"}, clear=False)
    def test_bitcotasks_offerwall_stays_retired_even_with_old_flag(self, client, user_a):
        token = _login(client)
        resp = client.get("/api/earn/providers", headers=_auth(token))
        providers = {p["id"]: p for p in resp.get_json()["providers"]}
        assert providers["bitcotasks"]["enabled"] is False
        blocked = client.get("/api/earn/bitcotasks/offerwall", headers=_auth(token))
        assert blocked.status_code == 410
        assert blocked.get_json()["error"] == "bitcotasks_offerwall_retired"

    def test_bitcotasks_disabled_when_env_unset(self, client, user_a):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("BITCOTASKS_ENABLED", None)
            token = _login(client)
            resp = client.get("/api/earn/providers", headers=_auth(token))
            providers = {p["id"]: p for p in resp.get_json()["providers"]}
            assert providers["bitcotasks"]["enabled"] is False


# ══════════════════════════════════════════════════════════════════════════
# 4b. EARN ROUTE COLLISION AND INTEGRATED ACCOUNT FLOW
# ══════════════════════════════════════════════════════════════════════════


class TestEarnRouteCollision:
    """Test 5: No route collision with existing Earn routes."""

    def test_all_earn_routes_are_unique(self, app):
        earn_rules = [
            rule for rule in app.url_map.iter_rules()
            if rule.rule.startswith("/api/earn")
        ]
        seen = {}
        for rule in earn_rules:
            for method in rule.methods - {"HEAD", "OPTIONS"}:
                key = (method, rule.rule)
                assert key not in seen, (
                    f"Route collision: {method} {rule.rule} registered twice "
                    f"(endpoints: {seen[key]} and {rule.endpoint})"
                )
                seen[key] = rule.endpoint

    def test_providers_route_does_not_shadow_cpx_or_bitcotasks(self, app):
        rules = {r.rule for r in app.url_map.iter_rules()}
        assert "/api/earn/providers" in rules
        assert "/api/earn/cpx/offerwall" in rules
        assert "/api/earn/bitcotasks/offerwall" in rules


class TestIntegratedAccountFlow:
    """Test 6: /api/earn/me, balance, history and provider list work together."""

    @patch.dict(os.environ, _CPX_ENV, clear=False)
    def test_full_authenticated_account_flow(self, client, store, user_a):
        token = _login(client)
        headers = _auth(token)

        me_resp = client.get("/api/earn/me", headers=headers)
        assert me_resp.status_code == 200
        me = me_resp.get_json()
        assert me["ok"] is True
        assert me["email"] == "alice@example.com"
        assert me["earn_user_id"].startswith("earn_")

        bal_resp = client.get("/api/earn/balance", headers=headers)
        assert bal_resp.status_code == 200
        bal = bal_resp.get_json()
        assert bal["ok"] is True
        assert "available" in bal
        assert "pending" in bal
        assert bal["currency"] == "THC"

        hist_resp = client.get("/api/earn/history", headers=headers)
        assert hist_resp.status_code == 200
        hist = hist_resp.get_json()
        assert hist["ok"] is True
        assert isinstance(hist["entries"], list)

        prov_resp = client.get("/api/earn/providers", headers=headers)
        assert prov_resp.status_code == 200
        prov = prov_resp.get_json()
        assert prov["ok"] is True
        assert len(prov["providers"]) >= 2
        provider_ids = {p["id"] for p in prov["providers"]}
        assert "cpx" in provider_ids
        assert "bitcotasks" in provider_ids

    @patch.dict(os.environ, _CPX_ENV, clear=False)
    def test_all_endpoints_reject_without_auth(self, client):
        for endpoint in ["/api/earn/me", "/api/earn/balance",
                         "/api/earn/history", "/api/earn/providers"]:
            resp = client.get(endpoint)
            assert resp.status_code == 401, f"{endpoint} did not require auth"


class TestActivityOutputSafety:
    """Test 7: Activity/history output is safe for wallet-linked and email-only accounts."""

    @patch.dict(os.environ, _CPX_ENV, clear=False)
    def test_history_safe_for_email_only_account(self, client, store, user_a):
        token = _login(client)
        headers = _auth(token)

        me = client.get("/api/earn/me", headers=headers).get_json()
        assert me["wallet_address"] is None

        u = store.user_for_session(token)
        store.record_cpx_receipt(
            trans_id="tx-safe-1", cpx_ext_user_id=u["cpx_ext_user_id"],
            status=1, amount_local="100", payload={"status": "1"},
        )

        hist = client.get("/api/earn/history", headers=headers).get_json()
        assert hist["ok"] is True
        assert len(hist["entries"]) >= 1
        raw = str(hist).lower()
        for forbidden in ["private_key", "secret", "password", "api_key", "mnemonic"]:
            assert forbidden not in raw, f"Forbidden '{forbidden}' in history output"

        entry = hist["entries"][0]
        assert "amount" in entry
        assert "state" in entry
        assert "source" in entry
        assert entry["provider_status"] == "received_pending_clearance"
        assert entry["received_at"] is not None
        assert entry["estimated_clearance_at"] is None

    @patch.dict(os.environ, _CPX_ENV, clear=False)
    def test_history_safe_for_wallet_linked_account(self, client, store, user_a):
        token = _login(client)
        headers = _auth(token)

        with store._tx() as con:
            con.execute(
                "INSERT OR REPLACE INTO earn_wallet_links (wallet_address, earn_user_id, public_key, linked_at) VALUES (?,?,?,?)",
                ("THR_TEST_WALLET_ADDR", user_a["earn_user_id"], "pubkey_placeholder", int(time.time())),
            )

        me = client.get("/api/earn/me", headers=headers).get_json()
        assert me["wallet_address"] == "THR_TEST_WALLET_ADDR"

        u = store.user_for_session(token)
        store.record_cpx_receipt(
            trans_id="tx-safe-2", cpx_ext_user_id=u["cpx_ext_user_id"],
            status=1, amount_local="200", payload={"status": "1"},
        )

        hist = client.get("/api/earn/history", headers=headers).get_json()
        assert hist["ok"] is True
        assert len(hist["entries"]) >= 1
        raw = str(hist).lower()
        for forbidden in ["private_key", "secret", "password", "api_key"]:
            assert forbidden not in raw

        bal = client.get("/api/earn/balance", headers=headers).get_json()
        assert bal["ok"] is True
        assert Decimal(bal["pending"]) >= Decimal("200")

    @patch.dict(os.environ, _CPX_ENV, clear=False)
    def test_two_accounts_history_isolated(self, client, store, user_a, user_b):
        token_a = _login(client, "alice@example.com", "password123")
        token_b = _login(client, "bob@example.com", "password456")

        u_a = store.user_for_session(token_a)
        store.record_cpx_receipt(
            trans_id="tx-iso-alice", cpx_ext_user_id=u_a["cpx_ext_user_id"],
            status=1, amount_local="500", payload={"status": "1"},
        )

        hist_b = client.get("/api/earn/history", headers=_auth(token_b)).get_json()
        assert hist_b["ok"] is True
        assert len(hist_b["entries"]) == 0


# ══════════════════════════════════════════════════════════════════════════
# 5. THC LEDGER — POSTBACK IDEMPOTENCY
# ══════════════════════════════════════════════════════════════════════════


class TestPostbackIdempotency:
    def test_receipt_creates_pending_thc_entry(self, store, user_a):
        _, t = store.login("alice@example.com", "password123")
        u = store.user_for_session(t)
        receipt, created = store.record_cpx_receipt(
            trans_id="tx-100", cpx_ext_user_id=u["cpx_ext_user_id"],
            status=1, amount_local="500", payload={"status": "1"},
        )
        assert created is True
        assert receipt["thc_entry_id"] is not None

        balance = store.thc_balance(user_a["earn_user_id"])
        assert Decimal(balance["pending"]) == Decimal("500")
        assert Decimal(balance["available"]) == Decimal("0")

    def test_duplicate_receipt_is_idempotent(self, store, user_a):
        _, t = store.login("alice@example.com", "password123")
        u = store.user_for_session(t)
        r1, c1 = store.record_cpx_receipt(
            trans_id="tx-dup", cpx_ext_user_id=u["cpx_ext_user_id"],
            status=1, amount_local="300", payload={},
        )
        r2, c2 = store.record_cpx_receipt(
            trans_id="tx-dup", cpx_ext_user_id=u["cpx_ext_user_id"],
            status=1, amount_local="300", payload={},
        )
        assert c1 is True
        assert c2 is False
        assert r1["trans_id"] == r2["trans_id"]
        assert Decimal(store.thc_balance(user_a["earn_user_id"])["pending"]) == Decimal("300")

    def test_concurrent_postbacks_no_duplicate_credits(self, store, user_a):
        _, t = store.login("alice@example.com", "password123")
        u = store.user_for_session(t)
        errors = []

        def post(i):
            try:
                store.record_cpx_receipt(
                    trans_id=f"concurrent-{i}",
                    cpx_ext_user_id=u["cpx_ext_user_id"],
                    status=1, amount_local="100", payload={},
                )
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=post, args=(i,)) for i in range(10)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()

        assert errors == []
        entries = store.thc_history(user_a["earn_user_id"], limit=200)
        assert len(entries) == 10
        assert Decimal(store.thc_balance(user_a["earn_user_id"])["pending"]) == Decimal("1000")

    def test_concurrent_duplicate_postbacks_remain_exactly_once(self, store, user_a):
        _, token = store.login("alice@example.com", "password123")
        user = store.user_for_session(token)
        results, errors = [], []

        def post_same_receipt():
            try:
                results.append(store.record_cpx_receipt(
                    trans_id="concurrent-duplicate",
                    cpx_ext_user_id=user["cpx_ext_user_id"],
                    status=1, amount_local="77", payload={"status": "1"},
                )[1])
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=post_same_receipt) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert errors == []
        assert results.count(True) == 1
        assert results.count(False) == 7
        history = store.thc_history(user_a["earn_user_id"])
        assert len(history) == 1
        assert history[0]["source_ref"] == "concurrent-duplicate"
        assert Decimal(store.thc_balance(user_a["earn_user_id"])["pending"]) == Decimal("77")

    def test_conflicting_user_for_same_trans_id_rejected(self, store, user_a, user_b):
        _, ta = store.login("alice@example.com", "password123")
        _, tb = store.login("bob@example.com", "password456")
        ua = store.user_for_session(ta)
        ub = store.user_for_session(t…23363 tokens truncated…    with pytest.raises(EarnError, match="publisher_already_registered"):
            self.store.publisher_register(uid, "cpx", "Site 2")

    def test_publisher_postback_configuration(self):
        user = self.store.register("postback@test.com", "StrongPass1!")
        uid = user["earn_user_id"]
        pub = self.store.publisher_register(uid, "cpx", "Test")
        result = self.store.publisher_update_postback(
            pub["publisher_id"], uid,
            "https://example.com/postback", "secret123",
        )
        assert result["postback_url"] == "https://example.com/postback"

    def test_publisher_placement_management(self):
        user = self.store.register("placements@test.com", "StrongPass1!")
        uid = user["earn_user_id"]
        pub = self.store.publisher_register(uid, "cpx", "Test")
        plc = self.store.publisher_add_placement(
            pub["publisher_id"], uid, "survey", "https://example.com",
        )
        assert plc["placement_id"].startswith("plc_")
        placements = self.store.publisher_get_placements(pub["publisher_id"], uid)
        assert len(placements) == 1
        assert placements[0]["placement_type"] == "survey"

    def test_publisher_moderation_requires_operator_secret(self):
        app = Flask(__name__)
        app.config["TESTING"] = True
        register_earn_account_routes(app, self.store)
        publisher = self.store.register("moderation@test.com", "StrongPass1!")
        pub = self.store.publisher_register(
            publisher["earn_user_id"], "cpx", "Moderation Test",
        )
        payload = {"publisher_id": pub["publisher_id"], "action": "approve"}
        with app.test_client() as client:
            with patch.dict(os.environ, {"EARN_ADMIN_TOKEN": ""}):
                missing = client.post("/api/earn/publisher/moderate", json=payload)
            assert missing.status_code == 503
            assert missing.get_json()["error"] == "earn_admin_not_configured"

            with patch.dict(os.environ, {"EARN_ADMIN_TOKEN": "admin-secret"}):
                denied = client.post(
                    "/api/earn/publisher/moderate", json=payload,
                    headers={"X-Earn-Admin-Token": "wrong"},
                )
                assert denied.status_code == 403
                approved = client.post(
                    "/api/earn/publisher/moderate", json=payload,
                    headers={"X-Earn-Admin-Token": "admin-secret"},
                )
            assert approved.status_code == 200
            assert approved.get_json()["status"] == "active"



def test_earn_sponsor_visit_uses_native_link_without_blank_popup():
    from pathlib import Path
    src = (Path(__file__).parent.parent / "templates/earn_beta.html").read_text()
    assert 'id="promo-visit" class="promo-visit" href="#"' in src
    assert "visitBtn.href = ad.url" in src
    assert "window.open(ad.url, '_blank'" not in src


def test_wallet_pwa_shell_cache_advanced_for_earn_release():
    from pathlib import Path
    sw = (Path(__file__).parent.parent / "public/wallet-pwa/sw.js").read_text()
    assert "thr-wallet-pwa-v29" in sw
    assert "'/wallet-pwa/app.js'" in sw
    assert "'/wallet-pwa/goblins-wood-christmas.webp'" in sw


def test_wallet_pwa_refreshes_stale_staking_ui_without_losing_offline_fallback():
    from pathlib import Path
    root = Path(__file__).parent.parent
    sw = (root / "public/wallet-pwa/sw.js").read_text()
    route = (root / "server_ext.py").read_text()
    app = (root / "public/wallet-pwa/app.js").read_text()
    assert "fetch(request).then(res =>" in sw
    assert ".catch(() => caches.match(request))" in sw
    assert "filename == 'sw.js'" in route
    assert "no-store, max-age=0" in route
    assert 'class="pwa-stake-term"' in app
    assert 'Choose your THC lock duration' in app


def test_christmas_banner_only_in_earn_surfaces_without_live_prize_claim():
    from pathlib import Path
    root = Path(__file__).parent.parent
    web = (root / "templates/earn_beta.html").read_text()
    wallet = (root / "public/wallet-pwa/app.js").read_text()
    wallet_home = wallet[wallet.index("async function showWallet("):wallet.index("async function showEarn(")]
    earn = wallet[wallet.index("async function showEarn("):wallet.index("async function showEarn(") + 6000]
    assert 'id="earn-christmas-title"' in web
    assert 'id="earn-christmas-timewall"' in web
    assert 'id="earnChristmasBanner"' in earn
    assert 'id="earnChristmasTimewall"' in earn
    assert "earnChristmasBanner" not in wallet_home
    assert "goblins-wood-christmas.webp" in earn
    assert (root / "public/wallet-pwa/goblins-wood-christmas.webp").is_file()
    assert "100 €" not in web[web.index('id="earn-christmas-title"'):web.index('id="earn-auth"')]

def test_thr_staking_http_rejects_unsigned_wallet_debit(client, store, user_a):
    token = _login(client)
    _link_wallet(store, user_a["earn_user_id"], "THR" + "ab" * 20)
    pool = next(p for p in store.staking_pools() if p["token"] == "THR")
    with patch.object(store, "_debit_wallet_for_stake", side_effect=AssertionError("unexpected debit")):
        response = client.post(
            "/api/earn/staking/stake",
            json={"pool_id": pool["pool_id"], "amount": "10"},
            headers=_auth(token),
        )
    assert response.status_code == 409
    assert response.get_json()["error"] == "thr_stake_requires_signed_wallet_intent"

def test_referrals_expose_masked_l1_l2_members_without_fabricated_rewards(store, user_a):
    root_id = user_a["earn_user_id"]
    direct = store.register("direct@example.com", "password123", ref_code=root_id)
    second = store.register("second@example.com", "password123",
                            ref_code=direct["earn_user_id"])
    stats = store.referral_stats(root_id)
    assert stats["referral_count"] == 1
    assert stats["level2_count"] == 1
    rows = store.referral_list(root_id)
    assert {row["level"] for row in rows} == {1, 2}
    assert all("@" not in row["email_hint"] for row in rows)
    assert all("reward" not in row for row in rows)
    assert second["earn_user_id"] not in str(rows)


def test_earn_web_referral_membership_panel_uses_server_data():
    src = (Path(__file__).parent.parent / "templates" / "earn_beta.html").read_text()
    assert 'id="ref-members"' in src
    assert "statsData.referrals" in src
    assert "memberList.appendChild(row)" in src

def test_basketball_ad_cors_preflight_allows_only_known_origins():
    import ast
    from flask_cors import CORS

    source = (Path(__file__).parent.parent / "server.py").read_text()
    module = ast.parse(source)
    assignment = next(
        node for node in module.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "_CORS_ORIGINS"
                for target in node.targets)
    )
    origins = ast.literal_eval(assignment.value)
    cors_app = Flask("basketball-ad-cors")
    CORS(cors_app, origins=origins, supports_credentials=True)

    @cors_app.post("/api/earn/ads/click")
    def click():
        return {"ok": True}

    for origin in ("https://tranfermarktbasket.com",
                   "https://www.tranfermarktbasket.com"):
        response = cors_app.test_client().options(
            "/api/earn/ads/click",
            headers={"Origin": origin, "Access-Control-Request-Method": "POST",
                     "Access-Control-Request-Headers": "content-type"},
        )
        assert response.headers.get("Access-Control-Allow-Origin") == origin
        assert "content-type" in response.headers.get(
            "Access-Control-Allow-Headers", "").lower()
    response = cors_app.test_client().options(
        "/api/earn/ads/click",
        headers={"Origin": "https://untrusted.example",
                 "Access-Control-Request-Method": "POST"},
    )
    assert response.headers.get("Access-Control-Allow-Origin") is None


def test_direct_sponsor_link_keeps_origin_referrer():
    source = (Path(__file__).parent.parent / "templates" / "earn_beta.html").read_text()
    tag = source.split('id="promo-visit"', 1)[1].split(">", 1)[0]
    assert 'rel="noopener sponsored"' in tag
    assert 'referrerpolicy="strict-origin-when-cross-origin"' in tag


# ══════════════════════════════════════════════════════════════════════════
# THC reservation ledger — cross-service commitment safety
# ══════════════════════════════════════════════════════════════════════════

class TestThcReservations:
    def test_reserve_is_idempotent_and_reduces_available_balance(self, store, user_a):
        uid = user_a["earn_user_id"]
        _seed_thc_confirmed(store, uid, "100")
        first = store.reserve_thc(
            uid, "30.000000", reservation_type="cashout",
            source_ref="cashout-1", idempotency_key="cashout-1",
        )
        retry = store.reserve_thc(
            uid, "30.000000", reservation_type="cashout",
            source_ref="cashout-1", idempotency_key="cashout-1",
        )
        assert retry["reservation_id"] == first["reservation_id"]
        assert store.thc_balance(uid)["reserved"] == "30.000000"
        assert store.thc_balance(uid)["available"] == "70.000000"

    def test_reservation_blocks_stake_against_same_cleared_thc(self, store, user_a):
        uid = user_a["earn_user_id"]
        _seed_thc_confirmed(store, uid, "100")
        store.reserve_thc(
            uid, "80.000000", reservation_type="cashout",
            source_ref="cashout-2", idempotency_key="cashout-2",
        )
        # 20 THC principal plus 0.018 THC fee exceeds the 20 THC left.
        with pytest.raises(EarnError, match="insufficient_thc_balance"):
            _stake_thc_with_fee(store, uid, "pool_thc_loyalty", "20")
        position = _stake_thc_with_fee(store, uid, "pool_thc_loyalty", "19.982")
        assert position["status"] == "active"

    def test_insufficient_reservation_does_not_create_row(self, store, user_a):
        uid = user_a["earn_user_id"]
        _seed_thc_confirmed(store, uid, "5")
        with pytest.raises(EarnError, match="insufficient_thc_balance"):
            store.reserve_thc(
                uid, "5.000001", reservation_type="cashout",
                source_ref="cashout-3", idempotency_key="cashout-3",
            )
        assert store.thc_reservations(uid) == []

    def test_released_reservation_returns_balance_to_user(self, store, user_a):
        uid = user_a["earn_user_id"]
        _seed_thc_confirmed(store, uid, "50")
        reservation = store.reserve_thc(
            uid, "25.000000", reservation_type="ad_escrow",
            source_ref="campaign-1", idempotency_key="campaign-1",
        )
        assert store.thc_balance(uid)["available"] == "25.000000"
        released = store.transition_thc_reservation(
            uid, reservation["reservation_id"], "released",
        )
        assert released["state"] == "released"
        assert store.thc_balance(uid)["reserved"] == "0.000000"
        assert store.thc_balance(uid)["available"] == "50.000000"

    def test_settled_reservation_stays_committed_until_reconciled(self, store, user_a):
        uid = user_a["earn_user_id"]
        _seed_thc_confirmed(store, uid, "50")
        reservation = store.reserve_thc(
            uid, "25.000000", reservation_type="cashout",
            source_ref="cashout-4", idempotency_key="cashout-4",
        )
        assert store.transition_thc_reservation(
            uid, reservation["reservation_id"], "settling",
        )["state"] == "settling"
        assert store.transition_thc_reservation(
            uid, reservation["reservation_id"], "settled",
        )["state"] == "settled"
        # A settlement that is not yet reflected in thc_ledger is conservatively
        # still unavailable; only its explicit reconciliation may free it.
        assert store.thc_balance(uid)["available"] == "25.000000"
        with pytest.raises(EarnError, match="invalid_thc_reservation_transition"):
            store.transition_thc_reservation(uid, reservation["reservation_id"], "released")

    @pytest.mark.parametrize("kind", ["cashout", "wallet_settlement", "ad_escrow"])
    def test_settling_reservation_cannot_be_generically_released(self, store, user_a, kind):
        uid = user_a["earn_user_id"]
        _seed_thc_confirmed(store, uid, "50")
        reservation = store.reserve_thc(
            uid, "25.000000", reservation_type=kind,
            source_ref="inflight:" + kind, idempotency_key="inflight:" + kind,
        )
        store.transition_thc_reservation(uid, reservation["reservation_id"], "settling")
        with pytest.raises(EarnError, match="invalid_thc_reservation_transition"):
            store.transition_thc_reservation(uid, reservation["reservation_id"], "released")
        assert store.thc_balance(uid)["reserved"] == "25.000000"
        assert store.thc_balance(uid)["available"] == "25.000000"

    def test_reserved_wallet_settlement_can_be_released_before_handoff(self, store, user_a):
        uid = user_a["earn_user_id"]
        _seed_thc_confirmed(store, uid, "50")
        reservation = store.reserve_thc(
            uid, "25.000000", reservation_type="wallet_settlement",
            source_ref="preflight-cancel", idempotency_key="preflight-cancel",
        )
        released = store.transition_thc_reservation(
            uid, reservation["reservation_id"], "released",
        )
        assert released["state"] == "released"
        assert store.thc_balance(uid)["available"] == "50.000000"

    @pytest.mark.parametrize("reservation_type", ["invalid", "", "stake"])
    def test_invalid_reservation_type_is_rejected(self, store, user_a, reservation_type):
        with pytest.raises(EarnError, match="invalid_thc_reservation_type"):
            store.reserve_thc(
                user_a["earn_user_id"], "1.000000",
                reservation_type=reservation_type, idempotency_key="bad-type",
            )


# ══════════════════════════════════════════════════════════════════════════
# WALLET UNLOCK PLEDGE LEDGER
# ══════════════════════════════════════════════════════════════════════════

class TestWalletUnlockPledgeLedger:
    def test_requires_full_cleared_unlock_amount(self, store, user_a):
        uid = user_a["earn_user_id"]
        _seed_thc_confirmed(store, uid, "10024.999999")
        with pytest.raises(EarnError, match="insufficient_thc_balance"):
            store.create_wallet_unlock_pledge(uid, idempotency_key="unlock-low")

    def test_reserves_full_pledge_with_locked_and_burn_eligible_receipts(self, store, user_a):
        uid = user_a["earn_user_id"]
        _seed_thc_confirmed(store, uid, "10025.000000")
        pledge = store.create_wallet_unlock_pledge(uid, idempotency_key="unlock-1")
        assert pledge["pledge_kind"] == "standard"
        assert pledge["status"] == "reserved"
        assert Decimal(pledge["total_thc"]) == Decimal("10025.000000")
        assert Decimal(pledge["permanently_locked_thc"]) == Decimal("5012.500000")
        assert Decimal(pledge["burn_eligible_thc"]) == Decimal("5012.500000")
        assert store.thc_balance(uid)["available"] == "0.000000"
        assert store.thc_balance(uid)["reserved"] == "10025.000000"

    def test_retry_is_idempotent_and_cannot_double_reserve(self, store, user_a):
        uid = user_a["earn_user_id"]
        _seed_thc_confirmed(store, uid, "10025.000000")
        first = store.create_wallet_unlock_pledge(uid, idempotency_key="unlock-idem")
        second = store.create_wallet_unlock_pledge(uid, idempotency_key="unlock-idem")
        assert second["pledge_id"] == first["pledge_id"]
        assert len(store.wallet_unlock_pledges(uid)) == 1
        assert store.thc_balance(uid)["available"] == "0.000000"

    def test_failed_wallet_factory_can_release_and_restore_balance(self, store, user_a):
        uid = user_a["earn_user_id"]
        _seed_thc_confirmed(store, uid, "10025.000000")
        pledge = store.create_wallet_unlock_pledge(uid, idempotency_key="unlock-release")
        released = store.release_wallet_unlock_pledge(uid, pledge["pledge_id"])
        assert released["status"] == "released"
        assert store.thc_balance(uid)["available"] == "10025.000000"
        assert store.release_wallet_unlock_pledge(uid, pledge["pledge_id"])["status"] == "released"

    def test_settlement_commits_pledge_and_cannot_be_released(self, store, user_a):
        uid = user_a["earn_user_id"]
        _seed_thc_confirmed(store, uid, "10025.000000")
        pledge = store.create_wallet_unlock_pledge(uid, idempotency_key="unlock-settle")
        address = "THR" + "a" * 40
        settled = store.settle_wallet_unlock_pledge(
            uid, pledge["pledge_id"], wallet_address=address,
            wallet_creation_ref="wallet-factory:one",
        )
        assert settled["status"] == "settled"
        assert settled["wallet_address"] == address.upper()
        assert store.thc_balance(uid)["available"] == "0.000000"
        assert store.settle_wallet_unlock_pledge(
            uid, pledge["pledge_id"], wallet_address=address,
            wallet_creation_ref="wallet-factory:one",
        )["status"] == "settled"
        with pytest.raises(EarnError, match="invalid_wallet_unlock_pledge_transition"):
            store.release_wallet_unlock_pledge(uid, pledge["pledge_id"])

    def test_settlement_requires_valid_wallet_and_factory_receipt(self, store, user_a):
        uid = user_a["earn_user_id"]
        _seed_thc_confirmed(store, uid, "10025.000000")
        pledge = store.create_wallet_unlock_pledge(uid, idempotency_key="unlock-validate")
        with pytest.raises(EarnError, match="wallet_creation_ref_required"):
            store.settle_wallet_unlock_pledge(
                uid, pledge["pledge_id"], wallet_address="THR" + "b" * 40,
                wallet_creation_ref="",
            )
        with pytest.raises(EarnError):
            store.settle_wallet_unlock_pledge(
                uid, pledge["pledge_id"], wallet_address="not-a-thr-wallet",
                wallet_creation_ref="wallet-factory:two",
            )

    def test_user_isolation_and_no_secret_fields(self, store, user_a, user_b):
        uid = user_a["earn_user_id"]
        _seed_thc_confirmed(store, uid, "10025.000000")
        # A public random identifier can coincidentally contain a secret-field
        # word. Pin a value that contains "pin" so this checks field names,
        # rather than incorrectly treating arbitrary field values as secrets.
        with patch("services.earn_account.secrets.token_urlsafe", return_value="public-pin-fragment"):
            pledge = store.create_wallet_unlock_pledge(uid, idempotency_key="unlock-isolation")
        assert store.wallet_unlock_pledges(user_b["earn_user_id"]) == []
        details = store.wallet_unlock_pledges(uid)
        assert "pin" in pledge["pledge_id"]
        for forbidden in ("private_key", "seed", "pin", "biometric", "recovery"):
            assert all(forbidden not in str(field).lower() for row in details for field in row)
        with pytest.raises(EarnError, match="wallet_unlock_pledge_not_found"):
            store.release_wallet_unlock_pledge(user_b["earn_user_id"], pledge["pledge_id"])


# ══════════════════════════════════════════════════════════════════════════
# External BTC cashout — one Earn reservation, node proof before settlement
# ══════════════════════════════════════════════════════════════════════════

class _VerifiedBtcPayment:
    def __init__(self, *, confirmed=True, txid="a" * 64, amount_sat=2500):
        self.confirmed = confirmed
        self.txid = txid
        self.amount_sat = amount_sat


class _FakeBtcVerifier:
    def __init__(self, proof):
        self.proof = proof
        self.calls = []

    def verify_tx(self, **kwargs):
        self.calls.append(kwargs)
        return self.proof


class TestExternalBtcCashoutReservations:
    _ADDRESS = "1BoatSLRHtKNngkdXEeobR76b53LETtpyT"
    _TXID = "a" * 64

    @staticmethod
    def _request(store, uid, *, gross="100000.000000", fee_bps=800,
                 sats=2500, key="cashout-1"):
        return store.create_external_btc_cashout(
            uid, btc_address=TestExternalBtcCashoutReservations._ADDRESS,
            gross_thc=gross, fee_bps=fee_bps, btc_amount_sat=sats,
            quote_ref="quote:provider:2026-11-14:1", idempotency_key=key,
        )

    def test_external_btc_requires_one_hundred_thousand_cleared_thc(self, store, user_a):
        uid = user_a["earn_user_id"]
        _seed_thc_confirmed(store, uid, "99999.999999")
        with pytest.raises(EarnError, match="btc_cashout_minimum_not_met"):
            self._request(store, uid, gross="99999.999999")
        assert store.external_btc_cashouts(uid) == []

    def test_cashout_reserves_the_same_authoritative_thc_balance(self, store, user_a):
        uid = user_a["earn_user_id"]
        _seed_thc_confirmed(store, uid, "100100.000000")
        request = self._request(store, uid)
        assert request["state"] == "reserved"
        assert store.thc_balance(uid)["reserved"] == "100000.000000"
        assert store.thc_balance(uid)["available"] == "100.000000"
        with pytest.raises(EarnError, match="insufficient_thc_balance"):
            _stake_thc_with_fee(store, uid, "pool_thc_loyalty", "100")

    def test_fee_policy_is_bounded_at_eight_to_eighteen_percent(self, store, user_a):
        uid = user_a["earn_user_id"]
        _seed_thc_confirmed(store, uid, "100000.000000")
        with pytest.raises(EarnError, match="btc_cashout_fee_out_of_bounds"):
            self._request(store, uid, fee_bps=799)
        with pytest.raises(EarnError, match="btc_cashout_fee_out_of_bounds"):
            self._request(store, uid, fee_bps=1801)

    def test_settlement_needs_begin_then_exact_node_proof(self, store, user_a):
        uid = user_a["earn_user_id"]
        _seed_thc_confirmed(store, uid, "100000.000000")
        request = self._request(store, uid, sats=2500)
        with pytest.raises(EarnError, match="invalid_btc_cashout_transition"):
            store.settle_external_btc_cashout(
                uid, request["cashout_id"], btc_txid=self._TXID,
                verifier=_FakeBtcVerifier(_VerifiedBtcPayment(amount_sat=2500)),
            )
        started = store.begin_external_btc_cashout(uid, request["cashout_id"])
        assert started["state"] == "settling"
        verifier = _FakeBtcVerifier(_VerifiedBtcPayment(amount_sat=2500))
        settled = store.settle_external_btc_cashout(
            uid, request["cashout_id"], btc_txid=self._TXID, verifier=verifier,
        )
        assert settled["state"] == "settled"
        assert settled["btc_txid"] == self._TXID
        assert verifier.calls == [{
            "txid": self._TXID, "expected_address": self._ADDRESS,
            "expected_amount_sat": 2500,
        }]
        assert store.thc_balance(uid)["available"] == "0.000000"

    def test_wrong_amount_or_unconfirmed_node_result_never_settles(self, store, user_a):
        uid = user_a["earn_user_id"]
        _seed_thc_confirmed(store, uid, "100000.000000")
        request = self._request(store, uid, sats=2500)
        store.begin_external_btc_cashout(uid, request["cashout_id"])
        with pytest.raises(EarnError, match="btc_cashout_amount_mismatch"):
            store.settle_external_btc_cashout(
                uid, request["cashout_id"], btc_txid=self._TXID,
                verifier=_FakeBtcVerifier(_VerifiedBtcPayment(amount_sat=2499)),
            )
        with pytest.raises(EarnError, match="btc_cashout_not_node_verified"):
            store.settle_external_btc_cashout(
                uid, request["cashout_id"], btc_txid=self._TXID,
                verifier=_FakeBtcVerifier(_VerifiedBtcPayment(confirmed=False, amount_sat=2500)),
            )
        assert store.external_btc_cashouts(uid)[0]["state"] == "settling"

    def test_release_is_safe_only_before_signer_handoff(self, store, user_a):
        uid = user_a["earn_user_id"]
        _seed_thc_confirmed(store, uid, "100000.000000")
        request = self._request(store, uid)
        released = store.release_external_btc_cashout(uid, request["cashout_id"])
        assert released["state"] == "released"
        assert store.thc_balance(uid)["available"] == "100000.000000"
        second = self._request(store, uid, key="cashout-2")
        store.begin_external_btc_cashout(uid, second["cashout_id"])
        store.mark_external_btc_cashout_uncertain(
            uid, second["cashout_id"], btc_txid=self._TXID,
        )
        with pytest.raises(EarnError, match="btc_cashout_reconciliation_required"):
            store.release_external_btc_cashout(uid, second["cashout_id"])


# Gym offerwall discovery is navigation-only, never an Earn ledger credit.
def test_t2e_gym_discovery_requires_earn_authentication(client):
    with patch.dict(os.environ, {
        "T2E_OFFERWALL_ENABLED": "1",
        "T2E_PUBLIC_URL": "https://gym.example.org/challenges",
    }, clear=False):
        assert client.get("/api/earn/t2e/discovery").status_code == 401


def test_t2e_gym_discovery_is_eligibility_only_and_feature_gated(client, user_a):
    token = _login(client)
    auth = _auth(token)
    with patch.dict(os.environ, {
        "T2E_OFFERWALL_ENABLED": "1",
        "T2E_PUBLIC_URL": "https://gym.example.org/challenges",
    }, clear=False):
        providers = client.get("/api/earn/providers", headers=auth).get_json()["providers"]
        gym = next(p for p in providers if p["id"] == "train2earn")
        assert gym["enabled"] is True
        result = client.get("/api/earn/t2e/discovery", headers=auth)
        assert result.status_code == 200
        payload = result.get_json()
        assert payload["url"] == "https://gym.example.org/challenges"
        assert payload["reward_mode"] == "eligibility_only"
        assert payload["thc_credit_enabled"] is False
        assert payload["wallet_required"] is False
    with patch.dict(os.environ, {
        "T2E_OFFERWALL_ENABLED": "0",
        "T2E_PUBLIC_URL": "https://gym.example.org/challenges",
    }, clear=False):
        result = client.get("/api/earn/t2e/discovery", headers=auth)
        assert result.status_code == 503
        assert result.get_json()["error"] == "gym_offerwall_not_enabled"


@pytest.mark.parametrize("unsafe_url", [
    "http://gym.example.org/challenges",
    "https://localhost/challenges",
    "https://127.0.0.1/challenges",
    "https://internal.local/challenges",
    "https://alice:password@gym.example.org/challenges",
    "https://gym.example.org/challenges#secret",
])
def test_t2e_gym_discovery_rejects_unsafe_urls(client, user_a, unsafe_url):
    token = _login(client)
    with patch.dict(os.environ, {
        "T2E_OFFERWALL_ENABLED": "1", "T2E_PUBLIC_URL": unsafe_url,
    }, clear=False):
        result = client.get("/api/earn/t2e/discovery", headers=_auth(token))
        assert result.status_code == 503
        providers = client.get("/api/earn/providers", headers=_auth(token)).get_json()["providers"]
        assert not next(p["enabled"] for p in providers if p["id"] == "train2earn")
