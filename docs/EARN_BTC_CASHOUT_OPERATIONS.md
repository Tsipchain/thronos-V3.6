# Earn BTC cashout operations and release gates

## Required environment variables

Safe defaults are shown below.  Keep the first two disabled in every Railway
web environment until the release gates are approved.

```text
EARN_BTC_EXTERNAL_CASHOUT_ENABLED=0
EARN_BTC_AUTOMATIC_PAYOUT_ENABLED=0
EARN_BTC_CASHOUT_MIN_THC=100000.000000
EARN_BTC_CASHOUT_MAX_THC=500000.000000
EARN_BTC_CASHOUT_DAILY_MAX_THC=0.000000
EARN_BTC_CASHOUT_MAX_OPEN_REQUESTS=0
EARN_BTC_CASHOUT_FEE_BPS=800
EARN_BTC_CASHOUT_SAT_PER_THC=0.000000
EARN_BTC_CASHOUT_NETWORK_FEE_SAT=0
EARN_BTC_CASHOUT_QUOTE_TTL_SECONDS=300
EARN_BTC_CASHOUT_REQUIRE_EMAIL_VERIFIED=1
EARN_BTC_CASHOUT_REQUIRE_RESERVE_ATTESTATION=1
```

`EARN_BTC_CASHOUT_SAT_PER_THC=0` intentionally makes quote creation fail
closed.  The web service must not receive Bitcoin RPC credentials or private
keys.  A restricted coordinator may inject a read-only `PythiaBtcReserveVerifier`
in a controlled process; signer credentials belong only to the separate
signer service.

## Release gates

Do not enable mainnet payout until all are evidenced:

1. Reserve accounting has independent confirmed-UTXO reconciliation.
2. The signer is offline/multisig or equivalently restricted and audited.
3. Regtest covers request, reservation, authorization, broadcast, six-block
   confirmation, replay, timeout, reorg and restart.
4. Identity/compliance and daily/transaction limits are approved.
5. A reconciliation drill resolves an uncertain broadcast without double
   withdrawal.
6. A rollback and reserve freeze procedure has been rehearsed.

## Reconciliation rule

An uncertain, stale, duplicate, reorged or observer-gap case becomes
`reconciliation_required`.  Operators compare canonical block hashes,
retained blocks on the pruned node, watched-address coverage, mempool
recovery, existing deposits, cashout records and outbox state.  A flag is
cleared only after signed/operator-approved evidence; an empty deposit table is
not evidence of safety.

## Monitoring

Alert on reserve verifier failures, stale quote consumption, open requests
over the configured limit, reconciliation-required rows, signer authorization
without broadcast, and any mismatch between cashout audit events and the
restricted payout service audit.

## Rollback

Set `EARN_BTC_EXTERNAL_CASHOUT_ENABLED=0`, keep automatic payout disabled,
stop the restricted payout service, preserve the SQLite database and audit
logs, then investigate.  Never release a `settling` or
`needs_reconciliation` reservation merely to make the dashboard look clean.
