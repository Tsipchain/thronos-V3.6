# Pair A OPS-1B — Regtest operator runbook

## Scope and trust

This package is a source overlay for the pinned #1009 runtime. It does not install,
enroll, restart, migrate, unlock, sign or broadcast on extraction. Production flags
must remain 0. No automatic execution is added to boot. Use a disposable isolated
pair for acceptance; the acceptance harness deliberately creates test wallets,
mines, signs and broadcasts **only on its new temporary Regtest chains** after
individual terminal approvals. It must never be pointed at existing data. The
22 inventory entries preserve the B3.8-B lifecycle checks. Package pin
verification is an additional prerequisite. No real acceptance or reboot is implied by CI.

Verify the inner archive against its SHA256 sidecar obtained over an independent
trusted channel. Extract into a new root/Administrators-owned directory, protected
from service accounts. Do not execute a package whose checksum or ACL fails.
Use Python 3.12+ with the existing reviewed dependencies (cryptography, jsonschema,
Flask and project dependencies); do not install unreviewed packages on live hosts.
Verify the interpreter and all resolved dependencies are protected against service
account writes, following #1009. Package hashes are not a substitute for host ACLs.

## Enrollment

An operator maps existing services; no discovery result is automatically trusted.
Use the same signed enrollment on both hosts. Review service identity, executable,
configuration, data directory, VM ID, permissions and existing checkpoint against
an independently administered record. Never enroll a mainnet service. Keep the
signed enrollment and configuration in protected locations outside the runtime.
The current v0550 Operator signs the canonical record using the established
controlled signing procedure; do not put private keys or passphrases in commands.
Pin its `hash` in `ops1b.enrollment_hash`, and its absolute path in
`ops1b.enrollment_file`. A changed mapping requires a new signed revision and
independent high water review. Restore of an older protected config must be
checked against the independently retained latest enrollment revision; no local
file can detect simultaneous rollback of both hosts.

Read-only evidence commands (replace paths and names with reviewed values):
```powershell
.\installers\pair-a\windows\Get-PairA-EnrollmentEvidence.ps1 -Kind service -Name $CoreService
.\installers\pair-a\windows\Get-PairA-EnrollmentEvidence.ps1 -Kind task -Name $WitnessTask
```
```sh
"$PY" -I -B "$PKG/run_ops1b.py" describe-systemd --unit "$CORE_UNIT"
"$PY" -I -B "$PKG/run_ops1b.py" describe-systemd --unit "$PEER_UNIT"
```
The signed envelope is `{body,hash,signature}` using existing canonical JSON,
`sign_object` domain `thronos/pair-a/ops1b/enrollment/v1\n`. Body fields:
`profile=thronos-pair-a-ops-enrollment-v1`, `network=regtest`,
`authority_id`, `registry_sha256`, `operator_key_id`, integer `revision`,
UTC `expires_at`, `vm_id` (nonempty GUID), and `roles`. Required roles:
`debian_core`, `debian_peer` (systemd), `windows_core` (service),
`windows_witness` (demand-only task). Optional `authorization_reader_N`
roles must be non-root systemd units. Each systemd mapping includes `kind`,
`name`, `user`, `fragment_sha256`, `exec_sha256`; Windows mappings include
`kind`, `name`, `user`, `definition_sha256`, `acl_sha256`. Core mappings also include
`binary_sha256`, absolute `data_dir`, `config_file`, `config_sha256`.
Windows service digest is UTF-8 PathName; task digest is UTF-8 exported XML.
The ACL digest is UTF-8 SDDL from `sc.exe sdshow` or the task security
descriptor (owner, group and DACL). Review the actual ACL for untrusted
configuration, start and modification rights before signing its digest.
Disable competing automatic monitor triggers before enabling the boot controller;
the controller starts the enrolled read-only monitor after Core is ready.
Systemd execution digest is SHA256 of compact JSON argv from ExecStart, as emitted
by the evidence tool. Enroll only after checking full command lines privately.
Explicit `-regtest` or `-chain=regtest`, `-datadir=` and `-conf=` are required
on Windows; Linux requires explicit datadir and either explicit conf or
`DATADIR/bitcoin.conf`. No includeconf or command-line RPC policy overrides.
The pinned Core config must use `rpcwhitelistdefault=1` and an explicit
whitelist for the monitor credential. Never use Core's admin cookie.

