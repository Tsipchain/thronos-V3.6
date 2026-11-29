# Thronos Decent Music — bounded closure audit

Date: 2026-11-29  
Repository: `Tsipchain/thronos-V3.6`  
Canonical entry point: `server.py`  
Audited baseline: `main` at `face64a7c14ec749d8834e59c50495e4350024e7`

This audit distinguishes the live `main` implementation from the focused branch patch. It does not claim that the Music service is production-ready merely because the existing test/build checks pass.

## End-to-end map

### Authoritative mining reward → Pythia/AI pool

The authoritative block submission path is `_process_mining_submission()` in `server.py`. On the master it calculates the existing base split:

- 80% miner;
- 10% AI/Pythia share;
- 5% full-node share;
- 5% ecosystem share.

The AI share is rounded to six decimals, included in `new_block.reward_split`, recorded in the mining reward metadata as `reward_to_ai`, and credited to `AI_WALLET_ADDRESS` in the same ledger write as the miner share. The simple miner submit route rejects `READ_ONLY`/replica writes, and the global read-only middleware rejects other state-changing requests on replicas.

This preserves the owner correction: the miner block reward is the source event; the 10% allocation is deterministic and ledger-recorded; Pythia may only use funds that already exist in that funded pool. No new percentage is introduced by this branch.

The current implementation still has two accounting concepts that must be reconciled in a future Wallet/Earn slice:

1. `AI_WALLET_ADDRESS` is the ledger-side funded account used by mining and several legacy reward paths.
2. `ai_pool.json` is a separate pool-state file. `credit_ai_pool()` currently documents and accepts music-tip-originated credits, while `distribute_ai_rewards_step()` distributes from that file using configurable miner/IoT shares and a configurable distribution percentage.

The latter is not evidence that a new mining reward was created. It is a separate pool-distribution mechanism and currently lacks one global source-event idempotency record. That is a production blocker, not something this Music-only patch should guess at.

### Direct artist tips

`POST /api/v1/music/tip` (plus legacy aliases) currently:

- authenticates through Wallet V1 signed format or `validate_effective_auth()`;
- resolves the artist from the server-side track record rather than trusting the submitted artist field;
- normalizes amounts with token decimals and `ROUND_DOWN`;
- supports native THR, WBTC, and catalogued transferable custom tokens;
- charges the existing THR tip fee on top, credits the exact tip to the artist, and splits the fee through the existing fee path;
- writes a `music_tip` transaction to chain/normalized history and emits a `MUSIC_TIP` event carrying the transaction id, track, sender, artist, token, amount, and fee.

The endpoint still has no request-level replay/idempotency key guard. A retry can therefore repeat a valid transfer. The mobile adapter also sends `address` while the server contract reads `from_address`; its artist and auth fields are not aligned with the canonical Wallet V1 tip envelope. These are explicit blockers for a financial follow-up, not changed here.

### Cross-Chain Events and wallet history

Cross-chain events are stored in the shared event bus and are normalized through the existing wallet-history pipeline. Cross-chain remains a history category/filter and transfer-scope classification; it is not a second wallet identity or ledger. The Music tip event links back to the `music_tip` transaction via `payload.tx_id`.

The existing categorizer also keeps `music_gps_telemetry`, `iot_telemetry`, `iot_reward`, `iot_mining_reward`, and `gps_mining` in the IoT category before the generic Music match. Mining rewards remain in the mining category, while normalized domain mapping keeps Music, AI, and IoT distinct.

### Wallet PWA / native APK surface

The repository contains the Wallet PWA/mobile source under `thronos-wallet-app/`, including `MusicScreen.tsx` and `services/api.ts`. It calls the Music track, play, tip, playlist, offline, session, and GPS routes.

Known adapter gaps in the current source:

- `recordPlay()` and `MusicScreen` send `{address}`, while `/api/v1/music/play/<track_id>` reads `listener_address`.
- `tipArtist()` and `MusicScreen` send `{address, artist, ...}`, while the canonical tip route reads `from_address` and requires Wallet V1 auth/signature data.
- Offline save is not bound to the canonical tip authentication contract and includes a legacy optional direct tip path.

