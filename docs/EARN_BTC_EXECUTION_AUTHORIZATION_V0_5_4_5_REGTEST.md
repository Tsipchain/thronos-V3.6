# Thronos Earn BTC execution authorization v0.5.4.5 (Regtest)

Status: fixture-only reference contract. This change extends the draft Earn contract in PR #998; it does not replace the existing backend, diagnostic service, payout engine, observer, durable authority, or signer infrastructure.

The profile is intentionally incapable of production execution. It does not open Bitcoin RPC or ZMQ, forward arbitrary RPC, load a wallet, sign a PSBT, broadcast a transaction, settle an Earn balance, or deploy a service. `fixture_only=true`, `production_authority=false`, and all financial flags remain disabled.

## Exact Regtest binding

The published fixture binds the following local test transaction:

| Field | Value |
| --- | --- |
| Network / height | `regtest` / `131` |
| Tip | `2d7106d19a432b5253a7b61d35438fcd41d7c4bbdd017b1d7f37b5df92149ae2` |
| Input outpoint | `8ea4ff9da829b2bafa4c4438db6b91344b8bfc694d6af20ea410fc1e5e3b53b3:0` |
| Input amount | `1000000` sat |
| Destination | `bcrt1qq3maztre8yu3wj6yn3p4rvwwv8h54ty80gquyw` |
| Payout | `125000` sat |
| Change | `bcrt1qlxekwxtvrdz7p4ma8n5k94wy4vpsjv0lllj29v` / `874500` sat |
| Change script | `0014f9b367196c1b45e0d77d3ce962d5c4ab030931ff` |
| Fee / maximum | `500` / `500` sat |
| Unsigned txid | `1422ef74008939b5ab2072814de8ffc78cf508560fe3ac47f95b69514a6897be` |
| Unsigned transaction digest | `sha256:4262baab602f69b5a7d2f64033c7a2f891540344e41ce242ea942430a99bd0f1` |
| Prepared PSBT digest | `sha256:f3cf80becf796736a4b5903e893db9e479900b2e8fdc67f22b13635b884a66d8` |

The unsigned transaction digest is the single SHA-256 of decoded unsigned transaction bytes. It is not the SHA-256 of UTF-8 hexadecimal text, the txid, or the complete PSBT. The PSBT digest is a separate commitment supplied by the local test operator. This fixture does not obtain either value from Bitcoin Core.

## Authority and signatures

The authority profile is `earn-regtest-execution-authorization-v0.5.4.5`. A local operator provisions the Ed25519 authority seed on the isolated Regtest authority host; the reference issuer reads it from `THRONOS_REGTEST_V0545_AUTHORITY_SEED_B64`. Provision it through protected local secret storage (for example, a root-owned systemd credential), never a shell command, repository file, log, Railway variable, or backend request. The key must not be shared with the operator-approval key or the signer-receipt key. All three public keys and identities are checked as distinct. The sample vector uses disposable fixture keys and does not contain any private seed.

The signed domains are distinct and include a trailing newline:

* `thronos/earn-btc-regtest-execution-grant/v0.5.4.5`
* `thronos/earn-btc-regtest-execution-grant-signature/v0.5.4.5`
* `thronos/earn-btc-regtest-execution-terms/v0.5.4.5`
* `thronos/earn-btc-regtest-execution-binding/v0.5.4.5`
* `thronos/earn-btc-regtest-operator-approval/v0.5.4.5`
* `thronos/earn-btc-regtest-execution-receipt/v0.5.4.5`
* `thronos/earn-btc-regtest-execution-receipt-signature/v0.5.4.5`
* `thronos/earn-btc-regtest-settlement-event/v0.5.4.5`
* `thronos/earn-btc-regtest-settlement-event-signature/v0.5.4.5`

Canonical serialization is the existing `canonical_json_v1`: UTF-8, NFC-normalized strings, lexicographically sorted object keys, no insignificant whitespace, finite JSON values only, duplicate JSON object keys rejected, and no ASCII escaping requirement beyond the canonical serializer. A hash is `sha256(domain || canonical_json_v1(fields))`. The Ed25519 message is `signature_domain || ASCII(hash)`, and the signature is unpadded base64url.

