"""Gym subscription offers for the Earn marketplace.

Registers T2E gym subscriptions as Earn partner offers:
- Athletes: 1 EUR/month → Earn THC reward eligibility
- Gyms: 100 EUR/month → Organization features + ad package

Offers are stored in the Earn DB and shown in the Earn marketplace.
Gym publishers serve ads to their members; subscribers earn THC for views.
"""
from __future__ import annotations

import os
import secrets
import sqlite3
import time
from decimal import Decimal
from typing import Any

_THC_SCALE = Decimal("0.000001")
_AD_VIEW_REWARD_RATE = Decimal(os.environ.get("GYM_AD_VIEW_REWARD_RATE", "0.10"))
_GYM_PUBLISHER_PROVIDER = "thronos_gym"

_OFFER_PLANS = {
    "athlete_basic": {
        "title": "Gym Earn Pass",
        "description": "Subscribe to your gym for 1 EUR/month and earn THC rewards for completing challenges",
        "monthly_eur": "1.00",
        "earn_benefit": "thc_reward_eligibility",
        "category": "fitness",
    },
    "gym_basic": {
        "title": "Gym Partner Plan",
        "description": "Full gym management platform with schedules, trainers, QR check-ins, and Earn ad package for 100 EUR/month",
        "monthly_eur": "100.00",
        "earn_benefit": "organization_and_ads",
        "category": "business",
    },
}


def _ensure_offers_table(store: Any) -> None:
    with store._tx() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS gym_earn_offers (
                offer_id TEXT PRIMARY KEY,
                plan_code TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                monthly_eur TEXT NOT NULL,
                earn_benefit TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'fitness',
                active INTEGER NOT NULL DEFAULT 1,
                featured INTEGER NOT NULL DEFAULT 0,
                t2e_service_url TEXT,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            )
        """)
        con.execute("""
            CREATE TABLE IF NOT EXISTS gym_earn_registrations (
                registration_id TEXT PRIMARY KEY,
                offer_id TEXT NOT NULL REFERENCES gym_earn_offers(offer_id),
                earn_user_id TEXT NOT NULL,
                t2e_tenant_id TEXT,
                t2e_subscription_ref TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                UNIQUE(offer_id, earn_user_id)
            )
        """)


def seed_offers(store: Any) -> list[dict[str, Any]]:
    _ensure_offers_table(store)
    results = []
    now = int(time.time())
    with store._tx() as con:
        for plan_code, plan in _OFFER_PLANS.items():
            existing = con.execute(
                "SELECT * FROM gym_earn_offers WHERE plan_code=?", (plan_code,),
            ).fetchone()
            if existing:
                results.append(dict(existing))
                continue
            offer_id = f"offer_{secrets.token_urlsafe(12)}"
            con.execute(
                """INSERT INTO gym_earn_offers
                   (offer_id, plan_code, title, description, monthly_eur,
                    earn_benefit, category, active, featured, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,1,?,?,?)""",
                (offer_id, plan_code, plan["title"], plan["description"],
                 plan["monthly_eur"], plan["earn_benefit"], plan["category"],
                 1 if plan_code == "athlete_basic" else 0, now, now),
            )
            results.append({
                "offer_id": offer_id, "plan_code": plan_code,
                "title": plan["title"], "monthly_eur": plan["monthly_eur"],
            })
    return results


def _read_con(store: Any) -> sqlite3.Connection:
    con = sqlite3.connect(store.db_path, timeout=15)
    con.row_factory = sqlite3.Row
    return con


def list_offers(store: Any, *, active_only: bool = True) -> list[dict[str, Any]]:
    _ensure_offers_table(store)
    con = _read_con(store)
    try:
        clause = "WHERE active=1" if active_only else ""
        rows = con.execute(
            f"SELECT * FROM gym_earn_offers {clause} ORDER BY featured DESC, plan_code",
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


# ── Gap 1: Gym as Ad Publisher ──────────────────────────────────────

def activate_gym_publisher(
    store: Any, earn_user_id: str, tenant_id: str, gym_name: str,
) -> dict[str, Any]:
    publisher_secret = secrets.token_hex(32)
    now = int(time.time())
    with store._tx() as con:
        existing = con.execute(
            "SELECT publisher_id, status FROM earn_publishers WHERE earn_user_id=? AND provider=?",
            (earn_user_id, _GYM_PUBLISHER_PROVIDER),
        ).fetchone()
        if existing:
            return {
                "publisher_id": existing["publisher_id"],
                "status": existing["status"],
                "idempotent": True,
            }
        publisher_id = "pub_" + secrets.token_urlsafe(18)
        con.execute(
            """INSERT INTO earn_publishers
               (publisher_id, earn_user_id, provider, provider_pub_id, label,
                postback_secret, status, approved_at, created_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (publisher_id, earn_user_id, _GYM_PUBLISHER_PROVIDER,
             tenant_id, gym_name, publisher_secret, "active", now, now),
        )
        for placement_type in ("gym_app", "gym_screen"):
            placement_id = "plc_" + secrets.token_urlsafe(18)
            con.execute(
                """INSERT INTO earn_publisher_placements
                   (placement_id, publisher_id, placement_type, status, created_at)
                   VALUES (?,?,?,?,?)""",
                (placement_id, publisher_id, placement_type, "active", now),
            )
    return {
        "publisher_id": publisher_id,
        "postback_secret": publisher_secret,
        "placements": ["gym_app", "gym_screen"],
        "status": "active",
    }


