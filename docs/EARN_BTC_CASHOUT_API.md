# Earn BTC cashout API contract

All endpoints are account-authenticated except the read-only configuration
endpoint.  Authentication uses the existing Earn Bearer session or secure
HttpOnly session cookie.  THR wallet ownership is not checked or required.

## `GET /api/earn/btc-cashout/config`

Returns feature state, thresholds, fee policy, quote TTL, and whether a rate
is configured.  It never returns reserve addresses or RPC details.

## `POST /api/earn/btc-cashout/quote`

Request:

```json
{"gross_thc":"100000.000000"}
```

Response includes `quote_ref`, gross THC, fee bps/THC, net THC,
`sat_per_thc`, network fee, exact `btc_amount_sat`, expiry, and
`wallet_required:false`.  Quotes are immutable and single-use.

## `POST /api/earn/btc-cashout/request`

Request:

```json
{
  "quote_ref":"ebq_...",
  "btc_address":"1BoatSLRHtKNngkdXEeobR76b53LETtpyT",
  "confirm":true,
  "idempotency_key":"client-generated-unique-key"
}
```

`confirm` must be the JSON boolean `true`.  The address must be a valid
Bitcoin mainnet Base58Check or Bech32/Bech32m address.  The server atomically
validates identity, balance, risk limits, quote status, reserve attestation,
quote consumption, THC reservation, cashout record and audit events.

The response contains `withdrawal_id` and starts in `funds_reserved`.

Possible fail-closed errors include `btc_cashout_not_enabled`,
`identity_verification_required`, `btc_cashout_quote_expired`,
`insufficient_thc_balance`, `btc_reserve_unavailable`, and
`btc_reserve_insufficient`.

## `GET /api/earn/btc-cashout/history`

Returns only the authenticated account's cashout records.

## `GET /api/earn/btc-cashout/<cashout_id>`

Returns the caller-owned cashout, lifecycle state, exact payout terms and
append-only audit events.  There is deliberately no public approve, sign or
broadcast endpoint.
