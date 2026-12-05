# THRONOS v0.5.5.0 fresh Regtest genesis

This procedure applies only to the separate epoch-1 domain `thronos-earn-regtest-v0550-fresh`. It does not initialize or reset historical v0548 epoch-1 state. All four production flags must remain `0`. No command in this procedure signs a Bitcoin transaction or broadcasts one.

## Trust and binding

Fresh genesis requires all of the following at once:

- The package-pinned v0550 public registry: Authority `thronos-regtest-authority-v0549`, Operator `thronos-regtest-operator-v0550`, and preserved Receipt `thronos-regtest-receipt-v0547`. Existing fingerprints are unchanged.
- Debian's `recovery-inspect` reports exactly `verified_never_initialized`, `candidate_for_fresh_genesis=true`, `open_reservations=0`, and `witness_state=uninitialized`.
- The Windows SQLite witness has no checkpoint, no authority rotation, and no prior genesis authorization.
- The operator reviews that Debian report and types a registry-digest-specific approval phrase. The active Operator and Authority encrypted keys sign the exact domain, epoch 1, registry digest, state report, bootstrap ID, and expiry. This is a new domain authorization; the two new signatures make no claim of continuity with retired Authority or Operator keys.
- The witness stores the signed authorization and the derived genesis checkpoint. The Debian journal stores the identical authorization, genesis ID, authority domain, registry digest, and authorization hash. Both include those fields in every later checkpoint and the local anchor.
- The first journal transition is a one-time witness CAS from the signed genesis checkpoint to the canonical `journal_bound` checkpoint. Grants for this domain use the fresh bundle profile; Operator approval and Authority grant signatures both include the exact fresh domain and v0550 registry digest.

The contract profile identifier and signed data shapes are in [the authorization schema](schemas/thronos-regtest-fresh-genesis-authorization-v0.5.5.0.json).

## Ceremony

Use the already staged v0550 candidate runtime. The in-place upgrader remains side-by-side; do not rerun the full installer, recreate wallets, provision keys, replace the PSBT, or copy runtime files over existing state. Use the `*-fresh.example.json` files as reference and place the local paths in protected host-local configs. The Debian certificate pin and all key paths must match the installed host values.

1. On Debian, before the Windows witness changes, run:

   ```sh
   bash installers/debian/preflight-fresh-genesis-v0550.sh \
     ~/.local/bin/thronos-regtest-v0550 \
     /etc/thronos/regtest-v0550/fresh-signer.json \
     /run/user/$(id -u)/debian-fresh-genesis-preflight.json
   ```

   Read the result. Any `unsafe_or_unknown`, initialized journal, partial file, nonzero reservation, witness outage, or unexpected witness checkpoint means **stop**. Transfer only this public JSON preflight report to Windows using the established local channel.

2. Stop the Windows witness service so the SQLite database can be opened locally. From Windows PowerShell 5.1, run the signed approval and witness step:

   ```powershell
   .\installers\windows\Initialize-ThronosRegtestFreshGenesis-v0550.ps1 `
     -Cli "$env:LOCALAPPDATA\Programs\ThronosRegtestSettlement\thronos-regtest-v0550.cmd" `
     -Config "C:\thronos\regtest-v0550\fresh-authority.json" `
     -DebianPreflight "C:\thronos\transfer\debian-fresh-genesis-preflight.json" `
     -AuthorizationOut "C:\thronos\transfer\fresh-genesis-authorization.json"
   ```

   The CLI displays the Debian state summary, verifies the empty witness, and asks for `APPROVE FRESH REGTEST <pinned-registry-sha256>`. It then prompts separately for each encrypted Authority and Operator key. It writes only the signed public authorization file. The witness initializer rechecks its empty state and consumes the approval exactly once. If it reports any existing state or digest mismatch, preserve the database and stop. Restart the Windows witness service after the script finishes.

3. Transfer `fresh-genesis-authorization.json` to Debian. Initialize only the signer journal:

   ```sh
   bash installers/debian/initialize-fresh-genesis-v0550.sh \
     ~/.local/bin/thronos-regtest-v0550 \
     /etc/thronos/regtest-v0550/fresh-signer.json \
     /etc/thronos/regtest-v0550/fresh-genesis-authorization.json
   ```

   The journal command checks the exact dual-signed approval, v0550 registry, absent local journal/anchor/WAL/SHM/artifact paths, and exact witness genesis. It then binds the journal to the witness with the single `journal_bound` compare-and-set. It does not touch the Bitcoin wallet, reserve accounting, diagnostic journals, PSBT, or production configuration.

4. Run `recovery-inspect` against the fresh Debian config. The expected result is `initialized_synchronized`, epoch `1`, authority ID `thronos-earn-regtest-v0550-fresh`, and a checkpoint carrying `genesis_profile`, `genesis_id`, `registry_sha256`, and `bootstrap_authorization_hash`. The first future payout remains a separate operator-gated Regtest workflow; genesis itself does not authorize or execute a transaction.

## Failure and restart rules

- An expired approval cannot initialize the Windows witness. Once the witness has committed the valid signed genesis, Debian may finish the journal bootstrap from that exact checkpoint after the short approval window; the journal command does not accept a different registry or checkpoint.
- If the process stops after the witness commits the journal-binding CAS but before the local DB advances, reopening the existing local journal completes only the exact signed genesis-to-`journal_bound` transition. If the local DB has already advanced but its anchor was not replaced, `recover-anchor` may repair it only when the independent witness exactly matches the local checkpoint.
- A repeated witness initialization, a second journal bootstrap, changed genesis ID, expired approval before witness commit, changed registry, stale or advanced witness, unexpected epoch, or altered anchor fails closed. Keep all files for investigation; do not delete, restore, or recreate them to make the check pass.
- Existing `thronos-earn-regtest-v0548` epoch 1 is historical and remains paired only with v0547. Its v0550 epoch-2 migration remains governed by the rotation certificate. Any initialized or ambiguous state follows the independent recovery-anchor stop in the recovery runbook; the fresh-genesis signatures cannot authorize recovery of that state.
- Old v0547/v0549 grants remain audit-only. Fresh execution requires the new domain-bound bundle; attaching an old grant or changing its domain label is rejected.

## Side-by-side update

The v0550 upgrade scripts stage the package and candidate launcher under versioned paths and leave the installed v0548 runtime, encrypted keys, Bitcoin Core wallet, databases, signed artifacts, PSBTs, reserves, and active launcher untouched. Keep the candidate command explicit until the genesis inspection is synchronized. No key recreation or wallet migration is part of this bootstrap.
