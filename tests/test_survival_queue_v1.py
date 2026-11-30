import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from survival_protocol_v1 import Checkpoint, Lifecycle, sign_envelope
from survival_queue_v1 import OfflineEnvelopeQueue, QueueError
from wallet_v1_address_derivation import derive_thronos_address


PRIVATE_KEY = "01" * 32
PUBLIC_KEY = "031b84c5567b126440995d3ed5aaba0565d71e1834604819ff9c17f5e9d5dd078f"
SENDER = derive_thronos_address(PUBLIC_KEY)
CHECKPOINT = Checkpoint(630001, "ab" * 32)


def make_envelope(**overrides):
    values = {
        "chain_id": "thronos-testnet-1",
        "asset_id": "THR",
        "sender": SENDER,
        "recipient": "THR" + "A" * 40,
        "amount_units": 125000,
        "fee_units": 100,
        "nonce": 7,
        "message_id": "11111111-1111-4111-8111-111111111111",
        "issued_at": 1730000000,
        "expires_at": 1730003600,
        "checkpoint": CHECKPOINT,
    }
    values.update(overrides)
    return sign_envelope(private_key_hex=PRIVATE_KEY, **values)


def test_enqueue_is_idempotent_and_survives_restart(tmp_path):
    db = tmp_path / "survival.sqlite3"
    queue = OfflineEnvelopeQueue(str(db))
    envelope = make_envelope()

    first = queue.enqueue(
        envelope,
        transport="bluetooth",
        trusted_checkpoints={630001: "AB" * 32},
        now=1730000001,
    )
    second = queue.enqueue(
        envelope,
        transport="wifi",
        trusted_checkpoints={630001: "AB" * 32},
        now=1730000001,
    )

    assert first == second
    assert OfflineEnvelopeQueue(str(db)).get(envelope.message_id) == first
    assert queue.counts() == {Lifecycle.LOCALLY_SIGNED.value: 1}


def test_sender_nonce_conflict_is_rejected(tmp_path):
    queue = OfflineEnvelopeQueue(str(tmp_path / "survival.sqlite3"))
    queue.enqueue(make_envelope(), now=1730000001)
    conflicting = make_envelope(
        message_id="22222222-2222-4222-8222-222222222222",
        amount_units=125001,
    )
    with pytest.raises(QueueError, match="sender_nonce_conflict"):
        queue.enqueue(conflicting, now=1730000001)


def test_concurrent_duplicate_enqueue_is_idempotent(tmp_path):
    db = str(tmp_path / "survival.sqlite3")
    envelope = make_envelope()

    def insert():
        return OfflineEnvelopeQueue(db).enqueue(envelope, now=1730000001)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _unused: insert(), range(2)))
    assert results[0] == results[1]
    assert OfflineEnvelopeQueue(db).counts() == {Lifecycle.LOCALLY_SIGNED.value: 1}


def test_concurrent_different_message_ids_cannot_reuse_sender_nonce(tmp_path):
    db = str(tmp_path / "survival.sqlite3")
    envelopes = [
        make_envelope(message_id="22222222-2222-4222-8222-222222222222"),
        make_envelope(message_id="33333333-3333-4333-8333-333333333333"),
    ]

    def insert(envelope):
        try:
            return OfflineEnvelopeQueue(db).enqueue(envelope, now=1730000001)
        except QueueError as exc:
            return str(exc)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(insert, envelopes))
    assert sorted(result if isinstance(result, str) else "accepted" for result in results) == [
        "accepted",
        "sender_nonce_conflict",
    ]


def test_same_message_id_with_changed_payload_is_rejected(tmp_path):
    queue = OfflineEnvelopeQueue(str(tmp_path / "survival.sqlite3"))
    original = make_envelope()
    queue.enqueue(original, now=1730000001)
    changed = make_envelope(message_id=original.message_id, amount_units=125001)
    with pytest.raises(QueueError, match="message_id_conflict"):
        queue.enqueue(changed, now=1730000001)


