# THRONOS Regtest integrated settlement signer v0.5.4.8

Status: separate, local-only Regtest execution package. This adds an operator-gated Windows–Debian signer/broadcaster workflow on top of the authorization concepts in PR #1001. It does not change the Flask backend, diagnostic services, PR #997–#1000 branches, or their journals. The package has no backend route, RPC proxy, private-key export, seed/passphrase interface, mainnet profile, or production switch.

The v0.5.4.5 reference fixture stays fixture-only. The v0.5.4.8 package is a separate runtime profile with its own schemas and signer adapter. Its journal uses SQLite `BEGIN IMMEDIATE`, unique reservation constraints, an expected-sequence/hash SQL compare-and-swap, WAL plus `synchronous=FULL`, and atomic fsync/replace for artifacts. The independently hosted Windows witness must accept the same checkpoint by mTLS compare-and-set before a signing claim or settlement transition is considered usable.

## Pinned v0547 public registry

The attached archive contained only `authority.b64`, `operator.b64`, `receipt.b64`, and `registry-manifest.csv`. Each file's SHA256 matched its manifest row. Each key decoded to exactly 32 bytes. No private or encrypted key files were read or copied. The package pins the resulting registry hash in code as well as in the read-only installation pin file.

The CSV names the three role files but contains no personal identity labels or validity interval. Accordingly, the registry assigns stable role identities from those filenames and defines the local v0547 package validity window as 2026-12-04 through 2027-12-04. These labels identify key roles; they do not assert a person's legal identity.

| Role | Pinned key ID | Pinned identity | Public key SHA256 fingerprint |
| --- | --- | --- | --- |
| Authority | `thronos-regtest-authority-v0547` | Thronos Regtest Authority v0.5.4.7 | `sha256:1643f22d947d2a7d9c55f2656faaa6a374f1adbda0d018b2ade31f37d21ae550` |
| Operator | `thronos-regtest-operator-v0547` | Thronos Regtest Operator v0.5.4.7 | `sha256:0c1a896e0f1fe387b13c070ad4204f25d392625952fd29f23f796f926f10b941` |
| Signer receipt | `thronos-regtest-receipt-v0547` | Thronos Regtest Signer Receipt v0.5.4.7 | `sha256:2220387edc8457e92546a5b526b75161be9ed6d8f16d8fae70fa1dcf13027ec6` |

Registry JSON SHA256: `sha256:842f72c6ed0a2cddb45785a459383e6aba2be5a2730ac9881013616efe052fb4`.

Source CSV SHA256: `sha256:1f335c6006e165543a202ecb338d0c49f46b47ecf4349385dd081b28964cb36e`.

Source ZIP SHA256: `sha256:4978438be97cf1b03e5d35be95f4a1f69f607ab2e41e1160e5333f2235ecdb27`.

After installing the package, verify the pins on each host:

```powershell
thronos-regtest registry-verify --registry C:\thronos\registry-v0547\trusted-regtest-registry.json --pin C:\thronos\registry-v0547\trusted-regtest-registry.pin.json
```

```bash
thronos-regtest registry-verify --registry "$HOME/.config/thronos-regtest/registry-v0547/trusted-regtest-registry.json" --pin "$HOME/.config/thronos-regtest/registry-v0547/trusted-regtest-registry.pin.json"
```

Verify encrypted private/public correspondence locally, one role at a time. The CLI asks for the encrypted key's passphrase on that host without echoing or persisting it:

```powershell
thronos-regtest check-keys --role operator --config C:\thronos\regtest-v0548\windows-config.json
thronos-regtest check-keys --role authority --config C:\thronos\regtest-v0548\windows-config.json
```

```bash
thronos-regtest check-keys --role receipt --config "$HOME/.config/thronos-regtest/debian-config.json"
```

The key files stay encrypted in their existing local Windows and Debian stores. The package and CI artifacts contain public keys only.

## Exact local transaction contract

