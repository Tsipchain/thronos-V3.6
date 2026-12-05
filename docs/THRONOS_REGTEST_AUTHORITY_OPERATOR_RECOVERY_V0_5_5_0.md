# THRONOS v0.5.5.0 — controlled Authority and Operator recovery

## Scope and trust boundary

This version pins the new Operator identity while retaining the already pinned v0.5.4.9 Authority and the v0.5.4.7 Receipt. The Authority and Receipt public fingerprints are verified against the public-only v0550 archive. No private material was read.

The original Authority and Operator credentials cannot establish continuity because their private keys are unavailable. Signatures from the new Authority and Operator are acknowledgments of the recovery request only. An initialized journal or witness requires a third, independent recovery trust anchor, distinct from every historical/current role key and administered outside the signer and operator-key custody domains. Its fingerprint must be established through an independent governance/recovery register before this procedure begins. If that source or its authorization cannot be verified, stop.

The package includes read-only state classification and recovery-certificate verification. It does not perform an initialized-state migration or activate the staged runtime. The independent recovery anchor has not been supplied or pinned in this release, so initialized-state migration is deliberately unavailable in this candidate. The verifier has no package-pinned recovery fingerprint; passing a fingerprint beside an authorization cannot establish trust and is rejected. A future release must add the independently established fingerprint to its reviewed package pin before initialized recovery can verify.

## Pinned registry

| Role | Key ID | SHA256 fingerprint | Policy |
| --- | --- | --- | --- |
| Authority | `thronos-regtest-authority-v0549` | `sha256:67d60ed91cf8f74d5cc563454dcfd738db9911aec3b56718ccce43db63ba96ec` | Preserve verified active Authority |
| Operator | `thronos-regtest-operator-v0550` | `sha256:a8b2b21997a085b4149d17db8f467a9eee9c45eb7d0f1a98c04119afcae6478a` | New active identity |
| Receipt | `thronos-regtest-receipt-v0547` | `sha256:2220387edc8457e92546a5b526b75161be9ed6d8f16d8fae70fa1dcf13027ec6` | Preserve historical/current receipt verification |

The v0550 ZIP contains only `authority.b64`, `operator.b64`, `receipt.b64`, and `registry-manifest.csv`. Import checks each manifest entry, the Ed25519 encoding and public-key fingerprints, role IDs, release pins, and the archive/manifest digests. v0547 and v0549 registries remain audit-only. Active authorization loads v0550 only; retired grants are never executable under that registry.

## State classification — inspect before any migration

Run the staged candidate's read-only command using the existing local configuration:

```powershell
thronos-regtest-v0550 recovery-inspect --config C:\thronos\config\debian-signer.json
```

```bash
thronos-regtest-v0550 recovery-inspect --config /etc/thronos/regtest/debian-signer.json
```

The result has three states:

- `verified_never_initialized`: the integrated journal, local anchor, WAL/SHM sidecars, and signed-artifact path are absent, and the independently administered witness explicitly reports uninitialized. This is only a candidate for a separate, explicitly approved epoch-1 bootstrap; this command does not authorize or perform initialization. If any local evidence exists, or the witness is unreachable/ambiguous, it is not this state.
- `initialized_synchronized`: the journal state row, checkpoint row, local anchor, and independent witness agree exactly. The report includes open-reservation count. Only epoch 1 with a durable zero-open quiescence checkpoint is eligible for independent recovery review. It is not authorized by this report.
- `unsafe_or_unknown`: any missing/partial/unknown journal, anchor mismatch, witness mismatch/unavailability, sidecar or artifact residue, unsupported epoch, or unknown schema. Do not bootstrap, reset, repair, or overwrite. Preserve the files and escalate for independent recovery review.

This inspects only the configured integrated settlement journal and artifact directory. Historical diagnostic journals are outside the configured paths and are left untouched. Do not use a directory-wide cleanup or copy an old wallet/PSBT/database over the candidate.

## Fresh, never-initialized installation

1. Stage v0550 beside v0548/v0549; do not activate it. Verify the bundle manifest and pinned registry.
2. Run `recovery-inspect` on both hosts and retain both outputs. A missing remote witness response is not proof of an empty witness.
3. Run local encrypted-key correspondence checks on the Windows Authority and Operator keys and the Debian Receipt key. Never send private keys or passphrases to the backend or support channel.
4. Obtain explicit operator approval over the registry hash, role IDs/fingerprints, `regtest` network, fresh authority ID, and epoch-1 genesis hash. Keep the written approval with the immutable registry evidence.
5. Initialize a new independent witness at the exact epoch-1 genesis, then initialize the new signer journal against that witness. If either path already contains state or the witness does not return the exact genesis, stop.
6. Retain the prior installation, configs, wallets, PSBT, databases, and reserves. The candidate adds only a separate package directory and command shim.

No transaction is signed or broadcast by initialization.

## Initialized-state recovery — independent anchor mandatory

