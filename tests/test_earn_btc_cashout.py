"""Regression coverage for wallet-optional Earn BTC cashout.

These tests exercise the account-side contract only.  The fake reserve
verifier is read-only and no test contains a signer, private key or broadcast
path.
"""
import os
import sqlite3
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from flask import Flask

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.earn_account import (  # noqa: E402
    EarnAccountStore,
    EarnError,
    _btc_cashout_address_is_mainnet,
    register_earn_account_routes,
)


VALID_ADDRESS = "1BoatSLRHtKNngkdXEeobR76b53LETtpyT"
VALID_BECH32 = "bc1qqqqsyqcyq5rqwzqfpg9scrgwpugpzysn4v0345"
INVALID_CHECKSUM = "1BoatSLRHtKNngkdXEeobR76b53LETtpyU"


class FakeReserve:
    def __init__(self, confirmed_sats=5_000_000):
        self.confirmed_sats = confirmed_sats
        self.observed_at = 1_700_000_000
        self.source = "test-reserve"
        self.calls = 0

    def snapshot(self):
        self.calls += 1
        return {
            "confirmed_sats": self.confirmed_sats,
            "observed_at": self.observed_at,
            "source": self.source,
        }


class VerifiedProof:
    confirmed = True

    def __init__(self, txid, amount_sat):
        self.txid = txid
        self.amount_sat = amount_sat


class FakeTxVerifier:
    def __init__(self, amount_sat):
        self.amount_sat = amount_sat
        self.calls = []

    def verify_tx(self, **kwargs):
        self.calls.append(kwargs)
        return VerifiedProof(kwargs["txid"], self.amount_sat)


@pytest.fixture()
def configured_env():
    values = {
        "EARN_BTC_EXTERNAL_CASHOUT_ENABLED": "1",
        "EARN_BTC_AUTOMATIC_PAYOUT_ENABLED": "0",
        "EARN_BTC_CASHOUT_SAT_PER_THC": "10",
        "EARN_BTC_CASHOUT_NETWORK_FEE_SAT": "100",
        "EARN_BTC_CASHOUT_REQUIRE_EMAIL_VERIFIED": "1",
        "EARN_BTC_CASHOUT_REQUIRE_RESERVE_ATTESTATION": "1",
        "EARN_BTC_CASHOUT_MAX_OPEN_REQUESTS": "1",
    }
    with patch.dict(os.environ, values):
        yield


@pytest.fixture()
def reserve():
    return FakeReserve()


@pytest.fixture()
def store(tmp_path, reserve, configured_env):
    return EarnAccountStore(str(tmp_path / "earn.db"), "test-key", btc_reserve_verifier=reserve)


@pytest.fixture()
def user(store):
    result = store.register("cashout@example.com", "password123")
    with sqlite3.connect(store.db_path) as con:
        con.execute(
            "UPDATE earn_accounts SET email_verified=1 WHERE earn_user_id=?",
            (result["earn_user_id"],),
        )
        con.commit()
    return result


@pytest.fixture()
def client(store):
    app = Flask(__name__)
    app.config["TESTING"] = True
    register_earn_account_routes(app, store)
    return app.test_client()


def _token(client):
    response = client.post(
        "/api/earn/login",
        json={"email": "cashout@example.com", "password": "password123"},
    )
    assert response.status_code == 200
    return response.get_json()["access_token"]


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _seed(store, uid, amount="150000.000000"):
    entry, _ = store.record_thc_credit(uid, "test", "cashout-seed", amount)
    store.transition_thc(entry["entry_id"], "confirmed")


def _quote(client, token, amount="100000.000000"):
    response = client.post(
        "/api/earn/btc-cashout/quote",
        json={"gross_thc": amount},
        headers=_auth(token),
    )
    assert response.status_code == 200
    return response.get_json()


