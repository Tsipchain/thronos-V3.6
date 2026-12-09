Warning: truncated output (original token count: 19673)
Total output lines: 489

# THRONOS master status — v0.5.4.5 Regtest execution authorization

Updated: 2026-12-04 (UTC)

## Critical addendum — Windows durable-authority concurrency failure

At PR #1000 head `1da71512aa29e3849814e425efd3ac9e25982d84`, hosted Windows Server 2025 / Python 3.12 job `144933955856` in run `47301517347` reported `1 failed, 38 passed`: `test_independent_process_concurrency_has_one_checkpoint_winner` counted two successful responses.

The failure signature is reproducible without a double checkpoint commit: `checkpoint_cas` intentionally returns its cached success for an identical `request_id` and payload. Two independent processes using the same request ID therefore both receive success while the SQLite journal contains one checkpoint. The old test minted IDs using `time.time_ns()` and did not coordinate or report workers' IDs, so the failed Windows log cannot establish whether that exact pair collided. The reproducer confirms a test attribution/synchronization defect: success responses are not equivalent to distinct CAS commits when request IDs can replay. No authority double-commit has been reproduced.

The fix uses parent-assigned, distinct request IDs and a three-party barrier (two workers plus the parent). The CAS write now also includes the expected sequence and checkpoint hash in the SQL `UPDATE` predicate and checks the affected-row count inside the `BEGIN IMMEDIATE` transaction. A deliberate same-ID multiprocessing test preserves and documents the valid replay case. The distinct-ID CAS race repeats ten times per run and requires exactly one success, one `STALE_CHECKPOINT`, and one persisted checkpoint. The execution profile adds five process races each for competing outpoint reservations and the one-time signing claim, asserting one committed winner and a single durable journal transition.

