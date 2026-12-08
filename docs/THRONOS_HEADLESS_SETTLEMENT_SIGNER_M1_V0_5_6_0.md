# THRONOS v0.5.6.0 — Headless settlement M1 implementation

## Scope and Pair A baseline

M1 is a read-only evidence and intent-proposal layer. The verified Pair A result supplied for 2026-12-08 remains the baseline: v0550 end-to-end Regtest settlement, including delayed broadcast and six-confirmation reconciliation, finished `initialized_synchronized`, epoch 1, witness sequence 7, `confirmed`, and zero open reservations. The confirmed transaction is `1422ef74008939b5ab2072814de8ffc78cf508560fe3ac47f95b69514a6897be`, confirmed in block 132 at height 137. The exact input, payout, change and fee were 1,000,000, 125,000, 874,500 and 500 sats. This implementation did not access either host or alter that record.

M1 does not load a wallet, call Bitcoin RPC, parse or prepare PSBTs, create approvals or reservations, issue v0550 grants, sign, broadcast, reconcile settlements, or move funds. M1 proposals have `authorization_grant`, `reservation`, and `execution` set to JSON `null`. Production flags remain disabled.

## Architecture audit and reuse decisions

| Existing component | Finding | M1 decision |
| --- | --- | --- |
| `services/btc_observer.py` | Bitcoin Core observation already uses read calls and persists txid:vout events, confirmations, reorg state, and reconciliation holds in SQLite. Hosted Windows CI exposed that its connection context manager committed but did not close handles, leaving temporary databases locked at teardown. | Reuse its existing SQLite database. Add namespaced evidence cursors and append-only proposal records; explicitly close every connection to release WAL/file handles on Windows. Do not create a second observer database. |
| `pythia_node_manager.py` | Pythia is the existing coordinator, but `oracle_verify_data()` marks BTC/AMM values verified with hard-coded confidence and `_sign_oracle_data()` returns an unkeyed SHA256 label. | Add only `propose_settlement_intent_m1()`, which delegates to the deterministic monitor. The simulated oracle path is not a trusted evidence source. |
| `services/pythia_btc_reserve.py` | Reads the configured reserve address using `listunspent` and integer satoshi accounting, but has no signed source identity, evidence sequence, chain anchor, or cross-source agreement. | Reusable as an input to a separately operated evidence signer; its current snapshot alone is not financial evidence. |
| `services/pythia_wallet_settlement_quote.py` | Preserves a useful deterministic boundary and validates a bounded quote, but treats any non-empty `attestation` string as sufficient. | Reuse the boundary concept only; do not accept this string field as cryptographic proof. |
| `pytheia_worker.py` | Health/advice worker that can post recommendations to governance. It is not an authorization or evidence authority. | Keep it in an advisory role. No new worker/coordinator is introduced. |
| `delphi_admin.py` (D3lfoi) | `_admin_ok()` accepts `ADMIN_SECRET` in query parameters and uses ordinary string equality. | P0 blocker before any financial governance integration. Remove URL-secret auth, rotate credentials, and use authenticated role-based requests before M2 governance controls. |
| `community_treasury_api.py` | Separate community treasury, stored as JSON, uses float amounts and time-derived proposal identifiers. | Do not reuse it for BTC reserves or settlement authorization; preserve the distinct accounting domain. |
| `quorum_consensus_bls.py` | `BLSSignature.verify()` and aggregate verification accept based on string length, not cryptographic validation. | Not a security quorum. Keep it out of M1/M2 settlement trust. |
| `quorum_crypto.py` | `BLS.generate_key()` overwrites its first value with a fixed-input `PrivateKey.from_seed` result. | Deterministic key derivation is unsafe for signer identities; replace and independently review before use. |
| `quorum_agent.py` | Automatically signs mempool entries and writes `agent_key.json` with plaintext key material. | Keep the agent disabled for financial settlement; no use as a headless signer. |
| `thronos_regtest_settlement` | v0550 already enforces exact authorization, operator approval, 120-second grant lifetime for signing, durable reservations, fence/lease, journal, witness CAS, receipts, delayed signed broadcast validation, and six-confirmation reconciliation. | Leave its transaction execution path unchanged. M2 must call the existing contracts and prove compatibility; M1 creates no substitute. |

