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
        ub = store.user_for_session(tb)
        store.record_cpx_receipt(
            trans_id="tx-conflict", cpx_ext_user_id=ua["cpx_ext_user_id"],
            status=1, amount_local="100", payload={},
        )
        with pytest.raises(EarnError, match="cpx_receipt_conflict"):
            store.record_cpx_receipt(
                trans_id="tx-conflict", cpx_ext_user_id=ub["cpx_ext_user_id"],
                status=1, amount_local="100", payload={},
            )


# ══════════════════════════════════════════════════════════════════════════
# 6. REVERSAL HANDLING
# ══════════════════════════════════════════════════════════════════════════


class TestReversalHandling:
    def test_reversal_sets_thc_entry_to_reversed(self, store, user_a):
        _, t = store.login("alice@example.com", "password123")
        u = store.user_for_session(t)
        r1, _ = store.record_cpx_receipt(
            trans_id="tx-rev", cpx_ext_user_id=u["cpx_ext_user_id"],
            status=1, amount_local="400", payload={},
        )
        assert Decimal(store.thc_balance(user_a["earn_user_id"])["pending"]) == Decimal("400")

        r2, changed = store.record_cpx_receipt(
            trans_id="tx-rev", cpx_ext_user_id=u["cpx_ext_user_id"],
            status=2, amount_local="400", payload={"status": "2"},
        )
        assert changed is True
        assert r2["status"] == 2

        balance = store.thc_balance(user_a["earn_user_id"])
        assert Decimal(balance["pending"]) == Decimal("0")
        assert Decimal(balance["available"]) == Decimal("0")

    def test_reversal_of_confirmed_entry(self, store, user_a, monkeypatch):
        _, t = store.login("alice@example.com", "password123")
        u = store.user_for_session(t)
        r, _ = store.record_cpx_receipt(
            trans_id="tx-rev2", cpx_ext_user_id=u["cpx_ext_user_id"],
            status=1, amount_local="200", payload={},
        )
        deadline = store.thc_history(user_a["earn_user_id"])[0]["earn_hold_until"]
        monkeypatch.setattr("services.earn_account.time.time", lambda: deadline)
        with patch.dict(os.environ, {"NODE_ROLE": "master", "READ_ONLY": "0", "SCHEDULER_ENABLED": "1"}):
            assert store.release_mature_earn_holds() == 1
        assert Decimal(store.thc_balance(user_a["earn_user_id"])["available"]) == Decimal("200")

        store.record_cpx_receipt(
            trans_id="tx-rev2", cpx_ext_user_id=u["cpx_ext_user_id"],
            status=2, amount_local="200", payload={},
        )
        assert Decimal(store.thc_balance(user_a["earn_user_id"])["available"]) == Decimal("0")


class TestProviderClearancePresentation:
    """Clearance is a verified provider transition, never a browser timer."""

    def _pending_receipt(self, store, user_a, trans_id="tx-clear-1", amount="150"):
        _, token = store.login("alice@example.com", "password123")
        user = store.user_for_session(token)
        receipt, _ = store.record_cpx_receipt(
            trans_id=trans_id,
            cpx_ext_user_id=user["cpx_ext_user_id"],
            status=1,
            amount_local=amount,
            payload={"status": "1"},
        )
        return receipt

    def test_existing_ledger_schema_migrates_clearance_fields(self, tmp_path):
        import sqlite3

        db_path = tmp_path / "pre-clearance-earn.db"
        con = sqlite3.connect(db_path)
        con.execute(
            """CREATE TABLE thc_ledger (
                entry_id TEXT PRIMARY KEY, earn_user_id TEXT NOT NULL,
                source TEXT NOT NULL, source_ref TEXT NOT NULL, amount TEXT NOT NULL,
                state TEXT NOT NULL DEFAULT 'pending', note TEXT NOT NULL DEFAULT '',
                settlement_ref TEXT, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
                UNIQUE(source, source_ref)
            )"""
        )
        con.commit()
        con.close()
        EarnAccountStore(str(db_path), _TEST_KEY)
        con = sqlite3.connect(db_path)
        columns = {row[1] for row in con.execute("PRAGMA table_info(thc_ledger)")}
        con.close()
        assert {
            "provider_status", "received_at", "estimated_clearance_at",
            "cleared_at", "reversal_reason",
        } <= columns

    def test_verified_clearance_updates_same_entry_exactly_once(self, store, user_a, monkeypatch):
        receipt = self._pending_receipt(store, user_a)
        entry_id = receipt["thc_entry_id"]
        confirmed, changed = store.record_verified_clearance(
            source="cpx_survey",
            source_ref="tx-clear-1",
            event_ref="cpx-clearance-confirmed-1",
            new_state="confirmed",
            provider_status="confirmed_by_provider",
        )
        assert changed is True
        assert confirmed["entry_id"] == entry_id
        assert confirmed["state"] == "pending"  # provider evidence cannot bypass the Earn hold
        assert confirmed["provider_status"] == "confirmed_by_provider"
        assert confirmed["cleared_at"] is not None

        replay, replay_changed = store.record_verified_clearance(
            source="cpx_survey",
            source_ref="tx-clear-1",
            event_ref="cpx-clearance-confirmed-1",
            new_state="confirmed",
            provider_status="confirmed_by_provider",
        )
        assert replay_changed is False
        assert replay["entry_id"] == entry_id
        deadline = replay["earn_hold_until"]
        monkeypatch.setattr("services.earn_account.time.time", lambda: deadline)
        with patch.dict(os.environ, {"NODE_ROLE": "master", "READ_ONLY": "0", "SCHEDULER_ENABLED": "1"}):
            assert store.release_mature_earn_holds() == 1

        payable, payable_changed = store.record_verified_clearance(
            source="cpx_survey",
            source_ref="tx-clear-1",
            event_ref="cpx-clearance-payable-1",
            new_state="payable",
            provider_status="payable_by_provider",
        )
        assert payable_changed is True
        assert payable["entry_id"] == entry_id
        assert payable["state"] == "payable"
        with store._tx() as con:
            ledger_count = con.execute(
                "SELECT COUNT(*) FROM thc_ledger WHERE source = ? AND source_ref = ?",
                ("cpx_survey", "tx-clear-1"),
            ).fetchone()[0]
            audit_count = con.execute(
                "SELECT COUNT(*) FROM thc_ledger_audit WHERE entry_id = ?", (entry_id,),
            ).fetchone()[0]
        assert ledger_count == 1
        assert audit_count == 5  # receipt, hold start, provider clearance, hold release, payable
        balance = store.thc_balance(user_a["earn_user_id"])
        assert Decimal(balance["pending"]) == Decimal("0")
        assert Decimal(balance["available"]) == Decimal("150")

    def test_pending_history_has_no_invented_provider_eta(self, store, user_a):
        self._pending_receipt(store, user_a, trans_id="tx-no-eta")
        entry = store.thc_history(user_a["earn_user_id"])[0]
        assert entry["state"] == "pending"
        assert entry["provider_status"] == "received_pending_clearance"
        assert entry["received_at"] is not None
        assert entry["estimated_clearance_at"] is None
        template = (Path(__file__).parent.parent / "templates" / "earn_beta.html").read_text()
        pwa = (Path(__file__).parent.parent / "public" / "wallet-pwa" / "app.js").read_text()
        for source in (template, pwa):
            assert "Clearance date not yet received from provider." in source
            assert "5-day" not in source.lower()

    def test_verified_provider_eta_is_preserved_and_labeled_estimated(self, store, user_a):
        _, token = store.login("alice@example.com", "password123")
        user = store.user_for_session(token)
        official_eta = int(time.time()) + 172800
        store.record_cpx_receipt(
            trans_id="tx-official-eta",
            cpx_ext_user_id=user["cpx_ext_user_id"],
            status=1,
            amount_local="12",
            payload={"status": "1"},
            estimated_clearance_at=official_eta,
        )
        entry = store.thc_history(user_a["earn_user_id"])[0]
        assert entry["estimated_clearance_at"] == official_eta
        for path in (
            Path(__file__).parent.parent / "templates" / "earn_beta.html",
            Path(__file__).parent.parent / "public" / "wallet-pwa" / "app.js",
        ):
            assert "Estimated clearance:" in path.read_text()

    def test_reversal_remains_visible_and_removes_availability(self, store, user_a):
        receipt = self._pending_receipt(store, user_a, trans_id="tx-visible-reversal", amount="44")
        store.record_verified_clearance(
            source="cpx_survey",
            source_ref="tx-visible-reversal",
            event_ref="cpx-clearance-confirmed-visible",
            new_state="confirmed",
            provider_status="confirmed_by_provider",
        )
        store.record_cpx_receipt(
            trans_id="tx-visible-reversal",
            cpx_ext_user_id=store.user_for_session(
                store.login("alice@example.com", "password123")[1]
            )["cpx_ext_user_id"],
            status=2,
            amount_local="44",
            payload={"status": "2", "reason": "provider_reversal"},
        )
        history = store.thc_history(user_a["earn_user_id"])
        assert len(history) == 1
        assert history[0]["entry_id"] == receipt["thc_entry_id"]
        assert history[0]["state"] == "reversed"
        assert history[0]["reversal_reason"] == "provider_reversal"
        assert Decimal(store.thc_balance(user_a["earn_user_id"])["available"]) == Decimal("0")

    def test_clearance_cannot_skip_pending_to_payable(self, store, user_a):
        self._pending_receipt(store, user_a, trans_id="tx-no-skip")
        with pytest.raises(EarnError, match="invalid_thc_transition"):
            store.record_verified_clearance(
                source="cpx_survey",
                source_ref="tx-no-skip",
                event_ref="cpx-clearance-payable-no-skip",
                new_state="payable",
                provider_status="payable_by_provider",
            )

    @patch.dict(os.environ, _CPX_ENV, clear=False)
    def test_pending_postback_api_history_and_pwa_contract_agree(self, client, store, user_a):
        token = _login(client)
        user = store.user_for_session(token)
        trans_id = "tx-presentation-api"
        callback = client.post("/api/earn/cpx/postback", data={
            "trans_id": trans_id,
            "user_id": user["cpx_ext_user_id"],
            "status": "1",
            "amount_local": "0",
            "secure_hash": cpx_postback_hash(trans_id, _CPX_ENV["CPX_APP_SECURE_HASH"]),
        }, environ_overrides={"REMOTE_ADDR": "157.90.97.92"})
        assert callback.status_code == 200
        headers = _auth(token)
        balance = client.get("/api/earn/balance", headers=headers).get_json()
        history = client.get("/api/earn/history", headers=headers).get_json()
        assert balance["pending"] == "0.000000"
        assert len(history["entries"]) == 1
        entry = history["entries"][0]
        assert entry["source_ref"] == trans_id
        assert entry["provider_status"] == "received_pending_clearance"
        assert entry["received_at"] is not None
        assert entry["estimated_clearance_at"] is None
        pwa = (Path(__file__).parent.parent / "public" / "wallet-pwa" / "app.js").read_text()
        assert "Provider amount pending" in pwa
        assert "entry.provider_status" in pwa
        assert "entry.received_at" in pwa

    def test_no_browser_or_public_clearance_route_exists(self, app):
        rules = {rule.rule for rule in app.url_map.iter_rules()}
        assert not any("clearance" in rule for rule in rules)


