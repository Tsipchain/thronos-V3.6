# Thronos Earn BTC Payout Engine Integration Contract

Version: btc-payout-engine/v0.4
Schema: `https://thronoschain.org/schemas/earn-btc-payout-engine-v0.4.json`
Status: contract-only, draft PR, not merged, not deployed

This document is the implementation boundary between the Earn backend and the
local Thronos Payout Engine v0.4. It does not enable mainnet payments,
automatic credits, deposit delivery, or any production signer.

## 1. Trust and network boundaries

The local engine initiates outbound HTTPS only. It exposes no inbound HTTP
endpoint. The Earn backend never calls the engine. Bitcoin Core RPC and ZMQ
remain local to the payout/observer host and are never published through
Railway, a reverse proxy, or this API.

Regtest and production are separate trust domains:

| Boundary | Regtest | Production |
| --- | --- | --- |
| API base URL | dedicated regtest URL | dedicated production URL |
| Earn database | dedicated regtest database | production database |
| engine/key identity | regtest-only pair | separate approved pair |
| reserve verifier | isolated regtest verifier | independently approved verifier |
| Bitcoin network | `regtest` | `mainnet` |
| payout/deposit flags | disabled | disabled |

The engine rejects a job whose `network` is different from its configured
network. The same HMAC secret, mTLS certificate, database, reserve verifier or
signer identity must never be reused across environments.

Required engine configuration is local secret material, never a request body:

```text
THRONOS_PAYOUT_ENGINE_ID
THRONOS_PAYOUT_ENGINE_KEY_ID
THRONOS_PAYOUT_ENGINE_HMAC_SECRET
THRONOS_PAYOUT_ENGINE_BASE_URL
THRONOS_PAYOUT_ENGINE_NETWORK
THRONOS_PAYOUT_ENGINE_CA_BUNDLE
```

Production may add mTLS. The client certificate key is transport material and
is not a Bitcoin private key. No seed phrase, wallet passphrase, signing key
or raw payment secret crosses this contract.

## 2. Authentication

Every request uses TLS with normal certificate verification. Regtest uses
HMAC-SHA256 request signing. Production additionally requires mTLS bound to
`engine_id`; HMAC remains mandatory inside the mTLS channel.

Required headers:

```text
Accept: application/vnd.thronos.btc-payout-engine.v0.4+json
Content-Type: application/json
X-Thronos-Contract: btc-payout-engine/v0.4
X-Thronos-Engine-Id: <engine_id>
X-Thronos-Key-Id: <key_id>
X-Thronos-Timestamp: <UTC Unix seconds>
X-Thronos-Nonce: <unique nonce>
X-Thronos-Request-Id: <unique request UUID>
X-Thronos-Signature: v1=<base64url without padding>
```

The signed string is exactly six newline-separated fields:

```text
timestamp
nonce
UPPERCASE_HTTP_METHOD
exact_path
canonical_query
lowercase_hex_sha256(request_body_bytes)
```

The signature is `base64url(HMAC-SHA256(secret_bytes, canonical_string_bytes))`.
The secret is encoded as UTF-8. JSON request bodies are UTF-8 bytes. For a GET
with no body, the body is the empty byte string and its digest is
`e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`.

Query encoding is deterministic RFC3986 encoding: sort by encoded parameter
name, then encoded value; encode spaces as `%20`, not `+`; encode comma as
`%2C`; join pairs with `&`. The path is not decoded or normalized after it is
selected for signing.

The backend binds the accepted `engine_id` and `key_id` as a pair. A key is
scoped to one environment, one engine, an expiry/revocation record and the
least-privilege scopes below:

```text
payout.jobs.read
payout.jobs.claim
payout.jobs.lease
payout.jobs.events
payout.observations.write
```

The engine has no reconciliation-approval scope and cannot approve its own
case. The backend rejects an unknown/revoked key, an engine/key mismatch, a
reused nonce, a bad body digest, a bad signature, a missing scope, or a
timestamp outside five minutes of server time.

### Retry rule

An idempotent retry keeps the same semantic `idempotency_key` or `event_id`,
but creates a new `X-Thronos-Nonce`, `X-Thronos-Request-Id` and signature. A
nonce is never reused. If the first response is lost, the backend returns the
same stored result for the same idempotency key/event ID. A retry with changed
terms is a conflict, not a new payout.

