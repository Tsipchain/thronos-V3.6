# Earn awards and festive season

For funded settlement and the activation gate, follow
[the funded awards runbook](EARN_FUNDED_AWARDS_RUNBOOK.md). The review and
advance commands below remain nonpaying tools; they cannot release awards.

## Approved first-cycle review

The requested prizes are 1 THR for rank 1 and 5,000 THC each for ranks 2
and 3. Rank 1 also receives a sponsored wallet unlock if no wallet is linked.
This is an entitlement for review, not a transfer or permission to create
private keys on the server. A wallet must be created and controlled by its user.

The review tool uses the existing verified-provider receipt predicate and the
original cycle boundaries. Pending receipts, tied prize ranks, dormant winners,
or an empty ranking block recording. It does not silently re-rank people or
clear provider rewards. Provider reversals can change a review after recording;
a changed digest requires independent adjudication, not a second payment.

On an authorized local copy or protected administrative host:

    python scripts/review_earn_awards.py --db /protected/earn.db

After reviewing the digest and blockers, an authorized local operator may record
the review in the existing database:

    python scripts/review_earn_awards.py --db /protected/earn.db --record --expected-sha256 DIGEST --operator OPERATOR_LABEL

The record is idempotent and has status awaiting_funding. The tool does not
credit THC, transfer THR, unlock a wallet, or expose an HTTP endpoint. Restrict
database access to authorized operators. Take a verified backup before writing.
A changed digest or conflicting recorded review stops the operation.

## Provisional Pythia commitments

After reviewing the original cycle, an authorized local operator may explicitly
record nonspendable pending credits for ranks 2 and 3. Use the review digest:

    python scripts/review_earn_awards.py --db /protected/earn.db
    python scripts/advance_earn_awards.py --db /protected/earn.db --expected-sha256 DIGEST --operator OPERATOR_LABEL --authorize-pending-advance --approve-provisional

The second command requires a protected database and explicit approval. It
allows only the pending-receipts blocker; ties, dormant winners, an unfinished
cycle, or changed evidence stop it. It records the exact review and ledger
credits atomically and is idempotent. Credits are pending and cannot be spent,
staked or cashed out. The rank 1 THR and sponsored unlock remain obligations
awaiting their separate funded settlement. No provider receipt is marked paid.

These are commitments, not verified treasury transfers. Before making any credit
spendable, independently establish unencumbered Pythia funding, reserve it and
implement an atomic settlement path. Never reimburse Pythia from dormant
user balances. Reversals or changed rankings require manual review; do not
silently overwrite the recorded commitment.

Before payment, verify provider settlement and actual available treasury funds,
fund the separate contest budget (including 1 THR and any sponsored pledge),
verify the recipient's wallet ownership, and implement or approve the existing
ledger's atomic, idempotent settlement path. Do not treat a ranking score or
internal clearance as provider payment. A winner without a wallet must complete
the existing user-controlled wallet creation/link flow. Sponsorship must be
funded separately and must not debit the winner. No prize is paid by this tool.

## Schedule a new season

A local operator can schedule a future, fixed 30-day window in the existing Earn
database. Pick the actual start and ID first; timestamps must include an offset.

    python scripts/schedule_earn_season.py --db /protected/earn.db --campaign-id festive-001 --start ISO_TIMESTAMP_WITH_OFFSET --operator OPERATOR_LABEL --approve-schedule

Scheduling is explicit and immutable. Overlaps are rejected. The shared web and
Wallet PWA leaderboard selects the most recently started season. Original
receipts and the original cycle remain unchanged. The command does not fund
prizes, mint NFTs or activate payments.

## Hidden NFTs and physical copies

Use the existing physical-assets registry and approved creator/production
workflow. Before launch, select the number of copies, verify design hashes and
serials, confirm the printer's capacity and shipping terms, and associate each
real NFT with its physical edition. A future discovery adapter must authenticate
the Earn account, reserve each discovery once, verify the existing NFT and
owner through the signed-intent asset flow, and reconcile fulfillment. Keep
claim secrets and delivery details private. Discovery and NFT issuance are not
enabled by the season scheduler.

## Wallet and staking

The existing wallet unlock flow reserves 10,025 THC and applies the existing
50% locked / 50% burn-eligible pledge policy. Its device-owned signed link is
required; the EARN_WALLET_UNLOCK_ENABLED gate remains controlled by the operator.
Do not enable it until the device flow and funding/pledge settlement are approved.
A free sponsored unlock needs a separate funded sponsor path; it cannot be
implemented by silently charging the winner.

Existing THC staking supports an optional one_year term with explicit fee
acceptance. Users choose their own amount and term. The current fee is 0.09%
on stake and unstake. Displayed returns are projections, not funded yield.
Do not lock pending or disputed rewards or promise an APY without a funded
reward policy.

Thirty or 32 days of inactivity does not transfer ownership. Do not sweep user
THC into Pythia or the contest pool. Existing dormancy status supports
reactivation. Only separately verified, unencumbered platform funds or an
explicitly consented and auditable user operation may fund a program. Keep
user claims, provider receivables, staking locks and platform reserves separate.