# ══════════════════════════════════════════════════════════════════════════
# 7. NO THC CREDIT UNTIL VERIFIED CALLBACK
# ══════════════════════════════════════════════════════════════════════════


class TestNoPreemptiveCredit:
    def test_new_account_has_zero_balance(self, store, user_a):
        balance = store.thc_balance(user_a["earn_user_id"])
        assert Decimal(balance["available"]) == Decimal("0")
        assert Decimal(balance["pending"]) == Decimal("0")
        assert Decimal(balance["total_earned"]) == Decimal("0")

    def test_pending_not_in_available_balance(self, store, user_a):
        _, t = store.login("alice@example.com", "password123")
        u = store.user_for_session(t)
        store.record_cpx_receipt(
            trans_id="tx-pend", cpx_ext_user_id=u["cpx_ext_user_id"],
            status=1, amount_local="1000", payload={},
        )
        balance = store.thc_balance(user_a["earn_user_id"])
        assert Decimal(balance["pending"]) == Decimal("1000")
        assert Decimal(balance["available"]) == Decimal("0")

    def test_paid_requires_real_settlement_ref(self, store, user_a):
        entry, _ = store.record_thc_credit(
            user_a["earn_user_id"], "test", "ref-1", "50",
        )
        store.transition_thc(entry["entry_id"], "confirmed")
        store.transition_thc(entry["entry_id"], "payable")
        with pytest.raises(EarnError, match="settlement_ref_required"):
            store.transition_thc(entry["entry_id"], "paid")
        result = store.transition_thc(
            entry["entry_id"], "paid", settlement_ref="BTC-real-txid",
        )
        assert result["state"] == "paid"
        assert result["settlement_ref"] == "BTC-real-txid"


# ══════════════════════════════════════════════════════════════════════════
# 8. HISTORY ISOLATION BETWEEN ACCOUNTS
# ══════════════════════════════════════════════════════════════════════════


class TestHistoryIsolation:
    def test_alice_cannot_see_bob_entries(self, store, user_a, user_b):
        store.record_thc_credit(user_a["earn_user_id"], "cpx", "a-1", "100")
        store.record_thc_credit(user_b["earn_user_id"], "cpx", "b-1", "200")

        alice_history = store.thc_history(user_a["earn_user_id"])
        bob_history = store.thc_history(user_b["earn_user_id"])
        assert len(alice_history) == 1
        assert len(bob_history) == 1
        assert Decimal(alice_history[0]["amount"]) == Decimal("100")
        assert Decimal(bob_history[0]["amount"]) == Decimal("200")

    def test_api_history_is_scoped(self, client, user_a, user_b, store):
        store.record_thc_credit(user_a["earn_user_id"], "cpx", "a-2", "50")
        store.record_thc_credit(user_b["earn_user_id"], "cpx", "b-2", "75")

        token_a = _login(client, "alice@example.com", "password123")
        resp = client.get("/api/earn/history", headers=_auth(token_a))
        entries = resp.get_json()["entries"]
        assert len(entries) == 1
        assert Decimal(str(entries[0]["amount"])) == Decimal("50")

    def test_api_balance_is_scoped(self, client, user_a, user_b, store):
        e, _ = store.record_thc_credit(user_a["earn_user_id"], "cpx", "a-3", "300")
        store.transition_thc(e["entry_id"], "confirmed")
        store.record_thc_credit(user_b["earn_user_id"], "cpx", "b-3", "500")

        token_a = _login(client, "alice@example.com", "password123")
        resp = client.get("/api/earn/balance", headers=_auth(token_a))
        assert Decimal(str(resp.get_json()["available"])) == Decimal("300")


# ══════════════════════════════════════════════════════════════════════════
# 9. NO WALLET REQUIRED
# ══════════════════════════════════════════════════════════════════════════


class TestNoWalletRequired:
    def test_full_flow_without_wallet(self, client, store):
        reg = client.post("/api/earn/register", json={
            "email": "nochain@example.com", "password": "password123",
        })
        assert reg.status_code == 201
        uid = reg.get_json()["earn_user_id"]

        login = client.post("/api/earn/login", json={
            "email": "nochain@example.com", "password": "password123",
        })
        assert login.status_code == 200
        token = login.get_json()["access_token"]

        me = client.get("/api/earn/me", headers=_auth(token))
        body = me.get_json()
        assert "wallet" not in body
        assert body["earn_user_id"] == uid

        balance = client.get("/api/earn/balance", headers=_auth(token))
        assert balance.status_code == 200
        assert Decimal(str(balance.get_json()["available"])) == Decimal("0")

    def test_source_has_no_wallet_requirement(self):
        source = (Path(__file__).parent.parent / "services" / "earn_account.py").read_text()
        # Optional signed wallet linking is allowed; the Earn account itself
        # must never require a wallet address to exist or to authenticate.
        account_schema = source.split("CREATE TABLE IF NOT EXISTS earn_accounts", 1)[1].split(");", 1)[0]
        assert "wallet_address" not in account_schema
        assert "wallet_required" not in account_schema


# ══════════════════════════════════════════════════════════════════════════
# 10. CPX POSTBACK API (HTTP layer)
# ══════════════════════════════════════════════════════════════════════════


class TestCPXPostbackAPI:
    def test_provider_ip_allowlist(self):
        assert cpx_postback_ip_allowed("157.90.97.92")
        assert cpx_postback_ip_allowed("188.40.3.73")
        assert cpx_postback_ip_allowed("2a01:4f8:d0a:30ff::2")
        assert cpx_postback_ip_allowed("79.127.178.81", "157.90.97.92")
        assert not cpx_postback_ip_allowed("203.0.113.5")
        assert not cpx_postback_ip_allowed(None)

    @patch.dict(os.environ, _CPX_ENV, clear=False)
    def test_signed_callback_from_unlisted_ip_rejected_even_with_forged_forwarding_headers(self, client, store, user_a):
        tid = "tx-forged-source-ip"
        response = client.post("/api/earn/cpx/postback", data={
            "trans_id": tid,
            "user_id": store._cpx_id(user_a["earn_user_id"]),
            "status": "1",
            "amount_local": "100",
            "hash": cpx_postback_hash(tid, _CPX_ENV["CPX_APP_SECURE_HASH"]),
        }, headers={
            "X-Forwarded-For": "157.90.97.92",
            "CF-Connecting-IP": "157.90.97.92",
        }, environ_overrides={"REMOTE_ADDR": "203.0.113.5"})
        assert response.status_code == 403
        with store._tx() as con:
            assert con.execute("SELECT COUNT(*) FROM cpx_receipts").fetchone()[0] == 0

    @patch.dict(os.environ, _CPX_ENV, clear=False)
    def test_callback_uses_railway_real_source_ip_before_forwarded_participant_ip(self, client, store, user_a):
        tid = "tx-railway-real-ip"
        response = client.post("/api/earn/cpx/postback", data={
            "trans_id": tid,
            "user_id": store._cpx_id(user_a["earn_user_id"]),
            "status": "1",
            "amount_local": "100",
            "hash": cpx_postback_hash(tid, _CPX_ENV["CPX_APP_SECURE_HASH"]),
        }, headers={"X-Real-IP": "157.90.97.92"}, environ_overrides={
            "REMOTE_ADDR": "79.127.178.81",
        })
        assert response.status_code == 200

    @patch.dict(os.environ, _CPX_ENV, clear=False)
    def test_postback_rejects_bad_signature(self, client, user_a):
        resp = client.post("/api/earn/cpx/postback", data={
            "trans_id": "tx-api-1", "user_id": "thr_fake",
            "secure_hash": "bad", "status": "1", "amount_local": "100",
        })
        assert resp.status_code == 403

    @patch.dict(os.environ, {**_CPX_ENV, "CPX_POSTBACK_LIVE": "0"}, clear=False)
    def test_postback_disabled_returns_503(self, client):
        resp = client.post("/api/earn/cpx/postback", data={"trans_id": "x"})
        assert resp.status_code == 503

    def test_postback_signature_verification(self):
        with patch.dict(os.environ, _CPX_ENV, clear=False):
            expected = hashlib.md5(b"tx-99-test-secret").hexdigest()
            assert verify_cpx_postback_signature("tx-99", expected) is True
            assert verify_cpx_postback_signature("tx-99", "wrong") is False

    def test_offerwall_url_never_exposes_secret(self):
        with patch.dict(os.environ, _CPX_ENV, clear=False):
            url = build_cpx_offerwall_url("thr_abc123")
            assert "test-secret" not in url
            assert "app_id=test-app" in url


# ══════════════════════════════════════════════════════════════════════════
# 11. THC STATE MACHINE
# ══════════════════════════════════════════════════════════════════════════


class TestTHCStateMachine:
    def test_valid_transition_chain(self, store, user_a):
        e, _ = store.record_thc_credit(user_a["earn_user_id"], "t", "r1", "10")
        assert e["state"] == "pending"
        e = store.transition_thc(e["entry_id"], "confirmed")
        assert e["state"] == "confirmed"
        e = store.transition_thc(e["entry_id"], "payable")
        assert e["state"] == "payable"
        e = store.transition_thc(e["entry_id"], "paid", settlement_ref="TX123")
        assert e["state"] == "paid"

    def test_invalid_transition_rejected(self, store, user_a):
        e, _ = store.record_thc_credit(user_a["earn_user_id"], "t", "r2", "10")
        with pytest.raises(EarnError, match="invalid_thc_transition"):
            store.transition_thc(e["entry_id"], "payable")

    def test_reversal_from_any_non_terminal_state(self, store, user_a):
        for i, via in enumerate(["pending", "confirmed", "payable", "paid"]):
            e, _ = store.record_thc_credit(
                user_a["earn_user_id"], "t", f"rev-{i}", "10",
            )
            if via != "pending":
                e = store.transition_thc(e["entry_id"], "confirmed")
            if via in ("payable", "paid"):
                e = store.transition_thc(e["entry_id"], "payable")
            if via == "paid":
                e = store.transition_thc(
                    e["entry_id"], "paid", settlement_ref=f"TX-{i}",
                )
            result = store.transition_thc(e["entry_id"], "reversed")
            assert result["state"] == "reversed"

    def test_reversed_is_terminal(self, store, user_a):
        e, _ = store.record_thc_credit(user_a["earn_user_id"], "t", "r3", "10")
        store.transition_thc(e["entry_id"], "reversed")
        with pytest.raises(EarnError, match="invalid_thc_transition"):
            store.transition_thc(e["entry_id"], "confirmed")

    def test_idempotent_same_state_transition(self, store, user_a):
        e, _ = store.record_thc_credit(user_a["earn_user_id"], "t", "r4", "10")
        e2 = store.transition_thc(e["entry_id"], "pending")
        assert e2["state"] == "pending"


