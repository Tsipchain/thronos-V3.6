"""Tests for the Pythia THR→THC Earn Funding Bridge.

Covers:
  1. THR→THC conversion at configurable exchange rate
  2. Idempotent funding operations
  3. THC distribution to users from treasury
  4. Batch distribution
  5. Double-payout protection
  6. Dormant user rejection
  7. Insufficient balance guards
  8. BTC inflow logging
  9. Funding status aggregation
 10. Admin API route auth and integration
"""
import json
import os
import secrets
import sys
import time
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest
from flask import Flask

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.earn_account import EarnAccountStore, EarnError, register_earn_account_routes
from services.pythia_earn_funding import (
    FundingError,
    ensure_schema,
    fund_earn_treasury,
    distribute_thc,
    batch_distribute,
    record_btc_inflow,
    btc_inflow_summary,
    funding_status,
    _rate,
    _DEFAULT_THR_TO_THC_RATE,
)

_TEST_KEY = "test-earn-identity-key-funding"
_PYTHIA_ADDR = "THR_pythia_treasury_test_address"
_POOL_VAULT = "THR_pool_vault_test_address"


@pytest.fixture()
def store(tmp_path):
    from services.pythia_earn_funding import _schema_initialized
    _schema_initialized.clear()
    return EarnAccountStore(str(tmp_path / "earn.db"), _TEST_KEY)


def _verify_email(store, earn_user_id):
    """Set email_verified=1 directly in the DB for testing."""
    import sqlite3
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
def user_a(store):
    u = store.register("alice@example.com", "password123")
    _verify_email(store, u["earn_user_id"])
    return u


@pytest.fixture()
def user_b(store):
    u = store.register("bob@example.com", "password456")
    _verify_email(store, u["earn_user_id"])
    return u


@pytest.fixture()
def app(store):
    flask_app = Flask(__name__)
    flask_app.config["TESTING"] = True
    register_earn_account_routes(flask_app, store)
    return flask_app


@pytest.fixture()
def client(app):
    return app.test_client()


def _make_mock_ledger(balance=50000.0):
    """Create a mock THR ledger module."""
    mock = MagicMock()
    mock.get_thr_balance.return_value = balance
    mock.debit_thr_balance.side_effect = lambda **kw: {
        "tx_id": f"TX-{int(time.time())}-{secrets.token_hex(4)}",
        "from": kw.get("from_address", ""),
        "to": kw.get("to_address", ""),
        "amount": kw.get("amount", 0),
        "fee_burned": 0.001,
        "status": "confirmed",
    }
    mock.credit_pythia_pool.side_effect = lambda **kw: {
        "pool_event_id": f"POOL-{int(time.time())}-{secrets.token_hex(4).upper()}",
    }
    return mock


def _patch_ledger(balance=50000.0):
    """Patch _thr_ledger() to return a mock."""
    return patch(
        "services.pythia_earn_funding._thr_ledger",
        return_value=_make_mock_ledger(balance),
    )


# ── Exchange Rate ───────────────────────────────────────────────────────