def test_claim_release_and_retry_are_durable(tmp_path):
    queue = OfflineEnvelopeQueue(str(tmp_path / "survival.sqlite3"))
    envelope = make_envelope()
    queue.enqueue(envelope, transport="wifi", now=1730000001)

    claimed = queue.claim_next(now=1730000002, lease_seconds=30, transport="wifi")
    assert claimed is not None
    assert claimed.delivery_attempts == 1
    assert claimed.lease_until == 1730000032
    assert queue.claim_next(now=1730000003, transport="wifi") is None

    released = queue.release(
        envelope.message_id,
        now=1730000004,
        error="peer_unreachable",
        retry_after=10,
    )
    assert released.last_error == "peer_unreachable"
    assert released.next_attempt_at == 1730000014
    assert queue.claim_next(now=1730000013, transport="wifi") is None
    retry = queue.claim_next(now=1730000014, transport="wifi")
    assert retry is not None
    assert retry.delivery_attempts == 2


def test_lifecycle_requires_delivery_and_settlement_evidence(tmp_path):
    queue = OfflineEnvelopeQueue(str(tmp_path / "survival.sqlite3"))
    envelope = make_envelope()
    queue.enqueue(envelope, now=1730000001)

    delivered = queue.transition(
        envelope.message_id,
        Lifecycle.DELIVERED_TO_PEER,
        now=1730000002,
        evidence={"peer_id": "offline-node-1", "received_at": 1730000002},
    )
    assert delivered.state is Lifecycle.DELIVERED_TO_PEER

    with pytest.raises(QueueError, match="settlement_evidence_required"):
        queue.transition(envelope.message_id, Lifecycle.NETWORK_SUBMITTED, now=1730000003)

    submitted = queue.transition(
        envelope.message_id,
        Lifecycle.NETWORK_SUBMITTED,
        now=1730000003,
        evidence={"source": "thronos-adapter", "reference": "thr-tx-1"},
    )
    assert submitted.state is Lifecycle.NETWORK_SUBMITTED

    confirmed = queue.transition(
        envelope.message_id,
        Lifecycle.CHAIN_CONFIRMED,
        now=1730000004,
        evidence={"source": "thronos-observer", "reference": "block-42:tx-1"},
    )
    assert confirmed.state is Lifecycle.CHAIN_CONFIRMED


def test_expiry_is_fail_closed_and_idempotent(tmp_path):
    queue = OfflineEnvelopeQueue(str(tmp_path / "survival.sqlite3"))
    envelope = make_envelope(expires_at=1730000100)
    queue.enqueue(envelope, now=1730000001)
    assert queue.expire(now=1730000100) == 1
    assert queue.expire(now=1730000101) == 0
    assert queue.get(envelope.message_id).state is Lifecycle.EXPIRED


def test_checkpoint_and_expiry_are_checked_before_persistence(tmp_path):
    db = tmp_path / "survival.sqlite3"
    queue = OfflineEnvelopeQueue(str(db))
    envelope = make_envelope()
    with pytest.raises(QueueError, match="checkpoint"):
        queue.enqueue(envelope, trusted_checkpoints={630001: "cd" * 32}, now=1730000001)
    with pytest.raises(QueueError, match="expired"):
        queue.enqueue(envelope, now=1730003600)
    assert queue.counts() == {}


def test_transport_limit_rejects_lora_payload_without_silent_fragmentation(tmp_path):
    queue = OfflineEnvelopeQueue(str(tmp_path / "survival.sqlite3"))
    with pytest.raises(QueueError, match="transport_payload_too_large"):
        queue.enqueue(make_envelope(), transport="lora", max_payload_bytes=16, now=1730000001)
    assert queue.counts() == {}


def test_evidence_cannot_store_private_material(tmp_path):
    queue = OfflineEnvelopeQueue(str(tmp_path / "survival.sqlite3"))
    envelope = make_envelope()
    queue.enqueue(envelope, now=1730000001)
    with pytest.raises(QueueError, match="secret_material_not_allowed"):
        queue.transition(
            envelope.message_id,
            Lifecycle.DELIVERED_TO_PEER,
            evidence={"peer_id": "node", "private_key_hex": PRIVATE_KEY},
            now=1730000002,
        )
    assert PRIVATE_KEY not in json.dumps(queue.get(envelope.message_id).envelope.as_dict())