class TestEarnBtcCashoutContract:
    def test_feature_is_disabled_by_default(self, tmp_path, reserve):
        with patch.dict(os.environ, {
            "EARN_BTC_EXTERNAL_CASHOUT_ENABLED": "0",
            "EARN_BTC_CASHOUT_SAT_PER_THC": "10",
        }, clear=False):
            store = EarnAccountStore(str(tmp_path / "disabled.db"), "test", btc_reserve_verifier=reserve)
            user = store.register("disabled@example.com", "password123")
            with pytest.raises(EarnError, match="btc_cashout_not_enabled"):
                store.issue_external_btc_quote(user["earn_user_id"], gross_thc="100000")

    def test_auth_required_and_no_public_signer_route(self, client):
        assert client.post("/api/earn/btc-cashout/quote", json={"gross_thc": "100000"}).status_code == 401
        assert client.post("/api/earn/btc-cashout/approve").status_code in (404, 405)
        assert client.post("/api/earn/btc-cashout/broadcast").status_code in (404, 405)

    def test_quote_has_explicit_rate_fee_and_network_cost(self, client, user, store):
        token = _token(client)
        quote = _quote(client, token)["quote_ref"]
        body = client.post(
            "/api/earn/btc-cashout/quote",
            json={"gross_thc": "100000.000000"}, headers=_auth(token),
        ).get_json()
        assert body["fee_bps"] == 800
        assert body["fee_thc"] == "8000.000000"
        assert body["net_thc"] == "92000.000000"
        assert body["sat_per_thc"] == "10.000000"
        assert body["network_fee_sat"] == 100
        assert body["btc_amount_sat"] == 919900
        assert quote != body["quote_ref"]
        assert body["wallet_required"] is False

    def test_mainnet_address_validation_rejects_bad_checksum_and_testnet(self):
        assert _btc_cashout_address_is_mainnet(VALID_ADDRESS)
        assert _btc_cashout_address_is_mainnet(VALID_BECH32)
        assert not _btc_cashout_address_is_mainnet(INVALID_CHECKSUM)
        assert not _btc_cashout_address_is_mainnet("tb1qqqqsyqcyq5rqwzqfpg9scrgwpugpzysn4v0345")

    def test_confirmation_identity_and_wallet_optional(self, client, user, store):
        _seed(store, user["earn_user_id"])
        token = _token(client)
        quote = _quote(client, token)
        missing_confirmation = client.post(
            "/api/earn/btc-cashout/request",
            json={"quote_ref": quote["quote_ref"], "btc_address": VALID_ADDRESS,
                  "confirm": False, "idempotency_key": "confirm-1"},
            headers=_auth(token),
        )
        assert missing_confirmation.status_code == 400
        assert missing_confirmation.get_json()["error"] == "btc_cashout_confirmation_required"
        response = client.post(
            "/api/earn/btc-cashout/request",
            json={"quote_ref": quote["quote_ref"], "btc_address": VALID_ADDRESS,
                  "confirm": True, "idempotency_key": "confirm-1"},
            headers=_auth(token),
        )
        assert response.status_code == 201
        body = response.get_json()
        assert body["status"] == "funds_reserved"
        assert body["cashout"]["earn_user_id"] == user["earn_user_id"]
        assert store.wallet_link_for_user(user["earn_user_id"]) is None

    def test_atomic_reservation_idempotency_and_balance_projection(self, client, user, store, reserve):
        _seed(store, user["earn_user_id"])
        token = _token(client)
        quote = _quote(client, token)
        payload = {"quote_ref": quote["quote_ref"], "btc_address": VALID_ADDRESS,
                   "confirm": True, "idempotency_key": "same-request"}
        first = client.post("/api/earn/btc-cashout/request", json=payload, headers=_auth(token))
        second = client.post("/api/earn/btc-cashout/request", json=payload, headers=_auth(token))
        assert first.status_code == 201 and second.status_code == 201
        assert first.get_json()["withdrawal_id"] == second.get_json()["withdrawal_id"]
        assert reserve.calls == 1
        balance = client.get("/api/earn/balance", headers=_auth(token)).get_json()
        assert balance["reserved"] == "100000.000000"
        assert balance["available"] == "50000.000000"
        assert balance["withdrawn"] == "0.000000"
        conflict = dict(payload, btc_address=VALID_BECH32)
        conflict_response = client.post("/api/earn/btc-cashout/request", json=conflict, headers=_auth(token))
        assert conflict_response.status_code == 409
        assert conflict_response.get_json()["error"] == "cashout_idempotency_conflict"

    def test_email_gate_and_reserve_gate_fail_closed(self, tmp_path, reserve, configured_env):
        store = EarnAccountStore(str(tmp_path / "gate.db"), "test", btc_reserve_verifier=reserve)
        user = store.register("unverified@example.com", "password123")
        quote = store.issue_external_btc_quote(user["earn_user_id"], gross_thc="100000")
        with pytest.raises(EarnError, match="identity_verification_required"):
            store.request_external_btc_cashout(
                user["earn_user_id"], quote_ref=quote["quote_ref"],
                btc_address=VALID_ADDRESS, idempotency_key="identity-1", confirm=True,
            )
        reserve.confirmed_sats = 10
        with sqlite3.connect(store.db_path) as con:
            con.execute("UPDATE earn_accounts SET email_verified=1 WHERE earn_user_id=?", (user["earn_user_id"],))
            con.commit()
        _seed(store, user["earn_user_id"])
        quote = store.issue_external_btc_quote(user["earn_user_id"], gross_thc="100000")
        with pytest.raises(EarnError, match="btc_reserve_insufficient"):
            store.request_external_btc_cashout(
                user["earn_user_id"], quote_ref=quote["quote_ref"],
                btc_address=VALID_ADDRESS, idempotency_key="reserve-1", confirm=True,
            )

    def test_history_and_audit_are_account_scoped(self, client, user, store):
        _seed(store, user["earn_user_id"])
        token = _token(client)
        quote = _quote(client, token)
        created = client.post(
            "/api/earn/btc-cashout/request",
            json={"quote_ref": quote["quote_ref"], "btc_address": VALID_ADDRESS,
                  "confirm": True, "idempotency_key": "history-1"},
            headers=_auth(token),
        ).get_json()
        cashout_id = created["withdrawal_id"]
        history = client.get("/api/earn/btc-cashout/history", headers=_auth(token)).get_json()
        assert history["withdrawals"][0]["cashout_id"] == cashout_id
        detail = client.get(f"/api/earn/btc-cashout/{cashout_id}", headers=_auth(token)).get_json()
        assert [event["to_state"] for event in detail["audit"]] == ["requested", "validated", "funds_reserved"]

    def test_settlement_is_observer_verified_and_idempotent(self, client, user, store):
        _seed(store, user["earn_user_id"])
        token = _token(client)
        quote = _quote(client, token)
        created = client.post(
            "/api/earn/btc-cashout/request",
            json={"quote_ref": quote["quote_ref"], "btc_address": VALID_ADDRESS,
                  "confirm": True, "idempotency_key": "settle-1"},
            headers=_auth(token),
        ).get_json()["cashout"]
        store.begin_external_btc_cashout(user["earn_user_id"], created["cashout_id"])
        verifier = FakeTxVerifier(created["btc_amount_sat"])
        settled = store.settle_external_btc_cashout(
            user["earn_user_id"], created["cashout_id"],
            btc_txid="a" * 64, verifier=verifier,
        )
        again = store.settle_external_btc_cashout(
            user["earn_user_id"], created["cashout_id"],
            btc_txid="a" * 64, verifier=verifier,
        )
        assert settled["state"] == "settled"
        assert settled["lifecycle_state"] == "completed"
        assert again["cashout_id"] == settled["cashout_id"]
        assert store.thc_balance(user["earn_user_id"])["withdrawn"] == "100000.000000"

    def test_reject_and_known_failure_release_only_pre_handoff(self, client, user, store):
        _seed(store, user["earn_user_id"])
        token = _token(client)
        quote = _quote(client, token)
        first = client.post(
            "/api/earn/btc-cashout/request",
            json={"quote_ref": quote["quote_ref"], "btc_address": VALID_ADDRESS,
                  "confirm": True, "idempotency_key": "reject-1"},
            headers=_auth(token),
        ).get_json()["cashout"]
        rejected = store.reject_external_btc_cashout(
            user["earn_user_id"], first["cashout_id"], reason="policy review",
        )
        assert rejected["lifecycle_state"] == "rejected"
        assert store.thc_balance(user["earn_user_id"])["available"] == "150000.000000"

        quote2 = _quote(client, token)
        second = client.post(
            "/api/earn/btc-cashout/request",
            json={"quote_ref": quote2["quote_ref"], "btc_address": VALID_ADDRESS,
                  "confirm": True, "idempotency_key": "failed-1"},
            headers=_auth(token),
        ).get_json()["cashout"]
        failed = store.fail_external_btc_cashout(
            user["earn_user_id"], second["cashout_id"], reason="reserve freeze",
        )
        assert failed["lifecycle_state"] == "failed"

    def test_restart_migration_is_additive(self, tmp_path, reserve):
        path = str(tmp_path / "restart.db")
        first = EarnAccountStore(path, "test", btc_reserve_verifier=reserve)
        second = EarnAccountStore(path, "test", btc_reserve_verifier=reserve)
        with sqlite3.connect(path) as con:
            columns = {row[1] for row in con.execute("PRAGMA table_info(earn_external_btc_cashouts)")}
            tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "lifecycle_state" in columns
        assert "network_fee_sat" in columns
        assert "earn_external_btc_quotes" in tables
        assert "earn_external_btc_cashout_audit" in tables
        assert first.db_path == second.db_path

    def test_automatic_payout_is_always_disabled_in_public_config(self, client):
        body = client.get("/api/earn/btc-cashout/config").get_json()
        assert body["automatic_payout_enabled"] is False