class TestExchangeRate:
    def test_default_rate(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PYTHIA_THR_TO_THC_RATE", None)
            assert _rate() == _DEFAULT_THR_TO_THC_RATE

    def test_custom_rate(self):
        with patch.dict(os.environ, {"PYTHIA_THR_TO_THC_RATE": "5000"}):
            assert _rate() == Decimal("5000")

    def test_invalid_rate_falls_back(self):
        with patch.dict(os.environ, {"PYTHIA_THR_TO_THC_RATE": "not_a_number"}):
            assert _rate() == _DEFAULT_THR_TO_THC_RATE

    def test_zero_rate_falls_back(self):
        with patch.dict(os.environ, {"PYTHIA_THR_TO_THC_RATE": "0"}):
            assert _rate() == _DEFAULT_THR_TO_THC_RATE

    def test_negative_rate_falls_back(self):
        with patch.dict(os.environ, {"PYTHIA_THR_TO_THC_RATE": "-100"}):
            assert _rate() == _DEFAULT_THR_TO_THC_RATE


# ── Fund Earn Treasury ──────────────────────────────────────────────────

class TestFundEarnTreasury:
    def test_basic_funding(self, store):
        with _patch_ledger():
            result = fund_earn_treasury(store, _PYTHIA_ADDR, "10")
        assert result["idempotent"] is False
        assert result["thr_amount"] == "10"
        assert Decimal(result["thc_minted"]) == Decimal("10") * _DEFAULT_THR_TO_THC_RATE
        assert result["exchange_rate"] == str(_DEFAULT_THR_TO_THC_RATE)
        assert result["funding_id"].startswith("pyf_")
        assert result["receipt_sha256"]

    def test_idempotent_funding(self, store):
        ref = "test_idem_ref_001"
        with _patch_ledger():
            r1 = fund_earn_treasury(store, _PYTHIA_ADDR, "5", funding_ref=ref)
            assert r1["idempotent"] is False
            r2 = fund_earn_treasury(store, _PYTHIA_ADDR, "5", funding_ref=ref)
            assert r2["idempotent"] is True
            assert r2["funding_id"] == r1["funding_id"]

    def test_insufficient_balance(self, store):
        with _patch_ledger(balance=0.5):
            with pytest.raises(FundingError, match="insufficient_pythia_thr_balance"):
                fund_earn_treasury(store, _PYTHIA_ADDR, "100")

    def test_invalid_amount(self, store):
        with pytest.raises(FundingError, match="invalid_amount"):
            fund_earn_treasury(store, _PYTHIA_ADDR, "not_a_number")

    def test_amount_too_large(self, store):
        with pytest.raises(FundingError, match="amount_out_of_range"):
            fund_earn_treasury(store, _PYTHIA_ADDR, "99999")

    def test_amount_too_small(self, store):
        with pytest.raises(FundingError, match="amount_out_of_range"):
            fund_earn_treasury(store, _PYTHIA_ADDR, "0.0001")

    def test_custom_exchange_rate(self, store):
        with _patch_ledger(), patch.dict(os.environ, {"PYTHIA_THR_TO_THC_RATE": "5000"}):
            result = fund_earn_treasury(store, _PYTHIA_ADDR, "2")
            assert Decimal(result["thc_minted"]) == Decimal("10000")
            assert result["exchange_rate"] == "5000"

    def test_treasury_credited(self, store):
        with _patch_ledger():
            fund_earn_treasury(store, _PYTHIA_ADDR, "1")
        summary = store.treasury_summary()
        assert Decimal(summary["total_balance"]) == Decimal("1000.000000")
        assert "pythia_thr_conversion" in summary["by_source"]


# ── Distribute THC ──────────────────────────────────────────────────────

class TestDistributeTHC:
    def _fund_treasury(self, store, amount="10"):
        with _patch_ledger():
            return fund_earn_treasury(store, _PYTHIA_ADDR, amount)

    def test_distribute_to_user(self, store, user_a):
        self._fund_treasury(store)
        result = distribute_thc(
            store, user_a["earn_user_id"], "500",
            reason="leaderboard_prize",
        )
        assert result["idempotent"] is False
        assert result["thc_amount"] == "500.000000"
        assert result["dist_id"].startswith("pyd_")

    def test_idempotent_distribution(self, store, user_a):
        self._fund_treasury(store)
        ref = "dist_idem_001"
        r1 = distribute_thc(store, user_a["earn_user_id"], "100", "prize", dist_ref=ref)
        r2 = distribute_thc(store, user_a["earn_user_id"], "100", "prize", dist_ref=ref)
        assert r1["idempotent"] is False
        assert r2["idempotent"] is True
        assert r2["dist_id"] == r1["dist_id"]

    def test_unknown_user_rejected(self, store):
        self._fund_treasury(store)
        with pytest.raises(FundingError, match="unknown_earn_user"):
            distribute_thc(store, "nonexistent_user", "100", "test")

    def test_unverified_user_rejected(self, store):
        self._fund_treasury(store)
        raw = store.register("unverified@example.com", "password123")
        with pytest.raises(FundingError, match="user_not_verified"):
            distribute_thc(store, raw["earn_user_id"], "100", "test")

    def test_insufficient_treasury_rejected(self, store, user_a):
        with pytest.raises(FundingError, match="insufficient_treasury_balance"):
            distribute_thc(store, user_a["earn_user_id"], "100", "test")

    def test_zero_amount_rejected(self, store, user_a):
        self._fund_treasury(store)
        with pytest.raises(FundingError, match="thc_amount_must_be_positive"):
            distribute_thc(store, user_a["earn_user_id"], "0", "test")

    def test_distribution_deducts_treasury(self, store, user_a):
        self._fund_treasury(store)  # 10 THR = 10000 THC
        distribute_thc(store, user_a["earn_user_id"], "3000", "prize")
        summary = store.treasury_summary()
        assert Decimal(summary["total_balance"]) == Decimal("7000.000000")


# ── Batch Distribution ──────────────────────────────────────────────────

class TestBatchDistribute:
    def _fund_treasury(self, store, amount="100"):
        with _patch_ledger():
            return fund_earn_treasury(store, _PYTHIA_ADDR, amount)

    def test_batch_multiple_users(self, store, user_a, user_b):
        self._fund_treasury(store)
        result = batch_distribute(store, [
            {"earn_user_id": user_a["earn_user_id"], "thc_amount": "5000", "reason": "1st_place"},
            {"earn_user_id": user_b["earn_user_id"], "thc_amount": "3000", "reason": "2nd_place"},
        ])
        assert result["succeeded"] == 2
        assert result["failed"] == 0
        assert Decimal(result["total_distributed"]) == Decimal("8000.000000")

    def test_batch_partial_failure(self, store, user_a):
        self._fund_treasury(store)
        result = batch_distribute(store, [
            {"earn_user_id": user_a["earn_user_id"], "thc_amount": "5000", "reason": "prize"},
            {"earn_user_id": "nonexistent", "thc_amount": "1000", "reason": "prize"},
        ])
        assert result["succeeded"] == 1
        assert result["failed"] == 1

    def test_batch_too_large(self, store):
        items = [{"earn_user_id": "x", "thc_amount": "1", "reason": "t"}] * 101
        with pytest.raises(FundingError, match="batch_too_large"):
            batch_distribute(store, items)


# ── BTC Inflow Logging ──────────────────────────────────────────────────

class TestBTCInflowLogging:
    def test_record_inflow(self, store):
        result = record_btc_inflow(
            store,
            block_height=870000,
            tip_hash="0000000000000000000abcdef1234567890abcdef1234567890abcdef12345678",
            source="node_observer",
            raw_data={"block_height": 870000, "confirmations": 6},
        )
        assert result["log_id"].startswith("btcin_")

    def test_inflow_summary(self, store):
        for i in range(3):
            record_btc_inflow(store, block_height=870000 + i, tip_hash=None,
                              source="test", raw_data={"i": i})
        summary = btc_inflow_summary(store)
        assert summary["total_observations"] == 3
        assert len(summary["recent"]) == 3


# ── Funding Status ──────────────────────────────────────────────────────

class TestFundingStatus:
    def test_empty_status(self, store):
        status = funding_status(store)
        assert status["total_thr_locked"] == "0"
        assert status["total_thc_minted"] == "0"
        assert status["total_thc_distributed"] == "0"
        assert status["funding_operations"] == 0
        assert status["btc_observations"] == 0

    def test_status_after_funding_and_distribution(self, store, user_a):
        with _patch_ledger():
            fund_earn_treasury(store, _PYTHIA_ADDR, "5")

        distribute_thc(store, user_a["earn_user_id"], "1000", "test")
        record_btc_inflow(store, block_height=870000, tip_hash=None,
                          source="test", raw_data={})

        status = funding_status(store)
        assert Decimal(status["total_thr_locked"]) == Decimal("5")
        assert Decimal(status["total_thc_minted"]) == Decimal("5000")
        assert Decimal(status["total_thc_distributed"]) == Decimal("1000")
        assert status["funding_operations"] == 1
        assert status["distribution_operations"] == 1
        assert status["btc_observations"] == 1


# ── Admin API Routes ────────────────────────────────────────────────────

class TestAdminRoutes:
    @pytest.fixture(autouse=True)
    def _env(self):
        with patch.dict(os.environ, {"EARN_ADMIN_TOKEN": "test-admin-secret"}):
            yield

    def test_fund_earn_requires_auth(self, client):
        resp = client.post("/api/admin/pythia/fund-earn",
                           json={"pythia_address": _PYTHIA_ADDR, "thr_amount": "1"})
        assert resp.status_code == 403

    def test_earn_status_requires_auth(self, client):
        resp = client.get("/api/admin/pythia/earn-status")
        assert resp.status_code == 403

    def test_earn_status_ok(self, client):
        resp = client.get(
            "/api/admin/pythia/earn-status",
            headers={"X-Earn-Admin-Token": "test-admin-secret"},
        )
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["ok"] is True
        assert "exchange_rate" in data

    def test_fund_earn_ok(self, client):
        with _patch_ledger():
            resp = client.post(
                "/api/admin/pythia/fund-earn",
                json={"pythia_address": _PYTHIA_ADDR, "thr_amount": "5"},
                headers={"X-Earn-Admin-Token": "test-admin-secret"},
            )
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["ok"] is True
        assert data["thr_amount"] == "5"
        assert Decimal(data["thc_minted"]) == Decimal("5000")

    def test_btc_inflow_ok(self, client):
        resp = client.post(
            "/api/admin/pythia/btc-inflow",
            json={"block_height": 870000, "tip_hash": "abc123", "source": "node_observer"},
            headers={"X-Earn-Admin-Token": "test-admin-secret"},
        )
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["ok"] is True
        assert data["log_id"].startswith("btcin_")

    def test_btc_inflows_list(self, client):
        resp = client.get(
            "/api/admin/pythia/btc-inflows",
            headers={"X-Earn-Admin-Token": "test-admin-secret"},
        )
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["ok"] is True
        assert "total_observations" in data
