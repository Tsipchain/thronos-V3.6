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


class TestGymPublisher:
    def _make_user(self, store, email):
        return store.register(email, "StrongPass1!")

    def test_activate_gym_publisher(self, earn_store):
        from services.gym_earn_offers import activate_gym_publisher
        user = self._make_user(earn_store, "gymowner1@test.com")
        result = activate_gym_publisher(
            earn_store, user["earn_user_id"], "tenant_abc", "FitZone Gym",
        )
        assert result["status"] == "active"
        assert result["publisher_id"].startswith("pub_")
        assert len(result["postback_secret"]) == 64
        assert "gym_app" in result["placements"]
        assert "gym_screen" in result["placements"]

    def test_activate_gym_publisher_idempotent(self, earn_store):
        from services.gym_earn_offers import activate_gym_publisher
        user = self._make_user(earn_store, "gymowner2@test.com")
        first = activate_gym_publisher(
            earn_store, user["earn_user_id"], "tenant_xyz", "PowerGym",
        )
        second = activate_gym_publisher(
            earn_store, user["earn_user_id"], "tenant_xyz", "PowerGym",
        )
        assert second.get("idempotent") is True
        assert second["publisher_id"] == first["publisher_id"]

    def test_activate_creates_placements(self, earn_store):
        from services.gym_earn_offers import activate_gym_publisher
        user = self._make_user(earn_store, "gymowner3@test.com")
        result = activate_gym_publisher(
            earn_store, user["earn_user_id"], "tenant_3", "Gym3",
        )
        with earn_store._tx() as con:
            placements = con.execute(
                "SELECT placement_type FROM earn_publisher_placements WHERE publisher_id=?",
                (result["publisher_id"],),
            ).fetchall()
        types = {p["placement_type"] for p in placements}
        assert types == {"gym_app", "gym_screen"}


class TestAdViewRewards:
    def _make_user(self, store, email):
        return store.register(email, "StrongPass1!")

    def test_credit_ad_view_reward(self, earn_store):
        from services.gym_earn_offers import credit_ad_view_reward
        user = self._make_user(earn_store, "viewer1@test.com")
        result = credit_ad_view_reward(
            earn_store, user["earn_user_id"], "devt_abc123", "camp_xyz", "1.000000",
        )
        assert result is not None
        assert result["reward_id"].startswith("advr_")
        assert result["thc_amount"] == "0.100000"
        assert result["status"] == "pending"

    def test_credit_ad_view_reward_idempotent(self, earn_store):
        from services.gym_earn_offers import credit_ad_view_reward
        user = self._make_user(earn_store, "viewer2@test.com")
        first = credit_ad_view_reward(
            earn_store, user["earn_user_id"], "devt_idem1", "camp_1", "2.000000",
        )
        second = credit_ad_view_reward(
            earn_store, user["earn_user_id"], "devt_idem1", "camp_1", "2.000000",
        )
        assert second.get("idempotent") is True
        assert second["reward_id"] == first["reward_id"]

    def test_credit_zero_charge_returns_none(self, earn_store):
        from services.gym_earn_offers import credit_ad_view_reward
        user = self._make_user(earn_store, "viewer3@test.com")
        result = credit_ad_view_reward(
            earn_store, user["earn_user_id"], "devt_zero", "camp_z", "0.000000",
        )
        assert result is None

    def test_credit_no_account_returns_none(self, earn_store):
        from services.gym_earn_offers import credit_ad_view_reward
        result = credit_ad_view_reward(
            earn_store, "nonexistent_user", "devt_no", "camp_n", "1.000000",
        )
        assert result is None

    def test_user_ad_view_rewards_summary(self, earn_store):
        from services.gym_earn_offers import credit_ad_view_reward, user_ad_view_rewards
        user = self._make_user(earn_store, "viewer4@test.com")
        uid = user["earn_user_id"]
        credit_ad_view_reward(earn_store, uid, "devt_a", "camp_a", "1.000000")
        credit_ad_view_reward(earn_store, uid, "devt_b", "camp_b", "3.000000")
        summary = user_ad_view_rewards(earn_store, uid)
        assert len(summary["rewards"]) == 2
        assert summary["total_thc"] == "0.400000"


