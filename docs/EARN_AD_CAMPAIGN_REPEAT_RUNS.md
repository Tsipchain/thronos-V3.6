# Earn advertising repeat runs

## Scope

This change lets an advertiser repeat a finalized paid campaign using its last approved settings and creatives. Every repeat is a new campaign run with its own campaign ID, counters, escrow entries, and report. The source run and its audit history remain intact.

A repeat is allowed only after the source run reaches `completed`, `exhausted`, or `refunded`. The advertiser must still be active, the source campaign policy must be approved, and at least one approved creative must pass policy again. A pending, active, or paused child run blocks another repeat in the same series.

## Advertiser flow

1. Open a finalized campaign and choose **Repeat campaign**.
2. The service creates a linked run with the same campaign type, bid, budget caps, placement, targeting, and approved creatives. A prior time window is carried forward by duration from the time of the new run.
3. The repeat action itself does not move THC. It returns a new campaign in `funding_required`.
4. The dashboard reads a fresh funding quote and presents the exact funding due.
5. The advertiser confirms the separate **Create & Fund** action. The existing session-authenticated walletless escrow flow reserves cleared Earn THC from that advertiser's available account balance.
6. Only a fully funded and approved run becomes active. Verified delivery proofs and view/click events continue to determine serving and billable use. Budget exhaustion finalizes the run; residual reserved THC is released by the existing finalization logic.

The request key is idempotent and kept in the browser session while a request is unresolved. Retrying the same key returns the already-created run instead of creating another. A second pending run in the same series is rejected.

## Accounting boundaries

- Campaign advertising funding in this path is an internal Earn THC escrow reservation. It is not a THR wallet transfer, a token mint, or a payment to the Pythia pool.
- The separate wallet-signed escrow route and its THR settlement adapter are not used by this repeat flow.
- CPM campaigns remain fundable under the current quote policy. A newly repeated CPC run is fundable because it is a fresh, policy-checked run; the legacy CPC funding guard remains for existing CPC campaigns.
- Campaign creation/repeat does not authorize or execute a charge. An advertiser must separately review and confirm the new run's funding amount.
- No production delivery secret, publisher credentials, wallet keys, balances, or deployment settings are changed by this PR.

## Delivery gate

Verified paid serving still requires all of the existing runtime gates: a non-empty `EARN_DELIVERY_SECRET`, an active publisher, an active placement, and authenticated publisher postbacks. This code change does not enable those production settings. House ads are not a substitute for verified paid delivery.

Before a live campaign is charged, verify the publisher preflight and delivery path in a test environment, use a test advertiser with cleared THC, confirm the escrow reservation and campaign report, exhaust a small budget, repeat the campaign, and reconcile both runs' THC balances and audit rows. Production enablement is a separate operator action.
