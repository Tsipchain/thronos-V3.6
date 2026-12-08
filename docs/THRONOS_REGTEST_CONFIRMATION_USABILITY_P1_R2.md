# THRONOS v0.5.5.0 Pair A visible confirmation update — P1-R2

This is a minimal, offline Debian update for the existing root-owned `/opt/thronos/fresh` runtime. It replaces only `thronos_regtest_settlement/cli.py`. It does not rebuild or replace the virtual environment, change its symlinks, alter wallet identity or RPC configuration, or touch genesis, journal, witness, registry, PSBT, keys, or reserves.

## Confirmation behavior

Public transaction confirmations now use visible `input()` on an interactive terminal. If stdin or stdout is not a terminal, the command fails closed before asking for a private-key passphrase. The encrypted Authority, Operator, and Receipt key passphrases continue to use `getpass`; a `getpass` echo-fallback warning is treated as an error before any key is loaded.

Before a signer or signing-recovery prompt, the CLI verifies the signed bundle against the pinned registry, executor, fence, lease, and grant lifetime. It displays the transaction summary: network/domain, exact outpoint and amount, confirmations, destination and payout, change and amount, fee cap, full unsigned txid, PSBT digest, reserve domain/amount, fence, grant ID, and expiry.

For offline VM typing, the operator enters a short phrase: `SIGN <16 uppercase hex characters>` or `RECOVER SIGN <16 uppercase hex characters>`. The 64-bit code is derived from the action, the complete canonical intent hash, the signed grant hash, and the full txid. It is an interactive confirmation aid, not a credential and not a replacement for transaction authorization. After it matches, the CLI passes the existing exact full-txid phrase into the unchanged `sign_psbt` or `recover_signing` workflow check. The signed grant still binds the entire transaction and PSBT; journal reservation, witness checkpoint, lease, fence, one-time signing claim, and recovery-state checks remain in force.

Grant lifetime remains **120 seconds**. No approval or signing is automatic, no production flags change, and the update has no genesis initialization path.

## Offline installation on Pair A Debian

Stop the Thronos signer process or service using its existing local procedure. Leave Bitcoin Core running. Transfer the tarball and its sidecar into the VM using the approved offline channel, then verify the direct tarball checksum:

```sh
sha256sum --strict -c thronos-regtest-visible-confirmation-update-v0.5.5.0-p1-r2-debian.tar.gz.sha256
```

Extract into a root-owned staging directory and apply as root:

```sh
sudo install -d -o root -g root -m 0700 /var/tmp/thronos-visible-confirmation-v0550-p1-r2
sudo tar -xzf /path/to/thronos-regtest-visible-confirmation-update-v0.5.5.0-p1-r2-debian.tar.gz -C /var/tmp/thronos-visible-confirmation-v0550-p1-r2
sudo bash /var/tmp/thronos-visible-confirmation-v0550-p1-r2/thronos-regtest-visible-confirmation-update-v0.5.5.0-p1-r2-debian/apply-visible-confirmation-root-v0550.sh \
  /var/tmp/thronos-visible-confirmation-v0550-p1-r2/thronos-regtest-visible-confirmation-update-v0.5.5.0-p1-r2-debian
```

The updater accepts only `/opt/thronos/fresh` in production and revalidates the existing Pair A interpreter/venv path chain, every relevant resolved path, root ownership, signer write access, isolated import origins, and wallet identity compatibility. It backs up the old CLI in a root-only directory, replaces `cli.py` by same-directory atomic rename, preserves ownership, mode, ACLs and extended attributes, then tests imports and confirmation/passphrase behavior as `thronossigner`. The rollback backup is `/var/lib/thronos-regtest-visible-confirmation-v0550-p1-r2/cli.py.before` with its SHA256 file beside it. Any post-replacement check failure triggers atomic restoration.

After apply, run the existing read-only `recovery-inspect`; verify the already initialized fresh-genesis state remains synchronized at epoch 1 / sequence 1, the existing wallet remains pinned as `thronos-regtest-singer`, and the restricted RPC probes still pass. Do not initialize genesis again. When an operator later runs the separately gated Regtest signer command, inspect the displayed transaction and type the short code directly into the Debian VM terminal. The public code is visible; the encrypted key passphrase is still hidden. A wrong code, non-terminal session, expired grant, or failed security check stops before signing.

## Rollback

With the signer stopped, run:

```sh
sudo bash /var/tmp/thronos-visible-confirmation-v0550-p1-r2/thronos-regtest-visible-confirmation-update-v0.5.5.0-p1-r2-debian/rollback-visible-confirmation-root-v0550.sh
```

Rollback verifies the package manifest and root-only backup SHA256 before restoring. It atomically restores the previous CLI, preserves metadata, and repeats isolated imports and identity checks as `thronossigner`. If validation fails, keep the signer stopped and retain the evidence for review.

This package performs no signing, broadcast, genesis initialization, service restart, or production activation.