Linux local targeted verification: **35 passed** (including ten distinct-ID checkpoint races, the duplicate-ID replay reproduction, five reservation races and five signing-claim races); Python compilation and `git diff --check` passed. Hosted Actions run [#307](https://github.com/Tsipchain/thronos-V3.6/actions/runs/47319215527) passed on code commit `0aa5628db35099f12a36d649c8e47be5f5489988`: Windows Python 3.12 durable-authority job **64 passed**; Linux BTC/authorization job **126 passed**, Earn regressions **546 passed**, and provider lifecycle Node tests passed. Run [#308](https://github.com/Tsipchain/thronos-V3.6/actions/runs/47319774983) also passed both jobs on PR head `c841b2a7e27d2f2261c2b0344fcd1badaefde205`; its Windows job had **64 passed**, and its Linux job had **126 BTC/authorization + 546 Earn tests passed** plus the Node checks. The prior run #305 alone did not meet this gate because its Windows job omitted `test_btc_execution_authorization_v0545.py`.

The hosted Windows and Linux CI gate has passed. The Regtest execution signer remains disabled. No signing, broadcast, merge or deployment was performed. All production financial flags remain `0`.

## Scope and relationship to PR #998

* Parent PR: [#998](https://github.com/Tsipchain/thronos-V3.6/pull/998), currently open and Draft.
* Parent head at start: `a1664063464befbb1a120e5fbcdc2ad153f23e6d`.
* Extension branch: `codex/earn-regtest-auth-v0545-20261204`.
* Profile: `earn-btc-regtest-execution-authorization-v0.5.4.5`.
* This is additive fixture and contract work. It leaves the existing backend, diagnostic services, journals, payout engine and Bitcoin observer in place.
* Separate Draft PR: [#1001](https://github.com/Tsipchain/thronos-V3.6/pull/1001), based on the PR #998 head branch so its diff contains only this extension.
* Code-bearing authorization commit after upload correction: `d4a5c4d66b4efc3b200cd51a2fe1813da609e2bc`.
* Concurrency/CAS correction commit: `0aa5628db35099f12a36d649c8e47be5f5489988` (hosted run #307 passed).

## Bound Regtest transaction

| Field | Bound value |
| --- | --- |
| Bitcoin Core / network / tip | `31.0` / `regtest` / height `131` |
| Tip hash | `2d7106d19a432b5253a7b61d35438fcd41d7c4bbdd017b1d7f37b5df92149ae2` |
| Dedicated input / amount / confirmations | `8ea4ff9da829b2bafa4c4438db6b91344b8bfc694d6af20ea410fc1e5e3b53b3:0` / `1,000,000` sat / `6` |
| Destination / payout | `bcrt1qq3maztre8yu3wj6yn3p4rvwwv8h54ty80gquyw` / `125,000` sat |
| Change / amount | `bcrt1qlxekwxtvrdz7p4ma8n5k94wy4vpsjv0lllj29v` / `874,500` sat |
| Fee / fee cap | `500` / `500` sat |
| Unsigned txid | `1422ef74008939b5ab2072814de8ffc78cf508560fe3ac47f95b69514a6897be` |
| Unsigned transaction digest | `sha256:4262baab602f69b5a7d2f64033c7a2f891540344e41ce242ea942430a99bd0f1` |
| Prepared PSBT digest | `sha256:f3cf80becf796736a4b5903e893db9e479900b2e8fdc67f22b13635b884a66d8` |
| Local signer reserve | `1,000,000` sat; required reserve `125,500` sat |
| Protected Earn reserve | `999,599,154` sat; transaction delta `0` |

The Windows wallet remains watch-only with no private keys. Supplied node, UTXO and reserve facts are fixture inputs; this contract does not independently query either Bitcoin Core node.

## Contract delivered

* Distinct local Ed25519 keys for the execution authority, explicit operator approval and signer receipt; only public verification keys appear in fixture artifacts.
* Signed approval and grant bind the exact PSBT/transaction digests and txid, outpoint, scripts, amounts, fee cap, reserve domain, signer, lease and fence.
* Durable outpoint reservation and one-time `signing_started` claim; expired, revoked, conflicting and repeated signing attempts fail closed.
* Signed execution receipts and monotonically versioned, idempotent settlement events bind the accepted receipt, txid, raw transaction hash and confirmation evidence.
* Crash recovery and independent rollback-witness requirements are documented. The same-host fixture anchor is explicitly not production rollback protection.
* No Bitcoin RPC, private BTC key, PSBT signing command, broadcast command or backend signing endpoint was added.

## Changed files

* `.gitignore` — allowlist only the new authorization schema and fixture examples.
* `.github/workflows/earn-account-tests.yml` — include the execution contract and repeated process races in Linux and Windows CI; trigger this workflow for master-status changes.
* `THRONOS_MASTER_STATUS.md` — this bounded status record.
* `docs/EARN_BTC_EXECUTION_AUTHORIZATION_V0_5_4_5_REGTEST.md` — transaction binding, key roles, approval, reserve, recovery, independent rollback and Debian integration instructions.
* `docs/schemas/earn-btc-execution-authorization-v0.5.4.5-regtest.json`.
* `docs/schemas/earn-btc-execution-receipt-v0.5.4.5-regtest.json`.
* `docs/schemas/earn-btc-settlement-event-v0.5.4.5-regtest.json`.
* `docs/examples/earn-btc-execution-authorization-v0.5.4.5-regtest.json`.
* `docs/examples/earn-btc-execution-authorization-v0.5.4.5-vectors.json` — independent grant, operator approval and receipt verification vectors.
* `tests/fixtures/btc_execution_authorization_v0545.py` — isolated fixture-only reference contract; no backend changes.
* `tests/test_btc_execution_authorization_v0545.py` — exact binding, negative, concurrency, restart, replay, rollback, schema and no-RPC coverage.
* `tests/test_btc_actual_clock_authorization_v1.py` and `tests/fixtures/btc_actual_clock_authorization_v1.py` — distinct-ID synchronized CAS races, duplicate-ID replay reproduction, and explicit SQL compare-and-swap.

## Verification

Local verification on the task checkout:

```text
Python compile: passed
BTC authorization, durable authority, payout-engine and prepared-registry suites: 123 passed
Published Ed25519 verification vector: verified=true; signing=false; broadcast=false
git diff --check: passed
```

Before this addendum, GitHub Actions run [#305](https://github.com/Tsipchain/thronos-V3.6/actions/runs/47314395106) passed the Linux BTC/Earn suites and the Windows durable-authority job. Its Windows command omitted the v0.5.4.5 execution suite and therefore did not meet the new gate. Runs #307 and #308 verify the CAS, reservation and signer-claim test suites on both operating systems. Existing diagnostic fixtures and journals remain intact.

## Financial safety state and remaining gates

These flags remain `0`:

```text
EARN_BTC_EXTERNAL_CASHOUT_ENABLED=0
EARN_BTC_AUTOMATIC_PAYOUT_ENABLED=0
BTC_DEPOSIT_DELIVERY_ENABLED=0
CREDIT_ENABLED=0
```

The non-public authority seed is not committed. Independent reserve verification, an external rollback witness, signer integration review, actual Regtest signing/broadcast evidence and financial activation remain out of scope. The extension stays Draft until review and CI complete.

## v0.5.4.8 integrated settlement signer — additive Regtest package

Updated: 2026-12-04 (UTC)

This separate package is based on PR #1001 final verified head `5795d848843e9e580dc8783d127a4fae3e3b7cba`. The new branch is `codex/earn-v0548-integrated-settlement-20261204`; it does not change or retarget PRs #997–#1001. PR #1001's fixture and diagnostic journals remain in place. The v0.5.4.8 runtime profile adds a distinct durable execution journal because signing, broadcast, and checkpoint transitions have different retention and crash-recovery requirements from fixture diagnostics.

### Public role registry

The attached v0547 ZIP is pinned by archive, manifest, registry and public-key fingerprints. It contained three raw 32-byte Ed25519 public keys only; no private/encrypted key files were read. The manifest identifies role filenames but does not state legal identities or validity dates. Role labels below are package role names; the one-year validity interval is a local profile policy, not source-manifest evidence.

| Role | Key ID | Pinned public-key SHA256 |
| --- | --- | --- |
| Authority | `thronos-regtest-authority-v0547` | `1643f22d947d2a7d9c55f2656faaa6a374f1adbda0d018b2ade31f37d21ae550` |
| Operator | `thronos-regtest-operator-v0547` | `0c1a896e0f1fe387b13c070ad4204f25d392625952fd29f23f796f926f10b941` |
| Signer receipt | `thronos-regtest-receipt-v0547` | `2220387edc8457e92546a5b526b75161be9ed6d8f16d8fae70fa1dcf13027ec6` |

Registry JSON SHA256: `842f72c6ed0a2cddb45785a459383e6aba2be5a2730ac9881013616efe052fb4`. Source manifest SHA256: `1f335c6006e165543a202ecb338d0c49f46b47ecf4349385dd081b28964cb36e`. Source ZIP SHA256: `4978438be97cf1b03e5d35be95f4a1f69f607ab2e41e1160e5333f2235ecdb27`.

### Integrated package and gates

* Windows operator/authority and Debian signer CLIs share signed exact-transaction contracts and the pinned public registry. Private/public correspondence is checked locally with encrypted private keys and hidden passphrase prompts; no secret is included in source or build artifacts.
* Explicit operator approval precedes an authority-signed grant. The grant binds the prepared PSBT and unsigned transaction digests, txid, sole outpoint, network and exact tip, destination/change scripts and amounts, fee cap, signer and reserve domain, lease, executor and fence.
* SQLite reservation and one-time signing claim use `BEGIN IMMEDIATE`, unique constraints and sequence/hash compare-and-swap. A separate Windows mTLS witness must accept authenticated monotonic checkpoints before the signing claim or settlement transition is usable.
* Debian verifies the exact PSBT and UTXO with its loopback Bitcoin Core 31.0 node, stages `walletprocesspsbt` output before finalization, and persists the raw signed transaction and receipt. Windows independently verifies the signed bytes, checks `testmempoolaccept`, requires a typed transaction-specific broadcast confirmation, then reconciles at six confirmations. Settlement events are signed and idempotent.
* Crash recovery never makes a second signing attempt. Missing, stale, ahead, forked or mismatched checkpoints fail closed. Reorg evidence emits `reconciliation_required`; confirmed evidence is not silently rewritten.
* Synthetic tests use fake Core RPC and do not contact either user's Regtest node. No real PSBT signing, transaction broadcast, merge or deployment was performed. The live Regtest workflow remains a separately gated operator procedure.
* The offline Debian bundle can be built in CI. The ISO builder requires an operator-provided Debian ISO, independently trusted SHA256, and `xorriso`; no base ISO was supplied, so no ISO image was produced in this implementation.

### Local verification and hosted CI

Local verification on the task checkout: **55 passed** across the v0.5.4.8 synthetic integration suite and the preserved v0545 execution-authorization / actual-clock suites; Python compilation passed; Debian installer shell syntax passed; `git diff --check` passed; registry hash/fingerprint verification passed. This includes repeated cross-process reservation and one-time signing-claim races, synthetic sign/recovery/broadcast/reconcile flow, six-confirmation event import, expiry, revocation, replay, fencing, CAS and rollback negatives.

Separate Draft PR: [#1002](https://github.com/Tsipchain/thronos-V3.6/pull/1002), stacked on PR #1001's verified head. GitHub Actions run [#47349359731](https://github.com/Tsipchain/thronos-V3.6/actions/runs/47349359731) passed both hosted jobs on implementation head `2fa737a4ea072276e43bd581776493cf7a395f87`: Windows Python 3.12 integration and installer smoke test **passed**; Linux Python 3.12 integration and offline Debian install **passed**. Both jobs ran the synthetic v0548 and preserved v0545 authorization/concurrency suites. Workflow artifacts were uploaded: Windows installer bundle, artifact ID `15850571119` (SHA256 `daf0f6af57069ec9fbbb7ef6c256b7cea7a74eef47ad7ab8c74facdb0eaa3bd7`); Debian offline bundle, artifact ID `15850111668` (SHA256 `87d5c2d46d428f3503d1681dbde7dc4e5be74fef78e05375311b2781217addd6`). The inherited Earn regression workflow run [#47349359441](https://github.com/Tsipchain/thronos-V3.6/actions/runs/47349359441) also passed both Windows durable-authority and Earn account/wallet-link jobs. The new Windows/Linux gate is green; the real local Regtest signer remains disabled pending the operator installation and review gates below.

All production financial flags remain `0`: `EARN_BTC_EXTERNAL_CASHOUT_ENABLED`, `EARN_BTC_AUTOMATIC_PAYOUT_ENABLED`, `BTC_DEPOSIT_DELIVERY_ENABLED`, and `CREDIT_ENABLED`. This Regtest package does not activate production flows.

### Changed files

* `.gitignore`; `.github/workflows/regtest-settlement-v0548.yml`; `THRONOS_MASTER_STATUS.md`.
* `thronos_regtest_settlement/{__init__,security,registry,protocol,bitcoin,witness,journal,workflow,cli}.py`; `requirements-regtest-runtime.txt`.
* `config/regtest-v0547/{trusted-regtest-registry.json,trusted-regtest-registry.pin.json}`; `config/regtest-v0548-intent.example.json`; `config/debian-signer-v0548.example.json`; `config/windows-operator-authority-v0548.example.json`.
* `docs/THRONOS_REGTEST_SETTLEMENT_SIGNER_V0_5_4_8.md`; `docs/examples/thronos-regtest-v0548-verification-vectors.json`; seven `docs/schemas/thronos-regtest-*-v0.5.4.8.json` contracts.
* `tests/test_regtest_settlement_v0548.py`.
* `installers/build_v0548_artifacts.py`; `installers/windows/Install-ThronosRegtest.ps1`; `installers/debian/install-offline.sh`; `installers/debian/build-offline-iso.sh`.

### Remaining blockers and production roadmap

The hosted Windows/Linux CI gate must pass before any local signer enablement. Local operators must install the trusted registry, verify private/public correspondence on their respective hosts, provision mutually authenticated witness TLS in separate administrative/backup domains, and independently reverify both Bitcoin Core nodes, the exact tip, UTXO, reserve, and prepared PSBT. The real Regtest workflow still requires a human operator's explicit approval and typed signer/broadcast confirmations. This task does not perform those actions.

BTC Pledge, Bridge deposits, Bridge withdrawals, Earn BTC Cashout, and System Wallet settlement remain separate production release tracks. Each needs its own reserve and accounting domain, independent attestations/witnessing, recovery/reorg policy, security and operations review, staged limits, and explicit production approval. See `docs/THRONOS_REGTEST_SETTLEMENT_SIGNER_V0_5_4_8.md` for the release-specific gates. All remain **NO-GO**.

## v0.5.4.9 controlled Regtest Authority rotation — Draft PR #1002 extension

Updated: 2026-12-04 (UTC)

This change extends the existing Draft PR #1002 branch and keeps its v0.5.4.8 execution backend, diagnostic fixtures, and journals. PRs #997–#1001 remain unchanged. The two installed v0.5.4.8 runtimes were not accessed or modified by Codex.

### Verified public registry

The attached public-only v0549 archive contained exactly three Ed25519 public keys and `registry-manifest.csv`; the manifest SHA256 entries match the included key files. No private/encrypted key or passphrase was read. The new Authority key is pinned under the distinct ID `thronos-regtest-authority-v0549` at `sha256:67d60ed91cf8f74d5cc563454dcfd738db9911aec3b56718ccce43db63ba96ec`. The Operator and Receipt IDs and fingerprints are unchanged.

| Registry evidence | SHA256 |
| --- | --- |
| Normalized v0549 registry | `sha256:8b3d6f4d5e67dfb5b4a32e5fbb2831498359d9df1547facb74cff48a5225f992` |
| Source manifest | `sha256:71edf7334116542fe0beefed37dd4f8d1cc31772e0b1cd313dabb82b44faa4d4` |
| Source public-only ZIP | `sha256:4611076f2abae7107ab5c2239741ca4dd782d7f55587c9c08f593a257d5ecb9b` |

The v0547 registry remains pinned for historical verification only. Current CLI execution config loading requires v0549, journal reservation enforces the registry/epoch pairing, and retired grants cannot be reserved or executed. Historical grants, receipts and events retain a separate audit-only verifier which explicitly returns `executable: false`.

### Rotation and data preservation

The only allowed migration is authority ID `thronos-earn-regtest-v0548`, epoch 1 to epoch 2. Epoch 2 cannot be bootstrapped. Before certification, the existing Debian signer must have no open reservation, signed, broadcast, or reconciliation work; a Receipt-signed zero-open quiescence checkpoint freezes epoch-1 execution. The Windows operator and new Authority then sign a certificate binding both pinned registries, preserved role identities, the exact source checkpoint, the quiescence evidence, and retired-grant policy. The Windows witness commits first; the existing Debian journal is migrated second with a conditional SQLite update and a durable certificate record. A Receipt-signed epoch-2 migration attestation is verified against the independent witness before launcher activation.

If quiescence SQLite commits before its witness CAS or anchor replace, rerunning `rotation-quiescence` with the exact same rotation ID safely completes only the canonical zero-open checkpoint when the witness is at its exact predecessor or target. If the witness commits before the Debian migration, rerunning the exact certificate safely completes the journal migration. If migration SQLite committed but the anchor replace did not, recovery verifies the saved certificate and repairs the anchor. Any unrelated, behind, ahead, forked or conflicting checkpoint fails closed; ordinary epoch bootstrap cannot reset it. The in-place upgrade scripts reuse the installed virtual environment, stage code and public registry side-by-side, and leave the active launcher untouched until proof verification. They do not overwrite configs, encrypted keys, Bitcoin Core wallets, PSBTs, signer database contents, signed artifacts, or reserve records. Rotation changes only journal checkpoint/migration rows and the independent witness checkpoint.

### Verification and artifacts

Local verification: **66 passed** across the v0.5.4.8 synthetic integration suite, v0.5.4.9 rotation suite, and preserved v0545 actual-clock/concurrency and execution-authorization suites. The prior independent-process checkpoint CAS test repeats ten synchronized races; the new rotation suite repeats eight reserve/quiescence races, both quiescence crash windows, and verifies that a valid anchor is not redundantly replaced. Python compilation, public-registry import/pin verification, Debian shell syntax and `git diff --check` passed. A Debian side-by-side staging smoke test verified v0549 and confirmed sentinel wallet, PSBT, journal, reserve files and the active launcher hashes stayed unchanged.

Direct v0.5.4.9 bundles built locally (SHA256 is for the installer file itself, not an outer Actions archive):

| Package | Size | SHA256 |
| --- | ---: | --- |
| Windows ZIP | 4,242,025 bytes | `157a8cfc404ca69679bf62640d2085183bbe3fa77d20d330d034bdc7a89a8325` |
| Debian tar.gz | 5,583,827 bytes | `95c9dbf220dce1ce0342cfacf1de84edb25f3842aa1ab935ca81f921537fc32a` |

Hosted workflow 47431217335 passed on the authority-rotation fix commit `1abc13de7bd35d623dc32e96ef09d03aa0c2d8d8`: both Windows and Linux passed all 66 tests, built their offline bundles, and passed in-place staging/sentinel checks. The Windows run confirms the anchor replacement race is fixed. Its workflow artifacts are Windows ID `15892593425` and Debian ID `15892473470` (retention through 2027-01-03). The separate Earn Account Regression run 47431217279 also passed its Windows durable-authority job; its Earn account job is tracked independently. Earlier workflow 47430366790 exposed the anchor-file race (1 failed, 64 passed): quiescence rewrote an already-valid local anchor before taking the SQLite writer lock, and that redundant `os.replace` collided with the winning reservation's anchor replacement. The durable checkpoint CAS remained serialized. The fix validates an already-current anchor without rewriting it and repairs only an invalid anchor after confirming exact agreement with the independent witness; a focused regression asserts the valid-anchor path performs only the one final checkpoint write. Workflow 47429980436 had passed its suite but its later repeat was needed to expose this Windows-only race. Workflow 47429587148 initially passed tests but failed bundle creation because the Windows v0549 example was excluded by the credentials ignore rule; the public example and explicit ignore exception were added. No v0549 private/public correspondence check was performed by Codex; that remains a local operator command on Windows and Debian using the encrypted keys.

No live Regtest quiescence, key rotation, Bitcoin transaction signing, broadcast, merge, deployment, or financial flag activation was performed. The nodes, wallets, PSBT, database and reserves remain as locally configured. Production financial flags remain `0`. BTC Pledge, Bridge deposits, Bridge withdrawals, Earn BTC Cashout and System Wallet settlement remain separate **NO-GO** production tracks with distinct reserve/accounting domains and their own release gates.

## v0.5.5.0 controlled Authority and Operator recovery — PR #1002 extension

Updated: 2026-12-05 (UTC)

### Verified registry rotation

The public-only `registry-v0550.zip` was read from the provided workspace attachment. It contains exactly the three public `.b64` role keys and `registry-manifest.csv`; each archive entry digest matches the manifest. The normalized package pin is `sha256:da09c45e69f7126441103512a2753a59b21583dc3e142faa03af5da5f74fe874`; source manifest SHA256 is `sha256:0f99b3fbbd2e970d2e88e88bdf9dcbfa21a168101ef5516d26cae20698a1bfe6`; source ZIP SHA256 is `sha256:849297294208b33c8da925ff3b738ee557f5bebe19da6427e7a5fca9c42d07fd`.

| Role | Active ID | Fingerprint | Result |
| --- | --- | --- | --- |
| Authority | `thronos-regtest-authority-v0549` | `sha256:67d60ed91cf8f74d5cc563454dcfd738db9911aec3b56718ccce43db63ba96ec` | Preserved from the verified v0549 public identity |
| Operator | `thronos-regtest-operator-v0550` | `sha256:a8b2b21997a085b4149d17db8f467a9eee9c45eb7d0f1a98c04119afcae6478a` | New active key ID/fingerprint; old Operator is audit-only |
| Receipt | `thronos-regtest-receipt-v0547` | `sha256:2220387edc8457e92546a5b526b75161be9ed6d8f16d8fae70fa1dcf13027ec6` | Preserved |

No private or encrypted key files or passphrases were read. The new Operator private/public correspondence check remains a local-only operator check; v0550 archive contains public keys only.

### Recovery gate and local state

The former Authority and Operator credentials cannot prove continuity. The new Authority and Operator signatures are acknowledgments, not evidence that the retired identities authorized recovery. Any initialized signer journal/witness therefore requires a third, independently administered recovery trust anchor, pinned through a governance/recovery source outside both the signer and role-key custody domains. No such fingerprint or signed recovery authorization has been supplied. If the integrated journal/witness is initialized or ambiguous, the migration must stop. The package verifies no state by assumption and does not run migration or activation.

The local facts remain: Windows v0549 candidate staged; Debian v0548 installed; v0549 epoch migration not run; v0548 journal/witness initialization unconfirmed; diagnostic journals, Bitcoin Regtest wallet, reserve, and prepared PSBT remain untouched. `recovery-inspect` classifies only the configured integrated settlement database, its anchor/sidecars/artifact path, and the independent witness. It returns `verified_never_initialized` only when every specified local state path is absent and the witness explicitly reports uninitialized; witness outage, partial paths, divergent checkpoints, unknown state, or unsupported epoch return `unsafe_or_unknown`.

The initialized recovery certificate binds both registry digests, exact checkpoint, 1→2 epoch, recovery ID and expiry, retired/active key IDs and fingerprints, preserved Receipt, Receipt-signed zero-open quiescence evidence, and signatures from the independent anchor plus new Authority/Operator. Only the independent anchor establishes the extra continuity authorization. The target checkpoint must advance once from the exact quiesced checkpoint. A certificate that lacks the separate anchor, is expired, conflicts with current state, or uses old registry identities is rejected. The read-only verifier reports `executable: false`. No independent recovery fingerprint has been supplied or package-pinned; the verifier now rejects every initialized recovery request with `INDEPENDENT_RECOVERY_ANCHOR_NOT_PINNED`, even if the caller passes a self-selected fingerprint alongside the certificate. A future reviewed release must add the anchor only after the external trust source is established. This candidate intentionally contains no command that mutates an initialized journal/witness without the separately authorized atomic recovery service.

### Candidate packaging and CI

The v0550 packages are staged side-by-side under versioned paths. Their installer manifest is verified before extraction; active launchers, configs, encrypted keys, Bitcoin files, historical diagnostics, prepared PSBT, signer database, and reserves are not copied or rewritten. Windows PowerShell 5.1 compatibility changes the Python dependency check to `split(chr(46))`; the new hosted Windows job explicitly asserts Windows PowerShell 5.1 and runs the side-by-side installer with state sentinels. Linux also runs the synthetic recovery, v0549 history, v0548 integration, and preserved Bitcoin authorization regressions and builds/stages the Debian bundle. The existing Earn Account Regression workflow is triggered by this status update and continues its Windows durable-authority plus Earn regression jobs.

Local final-source verification: **75 passed** across v0550 recovery, preserved v0549 rotation, v0548 integrated settlement, and both v0545 authorization/concurrency suites. Python compilation, registry/schema validation, Windows and Debian bundle manifest verification, `git diff --check`, and Debian side-by-side staging passed; sentinel wallet, PSBT, journal, reserve,…5673 tokens truncated…CI now uses Debian Trixie with the matching Python 3.13.5 path. Other fixture corrections were: install wheels inside an isolated venv rather than relying on unsupported pip flags; resolve dependencies for the matching Debian platform rather than excluding the cffi wheel with cross-target tags; start the import probe at / so checkout ownership does not contaminate the root-owned path check; skip only Python's <stdin> and <string> pseudo-origins; and make the rollback sentinel a valid importable module. These corrections preserve the production path, ownership, import-origin, signer write-access, atomicity and rollback checks.

### Package and hosted verification

The final offline Debian package was built reproducibly, compared byte-for-byte across builds, checked against its sidecar, and independently extracted from the hosted artifact. The direct inner tarball is 15,551 bytes, SHA256 b1aec4dfeba860e4e849d0f79ab1ae05a9c32e541b3655d0ff3c53151dcd12ad. This is the direct tarball checksum, not the outer Actions ZIP checksum. Artifact 16004929927 contains that tarball and its SHA256 sidecar; the outer ZIP SHA256 is 992dd4ad81cc9d317d50754a5315746fccb9aba3c05c34a37985f0151e41247d.

Hosted runs on implementation head 8f8f2e870dec366094a5f80cb41d14227e701c1c all passed:

- v0550 run [47693943793](https://github.com/Tsipchain/thronos-V3.6/actions/runs/47693943793): Windows PowerShell 5.1 integration job 146222516746 passed 87 tests; Linux integration/offline-upgrade job 146222516700 passed 87 tests; dedicated Pair A root updater job 146222516419 passed on Debian Trixie / Python 3.13.5, including package build, exact path validation, signer import, atomic apply, SHA-verified rollback and state/link preservation.
- v0549 compatibility run [47693943929](https://github.com/Tsipchain/thronos-V3.6/actions/runs/47693943929): Windows job 146222517076 and Linux job 146222516834 each passed 66 tests.
- Earn regression run [47693943859](https://github.com/Tsipchain/thronos-V3.6/actions/runs/47693943859): Windows durable-authority job 146222516717 passed 64 tests; Earn regression job 146222517010 passed 126 BTC/authorization tests and 546 Earn tests, with provider lifecycle checks.

Changed files for P1-R1: .github/workflows/regtest-settlement-v0550.yml; installers/debian/validate-wallet-identity-python-v0550.sh; installers/debian/apply-wallet-identity-root-v0550.sh; installers/debian/rollback-wallet-identity-root-v0550.sh; installers/build_wallet_identity_update.py; docs/THRONOS_REGTEST_WALLET_IDENTITY_UPDATE_V0_5_5_0.md; and this status record.

The package and automation are for operator-reviewed offline installation only. Codex did not access or modify Pair A hosts. Pair A epoch 1/checkpoint 1, wallet, restricted RPC credentials, journal, witness, registry, PSBT and reserve remain as reported. No signing, broadcast, genesis initialization, financial flag activation, merge or deployment was performed. Production flags remain OFF.


## v0.5.5.0 P1-R2 — visible transaction confirmation for offline VM operation

Updated: 2026-12-08 (UTC)

### Pair A finding and bounded correction

Pair A reported that the existing exact transaction confirmation was blocked by hidden terminal input and unreliable Hyper-V clipboard transfer. P1-R2 changes only the interactive CLI confirmation path and supplies a minimal atomic Debian module update. Public transaction confirmation now requires an interactive TTY and uses visible terminal input. Private Authority, Operator and Receipt passphrases remain on hidden `getpass` input; a getpass echo-fallback warning fails closed. No passphrase is displayed or accepted through the public confirmation prompt.

Before confirmation, the CLI verifies the signed bundle and displays the transaction-bound summary, including the complete outpoint, network/domain, destination and payout, change output, fee policy, full unsigned txid, PSBT digest, reserve domain, fence, grant identity and expiry. The offline-friendly phrase is `SIGN <16 uppercase hex characters>` or `RECOVER SIGN <16 uppercase hex characters>`. Its 64-bit value is domain-separated and derived from the action, canonical full-intent hash, signed grant hash and full txid. It is a human typing aid, not authorization or a secret. After acceptance, the unchanged signing workflow still receives and validates its original full-txid confirmation phrase. Grant lifetime remains 120 seconds. Approval, reservation, registry, lease, fence, journal, witness, one-time signing claim and recovery controls remain required; no automatic approval or signing path was added.

### Offline Debian update

The update is for the existing root-owned `/opt/thronos/fresh` runtime and replaces only `thronos_regtest_settlement/cli.py`. It validates the existing pinned interpreter/venv layout and imports as `thronossigner`, requires runtime code to remain non-writable by the signer, uses same-directory atomic replacement while preserving ownership/mode/ACL/xattrs, and stores a root-only backup. Rollback validates the backup SHA256 before atomic restoration and repeats signer import checks. The venv, symlinks, wallet, credentials, genesis, journal, witness, registry, PSBT, keys and reserves are outside the update payload and remain untouched.

Local deterministic package: `thronos-regtest-visible-confirmation-update-v0.5.5.0-p1-r2-debian.tar.gz`, **17,396 bytes**, direct-file SHA256 `6f0a431c0cf34ca0068a41f62e9114477d5285d7d556a6824a166d048640b3a9`. The sidecar verifies successfully, and two independent local builds were byte-identical. This checksum is for the inner installer tarball, not an outer Actions artifact ZIP.

### Verification and release state

The local targeted regression command passed **94 tests**, including fresh-genesis, settlement, CLI confirmation, authority rotation/recovery and authorization suites. Python compilation, shell syntax, workflow YAML parsing and `git diff --check` passed. Hosted CI on commit `e4f5b99c0735a9e5778eadaf4ca0e19398ba798f` passed: v0550 run [48049578537](https://github.com/Tsipchain/thronos-V3.6/actions/runs/48049578537) passed **94 tests on Windows and 94 on Linux**, including the Windows PowerShell 5.1 update path and Debian Trixie/Python 3.13.5 root-owned P1-R2 apply/rollback, exact path/dependency checks, hostile environment rejection, SHA mismatch rejection and state/metadata/symlink preservation. v0549 run [48049578514](https://github.com/Tsipchain/thronos-V3.6/actions/runs/48049578514) passed **66 tests on Windows and Linux**; Earn run [48049578494](https://github.com/Tsipchain/thronos-V3.6/actions/runs/48049578494) passed **64 Windows durable-authority tests and 546 Earn regression tests**.

Hosted artifact `16160929243` contains the direct installer and sidecar. The direct inner tarball is **17,396 bytes**, SHA256 `6f0a431c0cf34ca0068a41f62e9114477d5285d7d556a6824a166d048640b3a9`; the sidecar verified. The outer Actions ZIP is 18,029 bytes with SHA256 `da8a7cde8215f10f1d7bb3fa7be0fa45173f7d6cef17076731bc3509d5feca24`. The inner installer checksum is identical to the reproducible local package checksum.

Changed files for P1-R2: `.github/workflows/regtest-settlement-v0550.yml`; `thronos_regtest_settlement/cli.py`; `tests/test_regtest_cli_confirmation_v0550.py`; `installers/build_visible_confirmation_update.py`; `installers/debian/validate-visible-confirmation-python-v0550.sh`; `installers/debian/apply-visible-confirmation-root-v0550.sh`; `installers/debian/rollback-visible-confirmation-root-v0550.sh`; `docs/THRONOS_REGTEST_CONFIRMATION_USABILITY_P1_R2.md`; and this status record.

This remains a Draft PR update pending hosted CI and operator review. No Pair A host was accessed or changed; no genesis initialization, signing, broadcast, merge, deployment or production financial flag activation was performed. Production flags remain OFF.


## v0.5.5.0 P1-R3 — delayed broadcast of durably signed Pair A transaction

Updated: 2026-12-08 (UTC)

Pair A confirmed that the Regtest transaction was signed during the 120-second grant interval, but offline VHDX transfer took longer than the grant lifetime. P1-R3 keeps expiry enforcement on `sign_psbt` and permits a later Windows broadcast only after verifying the original signed grant and approval against the pinned registry, executor, fence, lease, transaction intent, and reserve domain; the Receipt signature and in-window issuance time; the exact raw transaction parse and SHA256; and the witness checkpoint's authority/epoch/genesis/registry binding, sequence floor, and journal hash commitment to the receipt and transaction digest. An already advanced witness is accepted only with its exact signed and version-checked settlement event in the outbox. Missing, revoked, conflicting, stale, replayed, substituted or rollback evidence fails closed.

The operator still types the explicit full-txid broadcast confirmation, and Windows Core must accept the bytes through `testmempoolaccept` before `sendrawtransaction`. The command now displays the verified transaction summary and witness sequence before confirmation. It does not invoke Bitcoin signing or request a replacement grant. The existing Authority signature remains on the separate settlement event. Reconciliation retains six-confirmation, block/tip consistency, idempotency and reorg checks. No change was made to Pair A's grant, keys, signed transaction, receipt, outbox, witness, wallet, journal, registry, reserve or host state.

The exact Pair A commands and artifact checks are in `docs/THRONOS_REGTEST_DELAYED_BROADCAST_P1_R3.md`. The expected txid is `1422ef74008939b5ab2072814de8ffc78cf508560fe3ac47f95b69514a6897be`; the exported 222-byte raw transaction SHA256 is `8bbb476e0a5a30ca94030d07ad1d2abfe54c6406778e47e97ff7666800c43e57`; the receipt is 1,198 bytes. Runbook commands are documented but were not executed by Codex.

Minimal offline Windows update ZIP: **31,807 bytes**, direct-file SHA256 `ed1850a272fa03226aea28deedee9391c24656f6c2e4666abdb0a2b1fdf03588`. The sidecar verifies and two independent local builds matched byte-for-byte. The package contains only the updated `cli.py`, `witness.py`, and `workflow.py`, Windows PowerShell apply/rollback scripts, and the runbook. The updater verifies its internal manifest, preserves target ACLs, atomically replaces each module on the existing volume, performs an import smoke test with the existing v0550 venv, and restores originals if application checks fail. Rollback validates saved module SHA256 values and refuses to overwrite later modifications. It does not read or alter Pair A runtime state during packaging. Hosted artifact `16201152707` contains the same 31,807-byte ZIP and sidecar; the direct file was extracted and byte-for-byte verified against the local package. The outer artifact ZIP SHA256 is `0243c8b1692e6713308506d2079e5e59f5d7883a2bdbe841ccb529fa4bdd10ef` and is not the direct package checksum.

Local verification: **111 passed** across fresh genesis, signed lifecycle, settlement, CLI confirmation, authority recovery/rotation, and preserved v0545 execution-authorization/concurrency suites. Focused delayed-broadcast checks cover an in-window signed receipt after expiry, explicit broadcast confirmation mismatch, `testmempoolaccept` ordering, no second signing call, replay idempotency, executor/fence/registry substitution, late receipt, raw digest and receipt-signature mismatch, missing/forged/revoked/rolled-back witness evidence, corrupted outbox events, and expired-grant signing rejection. Python compilation and `git diff --check` passed.

Hosted CI passed on implementation head `70ad1f5ceee595f1fc8e8b7919ccac2a6045beae`: v0550 run [48135237226](https://github.com/Tsipchain/thronos-V3.6/actions/runs/48135237226) passed **111 tests on Windows and 111 on Linux**; the Windows job used Windows PowerShell 5.1 and passed update apply, import validation, tampered-backup rejection, and SHA-verified rollback. The same run passed the P1-R1 and P1-R2 updater jobs. v0549 run [48135237166](https://github.com/Tsipchain/thronos-V3.6/actions/runs/48135237166) passed Windows and Linux integration. Earn run [48135237170](https://github.com/Tsipchain/thronos-V3.6/actions/runs/48135237170) passed **64 durable-authority tests**, **126 BTC/authorization tests**, and **546 Earn tests**. All three workflow runs concluded successfully.

Changed files for P1-R3: `.github/workflows/regtest-settlement-v0550.yml`; `THRONOS_MASTER_STATUS.md`; `thronos_regtest_settlement/{cli,witness,workflow}.py`; `tests/test_regtest_signed_lifecycle_v0550.py`; `tests/test_regtest_fresh_genesis_v0550.py`; `tests/test_regtest_settlement_v0548.py`; `installers/build_broadcast_lifecycle_update.py`; `installers/windows/Apply-ThronosRegtest-BroadcastLifecycle-P1R3.ps1`; `installers/windows/Rollback-ThronosRegtest-BroadcastLifecycle-P1R3.ps1`; and `docs/THRONOS_REGTEST_DELAYED_BROADCAST_P1_R3.md`.

P1-R3 remains in Draft PR #1002. Production flags remain OFF. No Pair A host changes, genesis initialization, signing, broadcast, merge or deployment were performed.


## v0.5.6.0 Autonomous Headless M1 — separate review branch

Updated: 2026-12-09 (UTC)

### Verified Pair A live baseline recorded

The operator-reported end-to-end Pair A v0550 Regtest settlement completed on 2026-12-08. P1-R1 wallet identity, P1-R2 visible confirmation, P1-R3 delayed broadcast, restricted RPC, Operator and Authority authorization, isolated Debian signing, offline artifact transfer, Windows broadcast, six confirmations, Authority reconciliation, and Debian signed-event import all passed. Final state was `initialized_synchronized`, epoch 1, witness sequence 7, status `confirmed`, and zero open reservations. Transaction `1422ef74008939b5ab2072814de8ffc78cf508560fe3ac47f95b69514a6897be` spent 1,000,000 sats for 125,000 payout, 874,500 change, and 500 fee; it confirmed in block 132 at height 137. Windows R3 used a separate clone at `C:\thronos\fresh-v0550-r3`; the original Fresh runtime was reported unchanged. Windows broadcast used local Regtest RPC/cookie configuration, and the node's `txindex=1` was enabled. No production flags were activated. Codex did not inspect or change the Pair A hosts or these live records.

### Existing architecture audit

The detailed audit and remaining security blockers are in `docs/THRONOS_HEADLESS_SETTLEMENT_SIGNER_M1_V0_5_6_0.md`. Pythia is the existing coordinator and now delegates proposal requests to deterministic code. The existing BTC observer SQLite store remains the sole M1 persistence database. `services/pythia_btc_reserve.py` is read-only reserve observation but has no signed identity/sequence/anchor. `pythia_node_manager.py`'s BTC/AMM oracle path fabricates verification flags and produces a plain hash rather than a cryptographic signature. Pytheia posts advice and is not an authorization service. The wallet quote boundary accepts a non-empty attestation string, not a verifiable signature. Community Treasury is a distinct JSON/float accounting domain and was not reused.

P0 blockers remain: D3lfoi accepts `ADMIN_SECRET` in URL parameters; the quorum BLS verification path is length-only; quorum key generation uses fixed seed material; and `quorum_agent.py` automatically signs mempool entries and writes plaintext `agent_key.json`. None of those components is trusted for settlement. These findings do not alter or weaken PR #1002's v0550 execution controls.

### M1 implementation

The separate v0560 branch adds Ed25519 verification for canonical, scoped, short-lived Regtest evidence envelopes; distinct pinned administrative source domains; replay/sequence and chain-anchor checking; reserve and accounting domain separation; exact UTXO/confirmation, output script, amount-conservation, fee, and policy-limit checks; and immutable content-addressed intent proposals. Proposals are appended to the existing observer SQLite database with atomic cursor compare-and-swap and update/delete triggers. A separately administered witness port detects local database rollback and recovers only the exact pending proposal after a local-commit/witness-CAS crash window. Pythia receives only an intent proposal; the proposal grants no authority and contains null authorization, reservation, and execution fields.

The M1 implementation imports no private Ed25519 key type and has no wallet, transaction-signing, or broadcast adapter. It does not call Bitcoin RPC. The v0550 lease, fence, authorization, journal, witness, receipt, delayed broadcast, and settlement code remains unchanged. No new coordinator, signer, or governance database was created.

Schemas: `schemas/settlement-evidence-m1.schema.json`, `schemas/settlement-intent-proposal-m1.schema.json`, and `schemas/settlement-policy-m1.schema.json`. Public verification vectors are in `docs/examples/settlement-intent-m1-vector.json`; the test key seeds are omitted. Operator/API integration requirements and short test commands are documented in the M1 implementation runbook.

### Acceptance and blockers

- [x] Record the verified Pair A baseline without modifying it.
- [x] Audit Pythia/Pytheia, D3lfoi, governance, quorum, node observer, oracle, and v0550 boundaries.
- [x] Implement authenticated synthetic evidence intake, deterministic reserve/accounting policy, immutable proposals, replay/stale/reorg/circuit-breaker/rollback/concurrency tests, schemas, and public vectors.
- [x] Preserve v0550 authorization protections and run their existing regression suites locally.
- [x] Hosted M1 matrix on commit `9cf8a6bdc2d94715f0b3027d79be38e6d936a376`, run [48178904454](https://github.com/Tsipchain/thronos-V3.6/actions/runs/48178904454): **205 passed on Windows and 205 passed on Ubuntu**. This includes the five-iteration independent reservation/signing-claim process test and the ten-iteration checkpoint-CAS process test. Observer foundation run [48178904681](https://github.com/Tsipchain/thronos-V3.6/actions/runs/48178904681) passed. Every workflow job set the production financial flags to `0`.
- [x] Resolved the Windows observer teardown errors from run `48177617530` by explicitly committing or rolling back and closing every observer SQLite connection. The rerun above passes without teardown errors.
- [x] The separate Windows reservation regression failure in run `48177617378` did not recur in the five-iteration test in run `48178904454`; the strict one-winner assertion was retained and diagnostic tracebacks were added. The original one-off `PermissionError` was not reproduced, so its root cause is not claimed as conclusively established. Keep the existing repeated process regression in Windows/Linux CI; no concurrency control or assertion was weakened.
- [ ] Provision independently operated observer public-key fingerprints and signed registry.
- [ ] Implement and pin the production mTLS adapter to the existing independent witness under a distinct evidence namespace.
- [ ] Connect an authenticated monotonic circuit-breaker provider after D3lfoi URL-secret authentication is removed.

M2 is design-ready but implementation remains blocked on the three unchecked integration gates above. Until they pass, M1 is synthetic-only and must not feed a financial authorization path. The separate review branch is `codex/headless-m1-v0560-20261209` and Draft PR #1003 targets PR #1002's head branch; PR #1002 remains Draft and unchanged. The original one-off Windows reservation `PermissionError` remains unreproduced rather than root-caused; no M1 result authorizes signing. All production financial flags remain `0`. No Pair A reinitialization, host modification, wallet access, signing, broadcast, merge, or deployment occurred.

## v0.5.6.0 M1-S1 Security Hardening — Draft PR #1004

Updated: 2026-12-09 (UTC)

Candidate branch: `codex/headless-m1-s1-security-20261209`, based on the verified PR #1003 M1 head `b71f03e3d31f0cc7999f86eaef24a5df12ba31f6`. Review: [Draft PR #1004](https://github.com/Tsipchain/thronos-V3.6/pull/1004). PR #1002 and #1003 were not modified. Pair A remains at the operator-reported epoch 1, witness sequence 7, confirmed, with zero open reservations. No live host, wallet, PSBT, reserve, journal, witness, registry, or checkpoint was accessed or changed.

### Security findings and remediation

- **D3lfoi authentication:** Removed ADMIN_SECRET URL-query authentication from D3lfoi role routes. Added fixed role scopes, salted PBKDF2 credential verifiers, 15-minute sessions, timestamped one-time nonces on reads and writes, CSRF protection on mutations, credential rotation/revocation, and hash-linked audit events. Query guards reject credential-shaped parameters; the local credential CLI uses hidden `getpass` prompts. Negative tests cover unauthenticated access, privilege escalation, expiration, and replay. Other legacy APIs still use shared `ADMIN_SECRET` body/header authentication and require a separate migration. The audit chain is not externally anchored, so privileged database rollback remains a blocker.
- **Pythia and independent evidence:** Legacy simulated/hash-only oracle output is financially ineligible. The M1 publisher takes read-only Regtest Core observations and signs evidence binding the source identity, service/network, chain anchors, outpoint, reserve/accounting domains, sequence, timestamp, and expiration. A root-pinned registry enforces key expiry/revocation and high-water state. Pythia coordinates proposals but cannot attest its own financial evidence. Test signer keys are synthetic; independently administered source keys and fingerprints remain unprovisioned.
- **Quorum:** Replaced length-only checks with pinned `chia_rs==0.50.0` BLS12-381 AugSchemeMPL verification, secure entropy, strict key/signature decoding and subgroup checks, aggregate verification, duplicate-key rejection, and augmented rogue-key protection. Validator persistence is public-key-only. The autonomous quorum agent is inert and automatic mempool signing remains disabled. Quorum is excluded from settlement pending independent cryptographic and consensus review.
- **Witness and circuit breaker:** Added TLS 1.3 mTLS with CA and server-certificate pins, endpoint allowlisting, and separate M1 evidence/registry/breaker tables and monotonic CAS in the existing witness. v0550 execution tables and endpoints remain separate. Breaker state is signed, bounded by expiry, chained by version, and requires two governance domains to close. The witness currently validates record shape, digest, predecessor, and sequence but does not independently verify governance signatures; live certificate enrollment is also outstanding.
- **Windows reservation race:** Linux reproduction showed constructor validation could observe the interval after SQLite commit but before witness/anchor CAS because it ran outside the process lock. The re-entrant process/OS lock now covers construction, consistency checks, checkpoint transitions, witness CAS, anchor updates, recovery, reservations, and one-time signing claims. The strict one-winner assertion is retained; losing processes must return a semantic conflict. Ten-iteration race coverage passed on both hosted operating systems. The original Windows `PermissionError` did not recur; its specific OS-level trigger is not claimed as independently proven.

### Verification, packaging, and CI

The operator preflight, side-by-side installation, and rollback instructions are in [the M1-S1 runbook](docs/THRONOS_M1_S1_SECURITY_HARDENING_V0_5_6_0.md). The package is a review artifact, not a live-host installer. The builder normalizes text to LF and uses stored ZIP members so Windows/Linux checkout and compressor differences do not alter the inner package bytes. Its test rebuilds twice, checks the manifest, verifies all production financial flags are `0`, and confirms signing, broadcast, and genesis initialization are disabled.

Current local Regtest-only package: `artifacts/thronos-regtest-m1-s1-security-v0.5.6.0.zip`, **2,749,745 bytes**, SHA256 `f357ee7a425ef5362abd1ee99d55f5e08f39a863adb9f5ac57c391d6a13b92c6`; the matching `.sha256` sidecar is beside it. The archive passes `unzip -t`. This hash includes the Earn assertion correction described below; the next hosted run must confirm the same value on both operating systems.

- Hosted M1-S1 workflow [48274674145](https://github.com/Tsipchain/thronos-V3.6/actions/runs/48274674145) passed on Windows job `148201219125` and Ubuntu job `148201218702`: **78 security/evidence/quorum/observer tests and 404 preserved settlement/Earn regressions passed on each OS**. Windows used Python 3.12 and `PYTHONUTF8=1`; the repeated process reservation test kept the one-winner assertion. Package artifacts from this run are Windows ID `16269960407` and Ubuntu ID `16269715581`; both inner packages had SHA256 `2a24101aef89913c01fb153cdb97ba39d9ae7805d760bfacc19299081917436d` before the runbook-only package content update below.
- The first Windows matrix attempt, workflow `48272093084`, exposed cp1252 default decoding in source-inspection tests (`Path.read_text()`); `PYTHONUTF8=1` corrected runner behavior without changing test assertions. A later packaging comparison found Windows/Ubuntu archive differences from checkout line endings and compressor output; LF normalization, stored ZIP entries, and the package reproducibility test corrected that. The latest PR #1004 Actions checks rebuild the runbook revision above and verify its direct-file hash on both operating systems.
- Workflow [48276236288](https://github.com/Tsipchain/thronos-V3.6/actions/runs/48276236288) exposed a flaky Earn no-secret assertion: a random public pledge ID contained `pin`, and the test scanned serialized values instead of field names. The correction inspects returned field names and explicitly supplies a harmless public ID containing `pin`, so actual secret fields remain rejected without depending on random identifier contents. This did not change Earn runtime behavior or loosen the security assertion; the corrected candidate is in the follow-up CI run.
- Earn workflow [48274674160](https://github.com/Tsipchain/thronos-V3.6/actions/runs/48274674160) passed its Windows durable-authority job (**64 passed**) and Earn account job (**126 BTC/authorization and 546 Earn tests passed**). The Earn job emitted nonfatal asynchronous logger-shutdown messages after pytest completed; its workflow conclusion was success. The BTC Observer, Cross-Chain Wallet Assets, Regtest Authority Rotation, and Controlled Authority/Operator Recovery workflows also concluded successfully for this candidate.
- Local checks after the package change: LF normalization and repeat-build checks passed, the package manifest flags were all `0`, `unzip -t` passed, and `git diff --check` passed. The full hosted regression matrix is authoritative for the candidate update; synthetic CI is not live Pair A acceptance.

### Remaining blockers and M2 readiness

- Provision and independently administer evidence-source signing keys; pin identities and establish revocation operations.
- Add witness-side governance signature verification or document and independently approve a distinct trust boundary; enroll the live Pair A mTLS certificate and perform read-only preflight.
- Externally anchor D3lfoi audit roots and migrate unrelated legacy `ADMIN_SECRET` endpoints under separate reviews.
- Complete independent BLS scheme/consensus review, validator-key provisioning, and recovery review. Do not integrate quorum signing into settlement.
- Approve a circuit-breaker governance, credential rotation, and recovery procedure; complete live operator acceptance for any later release.

**M2 readiness: blocked.** M1 remains a proposal-only monitor. All production financial flags remain `0`; no M2 signer, live grant, Bitcoin signing, broadcast, genesis initialization, Pair A host change, merge, or deployment occurred. PR #1002 remains unchanged, Draft, and unmerged; PR #1003's accepted M1 baseline and Pair A checkpoint remain intact.
