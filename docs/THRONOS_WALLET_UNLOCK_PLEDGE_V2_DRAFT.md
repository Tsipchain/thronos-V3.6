# Wallet Unlock Pledge V2 — Owner Draft

**Status:** non-activating design draft  
**Scope:** wallet access and pledge accounting only. This policy is separate from Earn awards/cash-out and from existing legacy/dormancy rules.

## Owner decisions recorded

- Eligibility: the user's presence as a participant in the finalized leaderboard for the immediately preceding month. A top rank or prize is not required; leaderboard membership alone is the participation proof.
- USD reference for the initial unlock pledge: $10.
- Owner-specified reference values: 10,025 THC = $10 and 1 THR = $10.
- Pledge allocation: 5,012.5 THC ($5 reference) to Pythia; the other 5,012.5 THC remains locked as the user's permanent pledge.
- User wallet credit: 0.5 THR ($5 reference) credited immediately so the wallet can use ThronosChain services.
- BTC, USDT and other payment routes use an executable quote at transaction time. A fixed 0.0001 BTC is not a permanent $10 equivalent.

## Proposed ledger flow

1. Verify the user's membership in the finalized leaderboard snapshot for the immediately preceding month. Bind the snapshot's cycle ID, closed-at time, stable participant ID and proof hash to the wallet intent. Do not use rank, THC balances/awards, provider revenue or legacy/dormancy state as eligibility conditions.
2. The user reviews and signs a device-owned wallet intent that binds the cycle receipt, wallet address, exact pledge amounts, conversion quote, fees, quote expiry, nonce and policy version.
3. The settlement layer atomically records the 5,012.5 THC Pythia allocation and 5,012.5 THC permanent lock. Pending, reversed, disputed or already pledged THC is ineligible.
4. Pythia credits 0.5 THR to the user's wallet from confirmed, unencumbered Pythia mining/treasury funds. This credit is spendable after the on-chain transfer is confirmed.
5. Separately, Pythia's 33-year legacy pool receives the THR acquired from its 5,012.5 THC allocation at the actual executable route. The target is 0.5 THR at the owner reference rate. The pool lock and user credit are separate positions; the same THR cannot satisfy both.
6. If the available route cannot acquire the full pool target after fees, slippage and minimum amounts, the flow remains pending and reports the shortfall. It must not mint a synthetic receipt or mark the pledge complete.

## Quote and fee rules

- The $10 amount is a policy reference, not a guarantee of outside-market value for THR or THC.
- BTC amount is calculated from the route's executable quote when the user confirms. The quote records source, price, timestamp, expiry, expected net output and maximum slippage.
- USDT requires the verified BNB Chain token contract and route-specific gas, trading, withdrawal and minimum-notional checks.
- Network fees, provider/exchange fees, pool fees and minimum spendable/withdrawal amounts are separate fields. They are shown before signature and are not silently deducted from the $10 pledge target.
- An expired quote, inadequate net output, changed route, or failed confirmation stops settlement. Retries use the same idempotency key and cannot charge or credit twice.

## Issuance and security gates

- The immediate 0.5 THR credit must come from an independently checked, available Pythia allocation. If an authorized consensus issuance path is used instead, it must respect the actual THR supply cap and persist a verifiable chain receipt. No application-only balance increment counts as a THR transfer.
- The 33-year lock must be enforced by an on-chain or consensus-backed mechanism with a durable maturity record. A database timestamp alone is insufficient.
- The Pythia THC allocation, permanent user lock, user THR transfer, legacy-pool THR lock and all fees use separate ledger entries and reconciliation IDs.
- The leaderboard snapshot source, THC source/ledger, Pythia wallet, pool contract, signed quote provider, actual reserves and recovery rules must be pinned before implementation can move funds.
- The wallet remains user-controlled. The server never creates or receives a user's private key, seed or recovery material.
- No production flag, mint, swap, pledge debit, wallet link or payout is enabled by this draft.

## Existing Earn boundary

The current Earn unlock implementation has its own 10,025 THC 50% locked / 50% burn-eligible rule and a disabled-by-default Earn flag. This V2 proposal does not reuse or alter that route, its database, or the funded awards settlement. See [EARN_FESTIVE_AWARDS.md](EARN_FESTIVE_AWARDS.md) and [EARN_FUNDED_AWARDS_RUNBOOK.md](EARN_FUNDED_AWARDS_RUNBOOK.md).