The grant signs and binds the cashout and authorization references, authority/key identity, terms and binding hashes, exact prepared PSBT and unsigned transaction digests, unsigned txid, input outpoint, destination and change script/address, all amounts and fee policy, reserve domain/evidence/snapshot, lease, fence, engine, signer and single-executor identities, and both grant and lease expirations. The operator's signed approval independently binds the PSBT digest, unsigned transaction digest and txid, both scripts, outpoint and confirmations, amounts, fee cap, reserve evidence, signer, lease and fence. `grant_hash` covers the complete signed grant field set except `grant_hash` and `grant_signature`.

The authority public key must be active, Regtest-scoped, within its validity interval, and resolved by `authority_key_id`. Unknown, revoked, expired, or environment-mismatched keys are rejected. A signature is evidence, not permission: the durable reservation, fence, single-executor check, operator approval, and current lifecycle state must also succeed.

## Approval, reserve and durable reservation

An explicit operator approval is required and is itself signed and hash-bound to the exact transaction, signer, lease and fence. The fixture records `1,000,000` sat in the isolated Debian Regtest signing-wallet reserve and requires `125,500` sat (payout plus the `500` sat maximum fee). It separately pins the protected Earn reserve to `999,599,154` sat with a zero-sat delta. Reserve evidence includes the Regtest tip, reserve domain, confirmed reserve, required reserve, fee buffer, validity window, snapshot hash, evidence hash, and explicit `fixture_only=true` / `independent_verification=false`. This is supplied fixture evidence; it is not an independent reserve observation.

`ExecutionAuthorizationStore` is an isolated SQLite journal. `BEGIN IMMEDIATE`, unique cashout/binding/grant/outpoint/request/event constraints, WAL and `synchronous=FULL` make the reservation and its checkpoint update one database transaction. A sidecar anchor is written with fsync and atomic replacement after commit. A crash between database commit and anchor replacement leaves an anchor lag; restart stops with an error. Reopening an older journal than the anchor also fails closed. Identical reserve requests may return their saved reservation result while the grant is current, but that result is not signing permission. The signing claim advances `reserved → signing_started` before the caller can reach a signer; reusing its attempt ID is rejected, and a second attempt ID is also rejected. Settlement events alone are idempotent by event ID and event hash. This local sidecar detects a fixture rollback only; it is not independent of the host or account.

Linux and Windows CI exercise repeated independent-process races for checkpoint compare-and-swap, conflicting outpoint reservations and the one-time signing claim. Each competing attempt has a distinct durable request ID; idempotent replays are checked separately from newly committed transitions. These tests only mutate fixture journals and never call a signer or Bitcoin Core.

The execution lifecycle is `reserved → signing_started → execution_receipt → broadcast → confirmed`; `reconciliation_required` is allowed from every active state. Revocation is durable before signing starts and blocks new signing claims. After `signing_started`, uncertainty must be reconciled; the reservation cannot be cleared or re-signed by issuing a new request. An accepted receipt identifies the exact authorized txid and raw transaction hash. A settlement event must cite that receipt, match its txid and raw transaction hash, use the next event version, and include block evidence for confirmation. Replaying the same accepted event is idempotent; reusing an event ID with different evidence is rejected.

Grant, lease, reserve evidence, operator approval and receipt expiry are strict (`now >= expires_at` is expired). Expired or revoked authorization cannot be replayed to regain permission. No automatic renewal is permitted. A future implementation may issue a new authorization for the same immutable transaction digest only after a new explicit operator approval, fresh reserve evidence, current lease and higher fence; it must never replace a previously bound transaction digest.

## Independent Debian signer integration

The signer remains a separate local process. It receives a verified bundle over the already-approved restricted transport and must independently verify the local Bitcoin Core and authorization evidence before any separately approved execution workflow:

