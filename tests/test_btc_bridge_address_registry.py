import threading

import pytest

from services.btc_bridge_address_registry import (
    BtcBridgeAddressRegistry,
    BtcBridgeAddressRegistryError,
    CONFIRMED,
    CONFIRMING,
    EXPIRED,
    QUARANTINED,
    OBSERVED,
)


ADDRESS_A = "1BoatSLRHtKNngkdXEeobR76b53LETtpyT"
ADDRESS_B = "1KFHE7w8BhaENAswwryaoccDb6qcT6DbYY"
SCRIPT_A = "0014" + ("11" * 20)
SCRIPT_B = "0014" + ("22" * 20)
TXID_A = "aa" * 32
TXID_B = "bb" * 32
BLOCK_A = "cc" * 32


def registry(tmp_path, *, fingerprint="a1b2c3d4", version="bridge-v1"):
    return BtcBridgeAddressRegistry(
        str(tmp_path / "bridge.sqlite3"),
        descriptor_fingerprint=fingerprint,
        config_version=version,
        now_fn=lambda: 1_700_000_000,
    )


def reserve(reg, *, intent="intent-1", recipient="thr-recipient-1",
            address=ADDRESS_A, script=SCRIPT_A, index=0, expires=1_700_000_300):
    return reg.reserve_address(
        intent_id=intent,
        recipient=recipient,
        address=address,
        script_pubkey=script,
        derivation_index=index,
        expires_at=expires,
    )


def test_registry_binds_network_descriptor_and_version(tmp_path):
    reg = registry(tmp_path)
    allocation = reserve(reg)

    assert allocation.network == "main"
    assert allocation.descriptor_fingerprint == "a1b2c3d4"
    assert allocation.config_version == "bridge-v1"
    assert allocation.state == "reserved"


def test_registry_binding_cannot_change_after_restart(tmp_path):
    registry(tmp_path)

    with pytest.raises(
        BtcBridgeAddressRegistryError,
        match="bridge_registry_binding_mismatch",
    ):
        BtcBridgeAddressRegistry(
            str(tmp_path / "bridge.sqlite3"),
            descriptor_fingerprint="deadbeef",
            config_version="bridge-v1",
        )


@pytest.mark.parametrize(
    "kwargs,error",
    [
        ({"network": "testnet"}, "bridge_network_not_mainnet"),
        ({"descriptor_fingerprint": "short"}, "descriptor_fingerprint_invalid"),
        ({"config_version": ""}, "config_version_missing"),
    ],
)
def test_registry_rejects_unsafe_binding(tmp_path, kwargs, error):
    args = {
        "db_path": str(tmp_path / "other.sqlite3"),
        "descriptor_fingerprint": "a1b2c3d4",
        "config_version": "bridge-v1",
    }
    args.update(kwargs)
    with pytest.raises(BtcBridgeAddressRegistryError, match=error):
        BtcBridgeAddressRegistry(**args)


def test_same_intent_is_idempotent(tmp_path):
    reg = registry(tmp_path)
    first = reserve(reg)
    second = reserve(reg)

    assert second == first
    assert reg.get_by_intent("intent-1") == first
    assert reg.get_by_address(ADDRESS_A) == first


def test_same_intent_with_changed_address_is_conflict(tmp_path):
    reg = registry(tmp_path)
    reserve(reg)

    with pytest.raises(
        BtcBridgeAddressRegistryError,
        match="allocation_conflict",
    ):
        reserve(reg, address=ADDRESS_B, script=SCRIPT_B)


def test_address_and_derivation_index_are_never_reused(tmp_path):
    reg = registry(tmp_path)
    reserve(reg)

    with pytest.raises(
        BtcBridgeAddressRegistryError,
        match="address_or_derivation_index_already_allocated",
    ):
        reserve(
            reg,
            intent="intent-2",
            recipient="thr-recipient-2",
            address=ADDRESS_A,
            script=SCRIPT_A,
            index=1,
        )

    with pytest.raises(
        BtcBridgeAddressRegistryError,
        match="address_or_derivation_index_already_allocated",
    ):
        reserve(
            reg,
            intent="intent-3",
            recipient="thr-recipient-3",
            address=ADDRESS_B,
            script=SCRIPT_B,
            index=0,
        )


def test_expired_address_is_kept_and_late_payment_is_quarantined(tmp_path):
    reg = registry(tmp_path)
    reserve(reg, expires=1_700_000_300)

    assert reg.expire_allocations(now=1_700_000_400) == 1
    observation = reg.attribute_output(
        txid=TXID_A,
        vout=0,
        address=ADDRESS_A,
        script_pubkey=SCRIPT_A,
        amount_sats=100_000,
        confirmations=6,
        block_hash=BLOCK_A,
        block_height=978_000,
    )

    assert observation.state == QUARANTINED
    assert reg.get_by_address(ADDRESS_A).state == EXPIRED