The example intent binds the supplied v0544 transaction evidence and all values below. The operator must compare the actual PSBT file to the prepared digest before approval. The signer independently parses the binary PSBT and asks Debian Bitcoin Core 31.0 to decode it.

| Field | Required value |
| --- | --- |
| Network / exact tip | Regtest / height `131`, hash `2d7106d19a432b5253a7b61d35438fcd41d7c4bbdd017b1d7f37b5df92149ae2` |
| Input / amount / confirmations | `8ea4ff9da829b2bafa4c4438db6b91344b8bfc694d6af20ea410fc1e5e3b53b3:0` / `1,000,000` sat / at least `6` |
| Destination / payout | `bcrt1qq3maztre8yu3wj6yn3p4rvwwv8h54ty80gquyw` / `125,000` sat |
| Change / amount | `bcrt1qlxekwxtvrdz7p4ma8n5k94wy4vpsjv0lllj29v` / `874,500` sat |
| Fee / cap | `500` / `500` sat |
| Unsigned txid | `1422ef74008939b5ab2072814de8ffc78cf508560fe3ac47f95b69514a6897be` |
| Unsigned transaction digest | `sha256:4262baab602f69b5a7d2f64033c7a2f891540344e41ce242ea942430a99bd0f1` |
| Prepared PSBT digest | `sha256:f3cf80becf796736a4b5903e893db9e479900b2e8fdc67f22b13635b884a66d8` |
| Dedicated signer reserve | `1,000,000` sat; payout plus fee cap is `125,500` sat |
| Protected Earn reserve | `999,599,154` sat; required delta `0` |

The profile requires exact scripts and output amounts, a single authorized input, an absolute fee cap, the `debian-regtest-signing-wallet-v0547` reserve domain, a lease, a positive fence, one executor identity, and distinct authority/operator/receipt keys. The signer requires the local Core tip to equal the signed tip exactly; if another block is mined, stop and issue a newly approved intent. No other service reserve or accounting balance is pooled into this signer reserve.

## Local topology and permissions

* Windows runs Bitcoin Core 31.0 in Regtest with the watch-only `thronos-debian-watch` wallet. Its package role is controlled broadcast plus the independent witness service. It has no Bitcoin private keys.
* Debian runs Bitcoin Core 31.0 in Regtest with `thronos-regtest-signer`. Only the local interactive signer calls `walletprocesspsbt` and `finalizepsbt` through loopback RPC with the node cookie.
* The signer uses only the loopback RPC allowlist: `getblockchaininfo`, `getblockhash`, `gettxout`, `getaddressinfo`, `decodepsbt`, `walletprocesspsbt`, and `finalizepsbt`.
* The Windows broadcaster uses its separate loopback allowlist: `getblockchaininfo`, `testmempoolaccept`, `sendrawtransaction`, `getmempoolentry`, `getrawtransaction`, and `getblockheader`.
* No HTTP server in THRONOS, web backend, Pythia, Earn, Bridge, or diagnostic process can call these methods. RPC credentials and the cookie never leave the local host.
* The witness must run on Windows in a separate process and storage/backup domain from the Debian signer. Use a private LAN address, host firewall rule limited to the Debian signer, TLS 1.2 or newer, a CA certificate whose SHA256 is pinned in the Debian config, client-certificate authentication, and client certificate Common Name `thronos-regtest-signer`. Do not expose port 9443 to the public Internet.
* Initialize the witness once with the package authority ID and epoch. Do not initialize a replacement witness over an existing database or reset its epoch to make a mismatch disappear.

The certificate authority, witness server certificate, and signer client certificate are not included. They are transport credentials, not the three Ed25519 contract keys. Provision them in the two local environments, pin the CA PEM hash on Debian, and back up the Windows witness database independently. A missing, stale, ahead, forked or mismatched checkpoint blocks the next state transition. `recover-anchor` only repairs a local atomic-write crash after the database and remote witness agree exactly; it cannot rebootstrap or lower a checkpoint.

