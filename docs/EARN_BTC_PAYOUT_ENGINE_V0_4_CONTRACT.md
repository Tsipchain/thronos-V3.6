# Thronos Earn BTC Payout Engine Integration Contract

Version: btc-payout-engine/v0.4
Status: contract-only, feature-flagged, not merged and not deployed
Owner boundary: Earn backend <-> local Thronos Payout Engine v0.4

This contract defines the outbound integration from the local payout engine to
the Earn backend. The local engine initiates every HTTPS request. The engine
does not expose an inbound HTTP endpoint, webhook listener, public RPC port, or
ZMQ port.

This contract does not authorize mainnet payouts. Production payout, deposit
delivery, automatic credits, and settlement flags remain disabled.

## 1. Environment separation

Regtest and production are separate trust domains.

| Property | Regtest | Production |
| --- | --- | --- |
| API base URL | THRONOS_EARN_REGTEST_BASE_URL | THRONOS_EARN_PRODUCTION_BASE_URL |
| Contract | btc-payout-engine/v0.4 | btc-payout-engine/v0.4 |
| Database | Dedicated regtest Earn database | Production Earn database |
| Engine credentials | Dedicated regtest key ID/secret/certificate | Separate production credentials |
| Reserve verifier | Regtest-only reserve verifier | Independently approved verifier |
| Bitcoin network | regtest | mainnet |
| Automatic payout | disabled | disabled |
| Deposit delivery/credits | disabled | disabled |

The engine must reject a job when job.network does not exactly match the
configured environment. Credentials must never be reused across environments.

Required local engine configuration names:

~~~text
THRONOS_PAYOUT_ENGINE_ID
THRONOS_PAYOUT_ENGINE_KEY_ID
THRONOS_PAYOUT_ENGINE_HMAC_SECRET
THRONOS_PAYOUT_ENGINE_BASE_URL
THRONOS_PAYOUT_ENGINE_NETWORK
THRONOS_PAYOUT_ENGINE_CA_BUNDLE
THRONOS_PAYOUT_ENGINE_CLIENT_CERT       # production mTLS, if enabled
THRONOS_PAYOUT_ENGINE_CLIENT_KEY        # production mTLS, local only
~~~

The client key above is transport authentication material only. It is not a
Bitcoin wallet key and must never be sent to the Earn backend. Bitcoin private
keys, wallet passphrases, seed phrases and raw signing secrets never cross this
API.

## 2. Authentication and request signing

All endpoints require HTTPS with TLS 1.3 or newer and normal certificate
validation. Certificate verification cannot be disabled.

Regtest requires HMAC authentication. Production additionally requires
mutual-TLS with a certificate bound to the engine ID. HMAC remains required
inside the mTLS channel.

Required headers:

~~~text
Accept: application/vnd.thronos.btc-payout-engine.v0.4+json
Content-Type: application/json
X-Thronos-Contract: btc-payout-engine/v0.4
X-Thronos-Engine-Id: <engine-id>
X-Thronos-Key-Id: <key-id>
X-Thronos-Timestamp: <UTC Unix seconds>
X-Thronos-Nonce: <unique random nonce>
X-Thronos-Request-Id: <unique request UUID>
X-Thronos-Signature: v1=<base64url HMAC-SHA256>
~~~

There is no token, signature or secret in a URL, query value, job payload,
Bitcoin transaction, log line or audit screenshot.

The signed canonical request is:

~~~text
timestamp + "\n" +
nonce + "\n" +
UPPERCASE_HTTP_METHOD + "\n" +
canonical_path + "\n" +
canonical_query + "\n" +
lowercase_hex_sha256(request_body_bytes)
~~~

The signature is:

~~~text
base64url(
  HMAC-SHA256(THRONOS_PAYOUT_ENGINE_HMAC_SECRET, canonical_request)
)
~~~

For a GET request, request_body_bytes is the empty byte string. Query
parameters are RFC3986-encoded, sorted by name and joined with '&'. The path
must be the exact path sent on the wire.

The backend rejects:

- timestamps outside a five-minute clock-skew window;
- a reused nonce for the same key ID;
- an unknown or revoked key ID;
- an engine ID/key ID mismatch;
- a bad signature or body hash;
- a missing required scope.

Scopes are separate and least-privilege:

~~~text
payout.jobs.read
payout.jobs.claim
payout.jobs.lease
payout.jobs.events
payout.reconciliation.submit
~~~

The engine credential does not receive reconciliation-approval scope. Approval
is restricted to an audited operator or restricted authorization service.

## 3. Base URL and versioned endpoints

All paths below are relative to:

~~~text
/api/internal/v1/btc-payout-engine/v0.4
~~~

### 3.1 Poll authorized jobs

~~~http
GET /jobs?state=approved,signing_pending,broadcast,confirming&limit=50&cursor=<cursor>
~~~

The response contains only jobs authorized for this engine's network and
scope. It never contains private keys, passphrases, seed phrases or raw
Bitcoin signing material.

The server orders jobs by created_at and cashout_id. limit is 1..50. The
cursor is opaque.

Example response:

~~~json
{
  "contract_version": "btc-payout-engine/v0.4",
  "jobs": [
    {
      "cashout_id": "ecb_regtest_01HXYZ",
      "authorization_ref": "auth_regtest_01HXYZ",
      "destination_address": "bcrt1qexampleaddress",
      "amount_sat": 125000,
      "network": "regtest",
      "expires_at": "2026-12-01T16:00:00Z",
      "required_confirmations": 6,
      "terms_hash": "sha256:4f3d...",
      "reserve_attestation": {
        "attestation_id": "reserve-regtest-0007",
        "snapshot_hash": "sha256:9c1a...",
        "network": "regtest",
        "confirmed_height": 120,
        "canonical_block_hash": "11aa...",
        "available_confirmed_sat": 5000000,
        "required_sat": 125000,
        "valid_until": "2026-12-01T15:55:00Z",
        "verifier_version": "pythia-reserve-v1"
      }
    }
  ],
  "next_cursor": null
}
~~~

The immutable payout terms are cashout_id, authorization_ref,
destination_address, amount_sat, network, expires_at, required_confirmations,
terms_hash and the reserve-attestation reference. A later response cannot
change these terms. A change requires a new authorization_ref and a new
cashout_id.

### 3.2 Claim a job with a lease and fencing token

~~~http
POST /jobs/{cashout_id}/claim
~~~

Request:

~~~json
{
  "engine_id": "payout-engine-regtest-01",
  "lease_seconds": 120,
  "idempotency_key": "claim-ecb_regtest_01HXYZ-v1"
}
~~~

The server atomically verifies state, expiry, network, authorization and
available lease. It returns one active lease. If the same idempotency key is
replayed, the exact prior response is returned.

Response:

~~~json
{
  "contract_version": "btc-payout-engine/v0.4",
  "cashout_id": "ecb_regtest_01HXYZ",
  "authorization_ref": "auth_regtest_01HXYZ",
  "lease_id": "lease_01J...",
  "fence_token": 17,
  "lease_expires_at": "2026-12-01T15:42:00Z",
  "terms_hash": "sha256:4f3d...",
  "job_state": "signing_pending"
}
~~~

Only one unexpired lease exists for a cashout. When a lease expires, a new
claim may receive a higher fence_token. Every subsequent event must carry the
current lease_id and fence_token. An old process is rejected with
409 stale_fence and cannot mutate state.

### 3.3 Renew a lease

~~~http
POST /jobs/{cashout_id}/lease/renew
~~~

Request:

~~~json
{
  "lease_id": "lease_01J...",
  "fence_token": 17,
  "lease_seconds": 120,
  "idempotency_key": "renew-lease_01J...-02"
}
~~~

Renewal is accepted only for the current lease and fence. It cannot extend a
lease beyond the backend maximum lease policy.

### 3.4 Submit execution and settlement evidence

~~~http
POST /jobs/{cashout_id}/events
~~~

Every event is engine-to-backend. The backend never calls an inbound engine
endpoint.

Common envelope:

~~~json
{
  "contract_version": "btc-payout-engine/v0.4",
  "event_id": "evt_01J...",
  "event_type": "signed",
  "cashout_id": "ecb_regtest_01HXYZ",
  "authorization_ref": "auth_regtest_01HXYZ",
  "lease_id": "lease_01J...",
  "fence_token": 17,
  "terms_hash": "sha256:4f3d...",
  "observed_at": "2026-12-01T15:41:12Z",
  "payload": {}
}
~~~

Supported event types:

- prepared: PSBT preparation committed locally; include psbt_sha256 and
  reserved UTXO references, never the private key.
- signed: local signing committed; include txid, signed_tx_sha256 and
  raw_tx_sha256. Do not send the raw transaction unless a later approved
  contract explicitly requires it.
- broadcast: the local node accepted the transaction; include txid,
  raw_tx_sha256, broadcast_at and a redacted node acknowledgement reference.
- confirming: include txid, canonical block height/hash, confirmation count
  and evidence timestamp.
