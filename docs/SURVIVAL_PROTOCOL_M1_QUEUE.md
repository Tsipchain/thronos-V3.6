# Survival Protocol M1 — durable offline queue

M1 adds the durable queue boundary after the signed M0 envelope. It is the
piece that lets an offline node restart without forgetting a signed message,
retry a delivery, or accepting the same sender nonce twice.

## What this implements

- SQLite with WAL and a unique `(sender, nonce)` constraint;
- idempotent `message_id` insertion;
- durable delivery attempts, leases, retry time and last error;
- explicit transport labels: `local`, `bluetooth`, `wifi`, `lora`;
- trusted-checkpoint and signature verification before persistence;
- lifecycle transitions inherited from M0;
- required source/reference evidence for network submission and chain
  confirmation;
- expiry and secret-material rejection.

## What this does not implement

The queue is not a wallet ledger and not a blockchain node. It does not:

- debit or credit THR, BTC, THC or any other asset;
- construct or sign a Bitcoin transaction or PSBT;
- broadcast to Bitcoin Core or the Thronos master node;
- treat Bluetooth/Wi-Fi/LoRa acknowledgement as confirmation;
- derive keys, store keys, store seeds, or accept private key material.

LoRa is suitable for a compact signed envelope reference, digest, or reviewed
fragment transport. This module deliberately rejects an oversized payload; it
does not invent fragmentation rules for a financial message.

## Next integration boundary

The later adapter must be separately authenticated and must perform, in order:

1. verify the envelope and trusted checkpoint;
2. verify durable replay/nonce state;
3. validate the Thronos transaction against canonical chain state;
4. charge the explicitly selected fee payer in the THR ledger;
5. return a durable transaction reference;
6. let the observer/chain confirmation move the envelope to
   `chain_confirmed`.

For BTC, the offline path must carry a PSBT or already signed transaction
created by an explicitly approved Bitcoin wallet. The observer remains
read-only and is the authority for network, txid, UTXO, confirmation and reorg
evidence. No AI, GPU rig, LoRa device, or relay may hold a Bitcoin private key.
