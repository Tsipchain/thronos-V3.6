# Earn BTC durable Regtest checkpoint and lease authority v1

Status: fixture-only reference implementation. This document and the accompanying service are not a production signer, payout service, reserve oracle, or Bitcoin bridge.

The actual-UTC authorization contract is documented separately in [EARN_BTC_ACTUAL_CLOCK_AUTHORIZATION_V1_REGTEST.md](EARN_BTC_ACTUAL_CLOCK_AUTHORIZATION_V1_REGTEST.md). The deterministic clocks used by this historical durable-authority fixture remain test-only and are not an execution-time authorization source.

The authority is intentionally a separate process with a separate SQLite database from the Windows payout engine. It records a monotonic checkpoint and the immutable transaction/lease binding needed by the engine, but it never opens Bitcoin Core RPC, reads private keys, signs PSBTs, or broadcasts transactions.

## Safety boundary

The implementation is available only as an isolated Regtest contract fixture:

- `production_authority=false`, `fixture_only=true`, and `operator_override_allowed=false` are part of the authority response.
- The example uses the previously verified unsigned Regtest transaction digest; it does not contain a raw transaction or a private key.
- A valid authority signature is not execution permission. The payout engine must still enforce its local durable binding, lease, fence, single-executor and one-time state machine.
- No production endpoint, Railway service, deposit credit, payout, signing, or broadcast is added.

The production flags remain:

```text
EARN_BTC_EXTERNAL_CASHOUT_ENABLED=0
EARN_BTC_AUTOMATIC_PAYOUT_ENABLED=0
BTC_DEPOSIT_DELIVERY_ENABLED=0
CREDIT_ENABLED=0
```

## Persistent authority state

The SQLite database is created only with an explicit `--bootstrap`. If the file is missing, empty, has the wrong schema, or has a different authority id, startup fails closed. The service never silently recreates authority identity or sequence state.

The durable state contains:

| State | Meaning |
| --- | --- |
| `authority_id` | Persistent identity of this authority instance. |
| `epoch` | Authority/key-generation epoch. Key rotation increments it. |
| `checkpoint_sequence` | Strictly monotonic committed sequence. |
| `previous_checkpoint_hash` | Hash link to the immediately preceding committed checkpoint. |
| `checkpoint_hash` | Current hash-linked state. |
| `authority_key_id` | Current Ed25519 response key. |
| `authorizations` | Immutable transaction binding plus current lease/fence. |
| `requests` | Durable request-idempotency receipts, including lost-response recovery. |
| `auth_nonces` | Durable HMAC nonce replay protection. |

Every CAS uses `BEGIN IMMEDIATE`, checks the expected epoch, sequence and previous hash, commits the new state and response receipt atomically, and rolls back the complete transaction on failure.

## Bound authorization

The registered binding covers exactly:

```text
cashout_id
authorization_ref
terms_hash
prepared_grant_hash
prepared_tx_sha256
local_binding_sha256
utxo.txid / utxo.vout
current_fence
lease_id
engine_id
single_executor_id
grant_id
grant_expires_at
lease_expires_at
prepared_grant
```

The prepared grant is independently verified against the existing v0.4/v0.5.1.1 fixture verifier. It must be Regtest-only and must carry the same terms, digest, engine, executor, lease and fence.

The outer `grant_expires_at` and `lease_expires_at` fields are not trusted independently. Each must equal the corresponding value inside the signed prepared grant; shortening or extending either unsigned field is rejected. Expiry is inclusive at the boundary: equality with either expiry time is expired.

The same `request_id` and identical payload return the original response. The same cashout cannot be registered with a different digest or binding. Reauthorization is explicit (`mode=reauthorize`) and requires:

1. the prior grant id;
2. the exact same `cashout_id`, authorization reference, terms, prepared transaction digest, local binding, UTXO, engine and executor;
3. a strictly greater fence and a new lease/grant;
4. a new `reauthorization_ref`;
5. a currently valid, correctly signed grant.

Expired authorizations are not refreshed implicitly. Revoked authorizations cannot be renewed. A new prepared transaction digest is never accepted for an existing cashout.

## API contract

All authenticated endpoints use the following headers:

```text
X-Thronos-Client
X-Thronos-Timestamp       Unix seconds
X-Thronos-Nonce           fresh per request
X-Thronos-Request-Id      idempotency key
X-Thronos-Signature       v1=<unpadded base64url HMAC-SHA256>
```

The signed request object is canonical-json/v1:

```json
{
  "body_sha256":"<lowercase hex without sha256:>",
  "client_id":"<client>",
  "method":"GET",
  "nonce":"<nonce>",
  "path":"/v1/checkpoints/current",
  "query":[["challenge","example-checkpoint-challenge"]],
  "request_id":"<request id>",
  "timestamp":"1796137200"
}
```

The HMAC input is:

