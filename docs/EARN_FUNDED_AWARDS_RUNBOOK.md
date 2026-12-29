# Original Earn leaderboard: funded settlement

The original cycle ends on 2026-12-05 at Athens midnight (exclusive).
Rank 1 receives 1 THR and, if not already linked, a sponsored 10,025 THC
wallet pledge. Ranks 2 and 3 receive 5,000 THC each. The pledge uses the
existing 50% locked / 50% burn-eligible policy; no winner balance is charged.

## Reserve both award assets independently

The rank-1 prize is exactly 1 THR from the configured Pythia treasury. Keep that
1 THR earmarked for the winner until the winner has linked a verified,
user-controlled wallet and any sponsored unlock is complete. Do not deduct the
unlock cost from the prize or from the winner. The operator handoff also needs
the existing 0.005 THR transfer fee, so the independently reserved THR amount is
at least 1.005 THR.

The sponsored wallet pledge is a separate 10,025 THC obligation, funded by the
Pythia/Earn treasury only when rank 1 has no linked wallet. Together with the
10,000 THC for ranks 2 and 3, the THC reserve requirement is 20,025 THC in that
case; it is 10,000 THC when rank 1 already has a verified wallet. Reserve and attest the final THR and THC amounts separately. Pythia may
use its own THR reserve as input to an approved, operator-controlled swap or
pool route to acquire THC. A quote, reserved THR, or expected pool output is
not available THC: only the net THC actually received, confirmed, and credited
to the dedicated treasury Earn account through a verified receipt path can
satisfy the THC threshold. The wallet/Pythia application has general swap functionality. The Earn
settlement tool does not perform swaps or ingest/reconcile receipts
into the Earn treasury ledger. It also does not auto-mint THC, so a THR reserve
by itself cannot make the current Earn review pass. Direct THC issuance is a
separate tokenomics operation and requires its own authorized mint rule, cap,
and reserve accounting; do not treat it as a completed swap. This runbook
defines no fixed THR/THC price peg. Preserve the 1.005 THR award-and-fee
reserve and other encumbrances while sizing any swap. Both final asset checks
must pass before settlement. The winner creates and controls their own wallet;
the server never creates or receives wallet private keys.

## Trust and prerequisites

Work on an authorized, protected master-node operator console. Back up the Earn
database and verify the master data directory first. Never upload the database,
wallets, provider receipts, or private credentials to CI. The tool opens existing
databases only. It does not sign, send THR, create wallet keys, clear provider
receipts or enable flags.

The account-first service opens `earn_accounts.db` under `DATA_DIR`. The server
derives `DATA_DIR` from `MUSIC_VOLUME`, then `DATA_DIR`, then `BASE_DIR/data`.
Use the exact runtime directory for both `--db <DATA_DIR>/earn_accounts.db`
and `--data-dir <DATA_DIR>`. On Railway, when the master volume is mounted at
`/app/data`, the expected paths are `/app/data/earn_accounts.db` and
`/app/data`; verify the live mount before running. Do not use the legacy
`earn_center.db` path.

The treasury custodian must independently reconcile actual received funding,
outstanding user claims, other reservations, fees and pool obligations, then
allocate unencumbered Pythia funds to this campaign. Provider postbacks and
leaderboard scores alone are **not** proof of received funds. The attestation
must come from that independent custodian; do not generate one from a score
or from a gross wallet balance. If no such custodian or funded platform Earn
account exists, stop. The current repository does not establish either one.

Configure these values through protected operator configuration:

- `EARN_PYTHIA_TREASURY_EARN_ID`: the dedicated platform Earn account,
  linked to the Pythia Earn service identity by verified wallet proof.
- `PYTHIA_SYSTEM_THR_ADDRESS`: the existing Pythia treasury/system wallet.
  Keep this address unchanged when separating Earn identity from treasury.
- `EARN_PYTHIA_SERVICE_WALLET_THR_ADDRESS`: optional dedicated signer address
  used only for the Earn service identity. It must match the public key derived
  from the encrypted Pythia key record. This variable does not move treasury
  balances or change the funding address.
- `PYTHIA_EVM_KEY_SECRET`: the existing 32+ character Railway secret used to
  encrypt the Pythia key record. Never expose it or put a private key in env.
- `EARN_TREASURY_ATTESTOR_ED25519_PUBKEY`: independently pinned custodian
  public key, 32 bytes encoded as hex. Protect configuration from application
  users. Never put a private key or passphrase in the tool.
- Match the master's `NODE_ROLE` and `USE_SQLITE_LEDGER` settings. With
  SQLite enabled (the master default), the tool reads `ledger.sqlite3`,
  not the possibly stale `ledger.json`.

The custodian supplies a JSON envelope with `payload` and a hex
`signature`. Sign the ASCII bytes of Python
`json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)`
with Ed25519. The payload has exactly these fields:

| Field | Meaning |
|---|---|
| domain | `thronos/earn/treasury-allocation/v1` |
| campaign_id | `earn-beta-2026-11-05` |
| allocation_id | Unique custodian reservation ID, never reused |
| treasury_id, treasury_wallet | Pinned platform account and wallet |
| thc_available, thr_available | Decimal strings, allocated amounts, at most six fractional digits |
| evidence_sha256 | SHA256 of the independently reconciled allocation evidence |
| issued_at, expires_at | UTC Unix seconds; validity at most 900 seconds |

The custodian must keep the allocation reserved until reconciled, including
across restarts and attestation renewals. A renewed attestation must retain
the allocation ID and evidence hash. Do not treat the tool's gross THR balance
check as proof that funds are unencumbered. Operator approval explicitly
acknowledges the independent reconciliation.

