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
