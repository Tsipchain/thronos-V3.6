# Parallel delivery: first integration slice

## Scope and dependencies

This draft builds on the unmerged M1-S1 security branch (PR #1004). It changes only
the read-only Regtest observer. No production flag or financial executor is enabled.
The existing Pair A signer remains the only BTC execution path. The observer
neither accesses wallet keys nor signs or broadcasts transactions.

## BTC evidence binding

The independent observer now checks that the selected outpoint appears exactly
once in the pinned reserve descriptor scan. Its amount, script, block height
and tip must agree with the separate gettxout result. Duplicate or malformed
scan entries fail before publication. This proves membership in the configured
descriptor, not provider funding provenance or exclusive possession of keys.
A funded reserve allocation and atomic reservation must still be independently
verified before any external cashout can execute.

## Workstream ownership and next gates

| Stream | Existing owner | Remaining gate |
| --- | --- | --- |
| BTC | `services/m1_s1_evidence.py`, Pair A execution journal and witness | Independently enroll observer keys, verify provider-funded allocations against actual receipts, reconcile available liquidity and atomic reservations; repeat Regtest acceptance. |
| Earn | `services/earn_account.py` | Keep leaderboard rewards in THC. Validate unlock and cashout against cleared balances; reconcile provider revenue and referral obligations. Review dormancy policy and user claims before reserve allocation. |
| Governance | Pythia, D3lfoi and M1-S1 witness adapters | Independently administer evidence keys and witness, anchor audit roots, rehearse revocation and circuit breakers. Pythia proposes only. |
| Survival | Existing offline wallet and observer interfaces | Verify offline replay, double-spend handling, recovery and chain reconciliation before enabling settlement. Preserve user key control. |
| Pair B / merchant / energy | Existing bridge coordinator and mining/energy services | Prove independent administration, accounting separation, merchant idempotency and energy measurement provenance. Do not reuse Pair A funds. |

## Validation and release

Run `python -m unittest discover -s tests -p test_reserve_scan_binding.py -v`
and `python -m pytest tests/test_m1_s1_evidence_publisher.py -q`.
The focused workflow runs on Windows and Ubuntu without node credentials.
Use only disposable test state. Hosted tests are synthetic; live acceptance,
external funding reconciliation, security review and operational recovery
remain required. Keep all financial flags off until the respective gates pass.