## Installers

The Windows ZIP contains the PowerShell installer and offline CPython 3.12 dependency wheels. Install as the local operator:

```powershell
Expand-Archive .\thronos-regtest-settlement-v0.5.4.8-windows.zip .\thronos-v0548
& .\thronos-v0548\thronos-regtest-settlement-v0.5.4.8-windows\Install-ThronosRegtest.ps1
```

The Debian tarball contains the CLI, public registry, runbook, schemas, offline Python wheels for CPython 3.11–3.13 on Linux x86_64, and the bootable-ISO builder:

```bash
tar -xzf thronos-regtest-settlement-v0.5.4.8-debian.tar.gz
cd thronos-regtest-settlement-v0.5.4.8-debian
bash installers/debian/install-offline.sh
```

To make a bootable Debian installer ISO, obtain the desired official Debian ISO, verify its published checksum/signature independently, then run:

```bash
bash installers/debian/build-offline-iso.sh debian.iso debian.iso.sha256 thronos-regtest-settlement-v0.5.4.8-debian.tar.gz debian-thronos-regtest.iso
```

The builder checks the operator-supplied base ISO checksum and embeds the bundle as a data file; it does not set up autorun, a wallet, keys, or network access. The ISO itself is not built until the operator supplies the Debian base image and its trusted checksum.

## Witness and operator flow

1. Install the Windows broadcaster/witness package and Debian signer bundle. Keep the four production financial flags at `0`; the CLI aborts if any are nonzero.
2. On Windows, create the witness database once, then start the mTLS listener from a protected local service account. Use the same `authority_id` and epoch as the Debian signer config:

   ```powershell
   thronos-regtest witness-init --database C:\thronos\witness\regtest-v0548.sqlite3 --authority-id thronos-earn-regtest-v0548 --epoch 1
   thronos-regtest witness-serve --database C:\thronos\witness\regtest-v0548.sqlite3 --host 0.0.0.0 --port 9443 --cert C:\thronos\witness\server.pem --key C:\thronos\witness\server-key.pem --client-ca C:\thronos\witness\client-ca.pem --expected-client-cn thronos-regtest-signer
   ```

3. Configure the Debian loopback cookie path, wallet, encrypted receipt key path, witness CA/client certificate paths and CA hash in a local copy of `config/debian-signer-v0548.example.json`. Configure Windows operator/authority encrypted key paths and watch-only Core cookie in a local copy of `config/windows-operator-authority-v0548.example.json`. These config files and private key paths are not committed.
4. On Debian, initialize the journal only after it can read the initialized Windows checkpoint:

   ```bash
   thronos-regtest journal-init --config "$HOME/.config/thronos-regtest/debian-config.json"
   ```

5. Copy the exact immutable v0544 PSBT to the approved Windows review path. The operator confirms its txid, payout, outpoint, destination, change and fee cap, then signs an approval with the encrypted local operator key:

   ```powershell
   thronos-regtest operator-approve --config C:\thronos\regtest-v0548\windows-config.json --intent C:\thronos\regtest-v0548\intent.json --output C:\thronos\regtest-v0548\operator-approval.json
   thronos-regtest authority-issue --config C:\thronos\regtest-v0548\windows-config.json --intent C:\thronos\regtest-v0548\intent.json --approval C:\thronos\regtest-v0548\operator-approval.json --output C:\thronos\regtest-v0548\bundle.json
   ```