1. profile, network and fixture scope;
2. public-key status, grant/receipt signature and all hashes;
3. exact PSBT digest, unsigned transaction digest, txid and input outpoint;
4. destination, change script, amounts and fee policy;
5. operator approval, reserve evidence, lease, fence, engine and executor identity;
6. durable reservation, one-time signing-attempt claim and current lifecycle state.

From a clean checkout on Debian, run the no-signing vector verification:

```bash
cd /path/to/thronos-V3.6
python3 -m tests.fixtures.btc_execution_authorization_v0545 \
  --verify-vector docs/examples/earn-btc-execution-authorization-v0.5.4.5-vectors.json
```

The vector contains disposable public test keys and synthetic receipt transaction-hash data. Its success proves the canonical encoding and Ed25519 role signatures only; it does not prove that the provided PSBT exists, matches the local wallet, has the stated UTXO, or was signed. Separately, the signer must compare the exact PSBT bytes and unsigned transaction with the transaction contract; stop on any mismatch in network, tip, six-confirmation input, destination script, change script, amounts, fee, or reserve. The contract test module and CLI provide no Bitcoin RPC client, PSBT signer, broadcast method or signing command. The operator must keep:

```text
EARN_BTC_EXTERNAL_CASHOUT_ENABLED=0
EARN_BTC_AUTOMATIC_PAYOUT_ENABLED=0
BTC_DEPOSIT_DELIVERY_ENABLED=0
CREDIT_ENABLED=0
```

No Bitcoin RPC port, private key, seed, wallet passphrase, or signing command is exposed through the backend.

## Published artifacts and limitations

* Schema: `docs/schemas/earn-btc-execution-authorization-v0.5.4.5-regtest.json`.
* Receipt schema: `docs/schemas/earn-btc-execution-receipt-v0.5.4.5-regtest.json`.
* Settlement schema: `docs/schemas/earn-btc-settlement-event-v0.5.4.5-regtest.json`.
* Complete fixture: `docs/examples/earn-btc-execution-authorization-v0.5.4.5-regtest.json`.
* Public-key grant/operator-approval/signer-receipt vectors: `docs/examples/earn-btc-execution-authorization-v0.5.4.5-vectors.json`.
* Reference implementation: `tests/fixtures/btc_execution_authorization_v0545.py`.

The published public keys are fixture verification keys only. A fixture operator must provision a different local non-public authority key and separately provision operator-approval and signer-receipt keys for any isolated test issuance. The reserve evidence is caller-supplied test input and explicitly not independent production evidence. The sidecar anchor detects rollback of the fixture journal only; it cannot protect against compromise or simultaneous rollback of both the journal and anchor, compromise of any signing key, a malicious signer, or a dishonest operator. These limits are why no mainnet execution, financial settlement, or deployment is enabled.

## Crash recovery and independent rollback detection

* Before the reservation transaction commits: no reservation exists; a retry may reserve only after the bundle is revalidated.
* After database commit but before the sidecar anchor is durably replaced: startup detects anchor lag and holds execution. Do not copy, reset or auto-adopt either file.
* After `signing_started` commits but before a signer receipt is saved: the one attempt is consumed. Recover the exact attempt from the signer's durable journal; if outcome cannot be proven, record `reconciliation_required`. Never issue a second attempt or release the input automatically.
* After a receipt or settlement event commits but its response is lost: replay the same immutable signed event to retrieve its idempotent result. Conflicting evidence fails closed.
* After broadcast but before a broadcast event is committed: reconcile the exact authorized txid and raw transaction hash against independently observed Regtest chain data. Do not sign or broadcast again.

The sidecar file is deliberately only a local crash/rollback fixture. Before production or financial use, the checkpoint must also be committed to an independent authority in a separate administrative, credential, storage and backup domain. That witness must authenticate a monotonically increasing epoch and sequence, previous checkpoint hash, current journal hash, and reservation/event identity using a separately protected key. Startup and every state transition must compare both directions with the witness; missing, stale, ahead, forked or mismatched checkpoints must put the service in a durable hold and require independent investigation. There must be no automatic rebootstrap, checkpoint rollback, or adoption of a local journal. The independent witness and reserve observer are not implemented by this PR.
