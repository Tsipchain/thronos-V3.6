# THRONOS Regtest Authority Rotation v0.5.4.9

This addendum extends the v0.5.4.8 local Regtest settlement signer. It rotates only the Regtest Authority key and advances the existing journal/witness from epoch 1 to epoch 2. Operator and Debian Receipt identities stay pinned. The rotation path never calls Bitcoin Core, signs a Bitcoin transaction, broadcasts, changes a wallet, or changes any reserve.

## Verified public registry

The public-only `registry-v0549.zip` was verified against its manifest. The normalized registry pins are:

| Item | Pin |
| --- | --- |
| New Authority key ID | `thronos-regtest-authority-v0549` |
| New Authority fingerprint | `sha256:67d60ed91cf8f74d5cc563454dcfd738db9911aec3b56718ccce43db63ba96ec` |
| Preserved Operator | `thronos-regtest-operator-v0547`, `sha256:0c1a896e0f1fe387b13c070ad4204f25d392625952fd29f23f796f926f10b941` |
| Preserved Receipt | `thronos-regtest-receipt-v0547`, `sha256:2220387edc8457e92546a5b526b75161be9ed6d8f16d8fae70fa1dcf13027ec6` |
| Normalized registry SHA256 | `sha256:8b3d6f4d5e67dfb5b4a32e5fbb2831498359d9df1547facb74cff48a5225f992` |
| Source manifest SHA256 | `sha256:71edf7334116542fe0beefed37dd4f8d1cc31772e0b1cd313dabb82b44faa4d4` |
| Source archive SHA256 | `sha256:4611076f2abae7107ab5c2239741ca4dd782d7f55587c9c08f593a257d5ecb9b` |

The old v0547 registry and pins remain in the package for history verification. Runtime configuration loading requires the v0549 pin. v0547 grants are refused by current authorization, reservation and execution paths; the audit-only command labels historical verification as non-executable. No v0547 signature is rewritten or discarded.

## Rotation contract

The transition is strictly `thronos-earn-regtest-v0548`, epoch 1 → epoch 2. There is no epoch-2 bootstrap path. The current signer must first commit a `rotation_quiesced` checkpoint to the independent witness. That checkpoint freezes epoch-1 reservation, signing, settlement and revocation mutations. It is bound to the exact rotation ID and old checkpoint. Quiescence fails if any reservation is `reserved`, `signing_started`, `signed`, `broadcast`, or `reconciliation_required`.

The preserved Receipt key signs the zero-open-reservation quiescence statement. The Windows operator and new Authority keys jointly sign the rotation certificate, which binds both registry digests, all three role identities, the exact old checkpoint, the epoch transition, the quiescence hash and the historical-only policy for old grants. The Windows witness applies the certificate with a SQLite transaction and a conditional update of authority ID, epoch, sequence and checkpoint hash. The existing Debian database then migrates with a conditional update, appends the epoch-2 checkpoint and records the complete certificate. A second Receipt-signed migration attestation binds the target checkpoint and is checked against the independent witness before launcher activation.

For the epoch change, ordering is witness first, signer journal second, launcher last. If the Windows witness has moved and Debian has not, rerun `rotation-journal` with the exact same certificate. If Debian committed the new row but crashed before replacing its anchor, rerun the same command in recovery mode; it verifies the saved certificate and repairs the anchor. Quiescence itself is a separate journal-then-witness checkpoint operation. If that operation crashes between its SQLite commit, witness compare-and-set, or local anchor replacement, rerun `rotation-quiescence` with the exact same rotation ID. Recovery proceeds only when the local checkpoint is the canonical quiescence row, the witness is its exact predecessor or exact target, and no execution is open. An unknown, forked, missing, ahead or conflicting checkpoint is a hard stop. Never initialize a replacement witness or journal to “fix” a mismatch.

The checkpoint itself is authenticated, but a local copy of the witness database is not independent rollback protection. Keep the Windows witness on its separate administrative host, preserve certificate/quiescence/migration proof copies outside both runtime hosts, and retain versioned, access-controlled witness backups. Restoring a witness below epoch 2 requires incident review and verification of the signed certificate plus retained checkpoint evidence; ordinary bootstrap is forbidden.

## Side-by-side package update

Both v0.5.4.8 runtimes can remain installed. The upgrade scripts verify the bundle manifest, reuse the existing Python virtual environment, stage code and public registry under a versioned directory, and create a separate candidate launcher. They do not overwrite the current launcher or the operator’s config, encrypted key files, Bitcoin Core wallets, PSBTs, signer database, signed transactions, or reserve records. There is no dependency reinstall.

Windows (PowerShell, using the extracted v0.5.4.9 bundle):

```powershell
.\installers\windows\Upgrade-ThronosRegtest-v0549.ps1 -BundleRoot .\thronos-regtest-settlement-v0.5.4.9-windows
```