- failed: include a stable error_code, retryable and safe_to_retry.
- reconciliation_required: include a reconciliation case and evidence hashes.
- cancelled: only when cancellation is authorized by the backend state machine.

The engine cannot submit completed directly. The backend marks completed only
after independently verifying the confirmation evidence and required
confirmation depth.

Broadcast example:

~~~json
{
  "contract_version": "btc-payout-engine/v0.4",
  "event_id": "evt_broadcast_01J...",
  "event_type": "broadcast",
  "cashout_id": "ecb_regtest_01HXYZ",
  "authorization_ref": "auth_regtest_01HXYZ",
  "lease_id": "lease_01J...",
  "fence_token": 17,
  "terms_hash": "sha256:4f3d...",
  "observed_at": "2026-12-01T15:41:20Z",
  "payload": {
    "txid": "22aa...",
    "raw_tx_sha256": "sha256:7b21...",
    "broadcast_at": "2026-12-01T15:41:20Z",
    "node_ack_ref": "regtest-node-ack-0001"
  }
}
~~~

Successful response:

~~~json
{
  "contract_version": "btc-payout-engine/v0.4",
  "event_id": "evt_broadcast_01J...",
  "accepted": true,
  "duplicate": false,
  "job_state": "confirming",
  "server_event_id": "sev_01J...",
  "audit_hash": "sha256:aa91..."
}
~~~

### 3.5 Confirmation and canonical chain evidence

The engine posts a confirming event using the same events endpoint:

~~~json
{
  "contract_version": "btc-payout-engine/v0.4",
  "event_id": "evt_confirm_01J...",
  "event_type": "confirming",
  "cashout_id": "ecb_regtest_01HXYZ",
  "authorization_ref": "auth_regtest_01HXYZ",
  "lease_id": "lease_01J...",
  "fence_token": 17,
  "terms_hash": "sha256:4f3d...",
  "observed_at": "2026-12-01T15:47:20Z",
  "payload": {
    "txid": "22aa...",
    "confirmations": 6,
    "block_height": 126,
    "block_hash": "00000000000000000000000000000000000000000000000000000000000000ab",
    "canonical": true,
    "chainwork": "0000000000000000000000000000000000000000000000000000000000000100",
    "evidence_hash": "sha256:dd02"
  }
}
~~~

The backend independently verifies txid, destination, amount, canonical block
hash, chain, confirmations and reserve evidence before completing settlement.
The engine's observation alone never credits the Earn ledger.

### 3.6 Reorg and reconciliation-required callback

~~~http
POST /jobs/{cashout_id}/events
~~~

Reorg example:

~~~json
{
  "contract_version": "btc-payout-engine/v0.4",
  "event_id": "evt_reorg_01J...",
  "event_type": "reconciliation_required",
  "cashout_id": "ecb_regtest_01HXYZ",
  "authorization_ref": "auth_regtest_01HXYZ",
  "lease_id": "lease_01J...",
  "fence_token": 17,
  "terms_hash": "sha256:4f3d...",
  "observed_at": "2026-12-01T15:48:00Z",
  "payload": {
    "case_id": "rec_01J...",
    "reason": "reorg",
    "txid": "22aa...",
    "old_block_hash": "0000old",
    "canonical_block_hash": "0000new",
    "old_block_height": 126,
    "canonical_block_height": 126,
    "reorg_depth": 1,
    "evidence_hashes": [
      "sha256:old-evidence",
      "sha256:new-evidence"
    ],
    "required_action": "freeze_and_review"
  }
}
~~~

The backend moves the job to reconciliation_required and freezes balance
release, completion and retryable payout actions.

### 3.7 Read current state after recovery

~~~http
GET /jobs/{cashout_id}
~~~

This endpoint is mandatory after a timeout, process restart, backend restart,
lease loss or uncertain broadcast. The response includes job_state, current
fence_token, current lease status, terms_hash, last accepted event_id and the
append-only audit cursor.

A client must not guess whether a broadcast happened from a timeout. It must
query current state or submit reconciliation_required evidence.

### 3.8 Explicit audited reconciliation approval

Engine credentials may submit a case but cannot approve it.

The restricted operator service uses a separate authenticated principal:

~~~http
POST /api/internal/v1/btc-payout-ops/v0.4/reconciliation/{case_id}/approve
~~~

Request:

~~~json
{
  "case_id": "rec_01J...",
  "decision": "resume",
  "approval_ref": "operator-approval-20261201-0001",
  "approved_by": "operator-role-id",
  "approved_at": "2026-12-01T16:05:00Z",
  "evidence_hash": "sha256:review-package",
  "reason": "Canonical chain and reserve evidence reconciled",
  "required_signers": 2
}
~~~