6. Transfer the signed bundle to Debian over the approved local channel. Verify the pinned signatures, then run the separately gated signer command. It displays the transaction summary, asks for a hidden exact confirmation, verifies the local Regtest tip, UTXO amount and confirmations, asks Bitcoin Core to decode the PSBT, and claims the outpoint before calling the local signer wallet:

   ```bash
   thronos-regtest verify-bundle --registry "$HOME/.config/thronos-regtest/registry-v0547/trusted-regtest-registry.json" --pin "$HOME/.config/thronos-regtest/registry-v0547/trusted-regtest-registry.pin.json" --bundle ./bundle.json --executor-id executor-debian-regtest-signer-v0548 --fence 1
   thronos-regtest sign --enable-regtest --config "$HOME/.config/thronos-regtest/debian-config.json" --bundle ./bundle.json --psbt ./prepared-v0544.psbt --receipt-out ./execution-receipt.json
   ```

   The signed PSBT stage is fsynced before finalization. If the process crashes after that stage is durable, use `recover-signing`; it only calls `finalizepsbt` and cannot consume another signing attempt. If no stage exists or the result is uncertain, do not sign again; stop for operator reconciliation.

7. Transfer the durable signed transaction artifact, signed receipt and bundle to Windows. The Windows adapter verifies the receipt and transaction bytes, runs `testmempoolaccept`, and requires the hidden exact phrase `BROADCAST REGTEST <txid>` before `sendrawtransaction`. It confirms Core returned the same txid and observed it in the local mempool:

   ```powershell
   thronos-regtest broadcast --enable-regtest --config C:\thronos\regtest-v0548\windows-config.json --bundle C:\thronos\regtest-v0548\bundle.json --receipt C:\thronos\regtest-v0548\execution-receipt.json --signed-tx C:\thronos\regtest-v0548\signed-transaction.tx --outbox C:\thronos\regtest-v0548\events.json
   ```

8. Reconcile from the Windows watch-only node. A `confirmed` event requires the exact raw transaction, block hash/height, current tip, and six or more confirmations. Reorg or conflicting block evidence yields a signed `reconciliation_required` event; it never silently rewrites a confirmed event:

   ```powershell
   thronos-regtest reconcile --enable-regtest --config C:\thronos\regtest-v0548\windows-config.json --bundle C:\thronos\regtest-v0548\bundle.json --receipt C:\thronos\regtest-v0548\execution-receipt.json --signed-tx C:\thronos\regtest-v0548\signed-transaction.tx --outbox C:\thronos\regtest-v0548\events.json
   ```

9. Transfer the signed outbox back to Debian and append it to the signer journal; each checkpoint advances only after the external witness CAS succeeds:

   ```bash
   thronos-regtest import-events --config "$HOME/.config/thronos-regtest/debian-config.json" --outbox ./events.json
   ```

The outbox and transaction artifacts are durable and idempotent. A repeated event ID with a different signature/hash is rejected. A repeated signing claim is rejected. Do not remove/recreate the reservation after `signing_started`; a fresh authorization requires operator review and a strictly newer lease/fence after the existing result is independently reconciled.

## Crash, replay, and rollback rules

* Before a reserve commit: no input is held.
* After a local journal commit but before the Windows witness CAS: the journal is ahead; all signer actions stop. Do not edit either database.
* After witness CAS and before a local sidecar anchor replace: `recover-anchor` may repair only if the remote witness and full local checkpoint match exactly.
* After the one-time signing claim and before the signed PSBT stage is durable: outcome is unknown; never call `walletprocesspsbt` again.
* After the signed PSBT stage is durable: `recover-signing` may call `finalizepsbt` only, and the stage is checked against the exact unsigned transaction first.
* After raw transaction persistence but before receipt response: reopen from the durable transaction artifact and issue no new signing attempt. Conflicting bytes cause a hold.
* After broadcast response loss: first reconcile the exact txid/raw bytes from local Core. Never rebroadcast a second transaction.
* After event response loss: re-import the same signed outbox. The same event hash is idempotent; same ID with different content fails closed.
* Witness ahead, witness behind, local journal rollback, missing witness, altered anchor, wrong epoch, invalid client identity, or a stale/forked checkpoint are hard stops. There is no automatic checkpoint reset or rebootstrap.

The independent witness is a separate administrative and backup domain from Debian. If the witness and signer databases plus their backups are all rolled back together, no local program can prove the lost monotonic history; retain append-only/offline copies of witness checkpoints and investigate mismatches independently.

