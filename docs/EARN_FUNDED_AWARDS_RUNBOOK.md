# Original Earn leaderboard: funded settlement

The original cycle ends on 2026-12-05 at Athens midnight (exclusive).
Rank 1 receives 1 THR; ranks 2 and 3 receive 5,000 THC each. If rank 1 has no
verified wallet, the first-place package also includes a sponsored Wallet
Unlock v2 entitlement. That entitlement is funded and settled separately from
the cash and token prizes. Wallet creation and key custody stay with the user.

## Reserve both award assets independently

The rank-1 prize is exactly 1 THR from the configured Pythia treasury. Keep it
reserved until the winner has linked a verified, user-controlled wallet. The
operator handoff also needs the existing 0.005 THR transfer fee, so the
independently reserved THR amount is at least 1.005 THR.

The THC reserve for this leaderboard settlement is exactly 10,000 THC for the
two 5,000 THC prizes. A sponsored unlock for rank 1 is separate and is not
included in that amount. Winner eligibility uses verified provider-receipt
participation in the closed cycle and an active, non-dormant Earn account;
email verification is not an extra requirement. A linked THR wallet is a
cryptographic ownership proof and is required before the 1 THR transfer. Rank
1 without a wallet can receive the separate sponsorship entitlement from the
verified participation record, but v2 settlement is still pending. Under v2 reference amounts it needs 10,025 THC, a
0.5 THR user credit, and a separate 0.5 THR pool target, plus executable-quote
and network fees. Size the actual THR reserve from the live route; never count
the user's credit toward the pool target. The v2 path is currently only a
read-only preflight, so this entitlement cannot yet be marked fulfilled.

THC is an internal Earn reward unit; it is not acquired by swapping THR.
The contest can use only the Pythia Earn service account's spendable
internal THC. The one-time first-cycle bootstrap is exactly 100,000 THC; it is
an owner-authorized internal allocation, not a THR-to-THC conversion or a fixed
peg. Record it only with scripts/credit_pythia_earn_bootstrap.py after an
independent treasury attestor verifies the manual transfer of at least 100 THR
from the configured system wallet to the verified
`EARN_PYTHIA_SERVICE_WALLET_THR_ADDRESS`, where the custodian reserves it. The
operator separately confirms the internal credit. The executor is
idempotent and writes only the service account's internal THC ledger. It does
not transfer or lock THR, credit human accounts, alter staking, or replenish
automatically. Later replenishment from ads must use confirmed provider-receipt
evidence. A THR quote or pool position is never evidence of an internal THC
credit.

Keep THR accounting separate: reserve the 1 THR rank-1 award and fee, and
separately calculate the Wallet Unlock v2 user credit and pool target from a
live executable route quote. This runbook defines no fixed THC/THR price peg.
Both final asset checks must pass before settlement. The server never creates
or receives wallet private keys.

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
- `EARN_PYTHIA_SERVICE_WALLET_THR_ADDRESS`: dedicated signer address for the
  Earn service identity and destination of the manually funded one-time THR
  reserve. It must match the public key derived from the encrypted Pythia key
  record and differ from the system treasury source address.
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

The custodian must keep each allocation reserved until reconciled, including
across restarts. A replacement authorization for the same approved operation
must retain its allocation ID and evidence hash. A later, separate settlement
leg may use a new allocation ID and evidence hash after a fresh independent
reconciliation; it must use the same pinned custodian key and treasury
identity. Keep every allocation and reconciliation record with the protected
audit records. Do not treat the tool's gross THR balance check as proof that
funds are unencumbered. Operator approval explicitly acknowledges the
independent reconciliation.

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
the two contest credits and records award receipts. It does not create,
reserve or charge the sponsored Wallet Unlock v2 pledge. It never changes
provider status or debits a winner. Retrying the same approval does not pay
again. Any error rolls back the SQLite transaction. Existing pending advances
are reused only when their evidence and amounts match.

A first-place sponsored unlock, when due, remains a separate obligation. The
operator-only reservation step can reserve its 10,025 THC after the ordinary
award settlement. It does not transfer THR, create a wallet, execute the live
route or establish the separate pool position.

The sponsor reservation is a single operator command: it prints the current
plan, checks a fresh signed allocation from the pinned custodian key, and asks
for the exact phrase before it writes. This avoids copying a short-lived
review hash into a second command. The new allocation must cover the 10,000
THC awards plus the 10,025 THC unlock reserve. It is separately reconciled and
recorded; it does not replace or alter the allocation bound to the completed
ordinary-award settlement.

    python scripts/settle_earn_funded_awards.py --db /protected/earn_accounts.db --data-dir /protected/data --funding-attestation /protected/allocation.json reserve-sponsor-unlock --operator OPERATOR_LABEL --interactive-confirm

The command records an idempotent sponsored pledge against the Pythia
service-account reservation. The winner does not need an existing wallet:
after this code is deployed, the authenticated PWA reveals the sponsored
wallet creation flow. It generates the wallet key on the winner's device and
downloads the recovery kit there. The PWA then opens the Earn account's wallet
link step; the winner approves a signed ownership challenge. The service never
receives the private key. The general self-funded wallet-unlock flag stays
independent; the authenticated wallet-link flow may consume only this specific
operator-created sponsored pledge. The current change still does not credit
the 0.5 THR user allocation or establish the separate 0.5 THR pool target.
Those legs require their own live route, verified chain receipt, separately
funded enforced 33-year position, and proof. Until all legs are reconciled,
the sponsored package is not paid. Inspect its current THC reservation without
changing state:

    python scripts/settle_earn_funded_awards.py --db /protected/earn_accounts.db --data-dir /protected/data sponsor-unlock-status

The award-only `status` command does not claim the sponsored unlock is complete.

## THR handoff and reconciliation

THR and Earn use separate stores. The tool does not send THR. Rank 1 must link
a verified wallet before the 1 THR claim. If a sponsored unlock is due, do not
treat local wallet creation, wallet linking or the 1 THR prize as proof that
the sponsored package's separate THR credit and pool position were fulfilled.
After the wallet is verified, inspect the exact recipient:

    python scripts/settle_earn_funded_awards.py --db /protected/earn_accounts.db --data-dir /protected/data --show-plan prepare-thr
    python scripts/settle_earn_funded_awards.py --db /protected/earn_accounts.db --data-dir /protected/data --funding-attestation /protected/allocation.json claim-thr --expected-sha256 CLAIM_SHA256 --operator OPERATOR_LABEL --confirm-unencumbered-thr

Only a new durable claim authorizes the operator to arrange **one** transfer
through the existing authorized wallet workflow. Supply a fresh signed
allocation from the pinned custodian key for this later THR leg; the claim
records that funding proof separately from the original award settlement.
Check the recipient, fee and current unencumbered reserve independently. A repeated claim returns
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
audit storage. A new season requires all three leaderboard awards and any
first-place sponsored unlock to be separately reconciled. The current scheduler
does not check the independent v2 THR and pool receipts, so its award-only
status cannot prove the unlock is complete.

Provider reversals, treasury insolvency, changed evidence or a conflicting
recipient block activation. Preserve the journal and obtain independent
adjudication. Do not delete receipts, reset claims or edit balances to retry.
