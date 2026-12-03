# P0-A — Canonical BTC Pledge Credit Hardening

Status: draft PR, review only. This change does not merge, deploy, reverse a historical balance, sign Bitcoin transactions, or enable financial execution.

## Immediate fail-closed mitigation

Until the canonical observer and reconciliation review are complete, keep these values set to zero on every credit-capable service:

```text
BTC_PLEDGE_CANONICAL_CREDIT_ENABLED=0
BTC_PLEDGE_CANONICAL_OBSERVER_ENABLED=0
BTC_DEPOSIT_DELIVERY_ENABLED=0
CREDIT_ENABLED=0
EARN_BTC_EXTERNAL_CASHOUT_ENABLED=0
EARN_BTC_AUTOMATIC_PAYOUT_ENABLED=0
```

The first flag makes `/api/btc/pledge` return `503` without mutating state. When canonical observer delivery is deliberately enabled, the legacy watcher becomes read-only and does not call the master credit endpoint.

## Canonical identity and request contract

The only accepted deposit identity is:

```text
(network, genesis_hash, btc_txid, vout)
```

`genesis_hash` and `btc_txid` are exactly 64 lowercase hexadecimal characters; `vout` is a non-negative integer. BTC is represented in satoshis and THR in micro-THR internally. `deposit_purpose` must be `pledge`. A retry must carry the same recipient, source address, BTC amount, THR amount and purpose.

The authenticated POST body is:

```json
{
  "secret": "server-side admin credential",
  "type": "btc_pledge",
  "thr_address": "THR...",
  "btc_address": "bc1...",
  "btc_amount": "0.00200000",
  "btc_amount_sats": 200000,
  "thr_amount": "66.666660",
  "thr_amount_micro": 66666660,
  "btc_txid": "64 lowercase hex characters",
  "vout": 0,
  "network": "mainnet",
  "genesis_hash": "64 lowercase hex characters",
  "deposit_purpose": "pledge"
}
```

Response behavior is explicit:

| Condition | HTTP | Meaning |
| --- | ---: | --- |
| New committed credit | `201` | The SQLite transaction committed exactly once. |
| Identical retry | `200` | Existing event returned; balance was not incremented. |
| Same outpoint, changed terms | `409` | Manual reconciliation required; no mutation. |
| Invalid request | `400` | No mutation. |
| Bad admin credential | `403` | No mutation. |
| Gate off, SQLite disabled, or store unavailable | `503` | Fail closed; no mutation. |

The response includes the stable `event_id`, `idempotency_key`, deterministic `tx_id`, canonical outpoint, current balance and projection state.

## Atomicity and projections

`services/btc_pledge_credit.py` creates or reuses the existing ledger SQLite database. In one `BEGIN IMMEDIATE` transaction it:

1. Locks and checks the unique canonical outpoint.
2. Rejects any conflicting recipient, amount or purpose.
3. Inserts the immutable credit event.
4. Updates the THR balance.
5. Inserts the `event_index` record.
6. Commits once.

`ledger.json` and `phantom_tx_chain.json` remain compatibility projections. They are written only after the authoritative transaction commits, and a projection failure leaves `projection_state=pending` for repair. A crash before commit leaves neither an event nor a balance increase. A crash after commit but before the HTTP response is an ordinary idempotent replay.

The historical JSON path is not a second authority anymore. The endpoint is off by default until the operator explicitly enables the hardened boundary.

## Watcher compatibility

The legacy watcher now sends `network`, `genesis_hash`, `btc_txid`, `vout`, `deposit_purpose` and exact satoshi amounts. It tracks `txid:vout`, not only a transaction ID, so two vault outputs in one transaction remain separate.

Its endpoint response contracts accept `200` and `201` for `/api/btc/pledge` and `/api/wallet/activate`. Other success codes are rejected. If `BTC_PLEDGE_CANONICAL_OBSERVER_ENABLED=1`, the watcher exits read-only; it is a compatibility observation path and has no independent credit authority.

## Historical audit and migration

The read-only audit reports canonical duplicate groups, legacy records missing outpoint identity, and SQLite event duplicates. It never reverses balances:

```bash
python tools/audit_btc_pledge_duplicates.py \
  --chain data/phantom_tx_chain.json \
  --sqlite data/ledger.sqlite3 \
  --json
```

Migration sequence:

1. Stop credit-capable workers and take verified copies of `ledger.sqlite3`, `ledger.sqlite3-wal`, `ledger.sqlite3-shm`, `ledger.json`, `phantom_tx_chain.json`, `pledge_chain.json`, and watcher state.
2. Run the audit tool and review every legacy/ambiguous record. Do not infer a vout from an old txid-only record.
3. Confirm `USE_SQLITE_LEDGER=1` on the persistent volume and verify the canonical observer's checkpoint/reconciliation state.
4. Deploy the code with `BTC_PLEDGE_CANONICAL_CREDIT_ENABLED=0` and run the regression suite in staging/regtest.
5. After review, enable canonical observer delivery first, then enable the canonical credit flag. Never enable the old watcher as a second authority.

Rollback means disabling the feature flag and stopping delivery. Do not delete the new table, restore an older database over a newer one, or reverse balances automatically. Preserve committed events and reconcile projections from the SQLite event table.

## Scope boundaries and blockers

This PR does not change `services/btc_node_agent.py`, `services/btc_observer.py` or `services/btc_deposit_outbox.py`; those are part of Core PR #997 and remain a separate review. It also does not decide whether pledge funds may back Bridge or Earn reserves.

Urgent separate P0 work items recorded in the master status:

- Wallet V1 re-key authorization: repair-token defaults, proof-of-possession and derived-address binding need a dedicated fail-closed review.
- Synthetic Bridge deposit addresses: the legacy bridge path must be audited for real chain-derived address ownership before any deposit can support a reserve.

The reported production build `c4364b4` was not assumed to equal audited HEAD `9daf433`; production rollout is therefore blocked pending source/build parity, PR #997 observer coordination, historical duplicate review and persistent-volume backup verification.