def test_output_requires_exact_allocated_script_and_address(tmp_path):
    reg = registry(tmp_path)
    reserve(reg)

    with pytest.raises(
        BtcBridgeAddressRegistryError,
        match="script_pubkey_mismatch",
    ):
        reg.attribute_output(
            txid=TXID_A,
            vout=0,
            address=ADDRESS_A,
            script_pubkey=SCRIPT_B,
            amount_sats=100_000,
            confirmations=0,
        )

    with pytest.raises(
        BtcBridgeAddressRegistryError,
        match="address_not_allocated_to_bridge",
    ):
        reg.attribute_output(
            txid=TXID_A,
            vout=0,
            address=ADDRESS_B,
            script_pubkey=SCRIPT_B,
            amount_sats=100_000,
            confirmations=0,
        )


def test_output_transitions_are_confirmation_gated(tmp_path):
    reg = registry(tmp_path)
    reserve(reg)

    first = reg.attribute_output(
        txid=TXID_A,
        vout=0,
        address=ADDRESS_A,
        script_pubkey=SCRIPT_A,
        amount_sats=100_000,
        confirmations=1,
    )
    assert first.state == CONFIRMING

    second = reg.attribute_output(
        txid=TXID_A,
        vout=0,
        address=ADDRESS_A,
        script_pubkey=SCRIPT_A,
        amount_sats=100_000,
        confirmations=6,
        block_hash=BLOCK_A,
        block_height=978_000,
    )
    assert second.state == CONFIRMED
    assert second.confirmations == 6


def test_unconfirmed_output_is_observed_not_confirmed(tmp_path):
    reg = registry(tmp_path)
    reserve(reg)

    observation = reg.attribute_output(
        txid=TXID_A,
        vout=0,
        address=ADDRESS_A,
        script_pubkey=SCRIPT_A,
        amount_sats=100_000,
        confirmations=0,
    )

    assert observation.state == OBSERVED
    assert observation.block_hash is None


def test_exact_txid_vout_is_idempotent_and_conflicts_are_rejected(tmp_path):
    reg = registry(tmp_path)
    reserve(reg)

    first = reg.attribute_output(
        txid=TXID_A,
        vout=0,
        address=ADDRESS_A,
        script_pubkey=SCRIPT_A,
        amount_sats=100_000,
        confirmations=1,
    )
    second = reg.attribute_output(
        txid=TXID_A,
        vout=0,
        address=ADDRESS_A,
        script_pubkey=SCRIPT_A,
        amount_sats=100_000,
        confirmations=1,
    )
    assert second == first

    with pytest.raises(
        BtcBridgeAddressRegistryError,
        match="observation_conflict",
    ):
        reg.attribute_output(
            txid=TXID_A,
            vout=0,
            address=ADDRESS_A,
            script_pubkey=SCRIPT_A,
            amount_sats=200_000,
            confirmations=1,
        )


def test_reorg_quarantines_output_and_reappearance_cannot_auto_clear(tmp_path):
    reg = registry(tmp_path)
    reserve(reg)

    reg.attribute_output(
        txid=TXID_A,
        vout=0,
        address=ADDRESS_A,
        script_pubkey=SCRIPT_A,
        amount_sats=100_000,
        confirmations=6,
        block_hash=BLOCK_A,
        block_height=978_000,
    )
    reorged = reg.mark_reorged(txid=TXID_A, vout=0)
    assert reorged.state == QUARANTINED

    replay = reg.attribute_output(
        txid=TXID_A,
        vout=0,
        address=ADDRESS_A,
        script_pubkey=SCRIPT_A,
        amount_sats=100_000,
        confirmations=6,
        block_hash=BLOCK_A,
        block_height=978_001,
    )
    assert replay.state == QUARANTINED


def test_restart_preserves_registry_and_observations(tmp_path):
    reg = registry(tmp_path)
    allocation = reserve(reg)
    reg.attribute_output(
        txid=TXID_A,
        vout=0,
        address=ADDRESS_A,
        script_pubkey=SCRIPT_A,
        amount_sats=100_000,
        confirmations=6,
        block_hash=BLOCK_A,
        block_height=978_000,
    )

    restarted = registry(tmp_path)
    assert restarted.get_by_intent("intent-1") == allocation
    assert restarted.counts() == {CONFIRMED: 1}


def test_concurrent_same_address_reservation_has_one_winner(tmp_path):
    db_path = str(tmp_path / "bridge.sqlite3")
    results = []
    errors = []

    def attempt(intent):
        try:
            reg = BtcBridgeAddressRegistry(
                db_path,
                descriptor_fingerprint="a1b2c3d4",
                config_version="bridge-v1",
                now_fn=lambda: 1_700_000_000,
            )
            results.append(
                reserve(
                    reg,
                    intent=intent,
                    recipient=intent,
                    address=ADDRESS_A,
                    script=SCRIPT_A,
                )
            )
        except BtcBridgeAddressRegistryError as exc:
            errors.append(str(exc))

    threads = [
        threading.Thread(target=attempt, args=("intent-a",)),
        threading.Thread(target=attempt, args=("intent-b",)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(results) == 1
    assert errors == ["address_or_derivation_index_already_allocated"]
