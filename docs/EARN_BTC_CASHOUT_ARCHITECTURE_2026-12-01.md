# Thronos Earn wallet-optional BTC cashout

Status: implemented behind disabled feature flags; mainnet payout is **NO-GO**.

## Decision

Earn remains account-first.  `thc_ledger` is the only reward ledger and
`earn_thc_reservations` is the only commitment ledger.  A user may request a
BTC cashout without linking a THR wallet.  The request reserves cleared THC;
it does not mint THR, create a wallet, or broadcast BTC.

The existing read-only Bitcoin observer and Pythia reserve verifier are used
only for observation and reserve attestation.  Signing and broadcasting belong
to a separate restricted service, represented by
`services/btc_payout_contract.py`.  No Railway web process receives Bitcoin
private keys or public Bitcoin RPC access.

## Separation of responsibilities

| Component | Responsibility | Must not do |
| --- | --- | --- |
| Earn account | Authentication, THC accounting, quote confirmation, atomic reservation, lifecycle/audit | Sign or broadcast BTC |
| BTC observer | Read-only chain/mempool observation and exact-output verification | Change Earn balances or sign |
| Pythia reserve verifier | Read-only confirmed reserve snapshot | Move reserve funds |
| Restricted payout service | Explicit authorization, signing, broadcast, signer audit | Accept unauthenticated browser requests |
| Reconciliation operator | Resolve uncertain/reorg states using evidence | Clear a flag because a table is empty |

## Lifecycle

`requested → validated → funds_reserved → approved → signing_pending → broadcast → confirming → completed`

Terminal or exceptional states are `rejected`, `cancelled`, `failed`, and
`reconciliation_required`.  The pre-existing operational `state` column
(`reserved`, `settling`, `needs_reconciliation`, `settled`, `released`) is
preserved for compatibility; `lifecycle_state` is the public state machine.

## Balance semantics

- `available`: confirmed/payable THC minus stakes, fees, debits and active
  reservations.
- `pending`: provider rewards not yet cleared.
- `reserved`: existing THC commitments, including commitments that remain
  locked after settlement under the existing reservation policy.
- `withdrawn`: paid ledger THC plus completed external BTC cashout gross THC.

No second balance projection is introduced.  The external cashout table is a
settlement record, not a balance authority.

## Mainnet gate

The web/API defaults are closed.  Even with the feature flag enabled, a
request fails closed unless an injected read-only reserve verifier is present,
the identity gate passes, a configured quote rate exists, and the reserve is
sufficient.  Automatic payout remains disabled unconditionally in this slice.

Before any mainnet enablement, the project still needs: approved compliance
policy, funded reserve accounting, signer threat review, offline/multisig
authorization, regtest end-to-end evidence, reconciliation drills, and an
operator rollback rehearsal.
