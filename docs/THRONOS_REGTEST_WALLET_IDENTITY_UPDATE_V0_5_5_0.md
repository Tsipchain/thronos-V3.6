# THRONOS v0.5.5.0 Pair A wallet identity update

This is a minimal, offline Debian module update for Pair A's already initialized fresh v0550 Regtest runtime. It corrects the package pin to the existing Core wallet name `thronos-regtest-singer`; it does not rename, recreate, load, or migrate the wallet.

## Pinned identity policy

The signer wallet is an exact package pin scoped to the durable authority domain:

| Authority domain | Required Bitcoin Core wallet name |
| --- | --- |
| `thronos-earn-regtest-v0550-fresh` | `thronos-regtest-singer` |
| `thronos-earn-regtest-v0548` | `thronos-regtest-signer` |

Both `sign_psbt` and `recover_signing` call the same validator before opening the wallet-scoped RPC adapter. A missing domain, typo, or any other wallet name fails with `SIGNER_WALLET_FORBIDDEN`. The update keeps the existing RPC allowlist and loopback restriction unchanged.

## Offline update

1. Transfer the `thronos-regtest-wallet-identity-update-v0.5.5.0-p0-debian.tar.gz` package to Debian using the established local channel and verify its external SHA256 against the separately supplied `.sha256` file.
2. Stop the signer CLI and extract the package in a private temporary directory:

   ```sh
   install -d -m 700 "$HOME/thronos-wallet-identity-update"
   tar -xzf thronos-regtest-wallet-identity-update-v0.5.5.0-p0-debian.tar.gz \
     -C "$HOME/thronos-wallet-identity-update"
   cd "$HOME/thronos-wallet-identity-update/thronos-regtest-wallet-identity-update-v0.5.5.0-p0-debian"
   ```

3. Apply it to the existing side-by-side v0550 runtime:

   ```sh
   bash apply-wallet-identity-v0550.sh . \
     "$HOME/.local/lib/thronos-regtest-settlement"
   ```

   The updater checks the internal manifest, writes a backup of only `workflow.py`, atomically replaces that module, imports the new wallet pin, and tests both domain-to-wallet bindings plus rejection of a substituted wallet. It leaves local host config unchanged because Pair A already names `thronos-regtest-singer`.

4. Run the existing read-only recovery inspection and verify the same fresh genesis ID, epoch 1, checkpoint sequence, registry digest, and synchronized witness/journal. Confirm the dedicated restricted RPC probes still pass. Do not initialize genesis again. Normal transaction authorization remains separately gated; this package performs no signing or broadcast.

To roll back the module update:

```sh
bash rollback-wallet-identity-v0550.sh \
  "$HOME/.local/lib/thronos-regtest-settlement"
```

The backup remains at `updates/wallet-identity-v0550/workflow.py.before`. If the update reports an error, stop the signer and preserve both files for review. Do not edit the journal, witness, wallet, PSBT, key files, or reserve to recover from an update error.

## Preserved controls

Genesis authorization, registry pins, signed transaction binding, lease/fence checks, one-time reservation, durable signing stage, receipt verification, independent witness checks, and recovery-state validation are unchanged. The wallet name is not added as a mutable operator field in the transaction grant. The existing four read-only RPC probes and six forbidden RPC checks retain their current policy. Production financial flags remain off.