No separate native APK repository was found in this `thronos-V3.6` checkout. No native code is invented in this PR. The exact next adapter is a versioned Wallet V1 Music contract shared by PWA and APK once the APK repository is identified.

### Telemetry / IoT listener rewards

`/api/iot/telemetry` records an IoT telemetry transaction and, when the current sample threshold is met, debits `AI_WALLET_ADDRESS` and records a separate `gps_mining` reward. The route accepts a `music_session` link, but that link is attribution metadata, not a license to reward a play.

`/api/music/gps_telemetry` records an IoT-class `music_gps_telemetry` event and a training contribution. It also contains a legacy every-ten-samples artist royalty debit from `AI_WALLET_ADDRESS`. `/api/music/auto_reward` calls `distribute_music_reward()` with an 80/10/10 Music split and comments that it is inflationary. These paths do not share a single authoritative eligibility, funding, replay, or `reward_paid/reward_txid` contract.

Therefore a listener must not be credited merely because a track was played until the authoritative eligibility and anti-abuse rules are unified. The existing code is useful evidence for the next design, but it is not a production-safe settlement contract.

## Focused implementation in this branch

This branch makes one reversible, non-financial closure slice:

- DB-backed playlist item writes require an explicit owner address;
- owner checks are fail-closed for add/remove/delete;
- unknown track ids are rejected before insertion;
- repeated insertion of the same track is idempotent and does not rewrite the playlist timestamp;
- API routes return a client error when the owner address is missing.

No ledger, payout, settlement, mining split, Pythia distribution, identity, tip, or native-wallet semantics are changed.

## Verification matrix

| Area | Current evidence | Status in this branch |
|---|---|---|
| Mining 10% allocation | `_process_mining_submission()` uses the existing 80/10/5/5 split, six-decimal rounding, reward metadata, and one master ledger write | Read-only audit; no economic code changed |
| Master/replica authority | `api_miner_submit`, AI-pool writes, and read-only middleware guard replica writes | Read-only regression checks |
| Tip amount/fee/category | Wallet V1 auth, decimal normalization, supported-token branches, `music_tip` tx and `MUSIC_TIP` event exist | Existing path read; replay remains blocked |
| Duplicate tip/replay | No request idempotency key or source-event guard on the Music tip path | Not production-ready; requires Wallet/Earn change |
| Wrong artist/account | Artist is resolved from track, but mobile contract is mismatched and the endpoint has no explicit artist-ownership assertion | Not closed by this PR |
| Unsupported currency | Unknown and non-transferable token branches return errors | Existing path read |
| Cross-chain attribution | Shared wallet history/filter and `MUSIC_TIP.payload.tx_id` linkage | Existing path read |
| Telemetry vs reward | IoT category is distinct, but legacy Music GPS/auto-reward paths still pay through separate logic | Not production-ready |
| Playlist isolation | Owner/track/idempotency behavior now covered by five focused tests | Closed in this slice |

## Not production-ready / blockers

1. Music tips need a canonical idempotency key bound to the authenticated sender, exact asset, amount, artist/track, and authoritative transaction id before retries can be safe.
2. Mining allocation and Pythia distribution need one source-event/reward record with replay protection. Existing `reward_paid`/`reward_txid` patterns elsewhere in the monolith are not yet applied consistently to this path.
3. The ledger-side AI wallet and JSON AI-pool accounting need a Wallet/Earn owner decision so a funded 10% mining allocation cannot be double-counted or confused with Music fees, Music rewards, or IoT listener rewards.
4. `offline/save`, `auto_reward`, and GPS telemetry require authentication, eligibility, anti-abuse, and funding rules before financial use.
5. The PWA/APK request envelope must be aligned to the canonical Wallet V1 Music contract; the APK repository/adapter is not present here.

## Next safe step

Create a separate Wallet/Earn review slice that first specifies the authoritative source-event id, `reward_paid`, `reward_txid`, and idempotency behavior for mining → Pythia allocation and for direct Music tips. Then add integration tests against master and replica app instances. Only after that should the PWA and native APK adapters be changed together.
