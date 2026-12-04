# Wallet V1 P0-B Authorization Hardening

Status: draft review only. No merge, deployment, balance mutation, mainnet
signing, private-key export, or financial-feature activation is permitted by
this change.

## Scope and dependency line

This work starts from the reviewed head of P0-A PR #999:
`de8ca3294c280fef0ebd2bac8423f261a343c7d7`.

The review line remains separate:

| Work | Relationship |
| --- | --- |
| Core PR #997 | BTC observer/node-agent recovery; separate review line |
| Earn PR #998 | BTC cashout/payout contract; separate development line |
| P0-A PR #999 | Canonical BTC pledge credit hardening; current parent, targets #998 |
| P0-B | Wallet V1 authorization hardening; separate draft branch, no merge |

The P0-B branch must be rebased or merged only by an explicit reviewer after
the parent dependency is accepted. It does not rewrite Wallet V1 identity,
ledger, pledge economics, cross-chain balances, or the Earn accounting model.

## Authorization contract

### Repair and administrative authorization

`WALLET_V1_REPAIR_TOKEN` is required for repair, re-key approval and other
privileged repair operations. The following states are fail-closed:

* missing or whitespace-only environment value: HTTP 503,
  `repair_token_not_configured`;
* missing request credential: HTTP 401, `repair_token_required`;
* incorrect credential: HTTP 403, `invalid_repair_token`.

Accepted transport forms are the dedicated repair-token headers and a Bearer
token. The token is compared with a constant-time comparison and is never
returned, logged, or persisted by this feature.

The token is not a substitute for user ownership. A re-key still requires a
durable ownership-verification session and proof-of-possession from the new
key. An administrator cannot replace an existing binding: the durable store is
first-binding-wins and conflicting keys return HTTP 409.

### Proof of possession

The new key signs the exact server-issued challenge. No private key, seed or
PIN is accepted by the server routes.

* curve: secp256k1;
* public key: 33-byte compressed SEC1 point, lower-case or upper-case hex is
  accepted and normalized;
* message: `THRONOS_WALLET_V1_AUTH_V1\x00 || canonical_json_v1(challenge)`;
* digest: one SHA-256 over those bytes;
* signature: ECDSA over the prehashed SHA-256 digest, DER encoded as lower-case
  hex;
* address: the server derives the THR address from the supplied public key and
  compares it byte-for-byte, case-normalized, with `new_key_address`.

`canonical_json_v1` recursively NFC-normalizes strings, rejects duplicate keys,
sorts object keys by Unicode code point, emits compact UTF-8 JSON with no ASCII
escaping and rejects NaN/Infinity. Challenge IDs are durable one-use records;
expiry is checked with `now >= expires_at`, so equality is expired.

### Financial signed requests

The historical compact `r || s` signature path remains wire-compatible but is
now cryptographically verified. The server reconstructs the exact legacy
payload from `action`, `canonical_v1_address`, `payload`, `timestamp` and
`nonce`, checks `signing_payload_hash`, and verifies the compact signature over
that payload. A correctly-shaped signature or a migration record alone is not
authorization.

## Durable authority

`wallet_v1_authorization.py` stores challenges, ownership sessions, immutable
bindings and authorization audit events in SQLite. The JSON binding file is a
compatibility projection only; it is written after the SQLite first-binding
commit and cannot replace a durable binding.

Configuration:

* `WALLET_V1_AUTH_DB`: optional absolute path to the authorization SQLite DB;
* otherwise the DB is created beside the configured binding JSON file;
* in the monolith, the direct routes align the handler path with
  `DATA_DIR/wallet_v1_public_key_bindings.json`.

The database uses `BEGIN IMMEDIATE`, a 15-second busy timeout and conditional
one-use consumption. Concurrent first bind attempts therefore produce one
winner and one `binding_already_exists` response. A lost HTTP response is
safe to replay only when the exact same public-key binding is requested; a
different key remains rejected.