class TestCampaignDashboard:
    def _make_user(self, store, email):
        return store.register(email, "StrongPass1!")

    def test_dashboard_draft_campaign(self, earn_store):
        from services.gym_earn_offers import advertiser_campaign_dashboard
        user = self._make_user(earn_store, "adv1@test.com")
        uid = user["earn_user_id"]
        camp = earn_store.create_campaign(uid, "Test Campaign", total_budget="100.000000")
        dashboard = advertiser_campaign_dashboard(earn_store, camp["campaign_id"], uid)
        assert dashboard["campaign_id"] == camp["campaign_id"]
        assert dashboard["name"] == "Test Campaign"
        assert dashboard["total_budget"] == "100.000000"
        assert "next_action" in dashboard
        assert dashboard["creatives"] == []
        assert dashboard["has_approved_creative"] is False

    def test_dashboard_not_found(self, earn_store):
        from services.gym_earn_offers import advertiser_campaign_dashboard
        with pytest.raises(ValueError, match="campaign_not_found"):
            advertiser_campaign_dashboard(earn_store, "camp_fake", "nobody")

    def test_dashboard_manual_review_message(self, earn_store):
        from services.gym_earn_offers import advertiser_campaign_dashboard
        user = self._make_user(earn_store, "adv2@test.com")
        uid = user["earn_user_id"]
        camp = earn_store.create_campaign(uid, "Review Me", total_budget="50.000000")
        with earn_store._tx() as con:
            con.execute(
                "UPDATE earn_ad_campaigns SET status='manual_review' WHERE campaign_id=?",
                (camp["campaign_id"],),
            )
        dashboard = advertiser_campaign_dashboard(earn_store, camp["campaign_id"], uid)
        assert "pre-fund" in dashboard["next_action"].lower()


class TestPreFundDuringReview:
    def test_escrow_intent_allowed_during_manual_review(self, earn_store):
        user = earn_store.register("advpf@test.com", "StrongPass1!")
        uid = user["earn_user_id"]
        camp = earn_store.create_campaign(uid, "Pre-fund Test", total_budget="10.000000")
        with earn_store._tx() as con:
            con.execute(
                "UPDATE earn_ad_campaigns SET status='manual_review' WHERE campaign_id=?",
                (camp["campaign_id"],),
            )
            con.execute(
                """INSERT INTO earn_wallet_links (earn_user_id, wallet_address, public_key, linked_at)
                   VALUES (?,?,?,?)""",
                (uid, "0xtest123", "04abcdef", 1000),
            )
        intent = earn_store.escrow_create_intent(uid, camp["campaign_id"], "deposit", "10.000000")
        assert intent["intent_id"].startswith("esci_")
        assert intent["action"] == "deposit"
        assert intent["amount"] == "10.000000"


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

    def test_activate_publisher_requires_auth(self, app_client):
        client, _ = app_client
        resp = client.post(
            "/api/earn/offers/activate-publisher",
            json={"tenant_id": "t1", "gym_name": "Gym"},
        )
        assert resp.status_code == 401

    def test_view_reward_requires_auth(self, app_client):
        client, _ = app_client
        resp = client.post(
            "/api/earn/ads/view-reward",
            json={"event_id": "e1", "campaign_id": "c1", "ad_charge": "1.0"},
        )
        assert resp.status_code == 401

    def test_my_view_rewards_requires_auth(self, app_client):
        client, _ = app_client
        resp = client.get("/api/earn/ads/my-view-rewards")
        assert resp.status_code == 401

    def test_campaign_dashboard_requires_auth(self, app_client):
        client, _ = app_client
        resp = client.get("/api/earn/ads/campaign/camp_fake/dashboard")
        assert resp.status_code == 401