## Boot and recovery

Stage the overlay side by side; preserve #1009 code, state, registry and wallet
paths. Review service definitions and ACLs before manually enrolling them. The
provided systemd unit is an example, not enabled by package extraction. Its
privileged oneshot starts only signed, pinned units; adjust protected paths to the
actual installation and review the unit before installation. Its dependencies
run as their existing non-root identities. The Windows witness task must be
demand-only with no automatic triggers. Set Hyper-V AutomaticStartAction to
Nothing through the separately approved host procedure. Never restore Saved
state automatically. Do not enroll a service that can unlock or execute funds.

```sh
sudo "$PY" -I -B "$PKG/run_ops1b.py" boot-linux --config "$CFG" --apply
"$PY" -I -B "$PKG/run_ops1b.py" status --config "$CFG" --role signer
```
```powershell
.\installers\pair-a\windows\PairA-OPS1B-Boot.ps1 -Python $Py -Config $Cfg
.\installers\pair-a\windows\PairA-OPS1B-Boot.ps1 -Python $Py -Config $Cfg -Apply
```
Windows starts the enrolled Core, starts an Off VM only, waits for Debian Core
and the peer over pinned mTLS, then starts the enrolled witness. Start Debian
first using the above service or the reviewed systemd boot unit. Saved, paused,
conflicting or failed services require manual investigation. All waits are
bounded. The existing monitor uses a process lock. Startup checks the independent
checkpoint, signed chain anchor, registry, breaker, pending artifacts and local
journal without initialization. Ambiguous signing remains blocked. Never reset
or recreate state. Inspect read-only status on both hosts before proceeding.

The Debian peer and Windows witness must use the staged verified
`run_ops1b.py service --service monitor|witness --role signer|witness --config PATH`
launcher with the existing service identities; keep the existing
configuration and state. Configure distinct protected local credentials and
`journal_peer`, `peer_server`, `reader` mTLS identities per #1009. The
reader's server certificate pin and CA must be independently verified. Do not
copy private keys between hosts. The new `tip_control` configuration requires
an independently signed chain anchor and pinned attestor public key and hash;
`chain_tip` must match that anchor. Bootstrap anchor version 1 has a null
`previous_hash`; provision it through independent operator review. The attestor
must be independent of the coordinator and both runtime administrators.
The independent peer exposes only the signed high water via mTLS.

## Approved tip advancement

Do not change a tip simply to clear a health failure. Independently validate the
new chain and have the independent attestor issue a version +1 anchor with
`previous_hash` equal to the prior signed record hash. The current Operator
approves the exact old and new anchor hashes within a maximum 300-second
approval window using the `thronos/pair-a/ops1b/tip-approval/v1\n` domain.
Anchor domain: `thronos/pair-a/ops1b/chain-anchor/v1\n`. The independent peer
must present the new signed anchor. On the other host:
```sh
"$PY" -I -B "$PKG/run_ops1b.py" verify-tip --config "$CFG" --proposed "$ANCHOR" --approval "$APPROVAL" --candidate "$NEWCFG"
```
This verifies exact independent evidence, approval, active Core tip and ancestry,
then writes a NEW exclusive candidate file only. Review and atomically install
the candidate with protected owner and ACL using the approved local config
procedure; coordinate both hosts and retain prior signed evidence. Restart only
the read-only services after review. If the previous block is no longer active,
stop for reorg investigation and independent recovery; there is no automatic
reorg acceptance. Existing high-water checkpoint and witness checks still apply.

## Disposable distributed acceptance