## Negative and verification coverage

`tests/test_regtest_settlement_v0548.py` runs a fully synthetic flow through the signer adapter, fake loopback Core RPC responses, durable claim, staged-signature recovery, signed receipt, fake `testmempoolaccept`/broadcast, six-confirmation reconciliation, and idempotent event import. It never connects to a real node. Five repeated process races test durable reservation and the one-time signing claim using distinct request IDs. Negative cases cover registry hash/fingerprint tampering, private/public mismatch, wrong network, expiry, stale fencing, changed PSBT bytes, wrong outpoint/scripts/amounts, RPC allowlist/loopback escape, key role reuse, revocation, replay, CAS divergence, local database rollback, checkpoint recovery, conflicting event IDs and fewer than six confirmations.

The published deterministic Ed25519 and checkpoint vectors are in `docs/examples/thronos-regtest-v0548-verification-vectors.json`. The schemas cover pinned registry, transaction intent, signed bundle, receipt, settlement event, monotonic checkpoint and local config. Hosted Windows and Linux jobs run this test set alongside the PR #1001 concurrency and authorization regression suites, and build offline installer artifacts. CI contains no Bitcoin keys/cookies and does not sign or broadcast.

## Separate Regtest execution gate

The real workflow requires all of the following at the operator's two local nodes: exact tip and UTXO still match; actual v0544 PSBT file hashes exactly; all three private/public key correspondences pass locally; Windows watch-only wallet is still keyless; Debian signer wallet and reserve are independently verified; both nodes report Regtest; witness TLS identities and checkpoint match; current lease and fence are fresh; operator approval is explicit; mempool policy allows the exact transaction; and the operator types the exact sign/broadcast confirmations. This package was not run against those nodes by Codex. No signing or broadcast occurred.

These flags remain disabled:

```text
EARN_BTC_EXTERNAL_CASHOUT_ENABLED=0
EARN_BTC_AUTOMATIC_PAYOUT_ENABLED=0
BTC_DEPOSIT_DELIVERY_ENABLED=0
CREDIT_ENABLED=0
```

## Production release roadmap — all NO-GO

Keep reserves and accounting isolated by service domain. A Regtest signer receipt does not authorize these production products.

| Release | Required gates before production review |
| --- | --- |
| BTC Pledge | Independently observed deposit UTXO and confirmations; pledge-specific reserve and liability ledger; independent rollback witness; refund/reorg policy; key custody and recovery review; mainnet policy and legal review; staged limits and audited reconciliation. |
| Bridge deposits | Chain-specific confirmation/finality and reorg rules; deposit-address ownership; deposit event dedupe; isolated bridge reserve/accounting; independent signer/witness quorum; proof-of-reserves and insolvency controls; threat model and external security review. |
| Bridge withdrawals | Operator-approved exact withdrawal intent; isolated hot/cold reserve limits; durable lease/fence/CAS and witness; PSBT verification and signing ceremony; fee and destination allowlists; replay/idempotency and recovery drills; external security review. |
| Earn BTC Cashout | Existing Earn cleared-balance and threshold rules; service-specific liability reserve; payout quote and fee accounting; idempotent claim/ledger lock; customer dispute/refund flow; six-confirmation reconciliation; audited mainnet pilot; explicit approved production flags. |
| System Wallet settlement | Per-service treasury policy and independent reserve attestations; threshold/key separation; immutable beneficiary and amount approvals; treasury journal and witness in separate administrative domains; reconciliation, recovery and limits; board/operator approval and audited production launch. |

## Files and compatibility

The package is additive to PR #1001 head `5795d848843e9e580dc8783d127a4fae3e3b7cba`. It leaves the `#997`, `#998`, `#999`, `#1000`, and `#1001` branches untouched and keeps all public observer/diagnostic contracts unchanged. The new PR remains Draft until Windows and Linux hosted CI pass and the remaining local operator blockers are reviewed.
