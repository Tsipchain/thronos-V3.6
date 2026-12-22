"""Tests for gym subscription offers in the Earn marketplace."""
from __future__ import annotations

import os
import tempfile
from unittest.mock import patch

import pytest

os.environ.setdefault("EARN_ADMIN_TOKEN", "test-admin-token-long-enough-for-tests")


@pytest.fixture()
def earn_store():
    with tempfile.TemporaryDirectory() as tmp:
        from services.earn_account import EarnAccountStore
        store = EarnAccountStore(os.path.join(tmp, "earn.db"), "test-identity-key-for-offers")
        yield store


@pytest.fixture()
def app_client(earn_store):
    from flask import Flask
    from services.earn_account import register_earn_account_routes
    app = Flask(__name__)
    app.config["TESTING"] = True
    register_earn_account_routes(app, earn_store)
    yield app.test_client(), earn_store


class TestGymEarnOffers:
    def test_seed_offers(self, earn_store):
        from services.gym_earn_offers import seed_offers
        result = seed_offers(earn_store)
        assert len(result) == 2
        codes = {r["plan_code"] for r in result}
        assert codes == {"athlete_basic", "gym_basic"}

    def test_seed_idempotent(self, earn_store):
        from services.gym_earn_offers import seed_offers
        first = seed_offers(earn_store)
        second = seed_offers(earn_store)
        assert len(second) == 2

    def test_list_offers(self, earn_store):
        from services.gym_earn_offers import seed_offers, list_offers
        seed_offers(earn_store)
        offers = list_offers(earn_store)
        assert len(offers) == 2
        athlete = next(o for o in offers if o["plan_code"] == "athlete_basic")
        assert athlete["monthly_eur"] == "1.00"
        assert athlete["active"] == 1
        gym = next(o for o in offers if o["plan_code"] == "gym_basic")
        assert gym["monthly_eur"] == "100.00"

    def test_register_for_offer(self, earn_store):
        from services.gym_earn_offers import seed_offers, register_for_offer
        offers = seed_offers(earn_store)
        athlete_offer = next(o for o in offers if o["plan_code"] == "athlete_basic")
        result = register_for_offer(
            earn_store, athlete_offer["offer_id"], "earn_user_123",
            t2e_tenant_id="gym_abc",
        )
        assert result["status"] == "pending"
        assert result["earn_user_id"] == "earn_user_123"

    def test_register_idempotent(self, earn_store):
        from services.gym_earn_offers import seed_offers, register_for_offer
        offers = seed_offers(earn_store)
        offer_id = offers[0]["offer_id"]
        first = register_for_offer(earn_store, offer_id, "earn_user_456")
        second = register_for_offer(earn_store, offer_id, "earn_user_456")
        assert second.get("idempotent") is True

    def test_registrations_query(self, earn_store):
        from services.gym_earn_offers import seed_offers, register_for_offer, offer_registrations
        offers = seed_offers(earn_store)
        offer_id = offers[0]["offer_id"]
        register_for_offer(earn_store, offer_id, "user_a")
        register_for_offer(earn_store, offer_id, "user_b")
        regs = offer_registrations(earn_store, offer_id=offer_id)
        assert len(regs) == 2

    def test_user_registrations(self, earn_store):
        from services.gym_earn_offers import seed_offers, register_for_offer, offer_registrations
        offers = seed_offers(earn_store)
        for offer in offers:
            register_for_offer(earn_store, offer["offer_id"], "user_x")
        regs = offer_registrations(earn_store, earn_user_id="user_x")
        assert len(regs) == 2


class TestGymOfferRoutes:
    def test_public_offers_endpoint(self, app_client):
        client, store = app_client
        from services.gym_earn_offers import seed_offers
        seed_offers(store)
        resp = client.get("/api/earn/offers")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["ok"]
        assert len(data["offers"]) == 2

    def test_admin_seed_offers(self, app_client):
        client, _ = app_client
        resp = client.post(
            "/api/admin/earn/offers/seed",
            headers={"X-Earn-Admin-Token": "test-admin-token-long-enough-for-tests"},
        )
        assert resp.status_code == 200
        assert resp.get_json()["ok"]
        assert len(resp.get_json()["offers"]) == 2

    def test_admin_seed_requires_auth(self, app_client):
        client, _ = app_client
        resp = client.post("/api/admin/earn/offers/seed")
        assert resp.status_code == 403

    def test_admin_list_all(self, app_client):
        client, store = app_client
        from services.gym_earn_offers import seed_offers
        seed_offers(store)
        resp = client.get(
            "/api/admin/earn/offers",
            headers={"X-Earn-Admin-Token": "test-admin-token-long-enough-for-tests"},
        )
        assert resp.status_code == 200
        assert len(resp.get_json()["offers"]) == 2