Use the separately isolated internal Hyper-V switch with the approved Pair A
mapping and no Debian default route. Verify both binaries against independent
SHA256 values. The package uses the existing pinned private-link identity; do
not edit that pin to fit a different network. Ports 9444–9447 and 19444 must be
free. The harness launches fresh temporary datadirs with empty config and
stops its own processes. It can take over 120 seconds to test real expiry.
An interactive terminal is mandatory for each sensitive action; decline or
timeout stops the run. Never approve an action without reviewing its operation.
The confirmation token binds the exact arguments. No unattended bypass exists.

```powershell
.\installers\pair-a\windows\Start-PairA-DisposableAcceptance.ps1 -Python $Py -Bitcoind $Core -CoreSha256 $CoreHash -Mapping $Map -Kit $Kit -Evidence $Evidence
```
Transfer the session ZIP using the offline medium only. It contains short-lived
TLS client private keys: treat it as secret; never upload it. Compare the SHA256
displayed on Windows independently on Debian. For an already mounted private
transfer medium, use:
```powershell
.\installers\pair-a\windows\Export-PairA-Session.ps1 -Kit $Kit -Destination $Media -ExpectedSha256 $KitHash
```
```sh
sh "$PKG/installers/pair-a/debian/accept-disposable.sh" "$PKG" "$PY" "$CORE" "$CORE_SHA" "$MAP" "$KIT"
```
The script asks for the Windows digest and explicit start, validates archive
members, and removes its temporary extracted session on exit. Securely dispose
of transferred session material under local policy. The redacted result contains
only scenario names and pass states. Retain private evidence locally. A PASS is
valid only when both sides finish and all 22 entries pass.

## OPS-1B-R1 physical retry — fresh session only

R1 fixes the disposable control exchange, not operational services. The original
100-second synchronous request could expire while the operator was still entering
approvals and leave Windows processing a registration after Debian disconnected.
The old log discarded exception categories and codes, so the exact historical
409 cause is unconfirmed. R1 reports only fixed stage/category/code diagnostics.

Use matching R1 Windows and Debian archives and a newly generated R1 session ZIP;
verify their independent SHA256 pins and manifests before executing. Do not mix
old runners, kits or session roots. Stop any previous disposable session, verify
its temporary listeners/firewall rules are gone, and unmount every layer of the
private transfer medium before reattaching it read-only exactly once. Never
overwrite operational data or run the old session again.

The mutually authenticated control response now streams bounded whitespace
heartbeats (every two seconds while waiting), then exactly one final JSON result.
An idle read times out at 30 seconds; each host session remains limited to 30
minutes and an interactive approval to 180 seconds or a shorter applicable
security deadline. These transport/operator limits never extend the 120-second
grant, evidence TTL, lease or breaker validity. Genesis and grant timestamps are
taken after the required approvals; ticket approvals must fit the fresh evidence
window. If authorization or evidence expires, stop rather than renew or re-sign.
The worker checks the live grant deadline again after a signing-related terminal
approval and before the critical Core RPC.

Registration is consumed before any mutation. A second registration, overlapping
control request, explicit abort, rejection or detected transport disconnect
cancels the run. Cancellation blocks subsequent approvals and RPCs (except
disposable Core shutdown); the temporary cancellation marker is also checked by
fresh worker processes. An RPC already in flight cannot be recalled, and the
whole disposable state is discarded after cleanup. The client attempts one
authenticated abort on failure; it never retries a state-changing request.
If disconnected between requests, the bounded host session must be stopped
or allowed to expire. Do not reuse the console/session after a cancelled prompt.

Keep both terminals visible; review and enter every displayed approval phrase
exactly. A slow or declined approval fails closed. On any failure, collect only
ACCEPTANCE DIAGNOSTIC stage/category/code and cleanup status, never the session
ZIP, certificates, cookie, full raw logs, wallet/receipt keys or transaction
bytes. Verify both processes have stopped and the private temporary network
rules are gone before starting a new session. Windows writes the final redacted
result only after successful final response and disposable service cleanup.
Require Debian final PASS, Windows final PASS and all 22 scenarios in the
redacted result before cold-boot verification. R1 does not authorize a reboot.