```text
thronos/durable-authority-request/v1\n || canonical_json_v1(request_object)
```

The fixture secret is UTF-8 bytes of `thronos-durable-authority-regtest-client-fixture-only`. It is test material only. Query parameters are parsed, sorted by key/value, and represented as a list of pairs. GET has an empty JSON object body (`{}`) for signing. Nonces are single-use; a timed-out request may be retried only with the same request id and a fresh nonce, and an already committed request returns its stored receipt.

### `GET /health`

Unauthenticated liveness only. It returns the authority contract and never indicates payout readiness.

### `GET /v1/checkpoints/current?challenge=<fresh challenge>`

Returns the current sequence and hash-linked state. The challenge must be 16–256 opaque characters and is included in the signed response. A response is valid for 120 seconds in the fixture.

### `POST /v1/authorizations/register`

Registers the immutable prepared transaction binding. The body is the `authorization_register_request` object in the schema. The server validates the grant, terms, digest, UTXO, lease and fence before persisting it.

### `POST /v1/checkpoints/cas`

The body is:

```json
{
  "expected_epoch": 1,
  "expected_sequence": 0,
  "expected_checkpoint_hash": "sha256:<current>",
  "checkpoint": { "...": "exact registered binding" },
  "challenge": "fresh-cas-challenge"
}
```

The operation succeeds only when all compare-and-swap values and all authorization fields still match. It advances the sequence by one and signs the new response. A stale local journal cannot move the authority backward.

### `GET /v1/leases/status/{cashout_id}?challenge=<fresh challenge>`

Returns the current `active`, `expired` or `revoked` status, bound to the cashout, terms, digest, executor, lease and fence. The status is signed using a separate lease-status domain. A revoked status is observable but cannot pass checkpoint CAS.

`active` requires the stored authorization status to be active and both the signed grant expiry and signed lease expiry to be strictly later than the authority clock. A revoked authorization remains `revoked` even after its grant or lease expires. A lost-response replay returns the original durable response only; it never refreshes its validity window or creates new execution permission.

## Canonical serialization and signature domains

The service reuses the established `canonical_json_v1` profile from the v0.4 fixture:

- UTF-8 output, no BOM;
- recursively NFC-normalize every string and object key;
- reject duplicate keys, including duplicates created by NFC normalization;
- sort object keys by UTF-8 byte order;
- compact separators `,` and `:`;
- preserve booleans, null and integers;
- allow only finite integer-valued numbers; reject fractional/non-finite floats and unsupported values;
- no implicit whitespace or trailing newline.

The domain-separated hashes and signatures are:

| Purpose | Hash input | Signature input |
| --- | --- | --- |
| Request authentication | `REQUEST_DOMAIN || canonical_json_v1(request_object)` | HMAC-SHA256 over that input |
| Bootstrap hash | `BOOTSTRAP_DOMAIN || canonical_json_v1({authority_id, epoch, schema_version})` | none |
| Binding hash helper | `BINDING_DOMAIN || canonical_json_v1(binding)` | none |
| Checkpoint hash | `CHECKPOINT_DOMAIN || canonical_json_v1(checkpoint_state)` | none |
| Checkpoint response | `CHECKPOINT_RESPONSE_DOMAIN || canonical_json_v1(response_without_response_hash_and_response_signature)` | `CHECKPOINT_SIGNATURE_DOMAIN || response_hash ASCII` |
| Lease status | `LEASE_STATUS_DOMAIN || canonical_json_v1(status_without_lease_status_hash_and_lease_status_signature)` | `LEASE_SIGNATURE_DOMAIN || lease_status_hash ASCII` |

All hashes are one SHA-256 and encoded as `sha256:` followed by 64 lowercase hexadecimal characters. The unsigned transaction digest is already fixed by the prior contract: SHA-256 of decoded unsigned transaction bytes, not UTF-8 hexadecimal text, TXID or complete PSBT. This authority stores and rebinds that digest; it does not recompute it because the reference service intentionally has no Bitcoin access.

Ed25519 signatures are 64 raw signature bytes encoded as unpadded base64url. Public keys are 32 raw Ed25519 bytes encoded as unpadded base64url. The fixture public key is:

```text
key_id: earn-regtest-checkpoint-authority-ed25519-2026-01
public_key: 2g65kMNhQ3Z6lZJCh6sBzGFayLVlfCov_4fj-Tzg1Vc
not_before: 2026-01-01T00:00:00Z
not_after: 2027-01-01T00:00:00Z
```

Unknown, inactive or out-of-validity keys are rejected. The direct fixture method `rotate_fixture_key()` inserts a new Regtest key, advances the epoch and leaves the old key active for an explicit overlap window. `revoke_key()` then removes that old key from the trust set. Real deployments require an external key ceremony and a separately secured trust-root update.

## Deterministic vectors

