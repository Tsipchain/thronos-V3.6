from __future__ import annotations

import json

import pytest

from quorum_crypto import BLS, aggregate, verify
from quorum_consensus_bls import BLSSignature, QuorumConsensus


def test_real_augmented_bls_keygen_sign_and_verify():
    sk1, pk1 = BLS.generate_key()
    sk2, pk2 = BLS.generate_key()
    message = b"thronos/quorum-test/v1\nblock-42"
    sig1 = BLS.sign(message, sk1)
    assert pk1 == BLS.public_key_from_private(sk1)
    assert pk1 != pk2
    assert BLS.validate_public_key(pk1)
    assert BLS.verify(message, pk1, sig1)
    assert not BLS.verify(message + b"x", pk1, sig1)
    assert not BLS.verify(message, "00" * 32, sig1)
    assert not BLS.verify(message, pk1, "00" * 96)
    assert not BLS.validate_public_key("00" * 48)
    assert not BLS.validate_public_key(pk1[:-2])


def test_aug_scheme_aggregate_and_rogue_key_resistance():
    message = b"thronos/quorum-test/v1\nidentical-round-message"
    secret_keys, public_keys, signatures = [], [], []
    for _ in range(3):
        sk, pk = BLS.generate_key()
        secret_keys.append(sk)
        public_keys.append(pk)
        signatures.append(BLS.sign(message, sk))
    aggregate_signature = BLS.aggregate_sigs(signatures)
    assert BLS.aggregate_verify(message, public_keys, aggregate_signature)
    assert verify(public_keys, message, aggregate_signature, "BLS")
    assert not BLS.aggregate_verify(message, [public_keys[0], public_keys[0]], aggregate_signature)
    assert not BLS.aggregate_verify(message, public_keys, "ab" * 96)
    # A single attacker's augmented signature cannot be counted for a second
    # identity, even when the aggregate verifier receives both public keys.
    attacker_sig = BLS.sign(message, secret_keys[0])
    assert not BLS.aggregate_verify(message, public_keys[:2], attacker_sig)


def test_aggregate_rejects_any_invalid_or_duplicate_partial():
    message = b"quorum aggregate"
    pairs = [BLS.generate_key(), BLS.generate_key()]
    items = []
    for index, (sk, pk) in enumerate(pairs):
        items.append({"signer": f"node-{index}", "pubkey": pk, "sig": BLS.sign(message, sk)})
    valid = aggregate(items, "BLS", message)
    assert valid and len(valid["signers"]) == 2
    assert aggregate(items + [{"signer": "bad", "pubkey": pairs[0][1], "sig": "ff" * 96}], "BLS", message) is None
    assert aggregate([items[0], {**items[1], "signer": items[0]["signer"]}], "BLS", message) is None


def test_consensus_refuses_missing_or_mismatched_registered_public_key(tmp_path):
    consensus = QuorumConsensus(data_dir=tmp_path)
    assert consensus.register_validator("v1", 20_000)[0] is False
    secret, public = BLS.generate_key()
    assert consensus.register_validator("v1", 20_000, public_key=public)[0] is True
    assert json.loads(consensus.validators_path.read_text())["v1"]["public_key"] == public
    assert "private" not in consensus.validators_path.read_text().lower()
    assert consensus.propose_block("a" * 64, 1, "v1")[0]
    other_secret, _ = BLS.generate_key()
    assert consensus.vote_on_block("v1", "a" * 64, 1, other_secret)[0] is False
    assert consensus.vote_on_block("v1", "a" * 64, 1, secret)[0] is True


def test_consensus_finalizes_only_after_valid_aggregate(tmp_path):
    consensus = QuorumConsensus(data_dir=tmp_path)
    consensus.quorum_threshold = 0.66
    signers = []
    for index in range(3):
        sk, pk = BLS.generate_key()
        assert consensus.register_validator(f"v{index}", 20_000, public_key=pk)[0]
        signers.append((f"v{index}", sk))
    assert consensus.propose_block("b" * 64, 1, "v0")[0]
    for vid, sk in signers[:2]:
        assert consensus.vote_on_block(vid, "b" * 64, 1, sk)[0]
    assert consensus.is_block_finalized("b" * 64)


def test_quorum_agent_has_no_network_or_persistent_key_path():
    from pathlib import Path
    import quorum_agent

    source = Path("quorum_agent.py").read_text(encoding="utf-8")
    assert quorum_agent.AUTO_MEMPOOL_SIGNING_ENABLED is False
    assert "requests" not in source
    assert "open(" not in source
    with pytest.raises(RuntimeError, match="disabled"):
        quorum_agent.load_or_create_key()
