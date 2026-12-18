# Pair A OPS-1 · Regtest only

This overlay adds a read-only recovery monitor and a guarded launcher for the
existing Windows witness. It does not start a signer, approve grants, sign,
broadcast, initialize genesis or migrate a database. All financial flags stay
off. It requires the exact pinned #1008 runtime and existing protected
credentials. This is a candidate for independent review.

## Preparation

1. Verify the archive SHA256 against the independently obtained release
   checksum before extraction. Verify every file against `manifest.json`.
   Archives contain code only; keep configuration, credentials, wallet, PSBT,
   journal, witness and signed artifacts outside the release.
2. Verify runtime ownership and ACLs, including every Python link, the actual
   interpreter, virtual environment, imported packages and parent directories.
   The service identities must have no write access to runtime or release code.
   Keep the existing virtual environment and links unchanged. Protect config
   against service writes; grant only required read access to credential files.
3. Use separate Windows service and Hyper-V task identities. The latter needs
   Hyper-V rights for the pinned VM only. The witness identity needs access to
   its existing database and TLS key; it must not have wallet signing rights.
   Use a dedicated S4U account only where local policy and credential access
   permit it. Do not put passwords in task arguments. Provision lock files
   beforehand in protected directories, each containing at least one byte.
4. Provision the config from independently verified local state. Required
   fields: `network=regtest`, `epoch=1`, `authority_id`, `registry_file`,
   `registry_pin_file`, `bitcoin_rpc_url` (literal loopback), `bitcoin_cookie_file`,
   `chain_anchor` and `chain_tip` (each with height and hash), `lock_file`.
   The monitor also needs existing `bitcoin_wallet`, `journal_file` and
   `signed_transaction_dir`. Provision the dedicated `thronosmonitor` identity
   with read access only; never grant wallet keys, signing RPC credentials or
   journal write permission. On Debian set `lock_file` to
   `/run/thronos-pair-a-monitor/monitor.lock`; systemd creates this ephemeral
   lock. The monitor needs a separate read-only Core RPC credential.
   Witness needs `witness_database` and `witness_server` keyword arguments
   matching the existing `build_witness_server` interface. Configure only the
   reviewed listener and TLS identities. The schema must match the pinned
   v0550 witness schema.
5. Both health configurations require `m1`: `manifest_file`,
   `root_public_key_b64`, `root_fingerprint`, `minimum_revision`.
   The signer monitor requires `reader` keyword arguments for
   `M1HttpsWitnessClient` (dedicated reader certificate and CA/server pins).
   The witness requires `ops_reader_cert_sha256` for that certificate. Its
   listener denies all reader POSTs and permits only checkpoint, registry and
   breaker reads. Use a distinct certificate, never a signer or M1 certificate.
   An independently authenticated, current,
   closed breaker and matching witness registry are required. If not
   provisioned, the monitor stays unhealthy. Do not invent a breaker or pin.
   Use a separate `vm.json` containing the approved `vm_id` GUID on Windows.

The Debian signer monitor also needs `peer_server` with `address` (an
explicit private IP), `port`, `cert`, `key`, `ca_file` and `client_sha256`.
The Windows witness needs `journal_peer` with the same client argument shape
as `reader`, pointing to the Debian peer. Restrict its firewall to the
Windows host. The peer serves only the local checkpoint over pinned mTLS;
it has no execution endpoint. Provision distinct TLS identities and pins
through the existing independent credential process. A missing peer or
checkpoint disagreement blocks witness boot. This detects a single host
rollback; simultaneous rollback of both hosts requires an independently
retained external high water and manual recovery.

## Read-only checks

Run the staged release with the existing trusted Python, for example on Debian:

```sh
/opt/thronos/fresh/.venv/bin/python -I -B RELEASE/run.py --runtime-root /opt/thronos/fresh status --config /etc/thronos/pair-a-ops/signer.json --role signer
```

Replace RELEASE with the absolute protected release directory. On Windows use
the protected Python executable and `--role witness` with its local config.
Status returns a nonzero exit on uncertainty and prints only codes, role,
height, sequence and count. It never advances the witness or repairs state.
The witness startup preflight checks its local checkpoint and schema without
calling its own listener. The signer monitor compares the independent witness,
anchor, registry and pending signed artifacts. A claimed signing operation,
missing evidence, changed tip, expired breaker or mismatch needs review.
The exact tip is pinned: independently verify and approve a new tip before
updating the protected config. Do not automatically accept a reorganization.

