# THRONOS Legacy pilot

This standalone pilot runs on localhost with a disposable SQLite ledger and
synthetic balances. It uses Wallet V1's compressed secp256k1 public-key address
format. There are no blockchain broadcasts, production imports, shared ledger
files or live fee collections in this pilot.

## Recorded policy

| Item | Pilot value |
|---|---|
| Estate in escrow | 100 THR test units |
| Heirs | 60% and 40%, each with a separate invitation and WebAuthn credential |
| Activation fees | 1,000 test satoshis and 1 THR test unit, paid once by the test owner |
| Wallet pledge | 2 THR test units per new heir wallet, held from that heir's share after explicit acceptance |
| Net wallet credits | 58 THR and 38 THR test units |
| Assets in the estate | THR test units in this pilot |

These fees are sample values. The test BTC fee comes from a fixture balance.
A future BTC fee adapter needs verified receipts through the authorized BTC
path and must not create another Pair A signer. Each future asset adapter needs
an explicit chain and asset identity, a custody or escrow policy, verified
funding and a replay-safe settlement strategy before its asset is eligible.
Wallet PWA or APK support for displaying an asset does not grant custody or
distribution authority. App Store and Play Store packaging remain separate
work for ThronosLabs after the web and testnet validation.

## Run locally

From the repository root with Python 3.12 and Node 20 or newer:

    python -m pip install -r tools/legacy_pilot/requirements.txt
    npm --prefix tools/legacy_pilot ci
    npm --prefix tools/legacy_pilot run build

On the test notary node, generate a fresh **test-only** signing key and retain
the private file on that node:

    python -m tools.legacy_pilot.cli notary-key ./legacy-test-notary.key

Send only its printed public key to the pilot operator. On the pilot machine:

    python -m tools.legacy_pilot.cli init ./legacy-test-state HEX_PUBLIC_KEY
    python -m tools.legacy_pilot.cli serve ./legacy-test-state

Open <http://localhost:8765/>. The invites.json file contains three separate
test invites. Enter the owner invite to activate the will. The sample fee debit
in both assets is one database transaction. Send policy.json to the test notary
for review. It contains the synthetic case, fees, pledge and directed shares.

On the test notary node, sign the exact policy after reviewing it:

    python -m tools.legacy_pilot.cli notarize ./policy.json ./legacy-test-notary.key approve ./legacy-approval.json

Upload only legacy-approval.json on the pilot page. The signed statement binds
the policy digest, case, network, decision and validity window. Use freeze in
place of approve to stop unsettled claims. The pilot treats a freeze as
terminal. Resolved claims remain available as receipts.

Use a separate browser profile or device and the corresponding test invite
for each heir. Register a passkey, then accept the quoted pledge and create a
wallet or restore the encrypted backup issued by this pilot. The browser
generates the wallet key, encrypts the backup with the password supplied by the
heir, and sends the public key and an ownership proof only. Keep the downloaded
backup and its password so the wallet can be restored. WebAuthn requires user
verification and uses a separate credential from the wallet key.

The server checks the notary authorization, passkey assertion, wallet ownership
proof and accepted pledge. An atomic transfer debits the test escrow and
records the wallet's net credit and held pledge separately. Retrying a completed
claim returns its receipt. No seed, private key or biometric template is
collected. The test notary key identifies a pilot operator and carries no legal
authority.

## Verify

    python -m pip install pytest
    python -m pytest -q tools/legacy_pilot/tests

Before a shared testnet deployment, connect the escrow to a verified THR testnet
ledger, configure its test fee source and finalize the policy for lost passkeys,
legal attestations and replacement of a will. The current service listens on
loopback and does not register routes in the production server.
