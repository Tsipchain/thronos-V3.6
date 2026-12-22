"""Tests for the T2E → Earn THC settlement connector."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from decimal import Decimal
from unittest.mock import patch, MagicMock

import pytest

from services.earn_account import EarnAccountStore
from services.t2e_earn_connector import (
    ConnectorError,
    settle_eligibility,
    settlement_history,
    settlement_summary,
    _schema_initialized as _connector_schema_initialized,
    _DEFAULT_T2E_TO_THC,
    _t2e_to_thc_rate,
)
from services.pythia_earn_funding import (
    fund_earn_treasury,
    _schema_initialized as _funding_schema_initialized,
    _THC_SCALE,
)

_TEST_KEY = "test-integration-key"
_PYTHIA_ADDR = "thr_pythia_test_addr"
_EXPORT_SECRET = "test-export-secret-key-for-hmac"


@contextmanager
def _patch_ledger(balance=50000.0):
    mock = MagicMock()
    mock.debit_thr_balance = MagicMock(return_value={"tx_id": "mock_tx_001"})
    mock.credit_pythia_pool = MagicMock(return_value={"pool_event_id": "mock_pool_001"})
    mock.get_thr_balance = MagicMock(return_value=balance)
    with patch("services.pythia_earn_funding._thr_ledger", return_value=mock):
        yield mock


def _sign_receipt(receipt: dict, secret: str) -> dict:
    canonical = json.dumps(receipt, sort_keys=True, separators=(",", ":"))
    sig = hmac.new(secret.encode(), canonical.encode(), hashlib.sha256).hexdigest()
    return {**receipt, "signature": sig}


def _make_receipt(event_id: str, earn_user_ref: str, reward: str = "5",
                  tenant_id: str = "gym1", challenge_id: str = "ch1") -> dict:
    return {
        "event_id": event_id,
        "earn_user_ref": earn_user_ref,
        "tenant_id": tenant_id,
        "challenge_id": challenge_id,
        "reward_t2e": reward,
        "completed_at": int(time.time()) - 3600,
        "status": "eligible",
        "source": "gym_verified_challenge",
        "credit_authorized": False,
        "payout_enabled": False,
    }


def _verify_email(store, earn_user_id):
    con = sqlite3.connect(store.db_path, timeout=15)
    try:
        con.execute(
            "UPDATE earn_accounts SET email_verified = 1 WHERE earn_user_id = ?",
            (earn_user_id,),
        )
        con.commit()
    finally:
        con.close()


@pytest.fixture()
def store(tmp_path):
    _connector_schema_initialized.clear()
    _funding_schema_initialized.clear()
    return EarnAccountStore(str(tmp_path / "earn.db"), _TEST_KEY)


@pytest.fixture()
def funded_store(store):
    with _patch_ledger():
        fund_earn_treasury(store, _PYTHIA_ADDR, "50")
    return store


@pytest.fixture()
def user_a(store):
    u = store.register("gym_alice@example.com", "password123")
    _verify_email(store, u["earn_user_id"])
    return u


class TestConversionRate:
    def test_default_rate(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("T2E_TO_THC_RATE", None)
            assert _t2e_to_thc_rate() == _DEFAULT_T2E_TO_THC

    def test_custom_rate(self):
        with patch.dict(os.environ, {"T2E_TO_THC_RATE": "2.5"}):
            assert _t2e_to_thc_rate() == Decimal("2.5")

    def test_invalid_rate_falls_back(self):
        with patch.dict(os.environ, {"T2E_TO_THC_RATE": "nope"}):
            assert _t2e_to_thc_rate() == _DEFAULT_T2E_TO_THC


class TestSettleEligibility:
    def test_settle_single_receipt(self, funded_store, user_a):
        receipt = _sign_receipt(
            _make_receipt("gym_evt_001", "earn_ref_alice", "10"),
            _EXPORT_SECRET,
        )
        result = settle_eligibility(
            funded_store, user_a["earn_user_id"], "earn_ref_alice",
            [receipt], _EXPORT_SECRET,
        )
        assert result["settled"] == 1
        assert result["skipped"] == 0
        assert result["results"][0]["status"] == "settled"
        assert result["results"][0]["thc_amount"] == "10.000000"

    def test_idempotent_settlement(self, funded_store, user_a):
        receipt = _sign_receipt(
            _make_receipt("gym_evt_002", "earn_ref_alice", "5"),
            _EXPORT_SECRET,
        )
        r1 = settle_eligibility(
            funded_store, user_a["earn_user_id"], "earn_ref_alice",
            [receipt], _EXPORT_SECRET,
        )
        assert r1["settled"] == 1
        r2 = settle_eligibility(
            funded_store, user_a["earn_user_id"], "earn_ref_alice",
            [receipt], _EXPORT_SECRET,
        )
        assert r2["settled"] == 0
        assert r2["skipped"] == 1
        assert r2["results"][0]["status"] == "already_settled"

    def test_bad_signature_rejected(self, funded_store, user_a):
        receipt = _make_receipt("gym_evt_003", "earn_ref_alice")
        receipt["signature"] = "bad_sig"
        result = settle_eligibility(
            funded_store, user_a["earn_user_id"], "earn_ref_alice",
            [receipt], _EXPORT_SECRET,
        )
        assert result["skipped"] == 1
        assert result["results"][0]["status"] == "invalid_signature"

    def test_not_eligible_skipped(self, funded_store, user_a):
        raw = _make_receipt("gym_evt_004", "earn_ref_alice")
        raw["status"] = "pending"
        receipt = _sign_receipt(raw, _EXPORT_SECRET)
        result = settle_eligibility(
            funded_store, user_a["earn_user_id"], "earn_ref_alice",
            [receipt], _EXPORT_SECRET,
        )
        assert result["results"][0]["status"] == "not_eligible"

    def test_dry_run(self, funded_store, user_a):
        receipt = _sign_receipt(
            _make_receipt("gym_evt_005", "earn_ref_alice", "20"),
            _EXPORT_SECRET,
        )
        result = settle_eligibility(
            funded_store, user_a["earn_user_id"], "earn_ref_alice",
            [receipt], _EXPORT_SECRET, dry_run=True,
        )
        assert result["settled"] == 1
        assert result["results"][0]["status"] == "would_settle"
        assert result["results"][0]["thc_amount"] == "20.000000"
        history = settlement_history(funded_store, user_a["earn_user_id"])
        assert len(history) == 0

    def test_custom_rate(self, funded_store, user_a):
        receipt = _sign_receipt(
            _make_receipt("gym_evt_006", "earn_ref_alice", "5"),
            _EXPORT_SECRET,
        )
        with patch.dict(os.environ, {"T2E_TO_THC_RATE": "10"}):
            result = settle_eligibility(
                funded_store, user_a["earn_user_id"], "earn_ref_alice",
                [receipt], _EXPORT_SECRET,
            )
        assert result["results"][0]["thc_amount"] == "50.000000"

    def test_multiple_receipts(self, funded_store, user_a):
        receipts = [
            _sign_receipt(_make_receipt(f"gym_multi_{i}", "earn_ref_alice", "3"), _EXPORT_SECRET)
            for i in range(5)
        ]
        result = settle_eligibility(
            funded_store, user_a["earn_user_id"], "earn_ref_alice",
            receipts, _EXPORT_SECRET,
        )
        assert result["settled"] == 5
        assert result["skipped"] == 0

    def test_empty_receipts(self, funded_store, user_a):
        result = settle_eligibility(
            funded_store, user_a["earn_user_id"], "earn_ref_alice",
            [], _EXPORT_SECRET,
        )
        assert result["settled"] == 0
        assert result["skipped"] == 0

    def test_missing_user_identity(self, funded_store):
        with pytest.raises(ConnectorError, match="missing_user_identity"):
            settle_eligibility(funded_store, "", "", [], _EXPORT_SECRET)


class TestSettlementHistory:
    def test_history_after_settlement(self, funded_store, user_a):
        receipt = _sign_receipt(
            _make_receipt("gym_hist_001", "earn_ref_alice", "7"),
            _EXPORT_SECRET,
        )
        settle_eligibility(
            funded_store, user_a["earn_user_id"], "earn_ref_alice",
            [receipt], _EXPORT_SECRET,
        )
        history = settlement_history(funded_store, user_a["earn_user_id"])
        assert len(history) == 1
        assert history[0]["t2e_event_id"] == "gym_hist_001"
        assert history[0]["thc_amount"] == "7.000000"


class TestSettlementSummary:
    def test_empty_summary(self, store):
        summary = settlement_summary(store)
        assert summary["total_settlements"] == 0
        assert summary["unique_users"] == 0

    def test_summary_after_settlements(self, funded_store, user_a):
        for i in range(3):
            receipt = _sign_receipt(
                _make_receipt(f"gym_sum_{i}", "earn_ref_alice", "10"),
                _EXPORT_SECRET,
            )
            settle_eligibility(
                funded_store, user_a["earn_user_id"], "earn_ref_alice",
                [receipt], _EXPORT_SECRET,
            )
        summary = settlement_summary(funded_store)
        assert summary["total_settlements"] == 3
        assert Decimal(summary["total_thc_settled"]) == Decimal("30.000000")
        assert summary["unique_users"] == 1


class TestAdminRoutes:
    @pytest.fixture()
    def client(self, funded_store, user_a):
        from flask import Flask
        from services.earn_account import register_earn_account_routes
        with patch.dict(os.environ, {"EARN_ADMIN_TOKEN": "test-admin-secret"}):
            app = Flask(__name__)
            app.config["TESTING"] = True
            register_earn_account_routes(app, funded_store)
            yield app.test_client()

    def test_settle_requires_auth(self, client):
        resp = client.post("/api/admin/t2e/settle", json={})
        assert resp.status_code == 403

    def test_settle_ok(self, client, user_a):
        receipt = _sign_receipt(
            _make_receipt("gym_route_001", "earn_ref_alice", "5"),
            _EXPORT_SECRET,
        )
        resp = client.post(
            "/api/admin/t2e/settle",
            json={
                "earn_user_id": user_a["earn_user_id"],
                "earn_user_ref": "earn_ref_alice",
                "receipts": [receipt],
                "export_secret": _EXPORT_SECRET,
            },
            headers={"X-Earn-Admin-Token": "test-admin-secret"},
        )
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["ok"] is True
        assert data["settled"] == 1

    def test_summary_ok(self, client):
        resp = client.get(
            "/api/admin/t2e/summary",
            headers={"X-Earn-Admin-Token": "test-admin-secret"},
        )
        assert resp.status_code == 200
        assert resp.get_json()["ok"] is True

    def test_settlements_ok(self, client):
        resp = client.get(
            "/api/admin/t2e/settlements",
            headers={"X-Earn-Admin-Token": "test-admin-secret"},
        )
        assert resp.status_code == 200
        assert resp.get_json()["ok"] is True
