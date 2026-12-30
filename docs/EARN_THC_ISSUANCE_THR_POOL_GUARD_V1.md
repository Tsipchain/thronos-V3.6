# Earn internal THC accounting and THR pool reserve guard v1

Status: read-only supply planner plus a manual, one-time Earn bootstrap executor
in PR #1022. The executor can write 100,000 internal THC to the verified Pythia
service account after a signed operator attestation; it does not transfer THR,
deposit to a pool, or lock assets.

## Asset model

THC is Thronos Labs' internal Earn reward/accounting unit. It is not a
cryptocurrency or a chain asset. Its authoritative record is the Earn
`thc_ledger`; there is no THC contract, THC chain mint receipt, or network-wide
THC supply query required by this design.

THR is a separate ThronosChain asset and remains subject to its own wallet,
treasury, quote, transfer, pool, and receipt checks. A local Earn row must not
be represented as a confirmed THR transfer or a chain-enforced lock.

## Purpose

Credit only finalized, verified Earn obligations. Reuse an existing available
Pythia Earn balance before creating additional internal reward credits. Count
pending credits and existing locks so retries cannot allocate the same
obligation twice. Calculate only the additional THR pool amount required after
confirmed existing pool positions.

The planner in `services/earn_supply_guard.py` is read-only. Its outputs are
planning values, never settlement authorization or receipts.

The first-cycle bootstrap is a separate, one-time owner-authorized allocation
of 100,000 internal THC to the Pythia service account. It is not a conversion
rate from THR and does not use a human or staked balance. The operator must
manually transfer and reserve at least 100 THR from the configured system
wallet to the verified service wallet, then provide an independent signed
attestation binding the confirmed transfer, reserve evidence, service account,
and exact THC amount. `scripts/credit_pythia_earn_bootstrap.py` records only the
internal THC ledger credit after a read-only review and explicit operator
confirmation. It does not move or lock THR. Ad-revenue replenishment remains a
separate verified-receipt flow and is not automatic.

## Internal Earn ledger accounting

The consistent Earn ledger snapshot must report:

- `total_created_thc`: cumulative internal THC units created through approved
  issuance events. Do not count transfers between Earn accounts as new units.
- `total_reversed_thc`: issued units whose original ledger credit was
  reversed.
- `net_created_thc = total_created_thc - total_reversed_thc`.
- `locked_thc`: active internal locks, including applicable wallet pledges and
  staking. This is a subset of net created units, not an additional issuance.
- `pythia_available_thc`: the Pythia Earn account's currently spendable
  balance after stakes, reservations, debits and other encumbrances.
- `cycle_pending_thc`: credits already queued for this exact cycle but not
  yet spendable.
- A digest of the consistent read snapshot and its observation/expiry times.

The ledger's states have distinct meanings. Pending credits are not spendable.
Reversed credits do not contribute to net created units. An internal transfer
must be paired with its debit and must not inflate cumulative created units.
For example, the current `pythia_contest_advance` path moves an existing
treasury allocation to a winner; it is a transfer, not a new issuance.

The full-snapshot source classifier for `total_created_thc` still needs a
consistent ledger adapter. The funded-award balance classifier is versioned
separately: it accepts verified provider receipts and only the signed
`pythia_internal_bootstrap` event; account transfers and unknown sources do not
count as funding. Invalid bootstrap evidence blocks award review.

## Exact cycle demand

For the finalized leaderboard cycle, pass only verified, unpaid THC
obligations. The current two THC prizes total 10,000 THC (5,000 each for ranks
2 and 3). Rank 1's THR prize and any sponsored Wallet Unlock v2 remain separate
obligations.

Calculate:

```text
unfunded_cycle_thc = max(0, verified_unpaid_demand_thc - pythia_available_thc)
additional_internal_credit_thc =
    max(0, unfunded_cycle_thc - cycle_pending_thc)
```

If existing Pythia Earn balance covers the demand, create zero new units. A
pending cycle credit prevents duplicate creation but cannot be spent until it
reaches the spendable ledger state. A credit plan must bind the cycle,
recipient, amount, current ledger snapshot, and idempotency key. A transfer or
credit is recorded once in the Earn SQLite transaction. This planner does not
perform that transaction or authorize issuance.

