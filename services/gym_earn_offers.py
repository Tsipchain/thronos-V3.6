"""Gym subscription offers for the Earn marketplace.

Registers T2E gym subscriptions as Earn partner offers:
- Athletes: 1 EUR/month → Earn THC reward eligibility
- Gyms: 100 EUR/month → Organization features + ad package

Offers are stored in the Earn DB and shown in the Earn marketplace.
"""
from __future__ import annotations

import secrets
import sqlite3
import time
from decimal import Decimal
from typing import Any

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
