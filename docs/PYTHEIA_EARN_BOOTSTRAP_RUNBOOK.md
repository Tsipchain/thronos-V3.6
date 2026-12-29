# Pythia Earn bootstrap: manual operator runbook

## Purpose and boundary

This is a one-time bootstrap for the Pythia Earn service account:

- Manually transfer and reserve at least 100 THR from the configured Pythia
  system wallet at the separately configured Earn reserve address.
- After that THR movement is independently confirmed, record exactly
  100,000.000000 internal THC in the Pythia Earn service account.
- The THC credit is an internal treasury allocation. It is not a THR-to-THC
  conversion, price peg, blockchain mint, or provider receipt.
- Human Earn balances and staking balances are not sources and are not changed
  by this bootstrap. Ad-revenue replenishment is a separate verified-receipt
  flow; this one-time command cannot be reused for top-ups.

The CLI only records the internal THC credit. It does not sign, send, or lock
THR. A signed reserve attestation is evidence from the independent treasury
custodian; it is not itself a consensus-enforced lock.

## Preconditions

Work from the protected master-node operator console with an existing Earn
SQLite database. Do not copy the database, wallet file, or private credentials
to CI or chat.

Protected configuration must identify:

- EARN_PYTHIA_TREASURY_EARN_ID: the Pythia Earn service account.
- PYTHIA_SYSTEM_THR_ADDRESS: the approved source treasury wallet.
- EARN_PYTHIA_SERVICE_WALLET_THR_ADDRESS: the service identity signer address.
- PYTHIA_EARN_THR_RESERVE_ADDRESS: the dedicated destination holding the THR
  reserve; it must differ from both the system treasury and identity signer.
- EARN_TREASURY_ATTESTOR_ED25519_PUBKEY: the pinned public key of the
  independent treasury attestor.
- NODE_ROLE=master.

The Earn service account must have account_kind='service' and a wallet link
whose address and public key match the configured service identity address.
Complete and verify the one-time wallet challenge before this step. Keep that
identity wallet separate from the reserve address. If identity or address does
not match, stop; do not change production wallet configuration to fit a
balance.

## Manual THR operation

The authorized operator transfers at least 100.000000 THR from the configured
system wallet to the configured reserve address and records the reserve
separately. Verify the confirmed transfer and reserve evidence from the
authoritative node or custodian record. Keep the transaction ID and a SHA-256
digest of the evidence. The service identity signer wallet does not receive
these funds. The internal THC script cannot verify or execute this movement.

Do not infer a 1:1000 exchange rate from the 100 THR reserve and 100,000 THC
bootstrap. They are separate policy allocations.

## Signed authorization

The independent treasury attestor signs the canonical JSON payload below with
the key whose public key is pinned in protected configuration. The signature
must cover exactly the listed payload fields. issued_at and expires_at are
Unix seconds, with a lifetime of at most 900 seconds.

    {
      "payload": {
        "domain": "thronos/earn/pythia-bootstrap-credit/v1",
        "credit_id": "pythia-earn-bootstrap-first-cycle-v1",
        "earn_user_id": "<configured pythia earn service id>",
        "treasury_wallet": "<configured system thr address>",
        "service_wallet": "<verified service identity thr address>",
        "reserve_wallet": "<configured reserve thr address>",
        "amount_thc": "100000.000000",
        "reserved_thr_amount": "100.000000",
        "reserve_tx_id": "<confirmed transfer id>",
        "reserve_evidence_sha256": "<64 lowercase hex characters>",
        "issued_at": 0,
        "expires_at": 0
      },
      "signature": "<128 hex characters>"
    }

The attestation binds the completed manual THR transfer and reserve evidence to
the one-time internal THC allocation. The application stores no attestor
private key.

## Review and record the bootstrap

First run the read-only review on the protected console:

    python scripts/credit_pythia_earn_bootstrap.py --db /protected/earn_accounts.db --authorization /protected/pythia-bootstrap.json review

If the result is blocked, stop and resolve the exact blocker. The review returns
a SHA-256 plan digest. Inspect full addresses only on the protected console:

    python scripts/credit_pythia_earn_bootstrap.py --db /protected/earn_accounts.db --authorization /protected/pythia-bootstrap.json --show-plan review

After verifying the plan, record the one-time internal credit:

    python scripts/credit_pythia_earn_bootstrap.py --db /protected/earn_accounts.db --authorization /protected/pythia-bootstrap.json credit --expected-sha256 <review_sha256> --operator <operator_label> --confirm-internal-credit

The transaction writes one confirmed pythia_internal_bootstrap ledger entry
and an immutable authorization record in the same SQLite transaction. Matching
retries return the existing entry; a different authorization or amount is a
conflict. The signed authorization must be current when the first write occurs.

## Verify and continue

On the protected database, confirm the service account has one bootstrap row
with source pythia_internal_bootstrap, source reference
pythia-earn-bootstrap-first-cycle-v1, amount 100000.000000, and state
confirmed. Confirm the row is joined to one authorization record with the
same account, amount, transfer ID, evidence digest, and valid signature.
Confirm human-account balances, active THC stakes, and reservation rows were
not changed by the bootstrap command.

Then run the separate funded-awards review using its own current signed funding
allocation. The first cycle requires 10,000 THC for the two 5,000 THC awards;
the rank-1 1 THR award and its 0.005 THR transfer fee remain separate. The
sponsored Wallet Unlock v2 entitlement is not fulfilled by this bootstrap and
still requires its own live route, reserve, user credit, pool position, and
receipts.

Do not run award settlement, claim THR, or mark the cycle complete until the
independent operator review passes and each applicable receipt is reconciled.