The currently stated local condition is not enough to choose this path: v0549 migration was not run, while v0548 journal/witness initialization is unconfirmed. First inspect the actual Windows witness and Debian signer using the commands above.

For an initialized state, the supported design is a single forward migration from the exact v0548 epoch-1 checkpoint to epoch 2 under the v0550 registry. A v0549 epoch migration must not be assumed or silently inserted. The recovery authorization binds both registry digests; the exact journal/witness checkpoint; the source and target epochs; old and new Authority/Operator IDs and fingerprints; the preserved Receipt identity; the retired-grant policy; a fresh recovery ID; expiry; and the Receipt-signed zero-open quiescence evidence. The target checkpoint must increment the sequence once and point its `previous_checkpoint_hash` at that exact source checkpoint.

The independent recovery anchor signs the canonical recovery digest. The new Authority and Operator also acknowledge and approve that same digest. The latter signatures are required but never replace the independent anchor signature. The validator rejects missing or mismatched trust-anchor pins, key reuse across roles, wrong registries, a changed checkpoint, non-quiescent state, wrong epoch, expired authorization, changed Receipt identity, or a malformed/replayed authorization. A retry after a committed migration must be matched to the exact consumed recovery ID and target checkpoint by a recovery-aware atomic witness/journal migration service; this candidate does not provide that mutation path.

**Stop condition:** if an independently administered recovery anchor and its authorization cannot be established against the exact synchronized checkpoint, do not rotate the journal, initialize a new witness, repair/replace an anchor, or activate v0550. Preserve evidence and keep signing disabled. This also applies if there are outstanding reservations, signed artifacts, a partial migration, epoch 2+, disagreement between hosts, or a missing witness.

The read-only verifier command accepts the source registry, v0550 target registry, certificate, source checkpoint, anchor public record, and a fingerprint that must match the package pin. No independent recovery fingerprint is pinned in this candidate, so the command currently fails closed with `INDEPENDENT_RECOVERY_ANCHOR_NOT_PINNED`; supplying an arbitrary CLI value cannot make it trusted. The following is the interface for a future release after the external governance authority has been established and the package pin updated:

```bash
thronos-regtest-v0550 recovery-verify --source-registry /etc/thronos/regtest-v0547/trusted-regtest-registry.json --source-pin /etc/thronos/regtest-v0547/trusted-regtest-registry.pin.json --target-registry /etc/thronos/regtest-v0550/trusted-regtest-registry.json --target-pin /etc/thronos/regtest-v0550/trusted-regtest-registry.pin.json --authorization recovery.json --source-checkpoint checkpoint.json --recovery-anchor recovery-anchor-public.json --recovery-anchor-fingerprint sha256:<independently-pinned-fingerprint>
```

A successful result means “cryptographically verified; not executable.” It is not a migration or activation instruction.

## Side-by-side upgrade and preservation

Windows PowerShell 5.1 staging:

```powershell
Expand-Archive .\thronos-regtest-settlement-v0.5.5.0-windows.zip .\v0550
.\v0550\thronos-regtest-settlement-v0.5.5.0-windows\installers\windows\Upgrade-ThronosRegtest-v0550.ps1 -BundleRoot .\v0550\thronos-regtest-settlement-v0.5.5.0-windows
```

Debian staging:

```bash
tar -xzf thronos-regtest-settlement-v0.5.5.0-debian.tar.gz
./thronos-regtest-settlement-v0.5.5.0-debian/installers/debian/upgrade-in-place-v0550.sh ./thronos-regtest-settlement-v0.5.5.0-debian
```

Both scripts verify the bundle manifest and v0550 registry, reuse the existing Python environment, and install to `package-v0.5.5.0` with a separate candidate command. They do not replace the active launcher, rewrite configs, copy or alter encrypted keys, Bitcoin Core wallets, the prepared PSBT, signer database, historical diagnostic journals, signed artifacts, witness state, or reserves. The Windows dependency check uses `split(chr(46))` for Windows PowerShell 5.1 compatibility. CI executes the staging script under the actual Windows PowerShell 5.1 host, not `pwsh`.

## Required recovery test vectors

The synthetic suite covers verified-empty vs initialized vs ambiguous state; exact journal/anchor/witness equality; a changed/rolled-back witness; pinned v0550 public identities; expired authorizations; wrong recovery-anchor pin or signature; role-key substitution; old registry downgrade; source checkpoint conflict/replay after the checkpoint advances; and the rule that Authority+Operator signatures alone do not authorize initialized recovery. Tests use synthetic keys and temporary databases only.

## Production financial policy

This release remains Regtest-only. Keep `EARN_BTC_EXTERNAL_CASHOUT_ENABLED`, `EARN_BTC_AUTOMATIC_PAYOUT_ENABLED`, `BTC_DEPOSIT_DELIVERY_ENABLED`, and `CREDIT_ENABLED` set to `0`. No mainnet execution, signing, broadcast, merge, or deployment is included.