No blockchain supply cap, chain mint, or crypto funding attestation is implied
for internal THC. Any product limit on internal Earn credits must be an
explicit Earn policy and checked in the internal ledger transaction.

## Sponsored Wallet Unlock v2

The reference unlock allocation is separate from leaderboard prizes:

- 10,025 internal THC units total when the sponsorship is actually due.
- 5,012.5 THC allocated to Pythia and 5,012.5 THC recorded as the user's
  permanent internal lock, under the approved pledge terms.
- The user's locked THC remains in internal accounting but is unavailable for
  spending or a second pledge.
- The immediate 0.5 THR user credit is separate from the 0.5 THR pool target.
  Neither one may satisfy the other.

The unlock must require finalized participation in the immediately preceding
monthly cycle, a one-time entitlement, and a user-controlled wallet link when
a THR credit is due. It does not require the user to verify an email as a
substitute for the cycle proof. The service must not generate or retain the
user's private key.

## THR pool reserve

Calculate the pool target from the exact policy-defined backed THC amount, an
approved collateral ratio, and a fresh executable Pythia quote. Do not infer a
fixed THC/THR peg from the internal reward ledger.

```text
target_pool_thr =
    quote_required_thr(verified_backed_thc, approved_ratio, live_route_fees)

additional_thr_lock =
    max(0, target_pool_thr - confirmed_unencumbered_existing_pool_thr)
```

The planner also checks the separate user THR credit and route/network fees
against unencumbered THR. If the route quote, minimum spend, pool availability,
fees, or reconciliation is missing, stale, or contradictory, stop before a
transfer.

A 33-year lock requires an enforceable THR lock mechanism and independently
verifiable settlement evidence. The repository's current `thr_ledger.py`
writes local JSON balances and pool records; those records alone do not prove
a consensus-enforced 33-year lock.

## Required invariants

Before enabling an automated award or unlock settlement:

1. Verify the finalized cycle, provider participation evidence, winner identity,
   exact unpaid obligations, and idempotency key.
2. Read a consistent Earn ledger snapshot and reconcile genuine issuance,
   reversals, transfers, active locks, reservations, and Pythia's spendable
   balance.
3. Create no additional internal THC units when available balance already
   covers the exact obligation; do not double count pending cycle credits.
4. Calculate only the remaining THR pool target after existing confirmed,
   unencumbered positions.
5. Settle internal credits atomically and idempotently. Keep THR transfers,
   pool deposits, and lock receipts as separate operations with their own
   reconciliation.
6. Do not mark the cycle complete or open the next cycle until every prize and
   any due sponsored unlock has its own reconciled receipt.

Any failed check leaves balances untouched and returns a blocked review.

## Remaining release blockers

The previous draft's requirement for a canonical THC chain, contract, on-chain
mint counter, or THC blockchain receipt is removed because THC is an internal
Earn reward unit.

Remaining implementation and production gates:

- A consistent ledger snapshot builder for total issuance, reversals, active
  locks, and cycle-pending credits.
- A generic cycle-bound internal credit/reservation executor. The current
  executor is deliberately limited to one signed 100,000 THC bootstrap and
  cannot issue repeat credits.
- A production Pythia Earn identity and wallet binding that match protected
  service configuration. The public THR address holding the treasury balance
  is the intended reserve address, but balance alone does not prove that the
  configured signer controls it. The current Pythia wallet record reports
  different stored and public-key-derived THR addresses and `needs_creation`;
  require a successful one-time wallet challenge signed by the funded address
  before changing production wallet configuration.
- Exact current-cycle winner eligibility and funding/participation evidence.
- Manual transfer/reserve receipt for at least 100 THR before the bootstrap
  credit can be recorded.
- A live quote and independent THR reserve, transfer, pool and lock receipt
  path for Wallet Unlock v2.
- A verified, enforceable 33-year THR lock before the service reports that
  legacy pool position as locked.
- Pair A's remaining local Windows/Debian and mTLS acceptance evidence for
  offline BTC settlement. That BTC path is separate from internal THC credits.

Until the release blockers are closed, PR #1022 remains a draft. No production
award credit, THR transfer, pool deposit, or lock was performed by this change.
