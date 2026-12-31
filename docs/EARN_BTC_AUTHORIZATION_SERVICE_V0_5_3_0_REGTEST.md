# Earn BTC authorization service v0.5.3.0 — Regtest reference

Status: fixture-only reference service for PR #998. It is not a payout engine, signer, reserve oracle, settlement service, Railway service or production authority.

The executable service is intentionally narrow:

- binds only to `127.0.0.1`;
- uses `RealUtcClock`;
- stores state in a separate SQLite database and a sidecar rollback anchor;
- issues/retrieves Regtest authorization bundles;
- returns signed, challenge-bound lease and checkpoint responses;
- never forwards arbitrary Bitcoin RPC;
- never opens Bitcoin RPC/ZMQ, signs, broadcasts, settles or credits funds.

All financial flags stay disabled:

```text
EARN_BTC_EXTERNAL_CASHOUT_ENABLED=0
EARN_BTC_AUTOMATIC_PAYOUT_ENABLED=0
BTC_DEPOSIT_DELIVERY_ENABLED=0
CREDIT_ENABLED=0
```

## Versioned UTXO binding

Historical v1 authorization fixtures remain unchanged. Their binding contract predates explicit UTXO binding.

v0.5.3.0 uses:

- `authorization_binding_version=2`;
- `terms_hash` domain `thronos/earn-btc-terms/v2\\n`;
- `binding_hash` domain `thronos/earn-btc-authorization-binding/v2\\n`;
- an exact `utxo={txid,vout}` in both the terms and immutable binding;
- the exact unsigned transaction digest `prepared_tx_sha256`.

`prepared_tx_sha256` is one SHA-256 over decoded unsigned transaction bytes. It is not a TXID, not SHA-256 of UTF-8 hexadecimal text, and not a complete PSBT digest.

Changing the UTXO, transaction digest, payout terms, reserve evidence, fee buffer, destination, lease, fence, engine or executor for an existing `cashout_id` returns `IMMUTABLE_BINDING_CONFLICT`. A new authorization is not an implicit renewal.

## Endpoint contract

The complete Draft 2020-12 endpoint schema is:

`docs/schemas/earn-btc-authorization-service-v0.5.3.0-http.json`

The bundle schema is:

`docs/schemas/earn-btc-authorization-service-v0.5.3.0-regtest.json`

| Method | Path | Auth | Challenge | Effect |
| --- | --- | --- | --- | --- |
| GET | `/health` | no | no | read-only capability/status |
| GET | `/v0.5.3/regtest/contract` | HMAC | no | read-only contract and checkpoint metadata |
| POST | `/v0.5.3/regtest/authorizations` | HMAC | no | idempotent initial/prepared grant issuance |
| GET | `/v0.5.3/regtest/authorizations/{cashout_id}` | HMAC | no | retrieve immutable bundle |
| GET | `/v0.5.3/regtest/authorizations/{cashout_id}/lease` | HMAC | yes | signed current lease status |
| POST | `/v0.5.3/regtest/authorizations/{cashout_id}/revoke` | HMAC | no | durable revocation |
| GET | `/v0.5.3/regtest/checkpoint` | HMAC | yes | signed current checkpoint |
| POST | `/v0.5.3/regtest/checkpoint/cas` | HMAC | yes | authenticated compare-and-swap checkpoint |

Any `/rpc` path is rejected. There is no generic proxy or pass-through route.

### Authentication

Required headers on every authenticated request:

```text
X-Thronos-Auth-Key-Id
X-Thronos-Timestamp       Unix seconds
X-Thronos-Nonce            fresh, single-use value
X-Thronos-Signature        unpadded base64url HMAC-SHA256
X-Thronos-Challenge        required only for signed lease/checkpoint endpoints
```

The HMAC key is a fixture client secret, supplied to the process as base64. The signed message is:

```text
thronos/earn-btc-live-http-auth/v1\\n
METHOD\\n
canonical_path\\n
canonical_query\\n
sha256_hex(raw_body)\\n
timestamp\\n
nonce\\n
key_id\\n
challenge
```

The query is parsed as UTF-8 form query data, sorted by key/value, and encoded with RFC3986-safe `-._~`. An empty GET body is hashed as SHA-256 of zero bytes. Nonces and timestamp windows are enforced durably by SQLite. A challenge is separately consumed durably and is also included in the HMAC message.

### Signed response

Lease and checkpoint responses use:

```text
response_hash =
  SHA256("thronos/earn-btc-live-response/v1\\n" ||
         canonical_json_v1(response_without_hash_and_signature))

signature =
  Ed25519.sign(server_private_key,
    "thronos/earn-btc-live-response-signature/v1\\n" ||
    ASCII(response_hash))
```

