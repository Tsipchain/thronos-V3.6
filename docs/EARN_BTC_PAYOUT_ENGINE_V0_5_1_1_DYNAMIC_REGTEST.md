# Thronos Earn BTC payout engine v0.5.1.1 dynamic Regtest fixture

Status: fixture-only reference flow in draft PR #998. It is not a payout
engine, not a reserve attestation, not a signer, and not deployable to
production.

Schema:
`https://thronoschain.org/schemas/earn-btc-payout-engine-v0.5.1.1-dynamic-regtest.json`

The fixture accepts operator-supplied Regtest evidence and derives fresh
evidence, reserve-snapshot, terms, lease-status, execution-grant and prepared
transaction authorization values. It never calls Bitcoin Core, signs a real
transaction, broadcasts a transaction, changes a wallet, or authorizes a
financial credit.

## 1. Verified fixture input

The committed example uses the supplied local reference input:

| Field | Value |
| --- | --- |
| network | `regtest` |
| genesis | `0f9188f13cb7b2c71f2a335e3a4fc328bf5beb436012afca590b1a11466e2206` |
| tip | height `125`, hash `3f88d9e7981bbd166489e3b405597f521e2493465b9f93c0d6d8207bbdf0139f` |
| confirmed reserve | `999599154` sat |
| reserve confirmations | `6` of required `6` |
| payout | `125000` sat |
| maximum fee buffer | `1000` sat |
| required reserve | `126000` sat |
| destination | `bcrt1qua30al0g4drzhensmavmfhqfcr08psppd7852r` |
| wallet label | `ThronosTestCustomer / EARN-V051` |
| source backup SHA-256 | `5bcc94eb73606343adb987a60a1d79c729d75d15ed7c904bdf562121b88af3ea` |

The destination is validated as a lowercase Regtest SegWit Bech32 address by
the reference code. It is a configurable input; the committed value is only
the verified customer fixture address. No private key, seed phrase or wallet
RPC credential is present in this repository.

The values generated from this input in the committed example are:

```text
evidence_hash:         sha256:10c79f905fc7aefe5bed66eb35a03aff01aef8c8fce783a5ece0fa1f02908207
reserve_snapshot_hash: sha256:7ec0180d2c28966786d6543b50c973357fbcb1a386cf672d90d384b99ef9dd9f
terms_hash:            sha256:7a8198c5473b2da8293b8e84be79d3467dd1be19ddab7ab6f38d790f4d57e045
```

These are derived values, not constants used by the verifier. Changing the
tip, reserve, destination, amount, authorization reference or source backup
changes the relevant hashes and signatures.

## 2. Evidence and reserve rules

The accepted input must contain the Regtest network, the configured genesis,
canonical tip, reserve amount, confirmation depth, fee buffer and validity
window. The fixture rejects missing fields, unsupported fields, wrong genesis,
invalid hashes, insufficient confirmations, expired evidence and reserve below
`amount_sat + max_fee_buffer_sat`.

`source_evidence_hash` and `source_snapshot_hash` are claims supplied by the
fixture operator. A claimed snapshot is accepted only when it equals the
freshly derived snapshot hash. A mismatch fails with
`BACKEND_RESERVE_SNAPSHOT_MISMATCH`.

The fixture deliberately emits:

```json
{
  "fixture_scope": "regtest-reference-only",
  "independent_verification": false,
  "production_eligible": false
}
```

Therefore caller-supplied evidence is never treated as independently verified
production reserve evidence. The source backup hash is provenance for the
fixture input; it is not proof of live chain state.

## 3. Authorization layers

There are three separate gates:

1. The existing v0.4 Ed25519 execution grant binds `cashout_id`,
   `authorization_ref`, `terms_hash`, `network`, `engine_id`, `fence_token`,
   `single_executor_id`, `lease_id` and expiry. The official v0.4 vectors are
   unchanged.
2. The fixture's separately domain-separated signed lease status binds the
   same terms, lease, fence, engine and executor. The authenticated lease
   endpoint analogue rejects unknown/replayed nonces, stale requests and bad
   HMAC signatures.
