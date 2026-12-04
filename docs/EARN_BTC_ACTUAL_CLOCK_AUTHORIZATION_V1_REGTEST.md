# Earn BTC actual-clock Regtest authorization v1

Status: fixture-only reference contract. This is the next authorization layer for the independent Linux signer; it is not a payout engine, signer, reserve oracle, bridge, Railway endpoint or production checkpoint authority.

The contract uses the real UTC clock by default. It does not accept a historical fixture clock from its command-line entry point. The deterministic clock exists only as an explicit dependency in unit tests and for the published vectors. The historical v0.4/v0.5.1.1 and durable-authority fixtures remain available unchanged for compatibility tests.

## Safety boundary

The module does not open Bitcoin Core RPC, read private keys, sign a PSBT, broadcast a transaction or settle a cashout. A valid Ed25519 grant is necessary but never sufficient for execution. A future payout engine must independently enforce its durable lease, fence, single-executor, one-time state and checkpoint rules.

All financial flags remain disabled:

```text
EARN_BTC_EXTERNAL_CASHOUT_ENABLED=0
EARN_BTC_AUTOMATIC_PAYOUT_ENABLED=0
BTC_DEPOSIT_DELIVERY_ENABLED=0
CREDIT_ENABLED=0
```

## Contract identity

| Field | Value |
| --- | --- |
| Profile | `earn-btc-actual-clock-authorization-v1-regtest` |
| Network | `regtest` only |
| Authority | `earn-regtest-actual-clock-authorization-v1` |
| Fixture scope | `fixture_only=true`, `production_authority=false` |
| Clock | `RealUtcClock` in the CLI; test injection only in tests |
| Schema | `docs/schemas/earn-btc-actual-clock-authorization-v1-regtest.json` |
| Bundle example | `docs/examples/earn-btc-actual-clock-authorization-v1-regtest.json` |
| Cross-language vectors | `docs/examples/earn-btc-actual-clock-authorization-v1-vectors.json` |

## Signed grants

The contract deliberately reuses the established cryptographic profiles so the independent Linux signer can verify the grants without a second incompatible signature implementation:

| Grant | Profile | Signed fields | Excluded fields |
| --- | --- | --- | --- |
| Initial | `ed25519-exec-grant-v1` | `authorization_ref`, `cashout_id`, `engine_id`, `expires_at`, `fence_token`, `grant_id`, `grant_profile`, `issued_at`, `lease_expires_at`, `lease_id`, `network`, `server_key_id`, `signature_algorithm`, `single_executor_id`, `terms_hash` | `grant_hash`, `grant_signature` |
| Prepared | `ed25519-prepared-exec-grant-v1` | The initial fields plus `prepared_tx_sha256` | `prepared_grant_hash`, `prepared_grant_signature` |

For each grant:

```text
grant_hash = SHA256("thronos/exec-grant/v1\n" || canonical_json_v1(signed_fields))
grant_signature = Ed25519.sign(fixture_private_key,
    "thronos/exec-grant-signature/v1\n" || ASCII(grant_hash))
```

The prepared profile uses the established prepared-grant domains from the v0.5.1.1 fixture. This is intentional compatibility, not a production key or a new signer. Signatures are 64 raw Ed25519 bytes encoded as unpadded base64url. The trusted public key in the vector is 32 raw Ed25519 bytes encoded as unpadded base64url:

```text
key_id:     earn-backend-regtest-ed25519-2026-01
public_key: A6EHv_POEL4dcN0Y50vAmWfk1jCbpQ1fHdyGZBJVMbg
environment: regtest
validity:   2026-01-01T00:00:00Z <= now <= 2027-01-01T00:00:00Z
```

Unknown, revoked, inactive, wrong-environment or out-of-validity keys are rejected. The fixture key is not a production signing key.

## Canonicalization and digest rules

`canonical_json_v1` is the existing v0.4 profile:

- recursively NFC-normalize every string and object key;
- reject duplicate keys, including duplicates produced by NFC normalization;
- sort object keys by UTF-8 byte order;
- encode UTF-8 with no BOM, no whitespace and no trailing newline;
- preserve booleans, null and integers;
- accept only finite integer-valued numeric inputs;
- use compact separators `,` and `:`.

All domain-separated hashes are one SHA-256 and are rendered as `sha256:` followed by 64 lowercase hexadecimal characters.

`prepared_tx_sha256` means exactly one SHA-256 over the decoded unsigned transaction bytes. It is not the TXID, not SHA-256 of UTF-8 hexadecimal text, and not a digest of the complete PSBT. This reference service stores and rebinds the digest; it cannot recompute it because it has no Bitcoin access.

The immutable authorization binding includes:

```text
cashout_id, authorization_ref, destination_address, amount_sat, terms_hash,
prepared_tx_sha256, utxo, engine_id, single_executor_id, current_fence,
lease_id, grant_expires_at, lease_expires_at, initial_grant_hash,
prepared_grant_hash, reserve_evidence_hash, reserve_snapshot_hash
```

The binding is domain-separated with `thronos/earn-btc-actual-binding/v1\n`. An outer field may not extend or replace a signed grant field: both expiry values, identifiers, network, engine, executor, fence, lease and terms must match the signed grants exactly.

## Time, lease and fence semantics

At authorization verification time all of the following must hold:

```text
issued_at <= current_utc
current_utc < expires_at
current_utc < lease_expires_at
expires_at <= lease_expires_at
```

Equality at either expiry boundary is expired. A grant that expires before its lease is valid only until the grant expires. A lease that expires first is also expired. A stale fence, wrong executor, wrong engine, changed terms, changed digest or changed lease is rejected. Renewal is not implicit; a future production protocol must issue a new signed authorization with a strictly greater fence and an independently persisted lease decision. This fixture does not authorize replacement of an existing immutable transaction digest.

