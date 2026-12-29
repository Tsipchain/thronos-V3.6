# Earn THC issuance and THR pool reserve guard v1

Status: design specification for PR #1022. This document does not authorize or
perform a mint, transfer, pool deposit, or lock. Production remains disabled
until the authoritative supply source, issuance authority, cap, and pool
collateral ratio are verified and configured.

## Purpose

Pay only verified monthly-cycle obligations. Do not mint THC to pre-fill a
treasury, pool, or user account. Do not lock more THR than the remaining,
quote-derived pool requirement. Keep Earn's internal reward credits distinct
from on-chain THC issuance.

## Current code status

`services/earn_supply_guard.py` now implements the side-effect-free arithmetic
planner for exact THC shortfall, supply-cap checks, quote-derived target pool
THR, and the remaining additional lock. It returns a review plan only and
always reports `mint_authorized: false`.

The planner is not wired into the award settlement command. No trusted,
signature-verifying network-wide THC supply adapter, executable pool quote
adapter, mint adapter, or consensus-enforced 33-year lock adapter exists in
this change. The code therefore cannot mint, pay, or lock assets until those
adapters and the release blockers below are completed.

## Supply accounting

Read supply from the authoritative THR/THC chain state and reconcile it to
confirmed mint and burn receipts. The Earn SQLite ledger alone is not a
network-wide supply source.

Use these non-overlapping values:

- `minted_total`: cumulative THC successfully minted on-chain.
- `burned_total`: cumulative THC burns confirmed on-chain.
- `net_supply = minted_total - burned_total`.
- `locked_total`: THC already included in `net_supply` that cannot currently
  be spent. It is a subset, never an extra subtraction from supply.
- `treasury_available`: confirmed, spendable THC in the approved treasury,
  after all reservations, pending transfers, and other encumbrances.
- `pending_mint`: authorized but not yet confirmed issuance. Count it against
  the cap to prevent concurrent requests from exceeding the limit.

A supply snapshot is valid only when its block height/hash, chain identity,
asset identity, and signed source receipt are present and fresh. Missing,
stale, inconsistent, or unreconciled data blocks issuance.

## Exact-demand mint rule

For a finalized cycle, calculate the obligations from the verified award plan.
For the current contest, ranks 2 and 3 require 5,000 THC each (10,000 THC
total). A first-place Wallet Unlock v2 entitlement is separate and is included
only if its independent eligibility proof says it is due. Pending or
unverified awards are not mint demand.

```text
demand = sum(verified, unpaid obligations)
shortfall = max(0, demand - treasury_available)
mint_needed = shortfall
```

If `shortfall == 0`, mint zero. If the shortfall is positive, the mint planner
must check both the configured net-supply ceiling and any explicitly approved
per-cycle issuance ceiling, counting `pending_mint`. If either ceiling would
be exceeded, reject the complete settlement; do not partially pay or silently
raise a cap. One idempotency key binds the cycle, recipients, amounts, supply
snapshot, and mint request. Only a confirmed chain mint receipt can increase
the available treasury amount.

An internal Earn ledger credit is not an on-chain mint receipt. It cannot be
counted as chain supply or as spendable THC in a wallet. No component may
invent a mint receipt or infer one from a successful API response.

## Wallet Unlock THC accounting

The approved reference unlock remains separate from ordinary prizes:

- 10,025 THC total obligation when the sponsored unlock is actually due.
- 5,012.5 THC for Pythia's allocation and 5,012.5 THC permanently locked for
  the user, subject to the approved pledge terms.
- The user's locked THC remains part of `net_supply`; it is unavailable for
  awards and cannot be counted again as treasury liquidity.
- The rank-1 award, user THR credit, and Pythia pool position are separate
  obligations and cannot satisfy one another.

Do not mint this unlock allocation merely because a user requested a wallet.
Require the finalized prior-cycle participation proof, a one-time entitlement,
the exact user-controlled wallet creation/link proof, and a complete funding
plan. The service must not generate or retain the user's private key.

## THR pool-lock rule

The pool target is derived from the verified THC amount that the approved
policy says must be backed, the configured collateral ratio, and a fresh,
signed executable Pythia quote. Do not use a fixed stale exchange rate, an
Earn display balance, or a proposed quote as evidence of available THR.

```text
target_pool_thr =
    quote_required_thr(verified_backed_thc, approved_collateral_ratio, fees)

additional_thr_lock =
    max(0, target_pool_thr - confirmed_unencumbered_33y_pool_thr)
```

Only `additional_thr_lock` may be considered for a new pool lock. If the
confirmed pool already meets the target, add no THR. If the quote, ratio,
minimum spend, route, pool availability, fees, or existing-lock reconciliation
is unavailable, stale, or contradictory, stop before any transfer. The
separate 0.5 THR user credit is not pool collateral, and the 0.5 THR pool
target is not a user credit. Transaction fees and minimum spend are added from
the live route quote, not deducted from either obligation.

A 33-year pool lock needs a chain-enforced maturity/withdrawal rule and a
confirmed receipt. A database row or Pythia statement by itself is not proof
that THR is locked.

## Repository audit note

The existing mining schedule and tokenomics files describe THR block issuance
and a proposed 21,000,001 THR ceiling. They do not establish an authoritative
network-wide THC mint counter, THC contract/chain identity, THC cap, or
THC-to-THR collateral ratio for Earn. The Earn reward database tracks internal
THC credits and cannot fill that gap. The current token registry
(`data/tokens_registry.json`) does not define THC, and Earn's `thc_ledger`
records app credits rather than network-wide mint/burn events. The repository's
THR ledger adapter also writes its local JSON ledger and transaction log; that
is not by itself proof of a consensus-enforced 33-year lock. These records must
not be used as global THC supply evidence, mint authorization, or pool-lock
receipt.

## Required invariants

Before any settlement or issuance:

1. Verify the finalized cycle, provider receipts, winner identity, and
   idempotency key.
2. Reconcile total minted, burned, net supply, locked supply, treasury
   availability, encumbrances, and pending mint requests to chain evidence.
3. Enforce the approved supply ceiling and per-cycle ceiling with an atomic
   reservation so concurrent cycles cannot overshoot.
4. Calculate exact award and unlock demand; mint only the positive, permitted
   shortfall.
5. Obtain a fresh executable quote and compute only the remaining THR pool
   lock after subtracting confirmed, unencumbered existing pool locks.
6. Reserve all assets atomically or perform no settlement. Do not start the
   next cycle until each award, user THR credit, and pool position has its own
   reconciled receipt.

Any failed check leaves assets untouched and records a blocked review with a
reason. No manual override may alter supply counters, cap, quote, or receipt
state.

## Release blockers

This rule cannot be enabled until all of the following are evidenced:

- The canonical THC contract/chain and authoritative network-wide
  `minted_total`, `burned_total`, and locked-balance sources.
- The authorized minting principal and a chain-enforced hard supply cap.
- The approved maximum net supply and per-cycle mint ceiling. No values are
  inferred or defaulted by this document.
- The approved THR collateral ratio and authoritative, signed price/route
  quote source.
- A chain-enforced 33-year pool lock and independently verifiable receipts.
- A production treasury reconciliation, including confirmed unencumbered
  balances and every existing reservation.
- An atomic, idempotent settlement executor and independent review of its
  authorization boundary.

Until those blockers are closed, PR #1022 remains a draft and production mint,
THR transfer, THC lock, and pool deposit remain unavailable.