## Route requirements

| Route | Required authorization |
| --- | --- |
| `POST /api/v1/wallet/authorization/challenge` | valid canonical address and supported purpose; returns a durable one-use challenge |
| `POST /api/v1/wallet/bind_public_key` | owner auth, matching migration relationship, challenge, DER PoP and exact derived address |
| `POST /api/v1/wallet/migrate` | legacy owner authorization, challenge, DER PoP and exact derived address |
| `POST /api/wallet/v1/ownership/verify` | legacy owner proof or explicitly approved recovery source; creates durable session/challenge |
| `POST /api/wallet/v1/rekey/request` | configured repair token, durable ownership session, challenge, DER PoP, immutable binding |
| `POST /api/wallet/v1/key-binding/register` | configured repair token, durable ownership session, challenge and DER PoP |
| `POST /api/wallet/v1/migration/repair` | configured repair token; it does not create or replace a signing key |
| `POST /api/wallet/v1/restore-migration` | authenticated legacy owner proof; migration metadata alone is insufficient |
| `POST /api/wallet/v1/resolve-address` | authenticated owner proof before either-side lookup |

The QR/PWA flow must use the same persistent challenge/session authority. An
in-memory challenge, localStorage-only approval, or a stale browser response is
not sufficient. QR login, PWA/APK unlock and future device handoff must carry
the challenge ID and server expiry through the authenticated session layer.

## Key and secret exposure audit

The hardened bind, migrate, re-key and restore handlers accept public keys and
proofs only; they do not accept private keys or generate a new private key on
behalf of a caller. The browser generates the new key locally and retains it in
the existing encrypted/local runtime flow.

The legacy pledge-created wallet path still contains historical server-side
seed/private-key generation and recovery-kit behavior. That path is not
silently rewritten in P0-B because doing so would change the existing Wallet V1
creation and recovery architecture. It is recorded as a separate P0 blocker:
production use requires a dedicated review of `/pledge_submit`,
`/api/pledge/status` and recovery-kit delivery before any new rollout. P0-B
does not treat those legacy responses as proof-of-possession and does not add
any new secret exposure.

## Compatibility boundaries

The contract leaves extension points for Digital Legacy recovery ceremonies,
biometric or hardware-backed authentication, and notary-node authorization.
Those services are not implemented here. Each future provider must produce a
server-audited authorization record and must not bypass the owner proof,
challenge expiry, immutable binding or balance-preservation rules.

## Migration and rollback

Before enabling the code in any environment:

1. Back up `wallet_v1_public_key_bindings.json`, the Wallet V1 migration files,
   the active ledger/event files and `wallet_v1_authorization.sqlite3`.
2. Run `PRAGMA integrity_check` and archive the result.
3. Configure a non-empty repair token through the secret manager; do not put it
   in source, a client bundle or a chat message.
4. Run the read-only regression suite and inspect the audit events.
5. Keep all financial flags disabled during review.

Rollback means stopping the new application process and reverting code while
retaining the SQLite database and JSON projection. Never delete or recreate the
authorization DB, reset challenge/session state, or overwrite a committed
binding with an older JSON copy. A rollback that cannot preserve the durable
DB is a stop-the-line incident, not a normal deployment rollback.

Required disabled flags:

```text
EARN_BTC_EXTERNAL_CASHOUT_ENABLED=0
EARN_BTC_AUTOMATIC_PAYOUT_ENABLED=0
BTC_DEPOSIT_DELIVERY_ENABLED=0
CREDIT_ENABLED=0
```

## Local infrastructure record

* Windows Bitcoin Core Regtest: height 125.
* Debian isolated Bitcoin Core: synchronized to the same canonical tip.
* Debian descriptor wallet: dedicated, locally generated private keys.
* Windows watch-only wallet: created.
* Dedicated test funding and actual restricted PSBT signing: pending.

No Bitcoin signing or broadcast is part of this PR.