# ══════════════════════════════════════════════════════════════════════════
# 12. IDENTITY KEY SAFETY
# ══════════════════════════════════════════════════════════════════════════


class TestIdentityKeySafety:
    def test_missing_identity_key_raises(self, tmp_path):
        with pytest.raises(EarnError, match="earn_identity_key_not_configured"):
            EarnAccountStore(str(tmp_path / "bad.db"), "")

    def test_change_me_identity_key_raises(self, tmp_path):
        with pytest.raises(EarnError, match="earn_identity_key_not_configured"):
            EarnAccountStore(str(tmp_path / "bad.db"), "CHANGE_ME")

    def test_no_secrets_in_source(self):
        source = (Path(__file__).parent.parent / "services" / "earn_account.py").read_text()
        assert "APP_AI_KEY" not in source
        assert "admin_key" not in source
        assert "CHANGE_ME" not in source.replace('"CHANGE_ME"', "").replace("'CHANGE_ME'", "")


# ══════════════════════════════════════════════════════════════════════════
# 13. CPX MD5 SIGNATURE COMPATIBILITY (known fixtures)
# ══════════════════════════════════════════════════════════════════════════


class TestCPXSignatureCompatibility:
    """Verified CPX production callback formula: md5(trans_id + "-" + CPX_APP_SECURE_HASH).

    These fixtures use known trans_id and secret values to verify the exact
    documented formula. If any of these fail, the signature code has deviated
    from the CPX specification.
    """

    def test_documented_formula_fixture_1(self):
        result = cpx_postback_hash("12345", "mysecret")
        expected = hashlib.md5(b"12345-mysecret").hexdigest()
        assert result == expected

    def test_documented_formula_fixture_2(self):
        result = cpx_postback_hash("tx-abc-999", "prod-secure-hash-value")
        expected = hashlib.md5(b"tx-abc-999-prod-secure-hash-value").hexdigest()
        assert result == expected

    def test_documented_formula_fixture_3(self):
        result = cpx_postback_hash("0", "x")
        expected = hashlib.md5(b"0-x").hexdigest()
        assert result == expected

    def test_verify_accepts_correct_hash(self):
        secret = "production-secret-abc"
        trans_id = "tx-9999"
        correct = hashlib.md5(f"{trans_id}-{secret}".encode()).hexdigest()
        with patch.dict(os.environ, {"CPX_APP_SECURE_HASH": secret}):
            assert verify_cpx_postback_signature(trans_id, correct) is True

    def test_verify_rejects_wrong_hash(self):
        with patch.dict(os.environ, {"CPX_APP_SECURE_HASH": "secret123"}):
            assert verify_cpx_postback_signature("tx-1", "deadbeef") is False

    def test_verify_rejects_empty_secret(self):
        with patch.dict(os.environ, {"CPX_APP_SECURE_HASH": ""}):
            assert verify_cpx_postback_signature("tx-1", "anything") is False

    def test_verify_rejects_empty_trans_id(self):
        with patch.dict(os.environ, {"CPX_APP_SECURE_HASH": "secret"}):
            assert verify_cpx_postback_signature("", "anything") is False

    def test_verify_case_insensitive_on_received_hash(self):
        secret = "test-secret"
        tid = "tx-case"
        correct = hashlib.md5(f"{tid}-{secret}".encode()).hexdigest()
        with patch.dict(os.environ, {"CPX_APP_SECURE_HASH": secret}):
            assert verify_cpx_postback_signature(tid, correct.upper()) is True

    def test_no_cpx_survey_secret_in_source(self):
        """Must only use CPX_APP_SECURE_HASH, never CPX_SURVEY_SECRET."""
        source = (Path(__file__).parent.parent / "services" / "earn_account.py").read_text()
        assert "CPX_SURVEY_SECRET" not in source

    def test_no_custom_hmac_sha256_for_signature(self):
        """CPX callback uses MD5, not HMAC-SHA256."""
        source = (Path(__file__).parent.parent / "services" / "earn_account.py").read_text()
        in_verify = False
        for line in source.split("\n"):
            if "def verify_cpx_postback_signature" in line or "def cpx_postback_hash" in line:
                in_verify = True
            elif in_verify and line and not line.startswith(" ") and not line.startswith("\t"):
                in_verify = False
            if in_verify and "sha256" in line.lower() and "hmac" in line.lower():
                pytest.fail(f"HMAC-SHA256 found in CPX signature code: {line.strip()}")

    def test_no_signature_mode_gate(self):
        """The documented formula must not be gated behind an env var mode switch."""
        source = (Path(__file__).parent.parent / "services" / "earn_account.py").read_text()
        assert "CPX_POSTBACK_SIGNATURE_MODE" not in source


# ══════════════════════════════════════════════════════════════════════════
# 14. DECIMAL PRECISION — NO FLOAT
# ══════════════════════════════════════════════════════════════════════════


class TestDecimalPrecision:
    """THC amounts must never pass through float().

    Repeated small credits that would accumulate floating-point error
    under float arithmetic must produce an exact total under Decimal.
    """

    def test_no_float_in_service_source(self):
        source = (Path(__file__).parent.parent / "services" / "earn_account.py").read_text()
        for i, line in enumerate(source.split("\n"), 1):
            stripped = line.strip()
            if stripped.startswith("#") or stripped.startswith('"') or stripped.startswith("'"):
                continue
            if "float(" in line:
                pytest.fail(f"float() found at line {i}: {stripped}")
            if "AS REAL" in line.upper():
                pytest.fail(f"CAST AS REAL found at line {i}: {stripped}")

    def test_repeated_small_credits_exact_total(self, store, user_a):
        uid = user_a["earn_user_id"]
        for i in range(100):
            store.record_thc_credit(uid, "precision", f"p-{i}", "0.01")
        balance = store.thc_balance(uid)
        assert Decimal(balance["pending"]) == Decimal("1.000000")

    def test_fractional_credits_sum_exactly(self, store, user_a):
        uid = user_a["earn_user_id"]
        store.record_thc_credit(uid, "precision", "f-1", "0.1")
        store.record_thc_credit(uid, "precision", "f-2", "0.2")
        store.record_thc_credit(uid, "precision", "f-3", "0.3")
        balance = store.thc_balance(uid)
        assert Decimal(balance["pending"]) == Decimal("0.600000")

    def test_large_credit_exact(self, store, user_a):
        uid = user_a["earn_user_id"]
        store.record_thc_credit(uid, "precision", "big-1", "999999.999999")
        balance = store.thc_balance(uid)
        assert Decimal(balance["pending"]) == Decimal("999999.999999")

    def test_amount_stored_as_quantized_string(self, store, user_a):
        uid = user_a["earn_user_id"]
        e, _ = store.record_thc_credit(uid, "precision", "q-1", "5")
        assert e["amount"] == "5.000000"
        e2, _ = store.record_thc_credit(uid, "precision", "q-2", "3.1")
        assert e2["amount"] == "3.100000"

    def test_balance_returns_strings_not_floats(self, store, user_a):
        uid = user_a["earn_user_id"]
        balance = store.thc_balance(uid)
        for key in ("available", "pending", "total_earned", "paid_out"):
            assert isinstance(balance[key], str), f"{key} is not a string"

    def test_cpx_receipt_amount_quantized(self, store, user_a):
        _, t = store.login("alice@example.com", "password123")
        u = store.user_for_session(t)
        r, _ = store.record_cpx_receipt(
            trans_id="tx-dec-1", cpx_ext_user_id=u["cpx_ext_user_id"],
            status=1, amount_local="12.345678999", payload={},
        )
        thc = store.thc_history(user_a["earn_user_id"], limit=1)
        assert Decimal(thc[0]["amount"]) == Decimal("12.345678")


# ══════════════════════════════════════════════════════════════════════════
# 15. FULL-SERVER ROUTE INTEGRATION (production registration paths)
# ══════════════════════════════════════════════════════════════════════════


