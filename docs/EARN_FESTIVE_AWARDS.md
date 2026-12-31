# Earn awards and festive season

For funded settlement and the activation gate, follow
[the funded awards runbook](EARN_FUNDED_AWARDS_RUNBOOK.md). The review and
advance commands below remain nonpaying tools; they cannot release awards.

## Approved first-cycle review

The requested prizes are 1 THR for rank 1 and 5,000 THC each for ranks 2
and 3. If rank 1 has no verified wallet, the first-place package also includes
a sponsored Wallet Unlock v2 entitlement. The winner does not need to bring an
existing wallet: Thronos sponsors the package, and the winner creates and
controls the wallet on their own device. The private key stays with the winner.
This entitlement is separate from the 1 THR leaderboard prize.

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
staked or cashed out. The rank 1 THR prize and ranks 2 and 3 THC prizes remain
obligations awaiting separate funded settlement. A conditional sponsored
Wallet Unlock v2 entitlement for an unlinked first-place winner is tracked
separately. No provider receipt is marked paid.

These are commitments, not verified treasury transfers. Before making any credit
spendable, independently establish unencumbered Pythia funding, reserve it and
implement an atomic settlement path. Never reimburse Pythia from dormant
user balances. Reversals or changed rankings require manual review; do not
silently overwrite the recorded commitment.

Before payment, verify provider settlement and actual available treasury funds,
fund the contest budget (10,000 THC for ranks 2 and 3 plus 1.005 THR for rank 1
and the transfer fee), verify wallet ownership, and use the atomic, idempotent
settlement path. Do not treat ranking or internal clearance as provider payment.
If rank 1 has no wallet, separately reserve the sponsored v2 unlock's 10,025
THC pledge. The operator-only `reserve-sponsor-unlock` command records this
THC reservation and sponsored pledge, with 5,012.5 THC marked permanently
locked and 5,012.5 THC marked burn-eligible under the existing pledge schema.
The reservation does not execute either disposition, credit the 0.5 THR user
allocation, or establish the separate 0.5 THR pool target. Those require a live
executable route, verified wallet and chain receipts, plus proof of the
enforced pool position. The sponsored unlock cannot be reported as paid until
all of those legs are reconciled. No THR prize is paid by the THC settlement
tool.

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

Wallet Unlock v2 is separate from ordinary leaderboard prizes. General
eligibility requires participation in the finalized immediately preceding
monthly cycle; a top rank is not required. Verified provider-receipt
participation is the Earn-cycle proof and email verification is not a separate
requirement. A cryptographically verified THR wallet link proves wallet
ownership for THR transfers. The first-place winner has an additional
sponsored entitlement if no verified wallet is linked. The target
economics are 10,025 THC total: 5,012.5 THC allocated to Pythia and 5,012.5
THC permanently locked for the user, plus an immediate 0.5 THR user credit
from a verified, unencumbered Pythia allocation. BTC and USDT pledges require
live executable quotes and separate route, network, pool and minimum-spend
checks. Pythia's 33-year pool position must be separately funded and enforced.
The sponsored reservation and local wallet-creation flow are staged in a draft
change. The reservation does not execute the permanent THC lock, credit the
0.5 THR user allocation, or establish the separate 0.5 THR pool target. Those
legs need their own executable routes and reconciled receipts. Do not count
this policy in the ordinary Earn prize budget or report the package paid until
all of its legs are fulfilled.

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