## Open integration gates

- Confirm whether the intended source is the existing `/api/earn/leaderboard` or a different competition leaderboard. The existing route is Earn/provider-receipt based, uses a 30-day window and returns at most 50 entries; it does not expose a complete historical participant snapshot. Pin a complete prior-month snapshot and stable participant mapping, without using Earn balances or awards for pledge accounting.
- Confirm the native/non-Earn THC asset and its source. Current Earn documentation describes Earn THC as an internal reward-ledger unit; it cannot be silently treated as a wallet-chain token.
- Verify Pythia's actual confirmed liquid THR allocation for immediate user credits and separately reconcile the 33-year pool target.
- Verify whether the existing wallet/chain has a permitted, capped THR issuance path. The current native-supply policy must be checked against the running consensus implementation.
- Specify recovery, errors, reorgs, duplicate receipts, user support, and accounting for a permanent pledge.
- Complete the independent Pair A physical/R6 gates before claiming offline BTC transaction readiness. This wallet policy does not close or substitute for Pair A acceptance.


## Integration audit — 2026-12-29

The following repository paths were checked before implementation:

| Area | Verified in current source | Consequence |
|---|---|---|
| Participation proof | The only implemented monthly leaderboard located is `/api/earn/leaderboard`. It is a 30-day window over verified provider receipts, returns at most 50 ranked entries, and has no prior-window snapshot/export endpoint. A new `/api/wallet/unlock-pledge-v2/preflight` read-only route checks the authenticated user's membership in the latest closed window. | The preflight uses membership only and returns no rank, prize or balance. It does not persist a finalized snapshot or authorize payment; a later settlement must re-check and atomically consume a durable entitlement. |
| Pythia service identity | `services/pythia_earn_signer.py` accepts only the `earn_pythia_service_account_enroll` challenge. The admin provisioning route documented in `docs/EARN_FUNDED_AWARDS_RUNBOOK.md` creates an Earn service identity; it does not authorize pledge settlement or THR transfers. | Keep that enrollment separate. A password or email is not needed for a service identity, but the currently documented signer must not be repurposed as this policy's proof or payment authority. |
| THC source | The documented Earn `thc_ledger` is an internal Earn account ledger. No independent wallet-chain THC ledger/source suitable for this pledge was identified. | The 5,012.5 + 5,012.5 THC split cannot be debited or locked until the owner-approved non-Earn THC source and its confirmation/reversal rules are identified. |
| THR transfer | `services/thr_ledger.py` writes the app's THR ledger and transaction files. Its staking helper records an `earn_staking` lock without a maturity/term argument. | Do not treat that helper as proof of mining reserve, a confirmed external chain transfer, or a 33-year lock. Use it only after the authoritative settlement and lock mechanism is specified. |
| Pythia pool | The Pythia pool helper updates pool reserve and position files; it documents that the caller must debit THR separately. | Pool accounting alone cannot prove funding, execute the THC-to-THR route, or enforce a 33-year maturity. |

Railway was also inspected read-only: production has no staged changes; the master, replica and BTC API adapter report successful deployments. This confirms service presence/health metadata only. It does not prove Pythia's unencumbered THR reserve, finalized leaderboard membership, a confirmed BTC anchor, or settlement readiness.

## Safe implementation order

1. Keep the new preflight read-only. Add an immutable, complete participant snapshot for the closed cycle, stable participant-to-wallet mapping, integrity proof and one-time entitlement journal. Reject duplicate cycle claims; do not use Earn balances or awards for pledge accounting.
2. Add a read-only preflight that reports verified leaderboard membership, non-Earn THC availability, Pythia free THR, route quote/minimums, and pool-lock capability without writing balances.
3. Add a sandbox settlement journal and reconciliation path with idempotency, exact amount/fee checks, and failure/reversal cases.
4. Only after those pass, connect the signed device intent to separate THC pledge entries, the 0.5 THR user credit, and the separately funded 33-year pool position.
5. Keep all production issuance, transfers, pledge debits, and feature flags disabled until Pair A's independent BTC/R6 acceptance and the required reserve/consensus evidence are complete.
