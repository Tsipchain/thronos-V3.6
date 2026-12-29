"""Read-only preflight for internal Earn THC credits and THR pool reserve.

THC is an internal Earn reward/accounting unit, not a chain asset. This module
does not mint crypto, write the Earn ledger, transfer THR, or lock assets.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_CEILING
import re
from typing import Any

THC_UNIT = Decimal("0.000001")
THR_UNIT = Decimal("0.000001")
RATE_UNIT = Decimal("0.000000000001")
MAX_LEDGER_SNAPSHOT_AGE_SECONDS = 900
MAX_POOL_QUOTE_TTL_SECONDS = 300
_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")


class SupplyGuardError(ValueError):
    """Invalid amount or inconsistent Earn/pool evidence."""


def _amount(value: Decimal | str, unit: Decimal, *, allow_zero: bool = True) -> Decimal:
    try:
        amount = Decimal(str(value))
        if not amount.is_finite() or amount < 0:
            raise ValueError
        quantized = amount.quantize(unit)
        if quantized != amount or (not allow_zero and amount == 0):
            raise ValueError
        return quantized
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise SupplyGuardError("invalid_amount_precision_or_sign") from exc


@dataclass(frozen=True)
class EarnInternalLedgerSnapshot:
    """Aggregates from one consistent, read-only Earn DB snapshot."""

    snapshot_id: str
    observed_at: int
    expires_at: int
    total_created_thc: Decimal
    total_reversed_thc: Decimal
    locked_thc: Decimal
    pythia_available_thc: Decimal
    cycle_pending_thc: Decimal
    evidence_sha256: str


@dataclass(frozen=True)
class VerifiedPoolQuote:
    """Fresh, signed executable quote verified by the Pythia route adapter."""

    quote_id: str
    expires_at: int
    thr_per_backed_thc: Decimal
    collateral_ratio: Decimal
    evidence_sha256: str


def _validate_snapshot(snapshot: EarnInternalLedgerSnapshot, now: int) -> list[str]:
    blockers: list[str] = []
    if not isinstance(snapshot, EarnInternalLedgerSnapshot):
        return ["earn_ledger_snapshot_unverified"]
    if (not snapshot.snapshot_id
            or not _DIGEST_RE.fullmatch(snapshot.evidence_sha256)):
        blockers.append("earn_ledger_snapshot_identity_invalid")
    if (snapshot.observed_at > now or snapshot.expires_at <= now
            or snapshot.expires_at - snapshot.observed_at > MAX_LEDGER_SNAPSHOT_AGE_SECONDS):
        blockers.append("earn_ledger_snapshot_stale_or_unbounded")
    return blockers


def plan_internal_rewards_and_pool_lock(
    *,
    verified_unpaid_demand_thc: Decimal | str,
    ledger: EarnInternalLedgerSnapshot | None,
    pool_backed_thc: Decimal | str,
    pool_quote: VerifiedPoolQuote | None,
    confirmed_unencumbered_pool_thr: Decimal | str,
    user_thr_credit: Decimal | str,
    route_and_network_fees_thr: Decimal | str,
    unencumbered_treasury_thr: Decimal | str,
    now: int,
) -> dict[str, Any]:
    """Plan exact internal THC credit demand and remaining THR pool reserve.

    `verified_unpaid_demand_thc` excludes obligations already settled. The
    snapshot's `cycle_pending_thc` must refer only to this cycle and prevents
    duplicate credits, but pending amounts are not spendable. Snapshot totals
    must come from a consistent Earn ledger read; the adapter must exclude
    internal transfers from `total_created_thc`.
    """
    demand = _amount(verified_unpaid_demand_thc, THC_UNIT)
    backed = _amount(pool_backed_thc, THC_UNIT)
    existing_pool = _amount(confirmed_unencumbered_pool_thr, THR_UNIT)
    user_credit = _amount(user_thr_credit, THR_UNIT)
    fees = _amount(route_and_network_fees_thr, THR_UNIT)
    thr_available = _amount(unencumbered_treasury_thr, THR_UNIT)
    blockers: list[str] = []

    created = reversed_thc = locked = available = pending = Decimal(0)
    if ledger is None:
        blockers.append("earn_ledger_snapshot_missing")
    elif not isinstance(ledger, EarnInternalLedgerSnapshot):
        blockers.append("earn_ledger_snapshot_unverified")
    else:
        blockers.extend(_validate_snapshot(ledger, now))
        created = _amount(ledger.total_created_thc, THC_UNIT)
        reversed_thc = _amount(ledger.total_reversed_thc, THC_UNIT)
        locked = _amount(ledger.locked_thc, THC_UNIT)
        available = _amount(ledger.pythia_available_thc, THC_UNIT)
        pending = _amount(ledger.cycle_pending_thc, THC_UNIT)
        net_created = created - reversed_thc
        if reversed_thc > created:
            blockers.append("earn_ledger_reversal_exceeds_created")
        if locked > net_created:
            blockers.append("earn_locked_exceeds_net_created")
        if available > max(Decimal(0), net_created - locked):
            blockers.append("earn_available_exceeds_unlocked_total")

    net_created = max(Decimal(0), created - reversed_thc)
    internal_shortfall = max(Decimal(0), demand - available)
    new_internal_credit = max(Decimal(0), internal_shortfall - pending)
    pending_covered = min(pending, internal_shortfall)
    spendable_gap = max(Decimal(0), demand - available)

    pool_target = Decimal(0)
    additional_pool_lock = Decimal(0)
    if pool_quote is None:
        if backed:
            blockers.append("pool_quote_missing")
    elif not isinstance(pool_quote, VerifiedPoolQuote):
        blockers.append("pool_quote_unverified")
    else:
        if (not pool_quote.quote_id
                or not _DIGEST_RE.fullmatch(pool_quote.evidence_sha256)):
            blockers.append("pool_quote_identity_invalid")
        if (pool_quote.expires_at <= now
                or pool_quote.expires_at > now + MAX_POOL_QUOTE_TTL_SECONDS):
            blockers.append("pool_quote_stale_or_unbounded")
        rate = _amount(pool_quote.thr_per_backed_thc, RATE_UNIT,
                       allow_zero=not bool(backed))
        try:
            ratio = Decimal(str(pool_quote.collateral_ratio))
        except (InvalidOperation, TypeError, ValueError):
            ratio = Decimal(0)
        if not ratio.is_finite() or ratio <= 0:
            blockers.append("collateral_ratio_invalid")
        elif backed:
            raw_target = backed * rate * ratio
            pool_target = raw_target.quantize(THR_UNIT, rounding=ROUND_CEILING)
            additional_pool_lock = max(Decimal(0), pool_target - existing_pool)

    total_thr_required = additional_pool_lock + user_credit + fees
    if thr_available < total_thr_required:
        blockers.append("insufficient_unencumbered_thr")

    blockers = sorted(set(blockers))
    if blockers:
        status = "blocked"
    elif new_internal_credit:
        status = "internal_thc_credit_required"
    elif spendable_gap and pending_covered:
        status = "cycle_credit_pending"
    else:
        status = "ready_for_independent_review"

    return {
        "status": status,
        "blockers": blockers,
        "verified_unpaid_demand_thc": str(demand),
        "total_created_thc": str(created),
        "total_reversed_thc": str(reversed_thc),
        "net_created_thc": str(net_created),
        "locked_thc_subset_of_net_created": str(locked),
        "pythia_available_thc": str(available),
        "internal_thc_shortfall": str(internal_shortfall),
        "cycle_pending_thc": str(pending),
        "pending_thc_covering_shortfall": str(pending_covered),
        "additional_internal_credit_needed_thc": str(new_internal_credit),
        "internal_credit_authorized": False,
        "pool_backed_thc": str(backed),
        "target_pool_thr": str(pool_target),
        "existing_confirmed_pool_thr": str(existing_pool),
        "additional_pool_lock_thr": str(additional_pool_lock),
        "separate_user_thr_credit": str(user_credit),
        "route_and_network_fees_thr": str(fees),
        "total_thr_required": str(total_thr_required),
        "unencumbered_treasury_thr": str(thr_available),
        "side_effects": False,
    }