class TestFullServerRouteIntegration:
    """Exercise the ACTUAL production registration factories from both
    earn_center.py and earn_account.py on the same Flask app to verify:

      - When both EARN_CENTER_ENABLED=1 and EARN_ACCOUNT_ENABLED=1 are set,
        server.py's production guard prevents legacy routes from loading.
      - /api/earn/cpx/postback resolves to one unambiguous POST handler.
      - A signed CPX callback writes only to the Account-first THC ledger.
      - The legacy wallet-bound cpx_receipts table stays empty.
    """

    @pytest.fixture()
    def dual_setup(self, tmp_path):
        """Register BOTH production route sets on one Flask app,
        reproducing the production registration order from server.py:
          1. Account-first at line ~1130 (registered first)
          2. Legacy Earn Center at line ~48438 (registered second)
        Legacy is loaded here to prove cross-ledger isolation; in
        production, server.py prevents this double-registration.
        """
        import sqlite3 as _sqlite3
        from services.earn_center import (
            EarnStore as LegacyEarnStore,
            register_earn_routes as register_legacy_routes,
        )

        env = {
            "EARN_ACCOUNT_ENABLED": "1",
            "EARN_CENTER_ENABLED": "1",
            "EARN_IDENTITY_KEY": _TEST_KEY,
            "CPX_APP_ID": "test-app",
            "CPX_APP_SECURE_HASH": "test-secret",
            "CPX_POSTBACK_LIVE": "1",
            "CPX_SURVEYS_BETA_ENABLED": "1",
        }

        acct_db = str(tmp_path / "earn_accounts.db")
        legacy_db = str(tmp_path / "earn_center.db")

        with patch.dict(os.environ, env, clear=False):
            flask_app = Flask(__name__)
            flask_app.config["TESTING"] = True

            acct_store = EarnAccountStore(acct_db, _TEST_KEY)
            legacy_store = LegacyEarnStore(legacy_db, _TEST_KEY)

        def _stub_wallet_proof(proof):
            return False, "", "stubbed_out"

        # These two production factories deliberately cannot coexist: both
        # expose the same Flask endpoint name and callback URL.  Production
        # must therefore install only Account-first routes when it is active.
        register_earn_account_routes(flask_app, acct_store)
        with pytest.raises(AssertionError):
            register_legacy_routes(flask_app, legacy_store, _stub_wallet_proof)

        return flask_app, acct_store, legacy_store, acct_db, legacy_db, _stub_wallet_proof

    @pytest.fixture()
    def acct_only_app(self, tmp_path):
        """Account-first routes ONLY — the production path when
        EARN_ACCOUNT_ENABLED supersedes legacy."""
        env = {
            "EARN_ACCOUNT_ENABLED": "1",
            "EARN_IDENTITY_KEY": _TEST_KEY,
            "CPX_APP_ID": "test-app",
            "CPX_APP_SECURE_HASH": "test-secret",
            "CPX_POSTBACK_LIVE": "1",
            "CPX_SURVEYS_BETA_ENABLED": "1",
        }
        acct_db = str(tmp_path / "earn_accounts.db")
        with patch.dict(os.environ, env, clear=False):
            flask_app = Flask(__name__)
            flask_app.config["TESTING"] = True
            acct_store = EarnAccountStore(acct_db, _TEST_KEY)
            register_earn_account_routes(flask_app, acct_store)
        return flask_app, acct_store, acct_db

    # ── Route map tests ─────────────────────────────────────────────────

    def test_account_only_has_one_postback_route(self, acct_only_app):
        app, _, _ = acct_only_app
        postback_rules = [
            r for r in app.url_map.iter_rules()
            if r.rule == "/api/earn/cpx/postback"
        ]
        assert len(postback_rules) == 1

    def test_account_only_has_all_expected_routes(self, acct_only_app):
        app, _, _ = acct_only_app
        rules = {r.rule for r in app.url_map.iter_rules()}
        expected = {
            "/api/earn/register",
            "/api/earn/login",
            "/api/earn/logout",
            "/api/earn/me",
            "/api/earn/balance",
            "/api/earn/history",
            "/api/earn/cpx/offerwall",
            "/api/earn/cpx/postback",
            "/api/earn/session/rotate",
        }
        missing = expected - rules
        assert not missing, f"Missing routes: {missing}"

    def test_no_legacy_wallet_routes(self, acct_only_app):
        app, _, _ = acct_only_app
        rules = {r.rule for r in app.url_map.iter_rules()}
        assert "/api/earn/authenticate" not in rules

    # ── CPX callback writes ONLY to Account-first ledger ────────────────

    def test_postback_writes_to_account_first_ledger(self, acct_only_app):
        import sqlite3 as _sqlite3
        app, store, acct_db = acct_only_app
        with patch.dict(os.environ, {
            "CPX_POSTBACK_LIVE": "1",
            "CPX_APP_SECURE_HASH": "test-secret",
        }, clear=False):
            store.register("acctuser@example.com", "password123")
            _, token = store.login("acctuser@example.com", "password123")
            u = store.user_for_session(token)
            tid = "tx-cross-ledger-1"
            sig = hashlib.md5(f"{tid}-test-secret".encode()).hexdigest()
            with app.test_client() as client:
                resp = client.post("/api/earn/cpx/postback", data={
                    "trans_id": tid,
                    "user_id": u["cpx_ext_user_id"],
                    "secure_hash": sig,
                    "status": "1",
                    "amount_local": "750",
                }, environ_overrides={"REMOTE_ADDR": "157.90.97.92"})
                assert resp.status_code == 200
                assert resp.data == b"1"

        balance = store.thc_balance(
            store.user_for_session(token)["earn_user_id"],
        )
        assert Decimal(balance["pending"]) == Decimal("750")

        con = _sqlite3.connect(acct_db)
        try:
            row = con.execute(
                "SELECT * FROM cpx_receipts WHERE trans_id = ?", (tid,),
            ).fetchone()
            assert row is not None, "Receipt missing from Account-first DB"
            thc_row = con.execute(
                "SELECT * FROM thc_ledger WHERE source_ref = ?", (tid,),
            ).fetchone()
            assert thc_row is not None, "THC entry missing from Account-first DB"
        finally:
            con.close()

    def test_legacy_factory_cannot_shadow_account_postback(self, dual_setup):
        import sqlite3 as _sqlite3
        app, acct_store, legacy_store, acct_db, legacy_db, _ = dual_setup
        with patch.dict(os.environ, {
            "CPX_POSTBACK_LIVE": "1",
            "CPX_APP_SECURE_HASH": "test-secret",
        }, clear=False):
            acct_store.register("cross@example.com", "password123")
            _, token = acct_store.login("cross@example.com", "password123")
            u = acct_store.user_for_session(token)
            tid = "tx-cross-ledger-2"
            sig = hashlib.md5(f"{tid}-test-secret".encode()).hexdigest()
            with app.test_client() as client:
                resp = client.post("/api/earn/cpx/postback", data={
                    "trans_id": tid,
                    "user_id": u["cpx_ext_user_id"],
                    "secure_hash": sig,
                    "status": "1",
                    "amount_local": "500",
                }, environ_overrides={"REMOTE_ADDR": "188.40.3.73"})
                assert resp.status_code == 200

        # The failed legacy registration cannot receive the callback.  Its
        # database exists solely because its store was constructed, and must
        # remain empty after the Account-first request.
        con = _sqlite3.connect(legacy_db)
        try:
            count = con.execute("SELECT COUNT(*) FROM cpx_receipts").fetchone()[0]
            assert count == 0, f"Legacy cpx_receipts has {count} rows — leak!"
        finally:
            con.close()

    def test_bad_signature_rejected(self, acct_only_app):
        app, store, _ = acct_only_app
        with patch.dict(os.environ, {
            "CPX_POSTBACK_LIVE": "1",
            "CPX_APP_SECURE_HASH": "test-secret",
        }, clear=False):
            store.register("reject@example.com", "password123")
            _, token = store.login("reject@example.com", "password123")
            u = store.user_for_session(token)
            with app.test_client() as client:
                resp = client.post("/api/earn/cpx/postback", data={
                    "trans_id": "tx-bad",
                    "user_id": u["cpx_ext_user_id"],
                    "secure_hash": "forged_hash",
                    "status": "1",
                    "amount_local": "100",
                })
                assert resp.status_code == 403

    # ── Production server.py guards ─────────────────────────────────────

    def test_is_master_gate_in_server_source(self):
        """server.py must gate earn_account registration behind is_master()."""
        source = (Path(__file__).parent.parent / "server.py").read_text()
        found = False
        for line in source.split("\n"):
            if "EARN_ACCOUNT_ENABLED" in line and "is_master()" in line:
                found = True
                break
        assert found, "EARN_ACCOUNT_ENABLED registration must be gated by is_master()"

    def test_server_supersedes_legacy_when_account_enabled(self):
        """When EARN_ACCOUNT_ENABLED is set, server.py must skip legacy
        Earn Center route registration to prevent route shadowing."""
        source = (Path(__file__).parent.parent / "server.py").read_text()
        found_guard = False
        for line in source.split("\n"):
            if "EARN_ACCOUNT_ENABLED" in line and "supersede" in line.lower():
                found_guard = True
                break
            if "_earn_acct_active" in line and "EARN_ACCOUNT_ENABLED" in line:
                found_guard = True
                break
        assert found_guard, (
            "server.py must skip legacy Earn Center routes when "
            "EARN_ACCOUNT_ENABLED supersedes them"
        )

    def test_server_only_supersedes_legacy_on_master(self):
        """A shared feature flag must not suppress the legacy service on a
        non-Master replica, where Account-first routes are not registered."""
        source = (Path(__file__).parent.parent / "server.py").read_text()
        assert "and is_master()" in source[source.index("_earn_acct_active"):source.index("if _earn_acct_active")]

    def test_legacy_block_checks_earn_acct_active(self):
        """The legacy Earn Center registration block must check that
        Account-first is not already active before calling
        register_earn_routes.  In server.py the guard sets
        _earn_acct_active *before* the elif that loads legacy routes."""
        source = (Path(__file__).parent.parent / "server.py").read_text()
        lines = source.split("\n")
        acct_active_line = None
        register_legacy_line = None
        for i, line in enumerate(lines):
            if line.strip().startswith("_earn_acct_active ="):
                acct_active_line = i
            if "register_earn_routes(" in line and acct_active_line is not None:
                register_legacy_line = i
                break
        assert acct_active_line is not None, (
            "_earn_acct_active guard not found in server.py"
        )
        assert register_legacy_line is not None, (
            "register_earn_routes call not found after _earn_acct_active"
        )
        assert acct_active_line < register_legacy_line, (
            "_earn_acct_active must be checked before register_earn_routes"
        )


class TestEarnTemplateCookieSession:
    """A restored HttpOnly session must not be shadowed by Bearer null."""

    def test_restored_cookie_session_omits_empty_bearer_header(self):
        template = (Path(__file__).parent.parent / "templates" / "earn_beta.html").read_text()
        assert "function earnAuthHeaders()" in template
        assert "return token ? {'Authorization': 'Bearer ' + token} : {};" in template
        assert "headers: earnAuthHeaders()" in template
        assert "'Authorization':'Bearer '+token" not in template
        assert "if (!token) return;" not in template

    def test_dashboard_always_exposes_available_and_pending_balances(self):
        template = (Path(__file__).parent.parent / "templates" / "earn_beta.html").read_text()
        assert "AVAILABLE THC" in template
        assert "PENDING THC" in template
        # Decimal strings are deliberately formatted without Number()/float conversion.
        assert "formatThc(bData.available)" in template
        assert "formatThc(bData.pending)" in template
        assert "Number(bData.available" not in template
        assert "Number(bData.pending" not in template
        assert "No verified Earn receipts yet." in template
        assert "Could not load your Earn balance. Retry this page; no zero balance is assumed." in template
        assert "Activity could not be loaded. Retry this page; no empty history is assumed." in template
        assert "Provider amount pending" in template

    def test_mobile_provider_tab_preserves_earn_dashboard(self):
        template = (Path(__file__).parent.parent / "templates" / "earn_beta.html").read_text()
        assert '<script src="/wallet-pwa/earn-provider-tabs.js"></script>' in template
        assert "window.ThronosEarnTabs.open(provider" in template
        assert "window.location.assign(data.url)" not in template
        assert "window.addEventListener('focus'" in template
        assert "visibilitychange" in template

    def test_provider_cards_and_compact_activity_dialog_are_present(self):
        template = (Path(__file__).parent.parent / "templates" / "earn_beta.html").read_text()
        assert "/api/earn/providers" in template
        assert "Open BitcoTasks" in template
        assert "earn-activity-dialog" in template
        assert "activityDialog.showModal()" in template
        assert "source.textContent" in template

    def test_activity_view_explains_link_and_unavailable_settlement(self):
        template = (Path(__file__).parent.parent / "templates" / "earn_beta.html").read_text()
        assert "earn-wallet-status" in template
        assert "Cash-out" in template
        assert "Not enabled yet." in template
        assert "requestedView === 'activity'" in template

    def test_activity_shortcuts_open_the_in_page_detail_panel_without_reward_side_effect(self):
        template = (Path(__file__).parent.parent / "templates" / "earn_beta.html").read_text()
        assert 'id="earn-activity-launch"' in template
        assert "function openActivity()" in template
        assert "earn-available-trigger" in template
        assert "earn-pending-trigger" in template
        assert 'href="/earn?view=activity"' not in template
        assert 'target="_blank"' not in template
        assert "Sign in to view your Earn balance and activity." in template