## M1 contracts

`services/settlement_intent_m1.py` accepts a candidate and independently signed snapshots through a read-only `read_latest(service_id, after_sequence)` source port. Ed25519 signatures cover a canonical JSON body. The caller pins public key fingerprints, service/network scopes, validity windows, and distinct administrative independence domains. Evidence is rejected for an unknown/retired key, bad signature, mismatched source, non-canonical payload, stale or future timestamp, excessive lifetime, duplicate source, disagreement, sequence replay/gap, or chain anchor rollback.

The deterministic service policy is Regtest-only and pins the bootstrap tip, script allowlists, minimum confirmations, source threshold, maximum evidence age/TTL, payout and fee ceilings, and a minimum post-reservation reserve. It verifies exact outpoint and amount, confirmation count against tip and block height, reserve domain and head, accounting domain and head, available payable amount, amount conservation, fee cap, and allowed destination/change scripts. Reserve and accounting domains must differ. A proposal is content-addressed and stored in the existing observer SQLite database. A database compare-and-swap updates evidence cursors atomically with the immutable proposal; SQLite triggers reject proposal update/delete. M1's local CAS is not treated as an independent rollback witness.

The `EvidenceCheckpointWitness` port requires a separately administered, authenticated witness adapter. It provides source enumeration, checkpoint reads, and atomic batch CAS. Local proposal persistence precedes witness CAS so a crash between those steps is recoverable: the next monitor start can only complete the exact pending proposal recorded in SQLite. Local database rollback, witness rollback, divergent state, or an ambiguous pending transition fails closed. Production wiring must pin the existing witness's mTLS identity and map this evidence namespace onto a distinct witness namespace; the synthetic test witness is not production wiring.

The circuit breaker is mandatory input and an `open` state blocks all proposals. Its authoritative adapter is not yet connected to D3lfoi/governance; that connection remains a release blocker because the audited D3lfoi authentication path is not safe. Do not treat a caller-provided `closed` value as production governance evidence.

Pythia calls `propose_settlement_intent_m1()` as coordinator. The method passes intent and evidence sources to the monitor and returns a proposal only. It has no call path to an authorization, reserve, signer, or broadcaster. Evidence signatures are made by independent observer services, never by Pythia claiming its own data is verified.

## Schemas and verification vectors

- `schemas/settlement-evidence-m1.schema.json` — signed evidence envelope and exact snapshot shape.
- `schemas/settlement-intent-proposal-m1.schema.json` — immutable proposal contract; execution-related fields must be null.
- `schemas/settlement-policy-m1.schema.json` — deterministic policy fields and bounds.
- `docs/examples/settlement-intent-m1-vector.json` — two public-only Ed25519 evidence vectors, canonical signing bytes, public key fingerprints, expected evidence digests, and expected intent hash. Test private seeds are omitted.

Run the M1 and preserved integration regressions with:

```text
python -m pytest tests/test_settlement_intent_m1.py tests/test_regtest_fresh_genesis_v0550.py tests/test_regtest_signed_lifecycle_v0550.py tests/test_regtest_settlement_v0548.py tests/test_regtest_cli_confirmation_v0550.py tests/test_regtest_authority_rotation_v0549.py tests/test_regtest_authority_recovery_v0550.py tests/test_btc_actual_clock_authorization_v1.py tests/test_btc_execution_authorization_v0545.py tests/test_btc_observer.py tests/test_pythia_btc_reserve.py tests/test_pythia_wallet_settlement_quote.py tests/test_earn_thr_linked_wallet_preflight.py -q
```

