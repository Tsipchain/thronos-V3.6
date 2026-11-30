# BTC bridge watch-only address registry

Status: draft safety slice. This registry does not activate bridge deposits.

## Purpose

The registry is the durable attribution boundary that was missing from the
legacy shared-address design. It stores one operator-derived mainnet address
for one intent and one canonical recipient, then records exact integer-satoshi
outputs as network:txid:vout observations.

The registry never:

- derives a private key, seed, or signer;
- signs or broadcasts Bitcoin;
- credits a Thronos balance;
- settles a bridge transfer;
- treats an acknowledgement as blockchain finality.

## Binding

The SQLite database is bound on first open to:

- network = main;
- one descriptor fingerprint;
- one bridge configuration version.

A restart with another network, descriptor fingerprint, or configuration version
fails closed. The address and derivation index have durable unique constraints,
so an expired or quarantined address cannot silently be reassigned.

The caller supplies an address and scriptPubKey already derived by the approved
watch-only descriptor workflow. This slice deliberately does not implement
descriptor derivation. No private key or seed belongs in the web service,
observer, GPU rig, AI agent, Bluetooth, Wi-Fi, or LoRa layer.

## Observation rules

An output is accepted only when:

1. the address already belongs to a persisted allocation;
2. the supplied scriptPubKey exactly matches the allocation;
3. amount_sats is a positive integer;
4. the txid and vout form a valid exact outpoint;
5. the network and block identity are valid when a block is supplied.

The same network:txid:vout is idempotent. Conflicting amount, allocation, script,
or block identity is rejected. Reorgs quarantine the outpoint, and a later
reappearance cannot automatically clear that quarantine.

Six confirmations remains the minimum confirmation policy for this slice.
The confirmed state is an observation state only. It is not permission to mint,
credit, or settle.

Late payments to expired allocations are preserved and quarantined for manual
review. Expiration is never address reuse.

## Operational prerequisites before activation

A later activation review still requires:

- an operator-approved watch-only descriptor and custody-role inventory;
- descriptor gap-limit and recovery evidence;
- a persistent Railway/local database volume with backup and restore drill;
- Bitcoin Core network/genesis verification;
- observer checkpoint and ZMQ-gap reconciliation;
- a separately reviewed idempotent accounting handoff;
- explicit fee-payer policy for any BTC-to-Thronos operation;
- independent approval before enabling any bridge deposit route.

Until those items are complete, keep the existing fail-closed bridge behavior
from PR #961 and do not deploy this draft.