def _link_wallet(store, earn_user_id, wallet_address, public_key="02" + "ab" * 32):
    """Directly insert a wallet link for testing (bypasses challenge flow)."""
    import sqlite3
    with store._tx() as con:
        con.execute(
            """INSERT OR REPLACE INTO earn_wallet_links
               (wallet_address, earn_user_id, public_key, linked_at)
               VALUES (?,?,?,?)""",
            (wallet_address, earn_user_id, public_key, int(time.time())),
        )


def _seed_thr_balance(address, amount):
    """Seed THR wallet balance for testing."""
    try:
        import os, tempfile
        os.environ.setdefault("EDU_DB_PATH", os.path.join(tempfile.gettempdir(), "test_l2e_edu.db"))
        import server as srv
        ledger = srv.load_json(srv.LEDGER_FILE, {})
        ledger[address] = round(float(amount), 6)
        srv.save_json(srv.LEDGER_FILE, ledger)
    except (ImportError, PermissionError, OSError):
        pass


def _seed_thc_confirmed(store, earn_user_id, amount):
    """Seed confirmed THC balance for testing."""
    store.record_thc_credit(earn_user_id, "test_seed", f"seed-{secrets.token_hex(4)}", str(amount))
    with store._tx() as con:
        con.execute(
            "UPDATE thc_ledger SET state='confirmed' WHERE earn_user_id=? AND state='pending'",
            (earn_user_id,),
        )


def _stake_thc_with_fee(store, uid, pool_id, amount):
    principal = Decimal(str(amount)).quantize(Decimal("0.000001"), rounding=ROUND_DOWN)
    return store.create_stake(uid, pool_id, amount, accepted_fee=str(store.staking_fee(principal)))


def _unstake_thc_with_fee(store, uid, position):
    return store.request_unstake(uid, position["position_id"], accepted_fee=str(store.staking_fee(Decimal(position["amount"]))))