The response contains the challenge, response type, issued/expiry times, authority/binding/fence data, `server_key_id`, `response_hash` and unpadded base64url `response_signature`. Equality with `expires_at` is expired.

The published cross-language vector is:

`docs/examples/earn-btc-authorization-service-v0.5.3.0-vectors.json`

It contains the exact canonical UTF-8 bytes as lowercase hexadecimal, binding hash, signed lease response hash/signature and trusted public key. The only trusted key in this fixture is:

```text
key_id:     earn-backend-regtest-ed25519-2026-01
public_key: A6EHv_POEL4dcN0Y50vAmWfk1jCbpQ1fHdyGZBJVMbg
```

No private key is exported.

## Reserve evidence

Evidence is caller-supplied test input and is never treated as independently verified production reserve evidence. It must prove, structurally:

```text
confirmed_reserve_sat >= payout_sat + max_fee_buffer_sat
required_sat == payout_sat + max_fee_buffer_sat
observed_at <= current_utc < valid_until
network == regtest
fixture_only == true
independent_verification == false
```

The evidence hash, reserve snapshot hash, tip height/hash, payout and fee limit are included in v2 terms and binding hashes.

## Durable behavior

The store uses WAL, `synchronous=FULL`, foreign keys and `BEGIN IMMEDIATE` around issuance, revocation and checkpoint CAS.

- Missing database requires explicit `--bootstrap`; runtime never silently recreates authority state.
- Request IDs are durable and idempotent; reuse with different payloads is rejected.
- Revocation wins over expiry in status.
- Expired grant or expired lease returns `expired`; equality at either boundary is expired.
- Checkpoint CAS requires the current sequence/hash, registered immutable binding and current fence.
- The challenge for checkpoint CAS is consumed before the state-changing CAS, so a replayed challenge cannot advance the checkpoint.
- The sidecar `.anchor.json` rejects restoration of an older SQLite checkpoint.
- The anchor is only fixture rollback evidence. If an attacker restores both SQLite and the anchor, or compromises the fixture signing key, this is not production rollback protection.

A valid signature is never execution permission. There is no signer integration and no write-capable Bitcoin operation.

## Local startup

### Linux/macOS

Use a fresh isolated fixture directory. Do not reuse a production or Windows authority database.

```bash
cd /path/to/thronos-V3.6
export EARN_BTC_EXTERNAL_CASHOUT_ENABLED=0
export EARN_BTC_AUTOMATIC_PAYOUT_ENABLED=0
export BTC_DEPOSIT_DELIVERY_ENABLED=0
export CREDIT_ENABLED=0
export THRONOS_EARN_REGTEST_AUTH_KEY_ID=regtest-client-v0530
export THRONOS_EARN_REGTEST_AUTH_SECRET_B64='<base64-of-at-least-32-random-bytes>'
mkdir -p /tmp/thronos-earn-v0530
python -m tests.fixtures.btc_authorization_service_v053 \
  --db /tmp/thronos-earn-v0530/authorization.sqlite3 \
  --bootstrap \
  --host 127.0.0.1 \
  --port 8793
```

For a restart, stop the process and run the same command without `--bootstrap`. A missing database or missing anchor fails closed.

### Windows PowerShell

```powershell
Set-Location C:\thronos\thronos-V3.6
$env:EARN_BTC_EXTERNAL_CASHOUT_ENABLED='0'
$env:EARN_BTC_AUTOMATIC_PAYOUT_ENABLED='0'
$env:BTC_DEPOSIT_DELIVERY_ENABLED='0'
$env:CREDIT_ENABLED='0'
$env:THRONOS_EARN_REGTEST_AUTH_KEY_ID='regtest-client-v0530'
$secret = [Convert]::ToBase64String((1..32 | ForEach-Object { [byte](Get-Random -Minimum 0 -Maximum 256) }))
$env:THRONOS_EARN_REGTEST_AUTH_SECRET_B64=$secret
$db = 'C:\thronos\authorization-fixture-v0530\authorization.sqlite3'
New-Item -ItemType Directory -Force (Split-Path $db) | Out-Null
py -3 -m tests.fixtures.btc_authorization_service_v053 \
  --db $db --bootstrap --host 127.0.0.1 --port 8793
```

For a normal restart, omit `--bootstrap`. Preserve the database and sidecar anchor; do not delete them to clear an error.

Run the service and contract tests with:

```text
python -m pytest tests/test_btc_authorization_service_v053.py -v
```

The test suite injects a deterministic clock only inside tests. The executable service always constructs `RealUtcClock`.

## Explicit non-goals

This PR does not:

- connect to Bitcoin Core or expose RPC/ZMQ;
- sign or broadcast Bitcoin transactions;
- move balances, settle payouts, issue credits or deliver deposits;
- deploy to Railway or alter Windows/Debian services;
- enable any production financial flag.
