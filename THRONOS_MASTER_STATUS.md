# Thronos Master Status — P0-B Wallet V1 Authorization Hardening

## Current P0-B review

Date: 2026-12-04
Status: draft PR, review only; no merge or deployment.

- Parent review head: `de8ca3294c280fef0ebd2bac8423f261a343c7d7` (P0-A PR #999).
- Working branch: `codex/p0-b-wallet-v1-hardening-20261204`.
- Implementation review HEAD: `a7372bd051b0ae35e6fb1f908dc15a81c13371a0`.
- The PR metadata is the authoritative current review HEAD; this status file is
  committed on that branch and intentionally does not self-reference its own
  commit SHA.
- Draft PR: [#1000](https://github.com/Tsipchain/thronos-V3.6/pull/1000).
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
The first P0-B Actions run ([run #3](https://github.com/Tsipchain/thronos-V3.6/actions/runs/47299373475))
failed before exercising the security assertions because the monolith's default
`/app/data` path is not writable on the hosted runner. Commit
`b2054c9e85161b0f140dfdfaf950a807e3ed8b99` sets `DATA_DIR` and `EDU_DB_PATH`
to runner-temporary storage, and the same corrected CI-style command passed
locally with 456 tests. GitHub did not materialize a replacement P0-B check on
the later PR synchronization because this draft's custom workflow is not yet
present on its base branch; the hosted check remains an infrastructure gate,
not evidence of a security-test failure.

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