3. Before any future signer could act, the prepared transaction digest needs a
   second Ed25519 authorization with profile
   `ed25519-prepared-exec-grant-v1`. It binds `prepared_tx_sha256` to the same
   terms, lease, fence and single executor. A valid initial grant alone is
   never sufficient for a prepared transaction.

Signature validity is not execution permission. A future real engine must also
have durable single-executor state, a current lease, a current fence, an
unconsumed authorization and an independently verified reserve. This fixture
does not implement Bitcoin signing or broadcast.

## 4. Time, lease and replay semantics

Tests use `InjectedClock`; no wall-clock sleeps are required. The initial grant
expires no later than its lease. Renewal is allowed only before lease expiry
and returns a new grant ID and signature. It never extends the old grant.

An expired grant, expired lease, wrong executor, stale fence, changed terms,
wrong network or invalid signature fails closed. Authenticated lease-status
nonces are durable within the fixture instance and cannot be replayed.

The `MonotonicCheckpointAuthority` is an explicit contract analogue for a
future independent durable authority. It accepts a checkpoint only when its
sequence is strictly greater than the last accepted sequence. Equal or lower
sequences are rejected as `CHECKPOINT_ROLLBACK`. It is not a replacement for
the local engine's SQLite journal and cannot clear reconciliation on its own.

## 5. Cryptographic profile

Dynamic hashes use the existing `canonical-json/v1` implementation from the
v0.4 fixture. Each hash is:

```text
sha256(UTF-8(domain + "\\n") || canonical-json-v1(fields))
```

Domains are distinct for Regtest evidence, reserve snapshots, terms, lease
status and prepared execution grants. Ed25519 signatures sign the ASCII
`sha256:<64 lowercase hex>` hash with a second, profile-specific signature
domain. Signatures are unpadded base64url. The trusted key is the existing
fixture-only Regtest Ed25519 key identified by
`earn-backend-regtest-ed25519-2026-01`.

The key is test material only. No production key or secret is generated,
stored or transmitted by this fixture.

## 6. Local execution

From the repository root:

```bash
python -m pytest tests/test_btc_payout_engine_v0511_dynamic.py -q
python -m pytest \
  tests/test_btc_payout_engine_v04_contract.py \
  tests/test_btc_payout_engine_v04_integration.py \
  tests/test_btc_payout_engine_v0511_dynamic.py -q
python -m tests.fixtures.btc_payout_engine_v0511_dynamic \
  --destination bcrt1qua30al0g4drzhensmavmfhqfcr08psppd7852r \
  --amount-sat 125000
```

PowerShell:

```powershell
cd C:\thronos\thronos-V3.6
$env:THRONOS_REGTEST_DESTINATION_ADDRESS = 'bcrt1qua30al0g4drzhensmavmfhqfcr08psppd7852r'
py -3 -m pytest tests/test_btc_payout_engine_v0511_dynamic.py -q
py -3 -m tests.fixtures.btc_payout_engine_v0511_dynamic `
  --destination $env:THRONOS_REGTEST_DESTINATION_ADDRESS `
  --amount-sat 125000
Remove-Item Env:THRONOS_REGTEST_DESTINATION_ADDRESS
```

The CLI prints a JSON snapshot containing `fixture_only: true` and
`production_eligible: false`. It does not contact the local Bitcoin node.

## 7. Safety gates

Keep these values disabled in every environment while this fixture is used:

```text
EARN_BTC_EXTERNAL_CASHOUT_ENABLED=0
EARN_BTC_AUTOMATIC_PAYOUT_ENABLED=0
BTC_DEPOSIT_DELIVERY_ENABLED=0
CREDIT_ENABLED=0
```

The fixture is intentionally isolated from the v0.5.1.1 Windows execution
engine. PR #998 remains draft; no merge, Railway deployment, mainnet payout,
automatic credit or deposit delivery is part of this change.
