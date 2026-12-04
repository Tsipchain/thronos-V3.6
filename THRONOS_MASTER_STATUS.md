# Thronos Master Status — P0-B Wallet V1 Authorization Hardening

## Current P0-B review

Date: 2026-12-04
Status: draft PR, review only; no merge or deployment.

- Parent review head: `de8ca3294c280fef0ebd2bac8423f261a343c7d7` (P0-A PR #999).
- Working branch: `codex/p0-b-wallet-v1-hardening-20261204`.
- Current local review HEAD: `a5c125cd5d679a7c28e82bf599d75c05a34e5ab9`.
- P0-A PR #999 remains separate and still targets the Earn development branch, not `main`.
- Core PR #997 and Earn PR #998 remain separate.
- All financial execution flags remain `0`.

### P0-B changed surfaces

- `wallet_v1_authorization.py` — canonical challenge serialization, real secp256k1 PoP verification, fail-closed repair token and durable SQLite authorization store.
- `wallet_v1_activation.py` — patchable lazy server facade; existing admission assertions remain active.
- `wallet_v1_blueprint.py`, `wallet_v1_handlers.py`, `server.py` — challenge route, owner/recovery checks, immutable first-binding-wins registration, derived-address binding, durable session consumption and removal of the structural-only financial signature path.
- `wallet_v1_production_final.py` — durable binding lookup before compatibility projection.
- `static/wallet_auth.js`, `static/wallet_session.js`, `public/static/wallet_auth.js`, `public/static/wallet_session.js`, `templates/base.html` — local key PoP and persistent challenge flow; private key remains client-side.
- `tests/test_wallet_v1_authorization_hardening.py` and updated Wallet V1 regression tests.
- `docs/WALLET_V1_P0_B_AUTHORIZATION_HARDENING.md` and `.github/workflows/wallet-v1-p0-b.yml`.

### Test evidence

Executed locally in the isolated worktree with Python 3.12 and installed test dependencies:

```text
P0-B bounded authorization/regression command: 456 passed, 3 warnings in 5.03s
P0-B focused authorization/activation/runtime/frontend/state command: 275 passed, 3 warnings
Centralized signing/public-key/system guard subset: 68 passed, 3 warnings
Pledge/observer/outbox/bridge/Earn adjacent subset: 74 passed, 3 warnings
Python compile checks: passed
Node syntax checks for mirrored wallet session/auth bundles: passed
```

The bounded command above is the P0-B review gate. For transparency, the full
legacy `tests/test_wallet_v1*.py` glob still contains parent-line failures:
the parent had 717 passed / 44 failed, while this branch has 730 passed / 37
failed. Those unrelated legacy failures are not hidden or weakened by this
PR and remain a review blocker before merge. The P0-B workflow currently runs
the bounded Linux Python 3.12 gate; Windows coverage remains dependent on the
repository's existing Windows authority workflow and a runner-compatible job.

### Remaining P0-B blockers

- Review the legacy `/pledge_submit` server-side key generation, recovery-kit
  and confirmed `/api/pledge/status` secret-delivery behavior as a separate
  migration decision; P0-B does not rewrite it.
- Persistent production storage and secret-manager provisioning for
  `WALLET_V1_AUTH_DB` and `WALLET_V1_REPAIR_TOKEN` must be verified before any
  deployment.
- Real device QA is still required for QR/PWA/APK challenge persistence and
  re-key recovery. No private-key export is permitted.
- Debian restricted signer, test funding and actual restricted PSBT signing
  remain pending; they are outside this Wallet V1 PR.

### Local infrastructure record

- Windows Bitcoin Core Regtest height: `125`.
- Debian isolated Bitcoin Core: synchronized to the same canonical tip.
- Dedicated Debian descriptor wallet: locally generated private keys.
- Windows watch-only wallet: created.
- Dedicated test funding and actual restricted PSBT signing: pending.

### Separate urgent P0 work items

1. Wallet V1 legacy server-side key/recovery secret exposure review.
2. Synthetic Bridge deposit addresses and real chain-derived ownership review.
3. Digital Legacy, biometric hardware and notary-node authorization contracts;
   compatibility only, not implementation in P0-B.

### Next bounded task

Review the draft PR and its bounded CI result, then separately resolve the
legacy Wallet V1 full-suite failures and the pledge/recovery secret-exposure
blocker before requesting merge authorization. Do not merge, deploy or activate
financial flags.

---

# Thronos Master Status — P0-A BTC Pledge Credit Hardening

Date: 2026-12-03
Status: draft PR, review only; no merge or deployment.

## Current line

- Base audited HEAD: `9daf4333fc5c3376b2329246875a2513d941a959`.
- Working branch: `codex/p0-a-canonical-pledge-credit-hardening-20261203`.
- Draft review PR: [#999](https://github.com/Tsipchain/thronos-V3.6/pull/999).
- Local verification commit: `577b51dc142417cafa103c9975cd36c00ac68e36`.
- GitHub review head: `15b5a3d89bf618b50ad512f9c180226640bb28a5`.
- Reported production build: `c4364b4` — source/build parity is not verified.
- Financial execution remains disabled.

## Related PRs

- [Core PR #997](https://github.com/Tsipchain/thronos-V3.6/pull/997): BTC node-agent/observer recovery. This P0-A diff intentionally does not modify its files.
- Earn PR #998: existing Earn BTC payout line. This P0-A branch is kept separate and targets that development line for review without merging either PR.
- This PR: canonical BTC pledge credit boundary and historical audit.

## Exact files modified

- `services/btc_pledge_credit.py` — transactional canonical outpoint credit store.
- `btc_pledge_watcher.py` — explicit 200/201 contracts, vout-aware observation and compatibility read-only mode.
- `server.py` — fail-closed canonical endpoint and SQLite-authoritative projection.
- `tools/audit_btc_pledge_duplicates.py` — read-only historical duplicate/ambiguity audit.
- `tests/test_btc_pledge_credit_boundary.py` — boundary, crash, concurrency, route and audit tests.
- `docs/BTC_PLEDGE_CREDIT_HARDENING.md` — contract, migration and rollback procedure.
- `.github/workflows/btc-pledge-retry-tests.yml` — CI coverage for the hardened boundary.

## Verification

Dependencies were installed from `requirements.txt` and `requirements-dev.txt` in the isolated development environment.

- New P0-A + watcher suite: `26 passed`.
- Existing BTC observer/outbox, bridge-safety, wallet migration/runtime and Earn cashout suite: `92 passed`.
- The separate `tests/test_wallet_v1_activation_check.py` baseline currently has five unrelated failures because the current module does not expose the test's expected `activation.server_module` attribute; this PR does not alter that Wallet V1 surface.
- Full existing wallet admission test file `tests/test_wallet_v1_migration.py`: passed in the 92-test regression run.
- CI: [P0-A run #14](https://github.com/Tsipchain/thronos-V3.6/actions/runs/47190114172), [Earn regression #289](https://github.com/Tsipchain/thronos-V3.6/actions/runs/47190114273), and [cross-chain wallet check #221](https://github.com/Tsipchain/thronos-V3.6/actions/runs/47190114130) all passed.

Commands:

```bash
python -m pytest -q tests/test_btc_pledge_credit_boundary.py tests/test_btc_pledge_watcher_retry.py
python -m pytest -q tests/test_btc_observer.py tests/test_btc_deposit_outbox.py tests/test_btc_pledge_watcher_retry.py tests/test_btc_pledge_credit_boundary.py tests/test_btc_bridge_withdrawal_safety.py tests/test_wallet_v1_activation_check.py tests/test_wallet_v1_runtime_registration.py tests/test_wallet_v1_migration.py
```

## Immediate mitigation

Keep `BTC_PLEDGE_CANONICAL_CREDIT_ENABLED=0`, `BTC_PLEDGE_CANONICAL_OBSERVER_ENABLED=0`, `BTC_DEPOSIT_DELIVERY_ENABLED=0`, `CREDIT_ENABLED=0`, `EARN_BTC_EXTERNAL_CASHOUT_ENABLED=0` and `EARN_BTC_AUTOMATIC_PAYOUT_ENABLED=0`. Stop the legacy watcher if any production process can reach the old endpoint. Do not manually credit or reverse a historical balance.

## Remaining blockers

- Historical records without `vout`/genesis need manual identity review.
- PR #997 observer delivery and reconciliation state must be merged/reviewed independently before enabling this boundary.
- Persistent Railway volume and source/build parity for `c4364b4` must be verified.
- The five Wallet V1 activation test failures require a separate baseline repair; they are not changed here.
- No production credit, Bridge reserve, Earn reserve or payout authorization is enabled.

## Windows / Debian integration requirements

- Windows BTC node/observer must retain its existing SQLite backups and never expose RPC/ZMQ publicly.
- Debian restricted signer and mTLS service are not modified or required for pledge credit; no private key crosses this boundary.
- When observer delivery is ready, set the legacy watcher to compatibility read-only mode and verify canonical outpoint events before any staged enablement.

## Separate urgent P0 work items

1. **Wallet V1 re-key authorization** — close repair-token/open-default behavior, require proof-of-possession and enforce new-key/derived-address binding server-side; do not let admin tools replace user signing keys without authorization.
2. **Synthetic Bridge deposit addresses** — replace/audit legacy synthetic `bc1q`-style identifiers and prove real chain-derived ownership before accepting them as Bridge deposits or reserves.

## Next bounded task

Review the read-only historical audit output against the real pledge/chain data, then reconcile PR #997's canonical observer delivery with this credit boundary. Only after both reviews should a regtest/staging flag-on test be considered.