Allowed decisions are resume, cancel, freeze and release_reservation. The
backend validates the operator role, writes an append-only audit event and
requires the correct number of signers. An empty deposits table, an expired
lease or a local engine assertion is never sufficient approval.

## 4. Idempotency, fencing and state transitions

Each semantic operation has a stable idempotency key:

- claim and lease renewal: request idempotency_key;
- every event: event_id;
- reconciliation approval: approval_ref.

Replaying the same key with the same canonical payload returns the original
receipt. Replaying a key with a different payload returns 409
idempotency_conflict. The backend persists the request hash and receipt.

The backend state machine is:

~~~text
approved
  -> signing_pending
  -> broadcast
  -> confirming
  -> completed

approved/signing_pending/broadcast/confirming
  -> failed
  -> reconciliation_required
  -> cancelled
~~~

A stale fence, terms_hash mismatch, network mismatch, expired authorization,
duplicate TXID for another cashout, reserve mismatch or canonical-chain
conflict is fail-closed and produces reconciliation_required where appropriate.

The local engine persists a journal before each irreversible step:

1. claim and lease;
2. UTXO reservation;
3. PSBT preparation;
4. signing commit;
5. broadcast attempt;
6. broadcast acknowledgement;
7. confirmation evidence.

No step is repeated with a new event ID until the prior event is resolved.

## 5. Recovery rules

- API timeout: retry the exact request with the same event_id or
  idempotency_key and the same body; then GET the job.
- Process termination after sign commit: restore the local journal, submit the
  same signed event, and never sign again for the same cashout/terms_hash.
- Crash before broadcast RPC: restore reservation and either broadcast the
  same signed transaction under a valid lease or submit reconciliation_required
  if authorization has expired.
- Crash after node acceptance before acknowledgement: query the local node by
  txid and submit the same broadcast event; never create a second transaction.
- Backend restart: poll GET /jobs and GET /jobs/{cashout_id}; durable backend
  state and event receipts determine the next action.
- Lease expiry: stop irreversible actions, reclaim only through claim, and use
  the new fence token. Old callbacks must fail with stale_fence.
- Reorg or observer gap: freeze and submit reconciliation_required. Do not
  release the reservation or mark completed locally.

## 6. Independent verification requirements

Before signing, the engine verifies independently:

- the job terms_hash and authorization_ref;
- network and destination address;
- amount_sat and expiry;
- reserve attestation validity, network, canonical block hash and required
  reserve;
- local UTXO reservation and no conflicting local job.

Before settlement, the backend independently verifies:

- the broadcast TXID and exact raw_tx_sha256;
- destination and amount in the canonical transaction;
- canonical block hash and confirmation depth;
- reorg status and observer gap status;
- reserve evidence and audit chain;
- uniqueness of cashout_id, authorization_ref and TXID.

Neither side treats the other side's assertion as the sole source of truth.

## 7. HTTP status and error contract

- 200: accepted or idempotent replay with the same payload.
- 400: malformed request.
- 401: missing, expired or invalid HMAC/mTLS authentication.
- 403: valid identity without the required scope.
- 404: unknown cashout/job.
- 409: stale fence, lease conflict, terms mismatch, duplicate TXID or
  idempotency conflict.
- 410: authorization or job expired.
- 422: valid JSON with invalid contract semantics.
- 429: rate limit; retry with backoff and the same idempotency key.
- 503: backend or verifier unavailable; do not assume execution state.

Error response:

~~~json
{
  "contract_version": "btc-payout-engine/v0.4",
  "error": {
    "code": "stale_fence",
    "message": "The lease fence is no longer current",
    "retryable": false,
    "request_id": "req_01J...",
    "audit_ref": "audit_01J..."
  }
}
~~~

## 8. Release gate

This contract may be implemented and tested in regtest, but it does not
authorize merge, Railway deployment, mainnet signing, mainnet broadcast,
automatic payout or deposit credit.

Required before a future enablement:

- v0.4 client/server contract tests pass in isolated regtest;
- separate regtest credentials, database and reserve verifier are used;
- crash/reorg/restart evidence matches the same cashout_id and TXID;
- operator reconciliation approval is durable and audited;
- independent reserve and canonical-chain verification passes;
- production flags remain disabled until explicit authorization.

~~~text
EARN_BTC_EXTERNAL_CASHOUT_ENABLED=0
EARN_BTC_AUTOMATIC_PAYOUT_ENABLED=0
BTC_DEPOSIT_DELIVERY_ENABLED=0
CREDIT_ENABLED=0
~~~
