# BTC Observer reconciliation runbook

This runbook is for the local read-only Bitcoin node agent and the Thronos
BTC API adapter. It is intentionally conservative: a reconciliation flag is
evidence that the observer may have missed or reordered Bitcoin Core events.
It is not cleared because the deposit table happens to be empty.

## Operating modes

The node agent separates four concerns:

| Concern | Meaning | Can continue during reconciliation? |
| --- | --- | --- |
| Node liveness | Local Bitcoin Core is reachable and the authenticated adapter heartbeat works | Yes |
| Observation | Blocks, ZMQ messages and retained mempool transactions are read and recorded | Yes, with bounded recovery |
| Deposit outbox | Confirmed observations are queued/delivered idempotently | No, while reconciliation is required |
| Financial settlement | Wallet/Earn balance credit or payout | Never performed by this agent |

The heartbeat status reports `mode=degraded_reconciliation_required`, the
reconciliation flags, checkpoint height, checkpoint lag, and settlement
readiness. A degraded heartbeat is useful evidence; it is not permission to
credit funds.

## When reconciliation is required

Reconciliation is required when any of these durable SQLite flags is non-zero:

- `observer_reconciliation_required`
- `zmq_gap_detected`

It is also required when the checkpoint is on a different canonical branch,
when the requested backfill crosses the retained boundary of a pruned node,
or when startup mempool coverage is incomplete.

The agent never resets the sequence counter, deletes the SQLite database, or
advances the observer checkpoint across this state.

## Evidence collection procedure

1. Stop only the node-agent process. Leave Bitcoin Core running. Preserve the
   SQLite database and take a byte-for-byte backup before inspection.
2. Record `getblockchaininfo`, `getbestblockhash`, the current block count,
   `pruneheight` when present, and `getzmqnotifications` from loopback RPC.
3. Record the durable observer checkpoint and the two reconciliation flags.
4. Compare the checkpoint hash with `getblockhash(checkpoint_height)`. If it
   differs, treat the checkpoint as a reorg and do not guess a replacement.
5. For every retained height from the checkpoint through the current tip,
   compare canonical hashes. Scan canonical blocks with `getblock(hash, 2)`.
   If any required block is below `pruneheight`, the pruned node cannot prove
   coverage; restore from a non-pruned/archive source or start a controlled
   rebuild with a reviewed database migration.
6. Validate every watched address against mainnet Bitcoin Core using the
   read-only `validateaddress` RPC. Compare the registry against the approved
   deposit-intent list. Do not derive addresses in the observer.
7. If `BTC_WATCH_WALLET` is configured, inspect it as a targeted recovery
   source only. Verify `getwalletinfo.lastprocessedblock` against the current
   canonical tip, `scanning=false`, every registry address has `ismine=true`,
   and paginate `listtransactions("*", count, skip, true)` to exhaustion.
   Record conflicts, unconfirmed entries, spent outputs and reorgs. A
   descriptor imported with `timestamp="now"` proves no historical coverage;
   it must never be treated as an authoritative historical scan.
8. Snapshot the current mempool with `getrawmempool false`, then re-read each
   retained transaction with `getrawtransaction txid true` in bounded batches.
   The default limit is 100,000 ids, the default batch is 250 and the default
   worker cap is 8. A transaction that disappears between the two snapshots
   is a coverage gap, not proof that it never existed. Progress is persisted
   in `btc_observer_recovery_progress` after each batch, so restart resumes
   the same fingerprint/cursor instead of starting blindly from zero.
9. Inspect existing observer events and outbox rows. Keep `txid:vout` and
   `main:txid:vout` identities intact. A pending, failed, claimed, or
   acknowledged outbox row is evidence and must not be deleted or replayed by
   hand.
10. Re-run the bounded observer recovery and compare the resulting canonical
   block hashes, event states, confirmations, and outbox rows with the saved
   evidence.
11. Only after an operator has reviewed the evidence may the flags be cleared
    in one SQLite transaction. If an event has `requires_reconciliation=1`,
    that event requires its own reviewed disposition; clearing global flags is
    not a substitute for that review.

## Manual flag clear gate

There is no automatic flag-clear command. A complete wallet or mempool scan
does not clear a pre-existing flag, and an empty deposit table does not prove
that no deposit was missed. After the procedure above, use a
SQLite transaction only after recording the evidence and confirming that no
unresolved reorg, retained-block gap, watched-address mismatch, or mempool
coverage gap remains:

```sql
BEGIN IMMEDIATE;
UPDATE btc_observer_meta
SET value = 0
WHERE key IN ('observer_reconciliation_required', 'zmq_gap_detected');
COMMIT;
```

If the database has no such rows, do not insert replacement rows merely to
make a health panel look green. Restart the agent and verify the flags through
the authenticated heartbeat. Keep `BTC_DEPOSIT_DELIVERY_ENABLED=0` until the
operator has separately approved the next test stage.

## `--once` contract

`--once` now performs preflight, bounded block recovery, startup mempool
recovery, and the outbox gate before publishing one tip/heartbeat.

- exit `0`: healthy read-only status;
- exit `2`: heartbeat was published but the agent remains degraded or a
  reconciliation-required recovery was observed;
- other non-zero exit: preflight or an unexpected local failure.

Exit `2` is deliberate. It prevents a script from treating a reconciliation
state as a successful clean recovery.

## Railway adapter persistence gate

The adapter's authenticated tip endpoint is independent of deposit delivery.
The adapter may report node liveness and reconciliation diagnostics while
`/api/node-agent/deposits` remains disabled.

Before enabling deposit ingest, the Railway adapter must have a persistent
volume mounted and `BTC_DEPOSIT_DB_PATH` must point inside that volume, for
example `/data/btc-deposits.sqlite`. A transient container filesystem is not a
production idempotency store. No volume or deploy is changed by this PR.

Automatic Bridge/Earn credit remains disabled. The adapter acknowledgement is
only durable receipt (`credit_applied=false`).

The node-agent heartbeat is independent of this gate. The adapter accepts the
authenticated `POST /api/node-agent/tip` endpoint and the equivalent
`POST /api/node-agent/heartbeat` alias. The agent sends both
`X-Node-Agent-Token` and `Authorization: Bearer ...`; either header is
validated, and missing/invalid credentials remain a hard 401. The heartbeat
reports recovery phase, cursor, total, coverage booleans and checkpoint lag,
but never reports RPC credentials, descriptors or private material.