Debian (run as the existing signer user, not root):

```sh
bash installers/debian/upgrade-in-place-v0549.sh ./thronos-regtest-settlement-v0.5.4.9-debian
```

The default install roots match the v0.5.4.8 installers. Use the script’s optional install/config root arguments if the existing runtime uses custom paths. Stop signer and witness writers during the rotation window. Before rotating, take SQLite online backups of the existing witness and signer databases and verify that the backups reopen; do not copy a live SQLite main file without its WAL state.

## Operator procedure

Use the new candidate command on each host. Replace the example paths with the actual local config and witness paths. Private key paths stay on their original hosts; CLI passphrases are prompted without echo and are never passed as arguments.

1. Verify the registry and local key correspondence. On Windows, check Operator and new Authority; on Debian, check Receipt.

   ```text
   thronos-regtest-v0549 registry-verify --registry <v0549-registry> --pin <v0549-pin>
   thronos-regtest-v0549 check-keys --config <windows-v0549-config>
   thronos-regtest-v0549 check-keys --config <debian-v0549-config> --role receipt
   ```

2. With signer processes stopped, inspect the existing journal. Revoke each still-unclaimed old grant with the existing epoch-1 config and explicit typed confirmation. Resolve signed/broadcast items before proceeding. The rotation command will refuse unresolved entries.

   ```text
   thronos-regtest-v0549 revoke-authorization --config <debian-v0548-config> --authorization-ref <ref> --reason authority-rotation --request-id <unique-id>
   ```

3. Freeze and Receipt-sign the zero-open journal checkpoint on Debian. This is the point of no ordinary epoch-1 execution; after it, complete the rotation or stop for recovery. If interrupted, rerun this command with the same rotation ID so the narrowly scoped quiescence recovery can finish.

   ```text
   thronos-regtest-v0549 rotation-quiescence --config <debian-v0548-config> --registry <v0547-registry> --pin <v0547-pin> --rotation-id <unique-id> --output rotation-quiescence.json
   ```

4. On Windows, verify the exact quiescence statement and create the certificate. The command displays the Authority fingerprint, epoch and rotation ID and requires the operator to type the full phrase. Both encrypted local key files are opened only on Windows.

   ```text
   thronos-regtest-v0549 rotation-certify --config <windows-v0549-config> --witness-database <existing-witness-db> --old-registry <v0547-registry> --old-pin <v0547-pin> --quiescence rotation-quiescence.json --rotation-id <unique-id> --output rotation-certificate.json
   ```

5. Apply the certificate once to the Windows witness, then copy only the public certificate, public registries and quiescence evidence to Debian.

   ```text
   thronos-regtest-v0549 rotation-witness --database <existing-witness-db> --old-registry <v0547-registry> --old-pin <v0547-pin> --new-registry <v0549-registry> --new-pin <v0549-pin> --certificate rotation-certificate.json
   ```

6. On Debian, use the v0549 config with `epoch: 2` and the same journal, artifact, wallet, receipt-key and witness paths. The migration command recovers idempotently and writes a Receipt-signed proof.

   ```text
   thronos-regtest-v0549 rotation-journal --config <debian-v0549-config> --old-registry <v0547-registry> --old-pin <v0547-pin> --certificate rotation-certificate.json --proof-out rotation-migration-attestation.json
   ```

7. Verify the proof from Windows against its independent witness. Only after this succeeds, activate the v0549 launcher on each host. The scripts keep the old launcher as a backup and refuse to replace a pre-existing backup.

   ```powershell
   .\installers\windows\Activate-ThronosRegtest-v0549.ps1 -MigrationCertificate .\rotation-certificate.json -MigrationAttestation .\rotation-migration-attestation.json -AuthorityConfigFile <windows-v0549-config>
   ```

   ```sh
   bash installers/debian/activate-v0549.sh <existing-install-root> <debian-v0549-config> rotation-certificate.json rotation-migration-attestation.json
   ```

Do not run the separately gated Regtest signing or broadcast commands as part of key rotation. This procedure only changes the authority epoch and durable checkpoint records. It does not sign or broadcast the prepared Bitcoin transaction.

## Synthetic checks and local operator boundary

CI uses generated synthetic keys and local SQLite/fake witness state. It tests strict fingerprints, key-ID replacement, preserved roles, dual signatures, quiescence, stale and replayed certificates, downgrade rejection, retired-grant active rejection, historical grant/receipt/event verification, witness/journal migration, crash recovery, concurrency around quiescence, and in-place staging with sentinel data files. Those tests never open the user’s wallet or contact Bitcoin Core.

Local private/public correspondence and the real Regtest checkpoint state can only be verified on the user’s Windows and Debian hosts. This package cannot prove those host-local facts from CI. Production financial flags stay disabled; mainnet, production deployment and financial activation remain out of scope.
