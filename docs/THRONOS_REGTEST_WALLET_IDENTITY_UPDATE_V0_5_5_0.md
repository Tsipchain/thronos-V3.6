# THRONOS v0.5.5.0 Pair A wallet identity update — P1-R1

This minimal offline update corrects the wallet pin used by Pair A's already initialized Regtest runtime. The actual Debian installation is root-owned at `/opt/thronos/fresh`, with its existing `.venv` inside that tree. It does not rename, recreate, load, or migrate the Bitcoin Core wallet.

## Pinned identity policy

| Authority domain | Required Bitcoin Core wallet name |
| --- | --- |
| `thronos-earn-regtest-v0550-fresh` | `thronos-regtest-singer` |
| `thronos-earn-regtest-v0548` | `thronos-regtest-signer` |

Both signing and crash-recovery paths call the same package-pinned validator before wallet-scoped RPC access. Missing/unknown domains, spelling differences, and substituted names fail closed. The existing restricted RPC allowlist, loopback restriction, signer credentials, and no-private-key boundary remain unchanged.

## Root-owned Debian installation

Stop the signer CLI/service before replacing its module. Do not stop or alter Bitcoin Core. First verify the downloaded direct installer file against the separately transferred SHA256 sidecar:

```sh
sha256sum -c thronos-regtest-wallet-identity-update-v0.5.5.0-p1-r1-debian.tar.gz.sha256
```

Extract the checked archive to a root-owned, non-writable staging directory. Substitute the local path where the verified archive was transferred:

```sh
sudo install -d -o root -g root -m 0700 /var/tmp/thronos-wallet-identity-v0550-p1
sudo tar -xzf /path/to/thronos-regtest-wallet-identity-update-v0.5.5.0-p1-r1-debian.tar.gz -C /var/tmp/thronos-wallet-identity-v0550-p1
sudo bash /var/tmp/thronos-wallet-identity-v0550-p1/thronos-regtest-wallet-identity-update-v0.5.5.0-p1-r1-debian/apply-wallet-identity-root-v0550.sh /var/tmp/thronos-wallet-identity-v0550-p1/thronos-regtest-wallet-identity-update-v0.5.5.0-p1-r1-debian
```

The production updater accepts only `/opt/thronos/fresh` and validates the physical interpreter chain confirmed on Pair A:

```text
/opt/thronos/fresh/.venv -> /opt/thronos/v0548/.venv
/opt/thronos/v0548/.venv/bin/python -> python3
/opt/thronos/v0548/.venv/bin/python3 -> /usr/bin/python3
/usr/bin/python3 -> python3.13
/usr/bin/python3.13  (root:root, mode 0755, Python 3.13)
```

The updater resolves and checks every path component and each pinned symlink target, verifies that the venv and import dependency paths are root-owned and not writable by `thronossigner`, and confirms the real system interpreter is not writable by the signer. It leaves the `.venv` link, venv contents and interpreter links unchanged. Import checks run as `thronossigner` with `env -i`, Python isolated mode (`-I -S`), no `PYTHONPATH`, no user site and no `sitecustomize` execution. The probe adds only the pinned runtime package directory, the verified venv site-packages, and root-owned standard/system package paths permitted by `pyvenv.cfg`; it checks imported module origins and write access before accepting wallet identity checks. Any path, interpreter, dependency or import mismatch fails before replacement (and a post-replacement check failure triggers atomic rollback).

A separate `--test-runtime-root` mode is constrained to the dedicated `/tmp/thronos-regtest-wallet-identity-ci-*/opt/thronos/fresh` synthetic CI tree; never use that option on the installed host. It uses the same relative symlink layout and the same resolved-path/import checks. The updater recognizes either the installed package subdirectory or direct module layout and refuses ambiguity, unpinned symlinks, non-root-owned paths, signer-writable dependencies, or otherwise unexpected paths. The only runtime file it replaces is `workflow.py`; it creates a root-only backup outside the runtime tree at:

```text
/var/lib/thronos-regtest-wallet-identity-v0550-p1/workflow.py.before
```

Replacement is atomic within the module directory. The updater copies the original ownership, mode, ACLs and extended attributes to the temporary file before changing its contents, verifies owner/group/mode after replacement, and checks that `thronossigner` still cannot write the runtime root, module directory or module. It runs the import and identity checks as `thronossigner` using the existing venv. If those checks fail, it atomically restores the original module. It does not chmod or chown runtime code to grant signer access.

After success, run the existing read-only recovery inspection and verify the same fresh-genesis ID, epoch 1, checkpoint sequence 1, registry digest, journal/witness agreement, wallet identity and restricted RPC probes. Do not initialize genesis again. This package performs no signing or broadcast.

## Rollback

With the signer stopped, run:

```sh
sudo bash /var/tmp/thronos-wallet-identity-v0550-p1/thronos-regtest-wallet-identity-update-v0.5.5.0-p1-debian/rollback-wallet-identity-root-v0550.sh
```

Rollback verifies the root-owned package manifest and root-only backup SHA256, atomically restores the original module, then repeats the full pinned interpreter/import-dependency and wallet-identity checks as `thronossigner`. The backup remains available for audit. If any check fails, leave the signer stopped and preserve the files for review.

## Older user-owned staged layout

For installations that still use `$HOME/.local/lib/thronos-regtest-settlement/package-v0.5.5.0`, the existing unprivileged `apply-wallet-identity-v0550.sh` and `rollback-wallet-identity-v0550.sh` scripts remain in this package. Do not use those scripts against the root-owned `/opt/thronos/fresh` installation.

## Preserved controls and state

Genesis authorization, registry pins, signed transaction binding, lease/fence checks, one-time reservation, durable signing stage, receipt verification, independent witness checks, and recovery-state validation are unchanged. The update does not modify the venv, configs, registry, journal, witness, genesis/checkpoint state, wallet, prepared PSBT, keys, RPC credentials or reserves. Production financial flags remain off.
