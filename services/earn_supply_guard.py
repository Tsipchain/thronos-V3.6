"""Read-only, fail-closed planner for Earn THC issuance and THR pool locks.

This module has no database, wallet, signing, RPC, mint, or transfer access.
Its inputs must come from independently verified supply/pool adapters. The
returned plan is for review only; it is never an authorization or receipt.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_CEILING
import re
from typing import Any

THC_UNIT = Decimal("0.000001")
THR_UNIT = Decimal("0.000001")
RATE_UNIT = Decimal("0.000000000001")
MAX_SUPPLY_SNAPSHOT_AGE_SECONDS = 900
MAX_POOL_QUOTE_TTL_SECONDS = 300
_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")


class SupplyGuardError(ValueError):
    """Invalid amount or inconsistent supply evidence."""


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


def _optional_amount(value: Decimal | str | None, unit: Decimal) -> Decimal | None:
    if value is None:
        return None
    return _amount(value, unit)


@dataclass(frozen=True)
class VerifiedSupplySnapshot:
    """Values supplied only after an adapter verifies the signed source proof."""

    chain_id: str
    asset_id: str
    block_height: int
    block_hash: str
    observed_at: int
    expires_at: int
    minted_total_thc: Decimal
    burned_total_thc: Decimal
    locked_total_thc: Decimal
    treasury_available_thc: Decimal
    pending_mint_thc: Decimal
    net_supply_cap_thc: Decimal | None
    per_cycle_mint_cap_thc: Decimal | None
    cycle_minted_thc: Decimal
    evidence_sha256: str


@dataclass(frozen=True)
class VerifiedPoolQuote:
    """Fresh, signed executable quote values supplied by the Pythia adapter."""

    quote_id: str
    expires_at: int
    thr_per_backed_thc: Decimal
    collateral_ratio: Decimal
    evidence_sha256: str


def _validate_snapshot(snapshot: VerifiedSupplySnapshot, now: int) -> list[str]:
    blockers: list[str] = []
    if not isinstance(snapshot, VerifiedSupplySnapshot):
        return ["supply_snapshot_unverified"]
    if (not snapshot.chain_id or not snapshot.asset_id or snapshot.block_height < 0
            or not snapshot.block_hash or not _DIGEST_RE.fullmatch(snapshot.block_hash)
            or not _DIGEST_RE.fullmatch(snapshot.evidence_sha256)):
        blockers.append("supply_snapshot_identity_invalid")
    if (snapshot.observed_at > now or snapshot.expires_at <= now
            or snapshot.expires_at - snapshot.observed_at > MAX_SUPPLY_SNAPSHOT_AGE_SECONDS):
        blockers.append("supply_snapshot_stale_or_unbounded")
    if snapshot.net_supply_cap_thc is None or snapshot.per_cycle_mint_cap_thc is None:
        blockers.append("supply_caps_missing")
    return blockers


def plan_issuance_and_pool_lock(
    *,
    verified_demand_thc: Decimal | str,
    snapshot: VerifiedSupplySnapshot | None,
    pool_backed_thc: Decimal | str,
    pool_quote: VerifiedPoolQuote | None,
    confirmed_unencumbered_pool_thr: Decimal | str,
    user_thr_credit: Decimal | str,
    route_and_network_fees_thr: Decimal | str,
    unencumbered_treasury_thr: Decimal | str,
    now: int,
) -> dict[str, Any]:
    """Calculate exact issuance shortfall and remaining THR lock; perform nothing.

    `pool_backed_thc` is the amount the separately approved collateral policy
    requires this pool to back. It must not be guessed from an Earn display
    balance. Quotes express THR required per THC and include the approved
    collateral ratio; adapters must verify signature, asset/chain identity,
    route, freshness, and price source before constructing VerifiedPoolQuote.
    """
    demand = _amount(verified_demand_thc, THC_UNIT)
    cycle_issued = Decimal(0)
    backed = _amount(pool_backed_thc, THC_UNIT)
    existing_pool = _amount(confirmed_unencumbered_pool_thr, THR_UNIT)
    user_credit = _amount(user_thr_credit, THR_UNIT)
    fees = _amount(route_and_network_fees_thr, THR_UNIT)
    thr_available = _amount(unencumbered_treasury_thr, THR_UNIT)
    blockers: list[str] = []

    if snapshot is None:
        blockers.append("supply_snapshot_missing")
        minted = burned = locked = treasury_thc = pending = Decimal(0)
        net_cap = cycle_cap = None
    elif not isinstance(snapshot, VerifiedSupplySnapshot):
        blockers.append("supply_snapshot_unverified")
        minted = burned = locked = treasury_thc = pending = Decimal(0)
        net_cap = cycle_cap = None
    else:
        blockers.extend(_validate_snapshot(snapshot, now))
        minted = _amount(snapshot.minted_total_thc, THC_UNIT)
        burned = _amount(snapshot.burned_total_thc, THC_UNIT)
        locked = _amount(snapshot.locked_total_thc, THC_UNIT)
        treasury_thc = _amount(snapshot.treasury_available_thc, THC_UNIT)
        pending = _amount(snapshot.pending_mint_thc, THC_UNIT)
        net_cap = _optional_amount(snapshot.net_supply_cap_thc, THC_UNIT)
        cycle_cap = _optional_amount(snapshot.per_cycle_mint_cap_thc, THC_UNIT)
        if burned > minted:
            blockers.append("supply_counters_inconsistent")
        net_supply = minted - burned
        if locked > net_supply:
            blockers.append("locked_thc_exceeds_net_supply")
        cycle_issued = _amount(snapshot.cycle_minted_thc, THC_UNIT)

    net_supply = minted - burned
    shortfall = max(Decimal(0), demand - treasury_thc)
    mint_candidate = shortfall
    if net_cap is None or cycle_cap is None:
        mint_candidate = Decimal(0)
    else:
        if net_supply + pending + shortfall > net_cap:
            blockers.append("net_supply_cap_exceeded")
        if cycle_issued + pending + shortfall > cycle_cap:
            blockers.append("cycle_mint_cap_exceeded")

    pool_target = Decimal(0)
    additional_pool_lock = Decimal(0)
    if pool_quote is None:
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
        rate = _amount(
            pool_quote.thr_per_backed_thc, RATE_UNIT, allow_zero=not bool(backed)
        )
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
    if treasury_thc < demand:
        blockers.append("thc_shortfall_requires_permitted_mint")
    if thr_available < total_thr_required:
        blockers.append("insufficient_unencumbered_thr")

    blockers = sorted(set(blockers))
    return {
        "status": "blocked" if blockers else "ready_for_independent_review",
        "blockers": blockers,
        "verified_demand_thc": str(demand),
        "treasury_available_thc": str(treasury_thc),
        "exact_mint_shortfall_thc": str(shortfall),
        "mint_candidate_thc": str(mint_candidate),
        "mint_authorized": False,
        "net_supply_before_thc": str(net_supply),
        "pending_mint_thc": str(pending),
        "locked_thc_subset_of_supply": str(locked),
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