The complete deterministic vector is in
`docs/examples/earn-btc-payout-engine-v0.4.json` under `hmac_test_vector`.
Its test-only UTF-8 secret is represented only by its public hex vector; it is
not a production credential.

## 3. Canonical serialization and hashes

All JSON hashes and authorization signatures use `canonical-json/v1`:

1. Objects are recursively normalized and key-sorted by the UTF-8 bytes of
   their NFC-normalized keys.
2. Arrays preserve order.
3. Every string value is Unicode NFC.
4. JSON is UTF-8, compact, with separators `,` and `:` and no trailing data.
5. Numbers are finite integers only, emitted without a leading plus sign,
   leading zeroes, decimal point or exponent.
6. Booleans and null use the JSON literals `true`, `false` and `null`.
7. JSON parsers must reject duplicate object keys. A key collision after NFC
   normalization is also a duplicate and is rejected; last-write-wins parsing
   is not permitted. NaN, Infinity, fractional numbers and trailing bytes are
   rejected.

For a domain object `O`, the digest is:

```text
sha256:<lowercase hex SHA-256(
  UTF-8("thronos/<domain>/v1\n") || canonical-json-v1(O)
)>
```

`terms_hash` uses domain `terms` and exactly these fields: `cashout_id`,
`authorization_ref`, `destination_address`, `amount_sat`, `network`,
`expires_at`, and `required_confirmations`. `terms_hash` is immutable. A
changed destination, amount, network, expiry or authorization creates a new
cashout and authorization reference.

`reserve snapshot_hash` uses domain `reserve-snapshot` and exactly the
reserve attestation fields excluding `snapshot_hash` itself.

`evidence_hash` uses domain `evidence` and a typed evidence object. Binary
evidence inside that object is base64url without padding; it is not silently
converted to platform text.

`signed_tx_sha256` and `raw_tx_sha256` are different from JSON hashes. Their
input is the decoded Bitcoin transaction bytes represented by the submitted
even-length hexadecimal transaction string. The hexadecimal text itself is
not hashed. `0x` prefixes, whitespace and odd-length hex are rejected. The
stored value is `sha256:` plus lowercase hexadecimal output.

The examples contain reproducible hashes, including:

```text
raw bytes 02000000000100 -> sha256:d47f31f28a5aff252f8e3558e09f70bdfd5077852f38fe0d37ce16008ebf85df
raw bytes 01000000000100 -> sha256:66024bccec669852529f41d625710fe945bb23b4c082e4fa73e04643e9a454aa
```

### 3.1 Ed25519 execution-grant profile

The contract profile is `ed25519-exec-grant-v1` with algorithm `Ed25519`.
The backend signs a hash, not an arbitrary JSON serialization:

```text
grant_hash = sha256(
  UTF-8("thronos/exec-grant/v1\n") || canonical-json-v1(S)
)
signed_bytes = UTF-8("thronos/exec-grant-signature/v1\n") || ASCII(grant_hash)
grant_signature = base64url_no_padding(Ed25519.Sign(private_key, signed_bytes))
```

`S` contains exactly these fields and no others:

```text
authorization_ref, cashout_id, engine_id, expires_at, fence_token,
grant_id, grant_profile, issued_at, lease_expires_at, lease_id, network,
server_key_id, signature_algorithm, single_executor_id, terms_hash
```

`grant_hash` and `grant_signature` are derived fields and are explicitly
excluded from `S`. HTTP headers, request IDs, HMAC material and transport
metadata are also excluded. The fields bind the grant to the immutable
cashout authorization, configured network, engine, lease, fence and exactly
one executor. `expires_at` must be no later than `lease_expires_at`, and
`issued_at <= now <= expires_at` is required at execution time.

The trusted key record is an out-of-band backend configuration object:

```json
{
  "key_id": "earn-backend-regtest-ed25519-2026-01",
  "algorithm": "Ed25519",
  "public_key": "<raw 32-byte public key, base64url without padding>",
  "environment": "regtest",
  "not_before": "2026-01-01T00:00:00Z",
  "not_after": "2027-01-01T00:00:00Z",
  "status": "active"
}
```

`server_key_id` resolves only to a configured record for the same environment.
Unknown, malformed, revoked, retired or out-of-period keys are rejected.
Rotation publishes the new key before its `not_before` time, then retires the
old key only after all grants it issued have expired or have been explicitly
revoked. Revocation is durable and checked before signature acceptance; it is
not inferred from a missing database row.