The suite covers signature and key-status rejection, invalid scope, stale/expired/future evidence, reserve/accounting separation, amount and script policy, source disagreement, source replay and sequence gaps, reorg/rollback, open circuit breaker, immutable persistence, interrupted local/witness commit recovery, database rollback against the independent witness, and concurrent duplicate proposals. The same suite is configured on Windows and Ubuntu with all financial flags explicitly set to `0`.

Hosted verification on commit `9cf8a6bdc2d94715f0b3027d79be38e6d936a376`: M1 run [48178904454](https://github.com/Tsipchain/thronos-V3.6/actions/runs/48178904454) passed all **205 tests on Windows and Ubuntu**; BTC observer foundation run [48178904681](https://github.com/Tsipchain/thronos-V3.6/actions/runs/48178904681) passed. The earlier Windows observer teardown failure was fixed by explicitly closing SQLite handles. A separate earlier reservation-process `PermissionError` did not recur in the five-iteration reservation and ten-iteration checkpoint-CAS tests; its original root cause remains unconfirmed, and the strict winner assertions remain intact.

## Operator integration sequence (synthetic only)

1. Construct `BtcObserverStore` using the already configured observer database; do not point it at settlement journals or create a new governance database.
2. Load an independently reviewed Regtest policy and a public-only evidence registry from a signed, version-pinned deployment package. Do not place private keys or passphrases in this configuration.
3. Inject two read-only evidence adapters with distinct pinned administrative domains, plus the separately authenticated witness adapter.
4. Call Pythia's `propose_settlement_intent_m1()` with the exact service candidate. Review `proposal_hash`, `intent_hash`, policy version, evidence bundle digest, outpoint and accounting domains.
5. Treat the response as a proposal record only. Do not pass it to the v0550 signer as an authorization or grant.

No live source keys, deployment registry, mTLS witness adapter, authenticated circuit-breaker adapter, or Pair A integration credentials were supplied to Codex. The synthetic vectors and CI validate the contracts and failure behavior; they do not prove live source independence or host integration.

## M1 acceptance checklist

- [x] Audit Pythia/Pytheia, D3lfoi, governance, quorum, node observer, oracle and v0550 interfaces.
- [x] Reuse the Pythia coordinator and existing BTC observer SQLite store; add no coordinator or governance database.
- [x] Verify public-key-signed, scoped, time-bounded, replay-protected evidence from distinct trust domains.
- [x] Enforce deterministic Regtest policy with independent reserve and accounting domains.
- [x] Persist only immutable proposal records with local atomic cursor CAS and an independent rollback witness contract.
- [x] Cover replay, stale evidence, reorg, rollback, circuit-open, crash recovery and concurrency with synthetic fixtures.
- [x] Keep production flags off and leave v0550 signing, broadcast, lease, fence, journal and settlement code unchanged.
- [ ] Enroll independently administered production evidence source keys and witness certificate pins.
- [ ] Connect an authenticated, monotonic governance circuit-breaker provider after D3lfoi authentication remediation.
- [x] Run hosted Windows and Linux CI on the review branch; 205 tests passed on each OS, with financial flags `0`.

## M2 readiness

**Design-ready; implementation blocked on the three unchecked integration gates above.** M2 may define an isolated OS-protected credential adapter and service lifecycle only after those gates have owners and test fixtures. It must bind the proposal hash plus exact unsigned transaction and PSBT digests, input outpoint, destination/change scripts, amounts/fee policy, service reserve/accounting domain, registry digest, lease and fence. The existing v0550 operator/authority grant, one-time signing claim, journal, witness CAS, Receipt and settlement contracts remain authoritative. Required M2 evidence is synthetic Windows/Linux crash/restart/concurrency/revocation testing with all production flags `0`; no routine production signing is authorized by M1. The historic one-off Windows reservation `PermissionError` remains an explicit observation to track: repeated tests now pass, but the original failure was not reproduced with a traceback and is not described as root-caused.
