# THRONOS v0.5.5.0 P1-R3 — delayed broadcast of a durably signed transaction

This update addresses Pair A's offline-transfer delay. It changes only the Windows settlement modules `cli.py`, `witness.py`, and `workflow.py`. It does not initialize or migrate genesis, contact Bitcoin Core during installation, alter the signed artifacts, or change any production flag.

## Authorization rule

The 120-second grant remains mandatory for starting a signing attempt. `sign_psbt` still verifies the grant with expiry enforcement. This update adds no expired-grant signing or signing-recovery path.

Windows may broadcast a transaction after the grant expires only when every part of the existing signing proof verifies:

* The active pinned registry verifies the signed Authority grant, Operator approval, executor identity, fence, transaction intent, PSBT binding, reserve domain, and key identities. Historical or retired registry identities are not made executable.
* The Receipt signature verifies and binds the grant, intent, signer identity, fence, unsigned/signed txid, and raw transaction digest. Its `issued_at` must fall inside both the original grant and lease intervals and cannot be in the future.
* The imported raw transaction independently parses to the exact authorized transaction and its SHA256 equals the signed receipt's digest.
* The independently stored witness checkpoint hash, authority domain, epoch, registry/genesis binding, sequence floor, and journal hash verify. For the signed checkpoint, its journal hash commits the exact receipt hash and raw transaction digest. A later checkpoint is accepted only when its exact signed settlement event is present and matches the witness tip.
* Existing settlement events are signature-checked and must have unique IDs, contiguous versions, and valid state transitions. Revoked, replayed, conflicting, missing, stale, or rolled-back evidence fails closed.

After those checks, Windows still requires the operator's explicit `BROADCAST REGTEST <full-txid>` confirmation. Bitcoin Core's `testmempoolaccept` must allow the exact bytes before `sendrawtransaction` is called. A repeat with an already committed event is idempotent and does not send again. No replacement grant or additional Bitcoin transaction signature is requested. The established Authority signature on each separate settlement event remains required for event integrity.

## Minimal offline Windows update

The ZIP contains only the three changed modules, apply/rollback scripts, and this note. Its adjacent `.sha256` sidecar covers the direct ZIP file. The ZIP also contains `SHA256SUMS` for its payload. Keep both files together and transfer them through the approved offline channel.

From Windows PowerShell 5.1, verify the package and extract it to a new directory:

```powershell
$Zip = (Resolve-Path '.\thronos-regtest-broadcast-lifecycle-update-v0.5.5.0-p1-r3-windows.zip').Path
$Sidecar = "$Zip.sha256"
$Expected = ((Get-Content -LiteralPath $Sidecar -Raw).Trim() -split '\s+')[0].ToLowerInvariant()
if ((Get-FileHash -LiteralPath $Zip -Algorithm SHA256).Hash.ToLowerInvariant() -ne $Expected) { throw 'Direct update ZIP SHA256 mismatch.' }
$Stage = Join-Path $env:TEMP 'thronos-regtest-broadcast-lifecycle-p1-r3'
if (Test-Path -LiteralPath $Stage) { throw "Preserve and inspect existing stage path: $Stage" }
Expand-Archive -LiteralPath $Zip -DestinationPath $Stage
$Bundle = Join-Path $Stage 'thronos-regtest-broadcast-lifecycle-update-v0.5.5.0-p1-r3-windows'
$InstallRoot = "$env:LOCALAPPDATA\Programs\ThronosRegtestSettlement"
```

Close any open Thronos settlement CLI process. This update script never starts or stops services. Apply from the extracted bundle:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Bundle 'Apply-ThronosRegtest-BroadcastLifecycle-P1R3.ps1') -BundleRoot $Bundle -InstallRoot $InstallRoot
```

The updater requires the existing v0.5.5.0 installation and virtual environment. It verifies the internal manifest, refuses reparse-point paths and an existing rollback directory, backs up each original module with its SHA256 and ACL descriptor, and atomically replaces each module on the same volume. It restores already-replaced files if a later replacement or import smoke check fails. It verifies imports using the existing venv. It does not touch configs, keys, wallet files, PSBTs, signed artifacts, journal, witness, registry, reserves, or the active launcher.

To roll back after a successful update, use the same extracted package and installation root:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Bundle 'Rollback-ThronosRegtest-BroadcastLifecycle-P1R3.ps1') -InstallRoot $InstallRoot
```

Rollback checks every saved original module SHA256 and refuses to overwrite a file that has changed since this update. It restores each module atomically with its saved ACL descriptor, verifies the restored digest, then runs the existing-venv import smoke check. Keep the `p1-r3-rollback` directory until the operator has completed local validation.

## Pair A artifact checks and commands

The following checks use only the already exported Pair A files. Set each path to the artifact transferred through the existing offline VHDX. `$Bundle` must be the original signed authorization bundle that was used for the successful Debian signing; do not issue a replacement grant.

```powershell
$InstallRoot = "$env:LOCALAPPDATA\Programs\ThronosRegtestSettlement"
$Config = (Resolve-Path (Read-Host 'Existing Windows v0550 authority config path')).Path
$Bundle = (Resolve-Path (Read-Host 'Original signed authorization bundle path')).Path
$Receipt = (Resolve-Path (Read-Host 'Exported signed receipt path')).Path
$SignedTx = (Resolve-Path (Read-Host 'Exported raw transaction path')).Path
$Outbox = (Read-Host 'Existing Windows settlement outbox path')
if ((Get-Item -LiteralPath $Receipt).Length -ne 1198) { throw 'Receipt length differs from the verified Pair A evidence.' }
if ((Get-Item -LiteralPath $SignedTx).Length -ne 222) { throw 'Raw transaction length differs from the verified Pair A evidence.' }
if ((Get-FileHash -LiteralPath $SignedTx -Algorithm SHA256).Hash.ToLowerInvariant() -ne '8bbb476e0a5a30ca94030d07ad1d2abfe54c6406778e47e97ff7666800c43e57') { throw 'Raw transaction SHA256 differs from the verified Pair A evidence.' }
```

Start the broadcast command in the visible Windows terminal. The existing Authority passphrase stays hidden. Review the transaction and type the displayed full-txid broadcast phrase when prompted:

```powershell
& (Join-Path $InstallRoot 'thronos-regtest-v0550.cmd') broadcast --enable-regtest --config $Config --bundle $Bundle --receipt $Receipt --signed-tx $SignedTx --outbox $Outbox
```

Expected transaction ID: `1422ef74008939b5ab2072814de8ffc78cf508560fe3ac47f95b69514a6897be`. The command validates `testmempoolaccept` before sending. It does not invoke wallet RPC signing.

Run reconciliation with the same files and outbox. If the transaction has fewer than six confirmations, the result remains `broadcast`; rerun this same command after six confirmations to record the signed `confirmed` event:

```powershell
& (Join-Path $InstallRoot 'thronos-regtest-v0550.cmd') reconcile --enable-regtest --config $Config --bundle $Bundle --receipt $Receipt --signed-tx $SignedTx --outbox $Outbox
```

Reconciliation may append an Authority-signed settlement event, but does not sign or broadcast a Bitcoin transaction. The workflow retains its existing block-hash, tip-height, confirmation-count, event-idempotency, and reorg checks. This document does not ask Codex to run either command; the operator decides whether to perform the gated Regtest steps.