## OPS-1B-R2 — observer RPC regression

The R1 physical run reached the independent funded UTXO and journal genesis
then failed closed with `ticket/CONTRACT_REJECTED` before durable M1 proposal.
Source audit identified that the disposable LocalRPC method allowlist omitted
`scantxoutset`, which the existing read-only observer must use to verify the
reserve descriptor. A regression exercises the actual packaged observer and
LocalRPC adapter, with synthetic JSON-RPC responses and no live Bitcoin Core.
The old allowlist reproduces `bitcoin_observer_unavailable`; the R2 allowlist
permits the reserve scan and publishes the signed synthetic evidence.
This fixes a reproducible defect, not proof that no other physical failures exist.

R2 adds only that missing method to the disposable allowlist. It does not
change operational Core credentials or policies, reserve validation, actual
grant expiry, evidence TTL, operator approvals or the 22 scenarios.
Observer and proposal failures report a fixed substage and allowlisted code.
Unknown exception text remains redacted. Use newly built matching R2
packages and an R2 session; do not reuse R1 session material. Require a new
physical PASS and cleanup before cold boot. CI alone is not physical proof.

## Reboot verification and rollback

Reboot is a separately authorized operator action. Record redacted status and
checkpoint sequence on both hosts before and after the reboot. Confirm the same
epoch, expected nondecreasing checkpoint, no unexpected reservations, and no new
signed or broadcast transactions. Check VM state and service identities. If
any dependency, mTLS pin, ACL or anchor fails, stop and investigate. Do not run
genesis, reset databases or retry signing. Disable the newly enrolled boot
trigger before restoring the previous protected code/configuration; verify
package hashes and check schema compatibility. No database migration is part of
OPS-1B. Preserve all durable state and signed artifacts. A simultaneous rollback
requires an independently retained high-water record and manual recovery.

## Configuration contract

The existing signer/witness configuration retains all #1009 fields. Add these
fields locally on each host (paths and pins below are placeholders):
```json
{
  "ops1b": {
    "enrollment_file": "/protected/enrollment.json",
    "enrollment_hash": "sha256:<signed-body-digest>"
  },
  "tip_control": {
    "attestor_public_key_b64": "<unpadded base64url raw Ed25519 public key>",
    "attestor_sha256": "<64 lowercase hex characters>",
    "anchor_file": "/protected/anchor-v1.json",
    "pinned_anchor_hash": "sha256:<signed-body-digest>"
  }
}
```
For version >1 also set `approval_file` and `pinned_approval_hash`. The
anchor body has exactly `profile=thronos-pair-a-chain-anchor-v1`, `network`,
`authority_id`, integer `version`, `previous_hash`, integer `height`,
and `block_hash`. The approval body has exactly
`profile=thronos-pair-a-tip-approval-v1`, `network`, `authority_id`,
`registry_sha256`, `operator_key_id`, `previous_anchor_hash`,
`next_anchor_hash`, `approved_at`, `expires_at`. Hashes and signatures use
the existing canonical JSON and Ed25519 signing contract. Retain all prior
anchors and approvals independently. Pin the latest enrollment revision and
anchor hash outside both hosts; the local software cannot establish freshness
if the entire trust domain is restored together.

The monitor unit must point at the protected extracted package and its existing
protected virtual environment. For Windows the demand-only witness task action
uses the protected Python executable with `-I -B PATH/run_ops1b.py service
--service witness --config PATH --role witness`. Update task definitions only
under separate operator authorization, before signing enrollment. Do not include
credentials in task arguments. The Linux controller accepts only the packaged
read-only monitor command for non-Core units. Its service user must not be able
to write the package, Python environment, configuration, or unit files.

