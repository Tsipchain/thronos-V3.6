# THRONOS v0.5.6.0 — M1-S1 security hardening

Status: implementation branch, review required. This is a Regtest-only candidate. No Pair A host was accessed or changed. No signing, grant, broadcast, genesis initialization, or fund movement occurred. Production financial flags remain `0`.

## Preserved baselines

- PR #1003 M1 base: `b71f03e3d31f0cc7999f86eaef24a5df12ba31f6`; reported hosted baseline was 205 tests on Windows and 205 on Ubuntu.
- Pair A live baseline supplied by the operator on 2026-12-08: execution epoch 1, witness sequence 7, confirmed transaction `1422ef74008939b5ab2072814de8ffc78cf508560fe3ac47f95b69514a6897be`, zero open reservations. This work does not establish a new live acceptance result.
- PR #1002 and the M1 branch are not edited by this candidate; this branch is based on PR #1003.

## Security findings and remediation

| Area | Finding | Change in this candidate | Remaining boundary |
| --- | --- | --- | --- |
| D3lfoi | The prior admin blueprint accepted a shared `ADMIN_SECRET` query parameter; credentials in URLs can leak through browser history, proxies, and logs. Governance access had no per-role grants or replay window. | `services/d3lfoi_security.py` adds role-scoped short sessions, PBKDF2 verifiers, 60-second timestamp/nonce validation on every authenticated request (reads included), one-time nonce storage, CSRF on mutations, revocation/rotation, and hash-linked audit events. D3lfoi routes use scopes. Global middleware rejects ADMIN_SECRET-shaped query parameters; D3lfoi also rejects credential-shaped parameters. `governance/d3lfoi_credentials.py` prompts through `getpass`; secrets are not accepted on argv or environment variables. | The audit hash chain lives in the same SQLite database. A privileged attacker able to rewrite the database and restore a matching older copy can rewrite the chain. External audit-root anchoring and a privileged deployment review remain release gates. Do not remove the shared `ADMIN_SECRET` setting from unrelated legacy APIs until those APIs have their own migration plan. |
| Pythia / BTC evidence | Legacy oracle code could label data verified based on a hash string without a trusted signature. Pythia is a coordinator, not an independent evidence signer. | `pythia_node_manager.oracle_verify_data()` now returns untrusted/financially ineligible output. `services/m1_s1_evidence.py` provides a read-only Regtest Bitcoin Core snapshot publisher using an injected OS/hardware signer handle, binds source/service/network/outpoint/chain/reserve/accounting/sequence/times, and stores sequence state in the existing observer DB. Ed25519 evidence is verified against an out-of-band root-signed registry with expiry, revocation, source independence, and witness high-water checks. | Actual source signing keys and independently administered source identities must be provisioned and reviewed outside this repository. The test signer is synthetic. Pythia cannot attest its own evidence. |
| Quorum | BLS checks accepted strings by length; key generation used fixed seed material; quorum agent persisted plaintext private material and automatically signed mempool entries. | `quorum_crypto.py` uses pinned `chia_rs==0.50.0` BLS12-381 AugSchemeMPL, secure entropy, strict key/signature decoding, subgroup parsing, cryptographic single and aggregate verification, duplicate-key rejection, and the augmented scheme for rogue-key resistance. `quorum_agent.py` is inert and fails closed. Validator persistence is public-key-only and rejects malformed keys. | Quorum is explicitly excluded from settlement. A separate cryptographic and consensus protocol review, independent validator-key provisioning, and migration review are required before any quorum production use. |
| M1 witness / circuit breaker | M1 evidence and v0550 execution state must never share authority or checkpoint namespace. Local-only breaker state is vulnerable to rollback. | `services/m1_s1_witness.py` adds a TLS 1.3 mTLS client with CA and server-leaf SHA256 pins and exact `/m1/v1/*` path allowlisting. The existing witness stores evidence checkpoints, registry high-water, and signed breaker high-water in separate M1 tables with monotonic CAS. Existing v0550 execution endpoints/tables remain separate. Monitor verifies breaker signatures, expiry, version chain, quorum of governance domains for closure, and writes exact signed state through mTLS. | The witness durably checks shape, digest, predecessor, and sequence; governance signature verification occurs in the monitoring process. Witness-side independent signature verification and live Pair A certificate enrollment remain hardening/release gates. The synthetic TLS fixture is not live witness acceptance. |
| Windows reservation concurrency | Prior hosted Windows run `48177617378` observed `LOCAL_ROLLBACK_OR_CRASH_DIVERGENCE` and `PermissionError` workers in the independent process test. Reproduction on Linux showed the divergence: a new journal constructor validated the DB/anchor before acquiring the reservation's process lock, so it could inspect the interval after SQLite commit and before witness/anchor CAS. | A re-entrant OS/process lock now covers constructor initialization and consistency validation, every journal checkpoint transition, witness CAS, anchor updates, recovery, reservation, and one-time signing claim. Windows replacement retries are bounded. The one-winner assertion is unchanged and losing workers must return a semantic replay/reservation/signing conflict; rollback divergence is no longer accepted as a race outcome. Worker failures include tracebacks. The strict repeated-process assertion passes on Windows and Ubuntu hosted runners. | The checkpoint race is reproduced and its shared-code cause fixed. The original Windows `PermissionError` did not recur in the current hosted run, so its specific OS-level trigger is not claimed as independently proven. Keep the repeated test and strict one-winner assertion. |

## D3lfoi account and credential operations