These values are generated by the committed fixture at `2026-12-01T15:00:00Z`:

| Vector | Value |
| --- | --- |
| bootstrap checkpoint hash | `sha256:5b27b13a6523ae343b0e12ee44e55658224ef03d73bd4ec347aa563111bc6ed1` |
| HMAC request vector | `v1=590UFdqnwCpAe9Bc6nlvaIDDdHrb2kCHAFOy0-rk_qI` |
| HMAC request id | `request-vector-0001` |
| HMAC nonce | `nonce-vector-0001` |
| HMAC timestamp | `1796137200` |
| CAS checkpoint hash | `sha256:dc10461606531735337a57af954b91a9b6071a87e63e5dd51ca2af1266d08781` |
| CAS response hash | `sha256:82b9897198de9f01b3ecb11e6a8aa9944f503a7bf6264bfdfb4c772869b47bc3` |
| CAS response signature | `_xDwozT68HQGwQ8KY95_Rn8rFrLVyeI0Khzp2dOGAaEZwjVmdz2wywYkjlyy4pO-GMH8rE9yUxLui07y1Yj9BQ` |

The complete schema-valid example, including the original prepared grant and the user-supplied unsigned Regtest transaction digest, is [earn-btc-durable-authority-v1-regtest.json](examples/earn-btc-durable-authority-v1-regtest.json). The machine-readable contract is [earn-btc-durable-authority-v1-regtest.json](schemas/earn-btc-durable-authority-v1-regtest.json).

## Bootstrap, recovery and availability

Bootstrap is a one-time operator action that creates the authority database and must be performed only after the path is backed up and verified. Normal restart omits `--bootstrap`; missing or damaged storage stops the process. Recovery restores a known-good authority database and verifies its SQLite integrity and external backup manifest before restart. Restoring an older payout-engine journal cannot lower the authority sequence or satisfy a CAS with an old hash.

If the authority is unavailable, the payout engine remains in `checkpoint_unavailable`/fail-closed state. It may keep read-only diagnostics and lease polling separate, but it must not sign, broadcast, or mark a cashout completed. There is no operator override.

An authority compromise is outside this fixture’s protection: an attacker who can replace its SQLite file and signing key can present a self-consistent alternate history. Production rollback protection therefore requires independent durable storage, restricted key custody, append-only audit evidence and an external checkpoint verifier. This fixture demonstrates the contract and failure modes; it is not that independent production authority.

## Local Windows launch

From PowerShell in the repository checkout:

```powershell
cd C:\thronos\thronos-V3.6
$env:EARN_BTC_EXTERNAL_CASHOUT_ENABLED='0'
$env:EARN_BTC_AUTOMATIC_PAYOUT_ENABLED='0'
$env:BTC_DEPOSIT_DELIVERY_ENABLED='0'
$env:CREDIT_ENABLED='0'
$db = 'C:\thronos\authority-fixture\authority.sqlite3'
New-Item -ItemType Directory -Force (Split-Path $db) | Out-Null
py -3 -m tests.fixtures.btc_durable_authority_v1 --db $db --host 127.0.0.1 --port 8787 --bootstrap --fixture-clock 2026-12-01T15:00:00Z
```

Run the bootstrap command only for a new, empty fixture database. For a normal restart use:

```powershell
py -3 -m tests.fixtures.btc_durable_authority_v1 --db C:\thronos\authority-fixture\authority.sqlite3 --host 127.0.0.1 --port 8787 --fixture-clock 2026-12-01T15:00:00Z
```

For the already initialized Windows authority database, stop the existing console with `Ctrl+C`, wait for the process to exit, and restart without `--bootstrap`:

```powershell
$authorityDb = 'C:\thronos\authority-fixture\authority.sqlite3'

# Run this in the authority's existing console first:
# Ctrl+C

py -3 -c "import sqlite3; c=sqlite3.connect(r'$authorityDb'); print(c.execute('PRAGMA integrity_check').fetchone()[0]); c.close()"
py -3 -m tests.fixtures.btc_durable_authority_v1 --db $authorityDb --host 127.0.0.1 --port 8787 --fixture-clock 2026-12-01T15:00:00Z
```

Do not delete the file, do not pass `--bootstrap`, and do not restore an older copy over the authority database. The restart must preserve epoch `1`, checkpoint sequence `0`, the registered cashout and fence `1`. A new checkpoint CAS remains blocked until the signed expiry and lease checks pass.

The service binds to loopback by default. Do not bind it to a public interface. The fixture client and tests use the in-process secret only; no Bitcoin RPC or ZMQ port is involved.

## Test command

```powershell
py -3 -m pytest tests/test_btc_durable_authority_v1.py -v
```

The CI job runs this suite together with the existing v0.4 and v0.5.1.1 payout contract suites. The feature remains draft-only and must not be deployed or merged as a production payout authority.