## Pythia Earn service account enrollment

Pythia is a system identity and does not need a mailbox or Earn password.
Do not create it through the human Earn registration form. If the Pythia
wallet record contains only an encrypted signer key for a new address, keep
`PYTHIA_SYSTEM_THR_ADDRESS` as the existing treasury and set
`EARN_PYTHIA_SERVICE_WALLET_THR_ADDRESS` to the address derived from that
key. The admin-only provisioning endpoint verifies that the address, stored
public key and encrypted key all match before it signs anything.

Provision the identity through the existing server admin gate:

```bash
curl -sS -X POST https://api.thronoschain.org/api/admin/earn/service-account/pythia/provision \
  -H "X-Admin-Secret: ${ADMIN_SECRET}" \
  -H 'Content-Type: application/json' \
  -d '{}'
```

The server issues a five-minute, single-use challenge, decrypts the key only
in process using `PYTHIA_EVM_KEY_SECRET`, signs the exact challenge and calls
the existing verified enrollment path. The endpoint returns the
`earn_user_id`; set that exact value as `EARN_PYTHIA_TREASURY_EARN_ID` in
protected master configuration. The private key and signature are not returned.
No THR balance is moved. The service account has no usable password and is not
email-verified. Funded settlement accepts it only as the treasury Earn
identity; the THR balance and custodian attestation remain bound to
`PYTHIA_SYSTEM_THR_ADDRESS`. It remains ineligible as a leaderboard recipient.
The existing human account email-verification policy is unchanged.

If using an external signer instead, the existing
`/api/earn/service-account/pythia/challenge` and `/complete` endpoints remain
available. Sign the exact challenge using compact secp256k1 `r || s` hex over
SHA256 of canonical JSON (sorted keys, separators `,` and `:`). Never export
or submit the wallet private key.

## Dry run and approval

Replace paths with existing protected locations. Commands below use a shell
variable only for paths; no credentials belong in arguments or shell history.

    python scripts/settle_earn_funded_awards.py --db /protected/earn_accounts.db --data-dir /protected/data --funding-attestation /protected/allocation.json review

Review the blockers, exact ranking, funding and recipient mapping. Use
`--show-plan` before `review` only on a private terminal to inspect identities.
Pending provider receipts, ties, dormant winners, unverified treasury identity,
insufficient funds or expired attestations stop settlement. Resolve disputes
through the existing provider and accounting processes; never clear receipts
by hand. A changed review or funding proof requires a new approval.

After independent operator review, use the exact returned SHA256:

    python scripts/settle_earn_funded_awards.py --db /protected/earn_accounts.db --data-dir /protected/data --funding-attestation /protected/allocation.json settle-thc --expected-sha256 REVIEW_SHA256 --operator OPERATOR_LABEL --confirm-unencumbered-thr

This atomically debits the dedicated treasury's cleared THC ledger, promotes
the two contest credits, reserves any sponsored pledge and records receipts.
It never changes provider status or debits a winner. Retrying the same approval
does not pay again. Any error rolls back the SQLite transaction. Existing
pending advances are reused only when their evidence and amounts match.

If sponsorship is needed, the winner creates their own wallet and completes
the existing signed wallet-link challenge using the reserved sponsorship.
The existing wallet unlock feature gate must already be approved and enabled
by the operator; this change does not enable it. The PWA displays sponsorship
in the existing biometric approval. The beneficiary never supplies a private key.

## THR handoff and reconciliation

THR and Earn use separate stores. The tool does not send THR. After the wallet
is verified and any sponsorship completed, inspect the exact recipient:

    python scripts/settle_earn_funded_awards.py --db /protected/earn_accounts.db --data-dir /protected/data --show-plan prepare-thr
    python scripts/settle_earn_funded_awards.py --db /protected/earn_accounts.db --data-dir /protected/data --funding-attestation /protected/allocation.json claim-thr --expected-sha256 CLAIM_SHA256 --operator OPERATOR_LABEL --confirm-unencumbered-thr

Only a new durable claim authorizes the operator to arrange **one** transfer
through the existing authorized wallet workflow. Check the recipient, fee and
current unencumbered reserve independently. A repeated claim returns
`new_claim: false`; never resend on timeout or a lost response. If interrupted,
inspect the authoritative chain and wallet records first. If no transfer can
be established, stop for independent adjudication; there is no automatic reset.

After the existing workflow confirms the transfer, inspect and record its ID:

    python scripts/settle_earn_funded_awards.py --db /protected/earn_accounts.db --data-dir /protected/data inspect-thr --tx-id TX_ID
    python scripts/settle_earn_funded_awards.py --db /protected/earn_accounts.db --data-dir /protected/data record-thr --tx-id TX_ID --expected-sha256 RECEIPT_SHA256 --operator OPERATOR_LABEL
    python scripts/settle_earn_funded_awards.py --db /protected/earn_accounts.db --data-dir /protected/data status

The receipt checks the master chain's unique confirmed transfer, sender,
recipient, amount and claim time. Repeated recording is idempotent. Verify
the chain independently if there is any ambiguity. Store receipts in protected
audit storage. The new season remains blocked until all three awards and any
sponsored wallet are verified. The existing season scheduler can then schedule
a future 30-day window; it does not mint NFTs or initiate payouts.

Provider reversals, treasury insolvency, changed evidence or a conflicting
recipient block activation. Preserve the journal and obtain independent
adjudication. Do not delete receipts, reset claims or edit balances to retry.