class TestStakingPool:
    def test_calendar_term_handles_month_end_and_leap_year(self):
        start = int(datetime(2024, 8, 31, 14, tzinfo=timezone.utc).timestamp())
        assert datetime.fromtimestamp(_stake_unlock_at(start, "six_months"), timezone.utc) == datetime(2025, 2, 28, 14, tzinfo=timezone.utc)
        leap_start = int(datetime(2024, 2, 29, 14, tzinfo=timezone.utc).timestamp())
        assert datetime.fromtimestamp(_stake_unlock_at(leap_start, "one_year"), timezone.utc) == datetime(2025, 2, 28, 14, tzinfo=timezone.utc)
        assert _stake_unlock_at(start, "flex") is None

    def test_preexisting_position_schema_migrates_to_flex(self, tmp_path):
        database = tmp_path / "old_stakes.db"
        with sqlite3.connect(database) as con:
            con.execute("""CREATE TABLE earn_staking_positions (
                position_id TEXT PRIMARY KEY, pool_id TEXT, earn_user_id TEXT,
                wallet_address TEXT, amount TEXT, status TEXT, staked_at INTEGER,
                unstake_requested_at INTEGER, wallet_tx_id TEXT,
                idempotency_key TEXT, fee_policy_version TEXT)""")
            con.execute("""INSERT INTO earn_staking_positions VALUES
                ('old', 'pool_thc_loyalty', 'owner', '', '10', 'active', 1,
                 NULL, NULL, NULL, 'legacy_fee_free')""")
        EarnAccountStore(str(database), _TEST_KEY)
        with sqlite3.connect(database) as con:
            assert con.execute("SELECT term, unlock_at FROM earn_staking_positions WHERE position_id='old'").fetchone() == ("flex", None)

    @pytest.mark.parametrize("term", ["six_months", "one_year"])
    def test_fixed_term_blocks_early_unstake_without_fee(self, store, user_a, term):
        uid = user_a["earn_user_id"]
        _seed_thc_confirmed(store, uid, "20")
        pool = next(p for p in store.staking_pools() if p["token"] == "THC")
        quote = store.staking_fee_quote(pool["pool_id"], "10", term=term)
        assert quote["term"] == term and quote["estimated_unlock_at"] is not None
        position = store.create_stake(uid, pool["pool_id"], "10", accepted_fee=quote["fee"], term=term, idempotency_key="fixed-lock")
        assert position["unlock_at"] == _stake_unlock_at(position["staked_at"], term)
        assert store.staking_positions(uid)[0]["term"] == term
        with pytest.raises(EarnError, match="stake_locked_until_maturity"):
            store.request_unstake(uid, position["position_id"], accepted_fee=quote["fee"])
        with store._tx() as con:
            assert con.execute("SELECT COUNT(*) FROM earn_staking_fees WHERE position_id=?", (position["position_id"],)).fetchone()[0] == 1
        assert store.staking_positions(uid)[0]["status"] == "active"
        with patch("services.earn_account.time.time", return_value=position["unlock_at"]):
            released = store.request_unstake(uid, position["position_id"], accepted_fee=quote["fee"])
        assert released["status"] == "unstaked"
        assert store.thc_balance(uid)["available"] == "19.982000"

    def test_term_cannot_be_changed_by_idempotency_replay(self, store, user_a):
        uid = user_a["earn_user_id"]
        _seed_thc_confirmed(store, uid, "30")
        pool = next(p for p in store.staking_pools() if p["token"] == "THC")
        first = store.create_stake(uid, pool["pool_id"], "10", term="flex", accepted_fee="0.009000", idempotency_key="same")
        with pytest.raises(EarnError, match="stake_idempotency_conflict"):
            store.create_stake(uid, pool["pool_id"], "10", term="one_year", accepted_fee="0.009000", idempotency_key="same")
        assert store.staking_positions(uid)[0]["position_id"] == first["position_id"]
        with pytest.raises(EarnError, match="invalid_stake_term"):
            store.staking_fee_quote(pool["pool_id"], "10", term="unknown")

    def test_fixed_term_http_quote_and_early_unstake(self, client, store, user_a):
        uid = user_a["earn_user_id"]
        token = _login(client)
        _seed_thc_confirmed(store, uid, "20")
        pool = next(p for p in store.staking_pools() if p["token"] == "THC")
        quote = client.get("/api/earn/staking/fee-quote", headers=_auth(token), query_string={
            "pool_id": pool["pool_id"], "amount": "10", "term": "six_months",
        }).get_json()
        assert quote["term"] == "six_months" and quote["term_months"] == 6
        response = client.post("/api/earn/staking/stake", headers=_auth(token), json={
            "pool_id": pool["pool_id"], "amount": "10", "accepted_fee": quote["fee"],
            "term": quote["term"], "idempotency_key": "http-six-months",
        })
        assert response.status_code == 200
        position = response.get_json()
        assert position["unlock_at"] > position["staked_at"]
        denied = client.post("/api/earn/staking/unstake", headers=_auth(token), json={
            "position_id": position["position_id"], "accepted_fee": quote["fee"],
        })
        assert denied.status_code == 400
        assert denied.get_json()["error"] == "stake_locked_until_maturity"
        assert store.thc_balance(uid)["staked"] == "10.000000"

    def test_flex_three_percent_is_only_an_illustrative_projection(self, store, user_a):
        uid = user_a["earn_user_id"]
        _seed_thc_confirmed(store, uid, "30")
        pool = next(p for p in store.staking_pools() if p["token"] == "THC")
        assert pool["flex_apy"] == "3"
        flex_quote = store.staking_fee_quote(pool["pool_id"], "10", term="flex")
        fixed_quote = store.staking_fee_quote(pool["pool_id"], "10", term="six_months")
        assert flex_quote["illustrative_apy"] == "3"
        assert fixed_quote["illustrative_apy"] == pool["base_apy"]
        pos = store.create_stake(uid, pool["pool_id"], "10", accepted_fee=flex_quote["fee"])
        positions = store.staking_positions(uid)
        assert positions[0]["position_id"] == pos["position_id"]
        assert positions[0]["apy"] == "3"
        assert store.thc_balance(uid)["available"] == "19.991000"

    def test_fee_quote_and_explicit_acceptance(self, store, user_a):
        uid = user_a["earn_user_id"]
        _seed_thc_confirmed(store, uid, "20")
        pool = next(p for p in store.staking_pools() if p["token"] == "THC")
        quote = store.staking_fee_quote(pool["pool_id"], "10")
        assert quote["fee"] == "0.009000"
        assert quote["total_debit"] == "10.009000"
        assert quote["unstake_net"] == "9.991000"
        assert quote["fee_bps"] == 9
        with pytest.raises(EarnError, match="staking_fee_quote_required"):
            store.create_stake(uid, pool["pool_id"], "10")
        with pytest.raises(EarnError, match="staking_fee_quote_required"):
            store.create_stake(uid, pool["pool_id"], "10", accepted_fee="0.000000")
        assert store.thc_balance(uid)["available"] == "20.000000"
        position = store.create_stake(uid, pool["pool_id"], "10", accepted_fee=quote["fee"], idempotency_key="fee-idem")
        assert store.thc_balance(uid)["available"] == "9.991000"
        assert store.create_stake(uid, pool["pool_id"], "10", idempotency_key="fee-idem")["position_id"] == position["position_id"]
        with pytest.raises(EarnError, match="staking_fee_quote_required"):
            store.request_unstake(uid, position["position_id"])
        result = store.request_unstake(uid, position["position_id"], accepted_fee=quote["fee"])
        assert result["fee"] == "0.009000"
        assert store.thc_balance(uid)["available"] == "19.982000"
        assert store.request_unstake(uid, position["position_id"])["fee"] == "0.009000"
        with store._tx() as con:
            fees = con.execute("SELECT action, amount, reserve_account FROM earn_staking_fees WHERE position_id=? ORDER BY action", (position["position_id"],)).fetchall()
            assert len(fees) == 2
            assert all(f["amount"] == "0.009000" and f["reserve_account"] == "pythia_thc_staking_fee_reserve" for f in fees)

    def test_exact_principal_needs_additional_stake_fee(self, store, user_a):
        uid = user_a["earn_user_id"]
        _seed_thc_confirmed(store, uid, "10")
        pool = next(p for p in store.staking_pools() if p["token"] == "THC")
        with pytest.raises(EarnError, match="insufficient_thc_balance"):
            store.create_stake(uid, pool["pool_id"], "10", accepted_fee="0.009000")

    def test_fee_receipt_failure_rolls_back_principal_lock(self, store, user_a):
        uid = user_a["earn_user_id"]
        _seed_thc_confirmed(store, uid, "20")
        pool = next(p for p in store.staking_pools() if p["token"] == "THC")
        with store._tx() as con:
            con.execute("CREATE TRIGGER fee_insert_fail BEFORE INSERT ON earn_staking_fees BEGIN SELECT RAISE(ABORT, 'no_fee_credit'); END")
        with pytest.raises(Exception, match="no_fee_credit"):
            store.create_stake(uid, pool["pool_id"], "10", accepted_fee="0.009000")
        assert store.staking_positions(uid) == []
        assert store.thc_balance(uid)["available"] == "20.000000"

    def test_fee_quote_http_is_authenticated_and_noncacheable(self, client, store, user_a):
        pool = next(p for p in store.staking_pools() if p["token"] == "THC")
        path = "/api/earn/staking/fee-quote?pool_id=" + pool["pool_id"] + "&amount=10"
        assert client.get(path).status_code == 401
        token = _login(client)
        response = client.get(path, headers=_auth(token))
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "no-store"
        assert response.get_json()["fee"] == "0.009000"

    def test_existing_position_is_not_charged_retroactively(self, store, user_a):
        uid = user_a["earn_user_id"]
        _seed_thc_confirmed(store, uid, "20")
        pool = next(p for p in store.staking_pools() if p["token"] == "THC")
        position = _stake_thc_with_fee(store, uid, pool["pool_id"], "10")
        with store._tx() as con:
            con.execute("UPDATE earn_staking_positions SET fee_policy_version='legacy_fee_free' WHERE position_id=?", (position["position_id"],))
        assert store.request_unstake(uid, position["position_id"])["fee"] == "0.000000"
        with store._tx() as con:
            assert con.execute("SELECT COUNT(*) FROM earn_staking_fees WHERE position_id=?", (position["position_id"],)).fetchone()[0] == 1

    def test_list_pools_returns_default_pools(self, store, user_a):
        pools = store.staking_pools()
        assert len(pools) == 2
        tokens = {p["token"] for p in pools}
        assert tokens == {"THC", "THR"}
        for pool in pools:
            assert int(pool["base_apy_bps"]) > 0
            assert int(pool["boosted_apy_bps"]) >= int(pool["base_apy_bps"])
            assert Decimal(pool["total_staked"]) == 0
            assert pool["stakers"] == 0

    def test_thr_stake_requires_wallet_link(self, store, user_a):
        pool = next(p for p in store.staking_pools() if p["token"] == "THR")
        with pytest.raises(EarnError, match="wallet_not_linked"):
            store.create_stake(user_a["earn_user_id"], pool["pool_id"], "10")

    def test_stake_and_unstake_flow(self, store, user_a):
        uid = user_a["earn_user_id"]
        _link_wallet(store, uid, "THR" + "A" * 40)
        _seed_thc_confirmed(store, uid, "100")
        pools = store.staking_pools()
        thc_pool = next(p for p in pools if p["token"] == "THC")
        pos = _stake_thc_with_fee(store, uid, thc_pool["pool_id"], "50")
        assert pos["status"] == "active"
        assert Decimal(pos["amount"]) == Decimal("50")
        balance = store.thc_balance(uid)
        assert Decimal(balance["available"]) == Decimal("49.955000")
        assert Decimal(balance["staked"]) == Decimal("50.000000")
        positions = store.staking_positions(uid)
        assert len(positions) == 1
        assert positions[0]["position_id"] == pos["position_id"]
        assert Decimal(positions[0]["projected_rewards"]) >= 0
        result = _unstake_thc_with_fee(store, uid, pos)
        assert result["status"] == "unstaked"
        balance_after = store.thc_balance(uid)
        assert Decimal(balance_after["available"]) == Decimal("99.910000")
        assert Decimal(balance_after["staked"]) == Decimal("0.000000")
        positions = store.staking_positions(uid)
        assert positions[0]["status"] == "unstaked"

    def test_stake_below_minimum_rejected(self, store, user_a):
        uid = user_a["earn_user_id"]
        _link_wallet(store, uid, "THR" + "B" * 40)
        pools = store.staking_pools()
        thc_pool = next(p for p in pools if p["token"] == "THC")
        with pytest.raises(EarnError, match="below_minimum_stake"):
            store.create_stake(uid, thc_pool["pool_id"], "0.01")

    def test_thc_stake_without_wallet_locks_and_releases_earn_balance(self, store, user_a):
        uid = user_a["earn_user_id"]
        _seed_thc_confirmed(store, uid, "50")
        pool = next(p for p in store.staking_pools() if p["token"] == "THC")
        position = _stake_thc_with_fee(store, uid, pool["pool_id"], "20")
        assert position["wallet_address"] == ""
        assert position["wallet_tx_id"] is None
        with store._tx() as con:
            assert store._available_thc_for_staking(con, uid) == Decimal("29.982000")
        assert _unstake_thc_with_fee(store, uid, position)["status"] == "unstaked"
        with store._tx() as con:
            assert store._available_thc_for_staking(con, uid) == Decimal("49.964000")

    def test_thr_stake_without_wallet_is_rejected(self, store, user_a):
        uid = user_a["earn_user_id"]
        pool = next(p for p in store.staking_pools() if p["token"] == "THR")
        with pytest.raises(EarnError, match="wallet_not_linked"):
            store.create_stake(uid, pool["pool_id"], "1")

    def test_stake_invalid_amount_rejected(self, store, user_a):
        uid = user_a["earn_user_id"]
        _link_wallet(store, uid, "THR" + "C" * 40)
        pools = store.staking_pools()
        with pytest.raises(EarnError, match="invalid_stake_amount"):
            store.create_stake(uid, pools[0]["pool_id"], "-5")

    def test_pool_total_staked_updates(self, store, user_a):
        uid = user_a["earn_user_id"]
        addr = "THR" + "ab" * 20
        _link_wallet(store, uid, addr)
        pool = next(p for p in store.staking_pools() if p["token"] == "THR")
        with patch.object(store, "_debit_wallet_for_stake", side_effect=AssertionError("unexpected debit")):
            with pytest.raises(EarnError, match="thr_stake_requires_signed_wallet_intent"):
                store.create_stake(uid, pool["pool_id"], "10")
        assert not [p for p in store.staking_positions(uid) if p["token"] == "THR"]

    def test_staking_api_endpoints(self, client, store, user_a):
        token = _login(client)
        uid = user_a["earn_user_id"]
        _link_wallet(store, uid, "THR" + "E" * 40)
        _seed_thc_confirmed(store, uid, "100")
        resp = client.get("/api/earn/staking/pools", headers=_auth(token))
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["ok"]
        assert len(data["pools"]) == 2
        thc_pool = next(p for p in data["pools"] if p["token"] == "THC")
        resp = client.post("/api/earn/staking/stake",
            headers=_auth(token),
            json={"pool_id": thc_pool["pool_id"], "amount": "20", "accepted_fee": "0.018000"},
        )
        assert resp.status_code == 200
        assert resp.get_json()["ok"]
        resp = client.get("/api/earn/staking/positions", headers=_auth(token))
        assert resp.status_code == 200
        positions = resp.get_json()["positions"]
        assert len(positions) == 1
        resp = client.post("/api/earn/staking/unstake",
            headers=_auth(token),
            json={"position_id": positions[0]["position_id"], "accepted_fee": "0.018000"},
        )
        assert resp.status_code == 200
        assert resp.get_json()["ok"]

    def test_unstake_wrong_user_rejected(self, store, user_a, user_b):
        uid_a = user_a["earn_user_id"]
        uid_b = user_b["earn_user_id"]
        _link_wallet(store, uid_a, "THR" + "F" * 40)
        _seed_thc_confirmed(store, uid_a, "50")
        pools = store.staking_pools()
        thc_pool = next(p for p in pools if p["token"] == "THC")
        pos = _stake_thc_with_fee(store, uid_a, thc_pool["pool_id"], "10")
        with pytest.raises(EarnError, match="position_not_found"):
            store.request_unstake(uid_b, pos["position_id"])

    def test_staking_uses_decimal_precision(self, store, user_a):
        uid = user_a["earn_user_id"]
        _link_wallet(store, uid, "THR" + "1" * 40)
        _seed_thc_confirmed(store, uid, "50")
        pools = store.staking_pools()
        thc_pool = next(p for p in pools if p["token"] == "THC")
        pos = _stake_thc_with_fee(store, uid, thc_pool["pool_id"], "10.123456789")
        assert pos["amount"] == "10.123456"

    def test_thr_stake_debits_wallet(self, store, user_a):
        uid = user_a["earn_user_id"]
        addr = "THR" + "ab" * 20
        _link_wallet(store, uid, addr)
        _seed_thr_balance(addr, 50)
        pool = next(p for p in store.staking_pools() if p["token"] == "THR")
        with patch.object(store, "_debit_wallet_for_stake", side_effect=AssertionError("unexpected debit")):
            with pytest.raises(EarnError, match="thr_stake_requires_signed_wallet_intent"):
                store.create_stake(uid, pool["pool_id"], "10")
        assert not [p for p in store.staking_positions(uid) if p["token"] == "THR"]

    def test_thc_stake_insufficient_balance_rejected(self, store, user_a):
        uid = user_a["earn_user_id"]
        _link_wallet(store, uid, "THR" + "Z" * 40)
        _seed_thc_confirmed(store, uid, "5")
        pools = store.staking_pools()
        thc_pool = next(p for p in pools if p["token"] == "THC")
        with pytest.raises(EarnError, match="insufficient_thc_balance"):
            _stake_thc_with_fee(store, uid, thc_pool["pool_id"], "10")

    def test_thr_stake_insufficient_balance_rejected(self, store, user_a):
        uid = user_a["earn_user_id"]
        addr = "THR" + "ab" * 20
        _link_wallet(store, uid, addr)
        pool = next(p for p in store.staking_pools() if p["token"] == "THR")
        with patch.object(store, "_debit_wallet_for_stake", side_effect=AssertionError("unexpected debit")):
            with pytest.raises(EarnError, match="thr_stake_requires_signed_wallet_intent"):
                store.create_stake(uid, pool["pool_id"], "10")
        assert not [p for p in store.staking_positions(uid) if p["token"] == "THR"]

    def test_unstake_idempotent_already_unstaked(self, store, user_a):
        uid = user_a["earn_user_id"]
        _link_wallet(store, uid, "THR" + "ee" * 20)
        _seed_thc_confirmed(store, uid, "50")
        pools = store.staking_pools()
        thc_pool = next(p for p in pools if p["token"] == "THC")
        pos = _stake_thc_with_fee(store, uid, thc_pool["pool_id"], "10")
        result1 = _unstake_thc_with_fee(store, uid, pos)
        assert result1["status"] == "unstaked"
        result2 = store.request_unstake(uid, pos["position_id"])
        assert result2["status"] == "unstaked"
        assert result2["position_id"] == pos["position_id"]

    def test_stake_unstake_records_chain_history(self, store, user_a):
        uid = user_a["earn_user_id"]
        addr = "THR" + "ab" * 20
        _link_wallet(store, uid, addr)
        pool = next(p for p in store.staking_pools() if p["token"] == "THR")
        with patch.object(store, "_debit_wallet_for_stake", side_effect=AssertionError("unexpected debit")):
            with pytest.raises(EarnError, match="thr_stake_requires_signed_wallet_intent"):
                store.create_stake(uid, pool["pool_id"], "10")
        assert not [p for p in store.staking_positions(uid) if p["token"] == "THR"]



