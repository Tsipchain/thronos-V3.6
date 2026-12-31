# Database migration: wallet-optional BTC cashout

The migration is additive and runs from `EarnAccountStore._init_db()` on
startup.  It does not reset sequence numbers, delete databases, or rewrite
existing ledger entries.

## Added cashout columns

`earn_external_btc_cashouts` receives `network_fee_sat`, lifecycle timestamps,
`lifecycle_state`, and reserve-attestation fields.  Existing rows retain their
operational settlement state and receive the compatibility lifecycle default
`funds_reserved`.

## Added tables

- `earn_external_btc_quotes`: immutable, expiring, single-use conversion
  quotes.
- `earn_external_btc_cashout_audit`: append-only state transition and policy
  evidence.

Both tables are protected by foreign keys and indexes.  The migration is safe
to rerun and is applied before the service accepts requests.

## Upgrade procedure

1. Stop the Earn web process or put it in maintenance mode.
2. Make a timestamped copy of the active `data/earn_accounts.db` and its WAL
   file if present.
3. Deploy the feature-flagged code.
4. Start once with `EARN_BTC_EXTERNAL_CASHOUT_ENABLED=0`.
5. Verify the schema and existing `thc_balance` values.
6. Leave automatic payout disabled and do not configure a signer in Railway.

Rollback is code rollback plus restoring the database backup only if a schema
problem is observed.  Because the migration is additive, code rollback is
normally sufficient; do not delete the new tables manually while a newer
binary may still be running.