## Windows staging and task installation

Use Windows PowerShell 5.1 in an elevated maintenance session after verifying
the ZIP and extracting into a protected staging directory:

```powershell
Get-FileHash .\thronos-pair-a-ops1-v0560-windows.zip -Algorithm SHA256
.\installers\pair-a\windows\Stage-PairAOverlay.ps1 -Source C:\Staging\Ops -ReleaseDirectory C:\Thronos\OpsReleases -Apply
```

Review the staged release ACLs. Run `PairA-InstallTasks.ps1` from that
release with `-ReleaseRoot`, `-RuntimeRoot`, `-Python`, `-ConfigRoot`,
`-ServiceAccount`, `-VmAccount` and `-Apply`. Paths and identities must be
absolute or locally provisioned as appropriate. It registers startup tasks
with duplicate suppression and three retries; it does not start them.
Stop the old witness first in an approved maintenance window. Do not run two
witness listeners against the same database. VM startup uses only the pinned
GUID and never restores a snapshot. A failed startup stops after bounded
retries; inspect status and intervene manually.

For rollback, export task XML and record the old protected release path
before changes. Stop the new tasks, remove only the newly installed task
definitions, and restore the reviewed prior task XML after verifying the
old release hashes and current witness state. Do not restore an old VM
snapshot or an old witness database. Task registration is not a database
rollback.

## Debian staging and service

Verify the archive first, extract into a root-protected staging directory, and
stop the monitor before switching. The installer checks resolved paths,
verifies release files, runs the local preflight as `thronosmonitor`,
and atomically switches the code symlink. It does not start or enable services.

```sh
sha256sum -c thronos-pair-a-ops1-v0560-debian.tar.gz.sha256
sudo python3 -I RELEASE/installers/pair-a/debian/install.py --install RELEASE --apply
```

After review, install the provided unit as root, run `systemctl daemon-reload`,
then explicitly enable/start `thronos-pair-a-monitor.service` in the approved
maintenance window. The unit runs only the monitor with a read-only system
view, bounded restarts and no new privileges. The existing signer remains
interactive and separately authorized. Check with `systemctl status
thronos-pair-a-monitor`. On failure, stop the unit and use the read-only status
command. Do not reset the journal.

To roll back code, stop the unit and run the installed trusted installer with
`--rollback /opt/thronos/pair-a-ops/releases/RELEASE_HASH --apply`. The
installer checks release hashes and current state before switching. No state
files are replaced. Keep the prior release until independent verification.

## Database backup and migration policy

This release performs no migrations. Both journal and witness schemas are
pinned; any additive or destructive drift blocks startup and code rollback.
Schema changes require a separate reviewed release. Before any future migration quiesce writers, take independent
checkpoint evidence, and use `pair_a_ops.backup` through the trusted runtime
to create a new SQLite backup with its SHA256 and schema digest. The SQLite
backup API includes committed WAL data. Verify a restore with
`restore-new SOURCE NEW --sha256 HASH --schema-sha256 HASH`; it never
overwrites a file. Retain the independent witness and compare its high water
before any manual cutover. An older backup is not safe to activate merely
because its integrity check passes. A schema mismatch or incomplete migration
requires an independently approved recovery plan; never downgrade in place.

## Acceptance and remaining gate

CI exercises synthetic cold boot, lock contention, interrupted claims,
rollback, schema drift and reproducible packages. The existing disposable
Regtest acceptance must be repeated by an operator on the exact integrated
runtime in isolated environments. No live Pair A state is used by this
package. The repository's `tests/live_m2_b36.py` is a separate disposable
Bitcoin Core harness, not proof of B3.8-B or physical Hyper-V boot acceptance.
Require independent B3.8-B evidence, Windows PowerShell 5.1 task/ACL review,
Debian systemd boot testing and witness outage recovery before release.
No automatic signing, broadcast, genesis initialization or production
activation is permitted.