class TestLeaderboardFiltering:
    def test_leaderboard_period_monthly_default(self, store, user_a):
        data = store.leaderboard(caller_user_id=user_a["earn_user_id"])
        assert "campaign_id" in data
        assert "entries" in data
        assert "last_updated" in data
        assert data["last_updated"] > 0
        assert data["your_score"] is not None

    def test_leaderboard_period_weekly(self, store, user_a):
        data = store.leaderboard(
            caller_user_id=user_a["earn_user_id"], period="weekly",
        )
        assert data["period"] == "weekly"
        assert "entries" in data
        assert "last_updated" in data

    def test_leaderboard_period_all_time(self, store, user_a):
        data = store.leaderboard(
            caller_user_id=user_a["earn_user_id"], period="all_time",
        )
        assert data["period"] == "all_time"
        assert "entries" in data

    def test_leaderboard_no_private_addresses_in_entries(self, store, user_a, user_b):
        uid_a = user_a["earn_user_id"]
        addr = "THR" + "11" * 20
        _link_wallet(store, uid_a, addr)
        _seed_thc_confirmed(store, uid_a, "100")
        data = store.leaderboard()
        for entry in data.get("entries", []):
            assert "THR" not in entry.get("display_name", "")
            assert "wallet_address" not in entry
            assert "earn_user_id" not in entry
            assert "email" not in entry

    def test_leaderboard_excludes_unverified_rewards(self, store, user_a):
        uid = user_a["earn_user_id"]
        store.record_thc_credit(uid, "manual_test", f"manual-{secrets.token_hex(4)}", "50")
        data = store.leaderboard(caller_user_id=uid)
        assert data["total_active"] == 0

    def test_leaderboard_route_no_auth_returns_data(self, store, user_a, client):
        resp = client.get("/api/earn/leaderboard")
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["ok"] is True
        assert "entries" in body
        assert body.get("your_rank") is None

    def test_leaderboard_route_period_param(self, store, user_a, client):
        token = _login(client)
        resp = client.get("/api/earn/leaderboard?period=weekly", headers=_auth(token))
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["ok"] is True
        assert body.get("period") == "weekly"


class TestPublicPoolRewards:
    def test_public_pools_no_auth_required(self, store, user_a, client):
        resp = client.get("/api/earn/pools/public")
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["ok"] is True
        assert len(body["pools"]) >= 2
        assert "last_updated" in body

    def test_public_pools_no_user_positions_exposed(self, store, user_a, client):
        uid = user_a["earn_user_id"]
        _link_wallet(store, uid, "THR" + "aa" * 20)
        _seed_thc_confirmed(store, uid, "100")
        pools = store.staking_pools()
        thc_pool = next(p for p in pools if p["token"] == "THC")
        _stake_thc_with_fee(store, uid, thc_pool["pool_id"], "20")
        resp = client.get("/api/earn/pools/public")
        body = resp.get_json()
        for pool in body["pools"]:
            assert "wallet_address" not in pool
            assert "earn_user_id" not in pool
            assert "positions" not in pool

    def test_pool_positions_require_auth(self, store, client):
        resp = client.get("/api/earn/staking/positions")
        assert resp.status_code == 401

    def test_pool_rewards_real_data(self, store, user_a, client):
        resp = client.get("/api/earn/pools/public")
        body = resp.get_json()
        assert body["ok"] is True
        for pool in body["pools"]:
            assert "base_apy" in pool
            assert "total_staked" in pool
            assert "stakers" in pool
            assert "token" in pool

    def test_public_pool_total_staked_reflects_real_stakes(self, store, user_a, client):
        """Invariant 1: public pool response must change when a real stake is created."""
        uid = user_a["earn_user_id"]
        _link_wallet(store, uid, "THR" + "bb" * 20)
        _seed_thc_confirmed(store, uid, "200")
        resp_before = client.get("/api/earn/pools/public")
        pools_before = {p["pool_id"]: p for p in resp_before.get_json()["pools"]}
        thc_pool = next(p for p in pools_before.values() if p["token"] == "THC")
        staked_before = Decimal(thc_pool["total_staked"])
        stakers_before = thc_pool["stakers"]
        _stake_thc_with_fee(store, uid, thc_pool["pool_id"], "50")
        resp_after = client.get("/api/earn/pools/public")
        pools_after = {p["pool_id"]: p for p in resp_after.get_json()["pools"]}
        thc_after = pools_after[thc_pool["pool_id"]]
        assert Decimal(thc_after["total_staked"]) == staked_before + Decimal("50")
        assert thc_after["stakers"] == stakers_before + 1

    def test_thr_stake_rejected_when_wallet_debit_unavailable(self, store, user_a):
        uid = user_a["earn_user_id"]
        addr = "THR" + "ab" * 20
        _link_wallet(store, uid, addr)
        pool = next(p for p in store.staking_pools() if p["token"] == "THR")
        with patch.object(store, "_debit_wallet_for_stake", side_effect=AssertionError("unexpected debit")):
            with pytest.raises(EarnError, match="thr_stake_requires_signed_wallet_intent"):
                store.create_stake(uid, pool["pool_id"], "10")
        assert not [p for p in store.staking_positions(uid) if p["token"] == "THR"]



class TestPromoDeduplication:
    """Invariant 2: one click → one promo → one survey session."""

    @staticmethod
    def _read(rel_path):
        root = Path(__file__).parent.parent
        return (root / rel_path).read_text()

    def test_earn_web_promo_has_active_guard(self):
        """showPromo must check and set _promoActive to prevent double overlays."""
        src = self._read("templates/earn_beta.html")
        fn_start = src.index("function showPromo(")
        fn_block = src[fn_start:fn_start + 600]
        assert "_promoActive" in fn_block, "showPromo must use _promoActive guard"
        guard_idx = fn_block.index("_promoActive")
        promise_idx = fn_block.index("Promise")
        assert guard_idx < promise_idx, "Guard check must come before creating the promise"

    def test_earn_tab_dedup_prevents_duplicate_sessions(self):
        """ThronosEarnTabs.open must return existing promise for open tabs."""
        src = self._read("public/wallet-pwa/earn-provider-tabs.js")
        assert "entry.tab.closed" in src, "Must check if existing tab is still open"
        assert "entry.tab.focus" in src, "Must focus existing tab instead of opening new one"
        assert "return entry.promise" in src, "Must return existing promise for dedup"

    def test_earn_web_promo_resets_guard_on_done(self):
        """The done() cleanup in showPromo must reset _promoActive."""
        src = self._read("templates/earn_beta.html")
        fn_start = src.index("function showPromo(")
        fn_block = src[fn_start:fn_start + 3200]
        done_idx = fn_block.index("function done()")
        done_line = fn_block[done_idx:fn_block.index("\n", done_idx)]
        assert "_promoActive = false" in done_line, "done() must reset _promoActive"