Replay is durable by `request_id`. Identical registration replay returns the original receipt. A reused request id with a different payload is rejected. A previously registered cashout cannot be bound to another digest. Revocation is durable and wins over expiry in status reporting. A lost response can be replayed, but it never refreshes a grant, lease or execution permission.

Checkpoint-CAS callers must give each independent attempt a distinct request ID. Replaying a successful CAS with the same request ID and payload intentionally returns the cached success without advancing the checkpoint again; this response must not be counted as a second concurrent winner. Concurrency tests synchronize workers and use explicit unique IDs.

## Reserve evidence and fee coverage

The evidence object is explicit and Regtest-only. It requires:

```text
confirmed_reserve_sat >= payout_sat + max_fee_buffer_sat
required_sat == payout_sat + max_fee_buffer_sat
observed_at <= current_utc < valid_until
fixture_only == true
independent_verification == false
```

The tip hash, height, reserve values, fee buffer, validity window and their domain-separated snapshot/evidence hashes are bound into the terms and authorization binding. Caller-supplied evidence is test input, not independently verified production reserve evidence. The reference contract therefore cannot authorize mainnet or real cashout.

## Durable fixture journal

`ActualClockAuthorizationStore` is an isolated SQLite replay/immutability journal. It uses WAL, `synchronous=FULL`, foreign keys and `BEGIN IMMEDIATE` for registration and checkpoint CAS. Missing storage fails closed unless `bootstrap=True` is explicitly supplied. It never silently recreates authority identity or resets a sequence.

The journal covers restart persistence, duplicate request replay, revocation, immutable digest conflicts, stale authorization, stale CAS preconditions, concurrent independent process CAS and restored-old-journal rejection. It is not an independent production checkpoint authority: compromise or restoration of its SQLite file together with fixture signing material defeats rollback protection. Production requires separately secured durable storage, key custody, audit evidence and an independent authority.

## Cross-language verification vector

The vector file contains the exact signed field objects, canonical UTF-8 bytes represented as lowercase hex, grant hashes, signatures and public key. An independent Linux signer should:

1. parse the JSON with duplicate-key rejection;
2. NFC-normalize and canonicalize the signed field object;
3. compare the resulting bytes with the published `*_canonical_json_hex` value;
4. calculate the domain-separated hash;
5. verify the unpadded base64url Ed25519 signature with the published public key;
6. separately enforce the UTC time, network, fence, lease, executor, reserve and immutable-digest checks.

The published initial grant hash is:

```text
sha256:9d734b7813b0a13b5d124813c0353db73267b8d879fda6964dafa5022e55d96e
```

The published prepared grant hash is:

```text
sha256:652f95929eb98c488650fd19c4e666220f07b58f210be58c23868f8828a03639
```

The independent signer must use only the public key. No private key, seed phrase or signer credential is transferred to this repository or to an AI agent.

## Local integration instructions

Run the contract tests with every financial flag disabled:

```bash
cd /path/to/thronos-V3.6
export EARN_BTC_EXTERNAL_CASHOUT_ENABLED=0
export EARN_BTC_AUTOMATIC_PAYOUT_ENABLED=0
export BTC_DEPOSIT_DELIVERY_ENABLED=0
export CREDIT_ENABLED=0
python -m pytest tests/test_btc_actual_clock_authorization_v1.py -v
python -m pytest tests/test_btc_durable_authority_v1.py tests/test_btc_actual_clock_authorization_v1.py -v
```

For a new isolated reference journal, bootstrap once. The command uses real UTC and has no historical-clock option:

```bash
python -m tests.fixtures.btc_actual_clock_authorization_v1 \
  --db /tmp/thronos-earn-actual-clock-regtest.sqlite3 \
  --bootstrap
```

For a normal restart, omit `--bootstrap`. If the file is missing or damaged, startup fails closed; do not delete it or recreate it automatically.

PowerShell equivalent, without touching the existing Windows durable-authority database:

```powershell
cd C:\thronos\thronos-V3.6
$env:EARN_BTC_EXTERNAL_CASHOUT_ENABLED='0'
$env:EARN_BTC_AUTOMATIC_PAYOUT_ENABLED='0'
$env:BTC_DEPOSIT_DELIVERY_ENABLED='0'
$env:CREDIT_ENABLED='0'
$actualDb = 'C:\thronos\authority-fixture\actual-clock-regtest.sqlite3'
New-Item -ItemType Directory -Force (Split-Path $actualDb) | Out-Null
py -3 -m tests.fixtures.btc_actual_clock_authorization_v1 --db $actualDb --bootstrap
py -3 -m tests.fixtures.btc_actual_clock_authorization_v1 --db $actualDb
py -3 -m pytest tests/test_btc_actual_clock_authorization_v1.py -v
```

The first PowerShell invocation is only for a new isolated file. The second demonstrates a restart and must be run without `--bootstrap` after the first command has completed. It is separate from `C:\thronos\authority-fixture\authority.sqlite3` and does not alter the Windows or Debian services.

## What remains deliberately blocked

This contract does not provide production reserve verification, independent rollback protection, PSBT signing, Bitcoin broadcast, automatic payout, deposit delivery, wallet movement or settlement. A second authorization is required for any future prepared-transaction execution protocol if the transaction digest or execution context changes; the current fixture rejects such changes. A future signer must also obtain an independently authenticated lease/checkpoint decision immediately before any write-capable operation. Until those controls exist, execution remains fail-closed.