Lease expiry and grant expiry are separate gates. A lease renewal returns a
new grant and a new `grant_id`; it never extends an old grant. A stale worker,
old fence or old executor fails closed even when the Ed25519 signature is
mathematically valid. The local execution journal must durably record
`cashout_id`, `grant_id`, fence, executor, transaction digest and outcome
before interacting with Bitcoin. Replaying the same grant and digest can
return the recorded result, but a different digest, fence or executor is a
conflict. Signature verification alone never authorizes a Bitcoin transaction.

### 3.2 Signed reconciliation receipts

Reconciliation uses a separate domain and profile so a grant signature cannot
be replayed as an approval:

```text
receipt_hash = sha256(
  UTF-8("thronos/reconciliation-receipt/v1\n") || canonical-json-v1(R)
)
signed_bytes = UTF-8("thronos/reconciliation-receipt-signature/v1\n") || ASCII(receipt_hash)
receipt_signature = base64url_no_padding(Ed25519.Sign(private_key, signed_bytes))
```

`R` contains exactly the receipt fields represented by the schema's
`ReconciliationReceiptSignedFields`: receipt/case/cashout/authorization IDs,
decision, policy ID, evidence and canonical-state hashes, signer counts,
approval/expiry timestamps, network, receipt profile, algorithm and server key ID.
`receipt_hash` and `receipt_signature` are excluded. The verifier requires an
active key for the same environment, `approved_at <= now <= expires_at`, and
`received_signers >= required_signers`. The required signer count comes from
the backend policy identified by `policy_id`; it cannot be lowered by an
operator request or by the local engine.

The exact fixture-only public key, canonical bytes, hashes and signatures for
both profiles are published in the example JSON under
`execution_grant_crypto_vector` and
`reconciliation_receipt_crypto_vector`. The vectors use a deterministic test
seed only; no production signing material is present.

## 4. API surface

Base path:

```text
/api/internal/v1/btc-payout-engine/v0.4
```