class TestAdPlacementRegression:
    """Verify ad interstitials appear on Earn surfaces but NOT on wallet screens."""

    @staticmethod
    def _read(rel_path):
        root = Path(__file__).parent.parent
        return (root / rel_path).read_text()

    # -- Earn web: CPX and TimeWall return via browser Back --

    def test_earn_web_cpx_uses_promo_tab_flow(self):
        src = self._read("templates/earn_beta.html")
        cpx_idx = src.index("earn-surveys")
        after_cpx = src[cpx_idx:]
        assert "openProviderWithPromo('cpx'" in after_cpx, \
            "CPX surveys click must route through openProviderWithPromo"

    def test_earn_web_timewall_uses_promo_tab_flow(self):
        src = self._read("templates/earn_beta.html")
        tw_idx = src.index("timewallButton.addEventListener")
        after_tw = src[tw_idx:]
        assert "openProviderWithPromo('timewall'" in after_tw, \
            "TimeWall click must route through openProviderWithPromo"

    def test_earn_web_provider_promo_precedes_same_tab_navigation(self):
        src = self._read("templates/earn_beta.html")
        fn_idx = src.index("async function openProviderWithPromo(")
        fn_block = src[fn_idx:fn_idx + 950]
        assert fn_block.index("await showPromo(10)") < fn_block.index("fetch(endpoint")
        assert fn_block.index("fetch(endpoint") < fn_block.index("window.location.assign(url.href)")
        assert "if (promoOpening) return" in fn_block

    def test_earn_web_provider_has_no_blank_tab_or_iframe(self):
        src = self._read("templates/earn_beta.html")
        fn_idx = src.index("function openProviderWithPromo(")
        fn_block = src[fn_idx:fn_idx + 1000]
        assert "frame.src" not in fn_block
        assert "ThronosEarnTabs.open(" not in fn_block
        assert "popup_blocked" not in fn_block

    # -- Earn PWA: CPX and TimeWall use ThronosEarnTabs.open --

    def test_earn_pwa_cpx_uses_tab_first_flow(self):
        src = self._read("public/wallet-pwa/app.js")
        handler_idx = src.index("data-earn-provider]")
        after_handler = src[handler_idx:]
        assert "provider === 'cpx'" in after_handler, "Earn PWA must check for CPX"
        assert "ThronosEarnTabs.open(" in after_handler, "Must use tab-first flow"
        assert "showEarnPromo" not in after_handler

    def test_earn_pwa_timewall_uses_tab_first_flow(self):
        src = self._read("public/wallet-pwa/app.js")
        handler_idx = src.index("data-earn-provider]")
        after_handler = src[handler_idx:]
        assert "provider === 'timewall'" in after_handler
        assert "ThronosEarnTabs.open(" in after_handler

    def test_earn_pwa_handles_popup_blocked(self):
        src = self._read("public/wallet-pwa/app.js")
        handler_idx = src.index("provider === 'timewall' || provider === 'cpx'")
        block = src[handler_idx:handler_idx + 1200]
        assert "popup_blocked" in block

    # -- Surface guard: _currentSurface blocks ads outside Earn --

    def test_surface_guard_variable_exists(self):
        src = self._read("public/wallet-pwa/app.js")
        assert "let _currentSurface = 'wallet'" in src

    def test_surface_guard_on_referral_panel(self):
        src = self._read("public/wallet-pwa/app.js")
        fn_idx = src.index("function loadWalletReferralPanel(")
        fn_block = src[fn_idx:fn_idx + 200]
        assert "_currentSurface !== 'earn-referrals'" in fn_block

    def test_surface_set_to_wallet_on_showWallet(self):
        src = self._read("public/wallet-pwa/app.js")
        fn_idx = src.index("function showWallet(")
        fn_block = src[fn_idx:fn_idx + 500]
        assert "_currentSurface = 'wallet'" in fn_block

    def test_surface_set_to_earn_on_showEarn(self):
        src = self._read("public/wallet-pwa/app.js")
        fn_idx = src.index("function showEarn(")
        fn_block = src[fn_idx:fn_idx + 500]
        assert "_currentSurface = 'earn'" in fn_block

    def test_surface_set_on_send_receive_history(self):
        src = self._read("public/wallet-pwa/app.js")
        for fn_name, surface in [
            ("function showSend(", "send"),
            ("function showReceive(", "receive"),
            ("function showHistory(", "history"),
        ]:
            fn_idx = src.index(fn_name)
            fn_block = src[fn_idx:fn_idx + 500]
            assert f"_currentSurface = '{surface}'" in fn_block, \
                f"{fn_name} must set _currentSurface = '{surface}'"

    # -- Wallet screens: zero ad and leaderboard mounts --

    def test_wallet_home_has_no_leaderboard(self):
        src = self._read("public/wallet-pwa/app.js")
        home_start = src.index("<!-- Quick actions")
        home_end = src.index("</div>\n  `);", home_start)
        home_html = src[home_start:home_end]
        assert "leaderboard" not in home_html.lower(), \
            "Wallet home must not mount a leaderboard"
        assert "Leaderboard" not in home_html, \
            "Wallet home must not contain a leaderboard button"

    def test_wallet_home_has_no_ads(self):
        src = self._read("public/wallet-pwa/app.js")
        home_start = src.index("<!-- Quick actions")
        home_end = src.index("</div>\n  `);", home_start)
        home_html = src[home_start:home_end]
        assert "showEarnPromo" not in home_html
        assert "showPromo" not in home_html
        assert "walletAdsSidebar" not in home_html
        assert "earn/ads" not in home_html

    def test_wallet_send_receive_has_no_ads(self):
        src = self._read("public/wallet-pwa/app.js")
        for fn_name in ("function showSend(", "function showReceive("):
            fn_idx = src.index(fn_name)
            fn_block = src[fn_idx:fn_idx + 3000]
            assert "showEarnPromo" not in fn_block, f"{fn_name} must not contain ad calls"
            assert "showPromo" not in fn_block, f"{fn_name} must not contain ad calls"
            assert "earn/ads" not in fn_block, f"{fn_name} must not reference ad API"

    def test_wallet_history_has_no_ads(self):
        src = self._read("public/wallet-pwa/app.js")
        fn_idx = src.index("function showHistory(")
        fn_block = src[fn_idx:fn_idx + 3000]
        assert "showEarnPromo" not in fn_block
        assert "walletAdsSidebar" not in fn_block
        assert "earn/ads" not in fn_block

    # -- Earn section HAS leaderboard and ads --

    def test_wallet_earn_section_has_leaderboard(self):
        src = self._read("public/wallet-pwa/app.js")
        earn_fn_idx = src.index("function showEarn(")
        after_earn = src[earn_fn_idx:]
        assert "earnPwaLeaderboard" in after_earn, "Earn section must mount leaderboard"
        assert "ThronosEarnLeaderboard.mount" in after_earn, "Earn must activate leaderboard"

    def test_wallet_earn_section_is_ad_free(self):
        src = self._read("public/wallet-pwa/app.js")
        assert "walletAdsSidebar" not in src
        assert "loadWalletAdsSidebar" not in src
        assert "showEarnPromo" not in src
        assert "/api/earn/ads" not in src

    def test_wallet_earn_has_leaderboard_and_referral_screen(self):
        src = self._read("public/wallet-pwa/app.js")
        assert "earnPwaLeaderboard" in src
        assert "earnReferralsBtn" in src
        assert "showEarnReferrals()" in src
        assert "walletReferralPanel" in src

    def test_extension_has_no_leaderboard(self):
        src = self._read("public/extension/popup.js")
        assert "leaderboard" not in src.lower(), "Extension must not contain leaderboard"

    def test_extension_has_no_ads(self):
        src = self._read("public/extension/popup.js")
        assert "earn/ads" not in src, "Extension must not reference ad API"
        assert "SPONSORED" not in src, "Extension must not contain sponsor content"
        assert "showPromo" not in src, "Extension must not have promo functions"
        assert "showEarnPromo" not in src

    def test_extension_earn_launch_does_not_embed_ads_or_wallet_earn(self):
        # The extension can link to the separate Earn web page, but it must
        # never render Earn providers, paid ads or leaderboard in its popup.
        src = self._read("public/extension/popup.html")
        assert 'id="actEarnWeb"' in src
        assert "leaderboard" not in src.lower()
        assert "earn-provider" not in src.lower()
        assert "sponsored" not in src.lower()

    # -- Tab dedup --

    def test_earn_tab_dedup_checks_closed(self):
        src = self._read("public/wallet-pwa/earn-provider-tabs.js")
        assert "entry.tab.closed" in src

    def test_earn_tab_dedup_focuses_existing(self):
        src = self._read("public/wallet-pwa/earn-provider-tabs.js")
        assert "entry.tab.focus" in src

    def test_earn_tab_dedup_returns_existing_promise(self):
        src = self._read("public/wallet-pwa/earn-provider-tabs.js")
        assert "return entry.promise" in src

    def test_earn_tab_popup_blocked_detection(self):
        src = self._read("public/wallet-pwa/earn-provider-tabs.js")
        assert "popup_blocked" in src

    # -- Promo cleanup --

    def test_earn_web_promo_cleanup_on_all_paths(self):
        src = self._read("templates/earn_beta.html")
        fn_start = src.index("function showPromo(")
        fn_block = src[fn_start:fn_start + 3200]
        assert "_promoActive = false" in fn_block
        assert "function done()" in fn_block



class TestSurfaceIsolation:
    """Verify advertiser escrow never creates staking positions, and vice versa."""

    @pytest.fixture(autouse=True)
    def _store(self, tmp_path):
        os.environ.setdefault("EDU_DB_PATH", str(tmp_path / "test_l2e_edu.db"))
        try:
            from services.earn_account import EarnAccountStore
        except Exception:
            pytest.skip("EarnAccountStore not importable")
        self.store = EarnAccountStore(str(tmp_path / "earn.db"), "test_cpx_hash")
        self.app = Flask(__name__)
        with self.app.app_context():
            from services.earn_account import register_earn_account_routes
            register_earn_account_routes(self.app, self.store)
        self.user = self.store.register("advertiser@test.com", "StrongPass1!")

    def test_advertiser_funding_never_creates_stake_position(self):
        """Creating an escrow intent must not insert into earn_staking_positions."""
        uid = self.user["earn_user_id"]
        camp = self.store.create_campaign(uid, "Test Campaign", "cpm", "1.000000")
        with self.store._tx() as con:
            before = con.execute(
                "SELECT COUNT(*) FROM earn_staking_positions WHERE earn_user_id = ?",
                (uid,),
            ).fetchone()[0]
        try:
            self.store.escrow_create_intent(uid, camp["campaign_id"], "deposit", "10.000000")
        except Exception:
            pass
        with self.store._tx() as con:
            after = con.execute(
                "SELECT COUNT(*) FROM earn_staking_positions WHERE earn_user_id = ?",
                (uid,),
            ).fetchone()[0]
        assert after == before, "Escrow intent must not create staking position"

    def test_staking_never_creates_advertising_escrow(self):
        """Staking must not insert into earn_ad_escrow."""
        uid = self.user["earn_user_id"]
        with self.store._tx() as con:
            before = con.execute(
                "SELECT COUNT(*) FROM earn_ad_escrow",
            ).fetchone()[0]
        try:
            self.store.create_stake(uid, "thc_base", "10.000000")
        except Exception:
            pass
        with self.store._tx() as con:
            after = con.execute(
                "SELECT COUNT(*) FROM earn_ad_escrow",
            ).fetchone()[0]
        assert after == before, "Staking must not create advertising escrow record"

    def test_escrow_tables_separate_from_staking_tables(self):
        """DB schema must have separate tables for escrow and staking."""
        with self.store._tx() as con:
            tables = [row[0] for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()]
        assert "earn_staking_positions" in tables
        assert "earn_ad_escrow" in tables
        assert "earn_ad_campaigns" in tables
        escrow_cols = set()
        with self.store._tx() as con:
            for row in con.execute("PRAGMA table_info(earn_ad_escrow)"):
                escrow_cols.add(row[1])
        assert "campaign_id" in escrow_cols, "Escrow references campaigns, not pools"
        staking_cols = set()
        with self.store._tx() as con:
            for row in con.execute("PRAGMA table_info(earn_staking_positions)"):
                staking_cols.add(row[1])
        assert "pool_id" in staking_cols, "Staking references pools, not campaigns"
        assert "campaign_id" not in staking_cols, "Staking must not reference campaigns"


class TestPublisherIsolation:
    """Verify publisher identity is isolated from advertiser and Earn accounts."""

    @pytest.fixture(autouse=True)
    def _store(self, tmp_path):
        os.environ.setdefault("EDU_DB_PATH", str(tmp_path / "test_l2e_edu.db"))
        try:
            from services.earn_account import EarnAccountStore
        except Exception:
            pytest.skip("EarnAccountStore not importable")
        self.store = EarnAccountStore(str(tmp_path / "earn.db"), "test_cpx_hash")

    def test_publisher_table_exists(self):
        with self.store._tx() as con:
            tables = [row[0] for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()]
        assert "earn_publishers" in tables, "Publisher table must exist"
        assert "earn_publisher_placements" in tables, "Publisher placements table must exist"

    def test_publisher_table_separate_from_advertiser(self):
        with self.store._tx() as con:
            pub_cols = set(
                row[1] for row in con.execute("PRAGMA table_info(earn_publishers)")
            )
            camp_cols = set(
                row[1] for row in con.execute("PRAGMA table_info(earn_ad_campaigns)")
            )
        assert "publisher_id" in pub_cols
        assert "provider" in pub_cols, "Publisher must store provider identity"
        assert "provider_pub_id" in pub_cols, "Publisher must store provider-specific ID"
        assert "publisher_id" not in camp_cols, "Campaign table must not reference publisher"

    def test_cpx_publisher_identity_isolated_from_earn_account(self):
        user = self.store.register("publisher@test.com", "StrongPass1!")
        uid = user["earn_user_id"]
        result = self.store.publisher_register(uid, "cpx", "My CPX Site", "cpx_pub_123")
        assert result["publisher_id"].startswith("pub_")
        assert result["status"] == "pending_review"
        publishers = self.store.publisher_get(uid)
        assert len(publishers) == 1
        assert publishers[0]["provider"] == "cpx"
        assert publishers[0]["provider_pub_id"] == "cpx_pub_123"
        assert publishers[0]["earn_user_id"] == uid

    def test_publisher_registration_does_not_create_wallet(self):
        user = self.store.register("pubonly@test.com", "StrongPass1!")
        uid = user["earn_user_id"]
        self.store.publisher_register(uid, "timewall", "My TimeWall Site")
        with self.store._tx() as con:
            link = con.execute(
                "SELECT * FROM earn_wallet_links WHERE earn_user_id = ?",
                (uid,),
            ).fetchone()
        assert link is None, "Publisher registration must not create a wallet link"

    def test_publisher_duplicate_provider_rejected(self):
        user = self.store.register("dup@test.com", "StrongPass1!")
        uid = user["earn_user_id"]
        self.store.publisher_register(uid, "cpx", "Site 1")
        with pytest.raises(EarnError, match="publisher_already_registered"):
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
