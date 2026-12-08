# THRONOS headless settlement signer — next implementation milestone

## Goal

Move from interactive laboratory validation to bounded, 24/7 Regtest settlement services without asking a founder or operator to type a key passphrase for every routine transaction. The v0.5.5.0 CLI remains the bootstrap and human-review tool. This milestone does not activate production financial flows.

## Reuse and audit before code

Start with an interface and threat-model audit of the existing Pythia/Pytheia, D3lfoi, quorum, governance, and node modules. Do not fork another coordinator, governance database, or quorum implementation.

- Pythia monitors authenticated chain/provider evidence and proposes settlement intents. It does not choose financial policy, sign, broadcast, or attest its own oracle values.
- Deterministic policy code checks eligibility, limits, fees, service-specific reserve, accounting domain, lease, fence, and circuit-breaker state.
- D3lfoi records governance/security oversight and raises holds for policy changes, abnormal activity, and emergency recovery. Remove `ADMIN_SECRET` URL authentication before any financial use.
- Quorum/security review must replace placeholder BLS verification and fixed-input deterministic key generation. Automatic mempool signing and plaintext `agent_key.json` storage remain disabled for settlement.
- Oracle evidence must be signed by authenticated independent sources, time-bounded, replay-protected, and independently verifiable. Simulated values and hash-only labels are never financial evidence.

## Service boundaries

1. **Intent monitor** — read-only chain/provider watchers and Pythia coordinator; emits an immutable evidence bundle and intent hash.
2. **Policy/authorization service** — deterministic policy engine and independent operator/governance authorization; performs durable reservation and monotonic fencing. Each reserve domain has its own policy, ledger and reserve account.
3. **Headless signer** — isolated Debian service, dedicated OS account, pinned registry and wallet. Credentials are TPM/HSM backed or OS protected, released only to a measured signer process. It accepts a one-time signed execution grant and exact PSBT digest, then returns signed bytes plus a Receipt signature.
4. **Broadcast adapter** — Windows watch-only adapter validates signed bytes and mempool policy, then broadcasts only to the configured Regtest node. A later production adapter is a separate release decision.
5. **Independent witness** — separately administered monotonic checkpoint and rollback witness. It verifies authenticated signer identity, one-time bootstrap/claim, immutable domain metadata, compare-and-set sequence, and receipt/event hashes.
6. **Settlement reconciler** — independent confirmation scanner and idempotent event importer. Reorgs create a hold/reconciliation event; confirmation evidence is not overwritten.

## Credential and operations contract

- Unlock hardware/OS-protected signer credentials at service start or via a short-lived protected service session, never through an HTTP query, log, command line, or backend API.
- Separate authorization, signer, broadcaster, and witness administrators and credentials. Prefer independently administered threshold authorization for limits above the routine tier.
- Routine jobs are unattended only inside preapproved per-domain amount/frequency/fee limits. Governance edits, limit increases, exceptional transactions, and emergency recovery require human approval.
- Use systemd/Windows service identities, restrictive filesystem ACLs, encrypted backups, health checks, bounded RPC allowlists, startup state verification, and fail-closed service readiness.
- Persist idempotency keys, grant hashes, one-time signing claims, signed artifacts, receipts, and monotonic witness checkpoints before acknowledging work.
- Add rotation/revocation, service restart recovery, credential rollback detection, circuit breakers, reserve reconciliation, rate limits, and replay defenses before unattended execution.

## Build sequence and acceptance gates

**M1 — Read-only monitor:** source audit, signed evidence adapters, deterministic policy vectors, replay/reorg simulations. No wallet access.

**M2 — Headless Regtest signer:** OS-protected credential adapter, service lifecycle, exact PSBT validation, one-time durable claim, receipt persistence, witness CAS. Run synthetic crash/restart/concurrency/revocation tests on Windows and Linux.

**M3 — Independent operations:** separate signer/witness administration, offline recovery drill, backup restore test, measured credential rotation, rollback and power-loss tests, 24-hour soak with production flags `0`.

**M4 — Controlled Regtest operations:** separately approved local Regtest execution and six-confirmation reconciliation; human operator authorizes only exceptional cases. This milestone is not authorization to run those commands automatically.

**M5 — Production release reviews:** independent code/security review, service isolation review, accounting/reserve proof, incident response, key custody and monitoring evidence, staged limits, explicit financial-owner approval, and separate production flag for each service. Any failure keeps that domain `NO-GO`.

## Independent release tracks

| Service | Separate release gate |
| --- | --- |
| BTC Pledge | Pledge eligibility, reserve coverage, watcher evidence, refund/reorg policy, and isolated pledge accounting |
| Bridge deposits | Confirmations, canonical deposit proof, replay protection, mint/credit accounting and bridge reserve controls |
| Bridge withdrawals | Burn/lock finality, destination binding, signer quorum, fee/limit policy, and independent broadcast reconciliation |
| Earn BTC Cashout | Cleared balance, provider fraud controls, payout lock, per-user limits, fee accounting and BTC reserve proof |
| System Wallet settlement | Explicit treasury policy, role separation, dual controls, accounting reconciliation and emergency stop |

Each service retains its own reserve and accounting domain. Passing one track does not enable another.

## M1 implementation record

The bounded M1 implementation and audit are documented in `docs/THRONOS_HEADLESS_SETTLEMENT_SIGNER_M1_V0_5_6_0.md`. It adds signed public evidence validation and immutable proposal persistence over the existing BTC observer database, with a separate monotonic witness adapter contract. It does not activate the signer or change the Pair A settlement baseline. M1 remains synthetic until independent source key pins, authenticated witness integration, and a safe governance circuit-breaker provider are provisioned.