The normative request/response and event shapes are in the Draft 2020-12
schema. The reference examples are all schema-validated in CI.

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/jobs` | Poll authorized jobs; only configured network and allowed states |
| `POST` | `/jobs/{cashout_id}/claim` | Atomically claim a lease and advance the fencing token |
| `POST` | `/jobs/{cashout_id}/lease/renew` | Renew the current lease with the current fence |
| `GET` | `/jobs/{cashout_id}` | Durable job detail and audit cursor, including completed jobs |
| `POST` | `/jobs/{cashout_id}/events` | Lease-bound lifecycle event receipt |
| `POST` | `/jobs/{cashout_id}/observations` | Lease-free post-completion/reorg observation |
| `GET` | `/reconciliation/{case_id}/receipt` | Fetch the backend-approved reconciliation receipt |

The operator approval endpoint, if implemented by Earn, is separate from the
engine scope and is not callable by the engine credential. Required signer
counts are derived from backend `policy_id` and reserve/risk policy. An
operator request cannot set or lower `required_signers`.

## 5. Poll, claim, lease and fencing

Polling is bounded to 50 jobs. A claim request contains the engine ID, a
30–300 second lease and an idempotency key. A successful claim returns:

- immutable job terms;
- `lease_id`;
- monotonic `fence_token`;
- lease expiry;
- a backend-signed, short-lived `execution_grant` bound to cashout ID,
  authorization reference, terms hash, network, engine ID, fence and one
  `single_executor_id`.

The backend atomically increments the fence when ownership changes. Renewal
requires the current lease ID and fence. An expired lease cannot be renewed;
renewal produces a new short-lived execution grant. A grant cannot outlive
its lease, and neither a valid old grant nor an old lease can authorize work
after a fence transition.
The backend does not treat an empty queue, empty deposit table or zero balance
as reconciliation evidence.

An accepted event is retained by `event_id` and its immutable request digest.
Replaying the identical event after lease expiry or a fence change returns the
original receipt with `duplicate: true`; it cannot mutate the new lease or
grant execution. A new event from an old lease/fence is rejected with
`stale_fence_token`. A stale worker can never obtain a new grant.

## 6. Event-specific validation

The schema enforces the payload by `event_type`, not merely `payload: object`:

| Event | Required payload |
| --- | --- |
| `prepared` | unsigned transaction digest, input/output counts, signer policy |
| `signed` | decoded-bytes transaction digest, txid, signer key IDs and count |
| `broadcast` | txid, raw transaction digest, broadcast time, node acknowledgement |
| `confirming` | txid, confirmation count, height, canonical block hash, evidence digest |
| `failed` | code, retryability, time and reason |
| `reconciliation_required` | case, reason, evidence digests and required action |
| `cancelled` | cancellation time and reason |

Every accepted event returns a durable receipt containing `event_id`, whether
it was a duplicate, resulting job state, server event ID, audit hash and
current fence. The event endpoint never accepts a payload for a different
event type.

## 7. Broadcast authorization boundary

Server-side fencing alone cannot stop an obsolete process from broadcasting if
that process can reach Bitcoin Core. Therefore the local architecture must
enforce a second boundary:

1. Only a single restricted signer/executor process holds Bitcoin RPC and
   signing authority. The Earn web service, observer and worker processes do
   not hold it.
2. The signer accepts requests only over authenticated local IPC/loopback and
   verifies the backend execution grant, pinned backend signing key, network,
   cashout ID, terms hash, fence, expiry and exact transaction digest.
3. The signer persists a single-executor journal keyed by cashout ID and grant
   ID. A different fence, engine, tx digest or executor epoch fails closed.
4. The grant is one-time for a transaction digest. Repeating the same request
   may query the existing broadcast result; it cannot authorize a different
   transaction.
5. If the signer crashes after committing an attempt and before receiving the
   RPC response, it queries the local node for the exact txid/digest before
   retrying. Unknown outcome becomes `reconciliation_required`; no second
   transaction is signed.

The reference implementation in the tests simulates this signer boundary and
rejects an obsolete grant. It is not a production signer and is not enabled by
this PR.

## 8. Completion, reorgs and reconciliation

`completed` jobs remain queryable and observable for the retention period.
Completion requires the backend's required confirmation count and an
independent canonical block/evidence check. Completion does not delete the job
or stop reorg monitoring.

The observation endpoint exists specifically because an expired lease must not
prevent reporting a later reorg. It accepts a typed `reorg_detected` payload,
requires authenticated engine observation scope, and grants no execution
permission. A duplicate observation is idempotent. A valid reorg changes the
backend state to `reconciliation_required` while retaining the completed
record and audit history.

The engine may restore execution only after receiving a backend-approved
`ReconciliationReceipt`. It verifies:

- backend signature under a pinned backend verification key;
- receipt expiry and policy ID;
- exact case, cashout, authorization and evidence hashes;
- `required_signers` from backend policy and `received_signers >= required_signers`;
- canonical state hash and environment/network;
- monotonic receipt/audit reference.

Local-admin approval, a local flag, an empty table or a manually edited SQLite
row is never sufficient. Invalid, expired, mismatched or unsigned receipts
keep the engine frozen.

## 9. Independent Regtest verification

The isolated Regtest verifier obtains blockchain evidence through a local
Bitcoin Core RPC client on the same host or a private authenticated socket. It
does not expose RPC publicly. The verifier returns canonical block hash,
height, tx inclusion/confirmations, mempool status and reserve UTXO evidence
to the test/reference server through an injected interface or a private local
channel.

Reserve evidence is independently recomputed from confirmed UTXOs and the
configured reserve policy. The backend compares the engine evidence with its
own verifier result; agreement is required. A transaction ID alone is not
proof of payment.

The reference HTTP server binds to loopback, uses a dedicated in-memory
regtest state and dedicated HMAC credentials, and never opens a Bitcoin RPC
listener. Its client/server tests cover HMAC, poll, claim, renewal, event
replay, fencing, signer fail-closed behavior, timeout/retry, reorg observation
and backend-approved reconciliation.

## 10. Required flags and release gates

The following remain disabled in every environment covered by this PR:

```text
EARN_BTC_EXTERNAL_CASHOUT_ENABLED=0
EARN_BTC_AUTOMATIC_PAYOUT_ENABLED=0
BTC_DEPOSIT_DELIVERY_ENABLED=0
CREDIT_ENABLED=0
```

No merge or deployment is authorized by this contract. Mainnet activation
requires a separate signer/security review, reserve and reconciliation review,
compliance approval, independent regtest end-to-end evidence, rollback drill,
and explicit merge authorization. The local v0.3.3 payout engine and its
SQLite manifests remain frozen and are not migrated by this PR.
