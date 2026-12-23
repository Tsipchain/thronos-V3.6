# MEDICE consent anchoring and hospital-node RFC

**Status:** design draft only. This RFC changes no live consensus settings and is not a production authorization.

## Purpose

Define the chain and node work needed before a MEDICE consent digest can safely enable a contracted hospital to read consent-scoped patient data. The patient-at-home path remains independent of hospital enrollment.

## Current implementation findings

The current main-node source does not provide suitable finality evidence for MEDICE:

- `/api/chain/hash/submit` appends a hash record directly to the chain JSON file and returns a calculated height. This does not prove that the record is included in a mined block.
- The legacy non-Stratum proof-of-work hash is calculated from the previous hash, miner address and nonce; it does not commit the transaction set.
- `/api/v1/receive_block` checks only that a block object has a hash and reward before accepting it. It does not validate proof-of-work, transaction inclusion or chain linkage.
- The block producer records a 5% full-node share as metadata, but the live payout path explicitly leaves rewards for registered full-node operators for a future phase. `core_node_management.py` is a standalone in-memory registry and is not wired into the live block path.

These paths must not be used to set a MEDICE consent to confirmed or to promise hospital-node rewards.

## Required consent transaction

The write API must accept a strict allowlist only:

- `consent_ref`: random, opaque reference unrelated to a patient or hospital identifier;
- `consent_digest`: SHA-256 digest of the canonical consent record;
- `consent_version` and an integer timestamp;
- an idempotency value derived from the digest.

It must reject names, AMKA, patient IDs, readings, preferences, consent text, and unknown fields. The endpoint must use a dedicated service credential, never an admin secret in a URL. An accepted write remains pending; API acceptance is not finality.

## Versioned block commitment

A new block version must commit the complete canonical transaction set:

1. Freeze the transaction snapshot for a mining job and produce a deterministic transaction root.
2. Include that root, the network identifier, block version, previous block hash, timestamp, target, nonce and miner identity in the canonical block header.
3. Require miners to submit the exact job version and transaction root; reject changed, omitted, duplicate or reordered commitments.
4. Store the transaction root and enough public transaction hashes to verify inclusion. Keep clinical payloads out of the block.
5. Update every full node and supported miner path to recompute the header, verify proof-of-work and verify the transaction root.
6. Replace shape-only peer ingestion with the same validator used by local block submission.

The serialization, hash algorithm, transaction ordering, activation height and legacy compatibility rules must be frozen before implementation. The new block version must be opt-in on an isolated test network until all node and miner implementations are compatible and governance approves activation. No production fork or silent default switch.

## MEDICE confirmation observer

MEDICE must treat a consent as confirmed only when its observer verifies:

- the exact digest and opaque reference in the committed transaction set;
- the block header, proof-of-work and transaction root;
- linkage to the canonical chain tip and the governance-approved confirmation depth;
- a consistent result from independently operated chain readers;
- no reorganization or revocation that invalidates the consent.

The observer exposes only pending, included, confirmed, orphaned or revoked status. On uncertainty, node disagreement, unavailable evidence or chain reorganization, hospital access remains closed. The hospital API must not contain a manual confirmation route.

## Contracted hospital node

The first on-premises hospital node is a read-only replica/observer:

- it stores and validates public chain data only;
- it has no MEDICE database access, patient identifiers, readings, hospital credentials, or MEDICE signing keys;
- it cannot write blocks, approve hospitals, or issue patient access;
- it is installed in a separated network segment and monitored independently.

A read-only node is network participation, but it does not automatically qualify for rewards. Reward eligibility requires an integrated registry, institution verification, governance approval, objective uptime/service evidence, a bounded allocation, and an audited payout path. Patient counts and clinical activity must not drive rewards.

## Rollout and acceptance gates

1. Implement canonical serialization, transaction root, block-version validation and peer verification behind an explicit test-network activation setting.
2. Update the supported miner implementations and verify mixed-version rejection before any activation.
3. Exercise invalid root, altered digest, duplicate transaction, wrong proof-of-work, stale parent, replay and reorganization paths in the chain test suite.
4. Build the MEDICE observer against two independent readers and keep access fail-closed when evidence disagrees.
5. Install a hospital node only in a synthetic-data staging environment first. Size the server after measuring sync time, chain storage, growth, bandwidth, backup and uptime.
6. Enable a production pilot only after protocol review, governance approval, hospital security/privacy review, and signed institutional agreement.

## Non-goals

This RFC does not move patient records onto ThronosChain, grant hospital access, alter the current reward split, activate a hospital node on production, or set a hospital equipment/service price.