Roles and capabilities are fixed in code: `viewer` can read; `operator` can read and chat; `governance_admin` can also change governance; `security_admin` can also administer credentials. Role changes are not allowed through password rotation. Accounts are provisioned locally by a service administrator, not through an unauthenticated web route.

```powershell
python -m governance.d3lfoi_credentials add ops-alice --role operator
python -m governance.d3lfoi_credentials rotate ops-alice --role operator
python -m governance.d3lfoi_credentials revoke ops-alice
```

```sh
python3 -m governance.d3lfoi_credentials add ops-alice --role operator
python3 -m governance.d3lfoi_credentials rotate ops-alice --role operator
python3 -m governance.d3lfoi_credentials revoke ops-alice
```

The tool reads new passphrases twice through hidden terminal input. Rotation increments the credential revision and revokes existing sessions. Revoke disables the account and all sessions. The service stores only a salted PBKDF2 verifier; request passwords and session tokens are never written to audit events. Requests use a per-request timestamp and cryptographically random nonce; all methods require them, and state-changing methods also require CSRF. Migrate one operator at a time: provision a role account, test a read-only route, test the intended role boundary, rotate/revoke the old role account, then review the audit chain. Do not put credentials in a URL, shell command, environment dump, or ticket.

The existing monolith has other APIs that still use legacy `ADMIN_SECRET` body/header authentication. This candidate globally rejects ADMIN_SECRET-shaped query arguments, but does not silently change those unrelated APIs. Keep that legacy secret isolated until their independent replacement and migration are reviewed.

## Verification commands

Use the isolated regression dependencies from `requirements-regtest-runtime.txt`. These commands operate on synthetic fixtures and temporary databases only.

```text
python -m pytest tests/test_d3lfoi_security_s1.py tests/test_quorum_security_s1.py tests/test_m1_s1_evidence_publisher.py tests/test_m1_s1_witness.py tests/test_settlement_intent_m1.py tests/test_btc_observer.py -q
python -m pytest tests/test_regtest_fresh_genesis_v0550.py tests/test_regtest_signed_lifecycle_v0550.py tests/test_regtest_settlement_v0548.py tests/test_regtest_cli_confirmation_v0550.py tests/test_regtest_authority_rotation_v0549.py tests/test_regtest_authority_recovery_v0550.py tests/test_btc_actual_clock_authorization_v1.py tests/test_btc_execution_authorization_v0545.py -q
python -m pytest tests/test_earn_account.py -q
```

Negative coverage includes anonymous and insufficient-role requests, escalation attempts, expired sessions and request timestamps, duplicate nonces for reads and mutations, URL credentials, rotation/revocation, audit tampering, signed evidence forgery/replay/revocation/staleness, reorg/rollback, invalid BLS keys/signatures/subgroups, rogue-key duplicates, wrong mTLS client/server identity, execution-namespace access, monotonic control rollback, crash restart, and conflicting witness state.

## Pair A package preflight, side-by-side install, and rollback

This procedure describes a candidate-only package verification. It does not authorize applying it to Pair A. Keep the existing Fresh runtime, wallet, prepared PSBT, reserve, restricted RPC credentials, journal, witness, registry, epoch 1, and sequence 7 untouched until separately approved live integration testing exists.

1. Copy the ZIP and `.sha256` sidecar through the offline transfer medium. Verify the SHA256 on the destination host before extraction. Compare against the value in the sidecar through an independently transferred channel.
2. Verify the package manifest states `network=regtest`, all financial flags are `0`, `signing_enabled=false`, and `broadcast_enabled=false`. Reject a missing or mismatched manifest.
3. Extract into a new staging directory beside the installed runtime. Do not overwrite `/opt/thronos/fresh`, its `.venv`, symlinks, service account, Bitcoin data, wallets, PSBTs, reserve, journal, witness DB, or registry. Do not run any genesis/bootstrap command.
4. Run compile/import and the package's security test commands under a disposable test profile. Run `python -m pytest tests/test_earn_account.py -q` for the Earn regression. Never point tests at Pair A data paths.
5. Before any future live rollout, an independent operator must compare the exact manifest SHA, trust-key fingerprints, mTLS certificate pins, service-account ACLs, configuration flags, execution namespace, and recovery/rollback behavior. This package has not passed that live preflight.
6. If staging verification fails, stop its candidate process, preserve logs with credential redaction, and remove only the candidate staging directory. Existing runtime and persistent data stay in place. Do not restore or overwrite databases from an older package.

The package builder normalizes checked-out text to LF and uses stored ZIP entries, so line-ending and compressor differences between Windows and Linux cannot change the inner package bytes. A package regression rebuilds twice and checks the manifest and disabled flags. The archive is a review artifact, not an installer that mutates a live host. Hosted Actions artifacts are outer ZIP archives; compare the sidecar SHA256 of the inner Regtest package when checking the actual package.

## M2 readiness

**M2 is not ready to enable signing.** The synthetic Windows/Linux and Earn regressions pass, but release still needs independently administered evidence-source key provisioning and registry fingerprints; witness-side verification of governance signatures or an independently approved trust boundary; live Pair A mTLS certificate enrollment and read-only preflight; external anchoring for the D3lfoi audit root; a migration plan for unrelated legacy `ADMIN_SECRET` endpoints; independent BLS/consensus review and validator-key provisioning; a reviewed circuit-breaker governance and recovery procedure; and live operator acceptance. M1 remains a proposal-only monitor. No financial authorization is derived from these changes.