To register the Windows boot trigger after reviewing the signed mapping and
protected paths, run `Install-PairA-StartupTask.ps1 -Python $Py -Config $Cfg
-TaskName $BootTask` for preflight, then repeat with `-Apply`. It refuses to
replace an existing task and does not start it. The startup task runs as SYSTEM;
the enrolled Core service and witness task retain their existing identities.
Install and enable the Linux boot unit only through the separately approved
host change process. The unit is a template and is never enabled by extraction.

For each host, retain local redacted reports before and after an independently
authorized reboot (use `--role witness` on Windows):
```sh
"$PY" -I -B "$PKG/run_ops1b.py" status --config "$CFG" --role signer > before.json
# After the separately authorized reboot:
"$PY" -I -B "$PKG/run_ops1b.py" status --config "$CFG" --role signer > after.json
"$PY" -I -B "$PKG/run_ops1b.py" verify-reboot --before before.json --after after.json
```
The comparison requires unchanged checkpoint, anchor, height and pending count.
Any change requires independent review. Reports are local evidence, not signed
proof; retain them under independent custody.

### Isolated Core observer check

With a locally verified Bitcoin Core 31.0 binary, run:

```sh
python scripts/check_pair_a_core_observer.py --bitcoind /path/to/bitcoind
```

The check starts a temporary, network-disabled Regtest node with wallets
disabled, mines to a public script, and exercises the actual read-only
observer and `scantxoutset` adapter. It removes its temporary data on exit.
Ubuntu CI downloads the pinned release archive and checks its SHA256 before
running this check. The checksum is recorded in the workflow; the release
manifest is also available in the Bitcoin Core guix.sigs repository.

### R3 proposal / durable ACK

The R2 physical report only retained `M1_V3_RECOVERY_REQUIRED`; it did not
retain the original exception. R3 reports fixed labels for phase, reason and
transport with the existing redaction. A reset during a read-only checkpoint
GET reconnects once. Certificate, pin, response, checkpoint and write errors
remain fail closed. An uncertain commit is recovered only by the existing exact
outbox replay and verified receipt path. Do not delete the outbox or reset
either witness.

CI checks the complete proposal-to-durable-ACK path against a fresh isolated
Core 31.0 node, mTLS and SQLite. It uses disposable funding and does not sign
or broadcast a payout. The separate distributed acceptance still requires all
22 scenarios and every manual approval. The evidence TTL is 60 seconds and the
grant remains 120 seconds.

Use matching R3 packages and a fresh disposable session after reviewing both
SHA256 sidecars. Do not reuse R2 session material. If the proposal fails, retain
only the redacted `stage`, `code` and optional `recovery` labels on both hosts.
The R2 report alone cannot establish the physical root cause. Stop on any
checkpoint conflict, pin failure or ambiguous commit; use the existing recovery
procedure. No genesis or operational database reset is part of an update.

### R4 strict X.509 fixture correction

The reproduced Python 3.13 failure was a missing Authority Key Identifier
in the disposable CA/leaf chain. R4 adds CA key usage, subject and authority
key identifiers, and leaf key usage and identifiers to the disposable
generator. The strict regression exercises the actual packaged harness with
the M1 witness, and rejects the M2 certificate on the M1 endpoint. Other
test-only certificate generators were brought into the same strict format.
No verification flags, pins, role checks or operational certificates change.

Use the matching R4 Windows and Debian archives and verify the SHA256 sidecars
and every manifest entry before starting a new disposable session. Run:

    python scripts/build_pair_a_ops1b.py --out ops-artifacts
    python scripts/check_pair_a_ops1b_r4_packages.py --packages ops-artifacts

These are developer build/check commands; operators use the downloaded
archives and the existing preflight and manual approval procedure above.
Do not reuse R3 session credentials. Preserve all 22 scenarios, the 60-second
evidence TTL and 120-second grant lifetime. Stop on certificate, pin,
checkpoint or receipt errors; retain only redacted diagnostics.