# ── Gap 3: Athlete Ad-View THC Rewards ──────────────────────────────

def _ensure_ad_view_rewards_table(store: Any) -> None:
    with store._tx() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS gym_ad_view_rewards (
                reward_id TEXT PRIMARY KEY,
                earn_user_id TEXT NOT NULL,
                event_id TEXT NOT NULL UNIQUE,
                campaign_id TEXT NOT NULL,
                thc_amount TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at INTEGER NOT NULL
            )
        """)
        con.execute("""
            CREATE INDEX IF NOT EXISTS idx_gym_ad_view_rewards_user
                ON gym_ad_view_rewards(earn_user_id)
        """)


def credit_ad_view_reward(
    store: Any, earn_user_id: str, event_id: str,
    campaign_id: str, ad_charge: str,
) -> dict[str, Any] | None:
    _ensure_ad_view_rewards_table(store)
    charge = Decimal(ad_charge)
    if charge <= 0:
        return None
    reward = (charge * _AD_VIEW_REWARD_RATE).quantize(_THC_SCALE)
    if reward <= 0:
        return None
    now = int(time.time())
    reward_id = "advr_" + secrets.token_hex(8)
    with store._tx() as con:
        existing = con.execute(
            "SELECT reward_id, thc_amount FROM gym_ad_view_rewards WHERE event_id=?",
            (event_id,),
        ).fetchone()
        if existing:
            return {"reward_id": existing["reward_id"],
                    "thc_amount": existing["thc_amount"], "idempotent": True}
        has_account = con.execute(
            "SELECT 1 FROM earn_accounts WHERE earn_user_id=?",
            (earn_user_id,),
        ).fetchone()
        if not has_account:
            return None
        con.execute(
            """INSERT INTO gym_ad_view_rewards
               (reward_id, earn_user_id, event_id, campaign_id,
                thc_amount, status, created_at)
               VALUES (?,?,?,?,?,?,?)""",
            (reward_id, earn_user_id, event_id, campaign_id,
             str(reward), "pending", now),
        )
    return {
        "reward_id": reward_id,
        "earn_user_id": earn_user_id,
        "thc_amount": str(reward),
        "status": "pending",
    }


def user_ad_view_rewards(
    store: Any, earn_user_id: str,
) -> dict[str, Any]:
    _ensure_ad_view_rewards_table(store)
    con = _read_con(store)
    try:
        rows = con.execute(
            """SELECT * FROM gym_ad_view_rewards
               WHERE earn_user_id=? ORDER BY created_at DESC LIMIT 50""",
            (earn_user_id,),
        ).fetchall()
        total = con.execute(
            "SELECT SUM(CAST(thc_amount AS REAL)) AS total FROM gym_ad_view_rewards WHERE earn_user_id=?",
            (earn_user_id,),
        ).fetchone()
        return {
            "rewards": [dict(r) for r in rows],
            "total_thc": str(Decimal(str(total["total"] or 0)).quantize(_THC_SCALE)),
        }
    finally:
        con.close()


# ── Gap 4: Advertiser Campaign Dashboard ────────────────────────────

def advertiser_campaign_dashboard(
    store: Any, campaign_id: str, advertiser_id: str,
) -> dict[str, Any]:
    con = _read_con(store)
    try:
        camp = con.execute(
            "SELECT * FROM earn_ad_campaigns WHERE campaign_id=? AND advertiser_id=?",
            (campaign_id, advertiser_id),
        ).fetchone()
        if not camp:
            raise ValueError("campaign_not_found")
        camp = dict(camp)

        creatives = con.execute(
            "SELECT creative_id, title, status, reject_reason FROM earn_ad_creatives WHERE campaign_id=?",
            (campaign_id,),
        ).fetchall()

        escrow_rows = con.execute(
            "SELECT action, amount FROM earn_ad_escrow WHERE campaign_id=?",
            (campaign_id,),
        ).fetchall()
        escrow_balance = Decimal("0")
        for r in escrow_rows:
            amt = Decimal(r["amount"]).quantize(_THC_SCALE)
            if r["action"] == "deposit":
                escrow_balance += amt
            else:
                escrow_balance -= amt

        total_budget = Decimal(camp["total_budget"])
        spent = Decimal(camp["spent"])
        remaining = max(Decimal("0"), total_budget - spent).quantize(_THC_SCALE)

        has_approved_creative = any(
            dict(c)["status"] == "approved" for c in creatives
        )

        status = camp["status"]
        if status == "draft":
            next_action = "Submit campaign for policy review"
        elif status == "policy_check":
            next_action = "Awaiting automated policy check"
        elif status == "manual_review":
            next_action = "Awaiting admin review — you can pre-fund with THC now"
        elif status == "funding_required":
            if not has_approved_creative:
                next_action = "Add an approved creative to your campaign"
            elif escrow_balance < remaining:
                next_action = f"Fund {remaining - escrow_balance} THC to activate"
            else:
                next_action = "Campaign should activate shortly"
        elif status == "approved":
            next_action = "Campaign approved — funding will start delivery"
        elif status == "active":
            next_action = "Campaign is live and delivering ads"
        elif status == "paused":
            next_action = "Resume campaign when ready"
        elif status == "rejected":
            next_action = f"Rejected: {camp.get('reject_reason', 'policy violation')}"
        else:
            next_action = "Campaign completed"

        return {
            "campaign_id": campaign_id,
            "name": camp["name"],
            "status": status,
            "campaign_type": camp["campaign_type"],
            "bid_amount": camp["bid_amount"],
            "total_budget": str(total_budget.quantize(_THC_SCALE)),
            "spent": str(spent.quantize(_THC_SCALE)),
            "remaining": str(remaining),
            "escrow_balance": str(escrow_balance.quantize(_THC_SCALE)),
            "impressions": camp["impressions"],
            "clicks": camp["clicks"],
            "creatives": [dict(c) for c in creatives],
            "has_approved_creative": has_approved_creative,
            "policy_status": camp.get("policy_status"),
            "next_action": next_action,
            "starts_at": camp.get("starts_at"),
            "ends_at": camp.get("ends_at"),
        }
    finally:
        con.close()


def register_for_offer(
    store: Any, offer_id: str, earn_user_id: str,
    t2e_tenant_id: str | None = None, t2e_subscription_ref: str | None = None,
) -> dict[str, Any]:
    _ensure_offers_table(store)
    now = int(time.time())
    with store._tx() as con:
        offer = con.execute(
            "SELECT * FROM gym_earn_offers WHERE offer_id=? AND active=1",
            (offer_id,),
        ).fetchone()
        if not offer:
            raise ValueError("offer_not_found")
        existing = con.execute(
            "SELECT * FROM gym_earn_registrations WHERE offer_id=? AND earn_user_id=?",
            (offer_id, earn_user_id),
        ).fetchone()
        if existing:
            return {**dict(existing), "idempotent": True}
        reg_id = f"reg_{secrets.token_urlsafe(12)}"
        con.execute(
            """INSERT INTO gym_earn_registrations
               (registration_id, offer_id, earn_user_id, t2e_tenant_id,
                t2e_subscription_ref, status, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (reg_id, offer_id, earn_user_id, t2e_tenant_id,
             t2e_subscription_ref, "pending", now, now),
        )
        return {
            "registration_id": reg_id, "offer_id": offer_id,
            "earn_user_id": earn_user_id, "status": "pending",
        }


def offer_registrations(
    store: Any, offer_id: str | None = None, earn_user_id: str | None = None,
) -> list[dict[str, Any]]:
    _ensure_offers_table(store)
    con = _read_con(store)
    try:
        if offer_id:
            rows = con.execute(
                """SELECT r.*, o.title, o.plan_code, o.monthly_eur
                   FROM gym_earn_registrations r
                   JOIN gym_earn_offers o ON o.offer_id=r.offer_id
                   WHERE r.offer_id=? ORDER BY r.created_at DESC""",
                (offer_id,),
            ).fetchall()
        elif earn_user_id:
            rows = con.execute(
                """SELECT r.*, o.title, o.plan_code, o.monthly_eur
                   FROM gym_earn_registrations r
                   JOIN gym_earn_offers o ON o.offer_id=r.offer_id
                   WHERE r.earn_user_id=? ORDER BY r.created_at DESC""",
                (earn_user_id,),
            ).fetchall()
        else:
            rows = con.execute(
                """SELECT r.*, o.title, o.plan_code, o.monthly_eur
                   FROM gym_earn_registrations r
                   JOIN gym_earn_offers o ON o.offer_id=r.offer_id
                   ORDER BY r.created_at DESC LIMIT 100""",
            ).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()
