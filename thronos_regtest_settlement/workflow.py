"""Bound local Regtest signer and Windows watch-only broadcast operations."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
from datetime import timedelta
from pathlib import Path
from typing import Any, Mapping

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .bitcoin import BROADCAST_METHODS, SIGNER_METHODS, CoreRpc, verify_core_decoded_psbt, verify_core_state, verify_psbt, verify_signed_raw, verify_signed_stage
from .journal import DurableJournal, JOURNAL_DOMAIN
from .protocol import (approve_intent, issue_grant, make_receipt, make_settlement_event, txid_from_raw,
                       verify_bundle, verify_settlement_event, verify_signed_receipt)
from .registry import assert_private_matches, key_for_role, load_current_pinned_registry, load_pinned_registry
from .security import ContractError, DOMAINS, digest_bytes, digest_object, iso, parse_time, strict_json
from .witness import CheckpointWitness, HttpsWitnessClient


# The old v0548 signer retains its original wallet identity. Pair A's fresh
# v0550 genesis was initialized against the already existing Debian wallet
# whose name is `thronos-regtest-singer`. Keep this as an explicit package pin
# scoped to the authority domain; never trust an arbitrary config wallet name.
PINNED_SIGNER_WALLET_BY_AUTHORITY_DOMAIN = {
    "thronos-earn-regtest-v0548": "thronos-regtest-signer",
    "thronos-earn-regtest-v0550-fresh": "thronos-regtest-singer",
}


def validate_signer_wallet_identity(config: Mapping[str, Any]) -> str:
    """Return the package-pinned wallet name for this authorization domain."""
    authority_domain = config.get("authority_id")
    expected_wallet = PINNED_SIGNER_WALLET_BY_AUTHORITY_DOMAIN.get(authority_domain)
    if expected_wallet is None or config.get("bitcoin_wallet") != expected_wallet:
        raise ContractError(
            "SIGNER_WALLET_FORBIDDEN",
            "configured Bitcoin wallet does not match the package-pinned wallet identity for this authority domain",
        )
    return expected_wallet


def load_json(path: str | Path) -> Any:
    return strict_json(Path(path).read_bytes())


def write_json_atomic(path: str | Path, value: Mapping[str, Any]) -> None:
    target = Path(path); target.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8") + b"\n"
    DurableJournal._atomic_private_write(target, raw)


def private_key_for_role(path: str | Path, registry: Mapping[str, Any], role: str, passphrase: bytes) -> Ed25519PrivateKey:
    from .security import load_encrypted_private_key
    record = key_for_role(registry, role)
    key = load_encrypted_private_key(path, passphrase)
    assert_private_matches(key, record)
    return key


def make_registry(config: Mapping[str, Any]) -> dict[str, Any]:
    # Current v0.5.4.9 execution paths must never accept the retired v0547
    # authority, even when an old config file is accidentally reused.
    return load_current_pinned_registry(config["registry_file"], config["registry_pin_file"])


def make_witness(config: Mapping[str, Any]) -> CheckpointWitness:
    w = config["witness"]
    return HttpsWitnessClient(w["url"], w["ca_file"], w["client_cert"], w["client_key"], w["ca_sha256"])


def make_journal(config: Mapping[str, Any], witness: CheckpointWitness, *, bootstrap: bool = False, recovery_only: bool = False) -> DurableJournal:
    from .bootstrap import FRESH_AUTHORITY_ID
    registry = config.get("_trusted_registry")
    if registry is None and config.get("authority_id") == FRESH_AUTHORITY_ID:
        registry = make_registry(config)
    authorization = config.get("_fresh_bootstrap_authorization")
    if authorization is None and bootstrap and config.get("fresh_bootstrap_authorization_file"):
        authorization = load_json(config["fresh_bootstrap_authorization_file"])
    return DurableJournal(config["journal_file"], config["signed_transaction_dir"], witness,
                          authority_id=config["authority_id"], epoch=int(config.get("epoch", 1)), bootstrap=bootstrap,
                          recovery_only=recovery_only, registry=registry,
                          bootstrap_authorization=authorization)


def make_rpc(config: Mapping[str, Any], *, wallet: str | None, broadcast: bool = False) -> CoreRpc:
    return CoreRpc(config["bitcoin_rpc_url"], config["bitcoin_cookie_file"], wallet,
                   BROADCAST_METHODS if broadcast else SIGNER_METHODS)


def create_operator_approval(intent: Mapping[str, Any], operator_key: Ed25519PrivateKey,
                             operator_record: Mapping[str, Any], *, expires_seconds: int = 180,
                             authority_domain_id: str | None = None, registry_sha256: str | None = None) -> dict[str, Any]:
    from .security import utc_now
    now = utc_now()
    return approve_intent(intent, operator_key, operator_record, now=now, expires_at=now + timedelta(seconds=expires_seconds),
                          authority_domain_id=authority_domain_id, registry_sha256=registry_sha256)


def issue_authority_bundle(intent: Mapping[str, Any], approval: Mapping[str, Any], authority_key: Ed25519PrivateKey,
                           authority_record: Mapping[str, Any], registry: Mapping[str, Any], *, grant_seconds: int = 120,
                           authority_domain_id: str | None = None) -> dict[str, Any]:
    from .security import utc_now, verify_object
    operator = key_for_role(registry, "operator")
    approval_names = ("profile", "approval_id", "decision", "operator_identity", "operator_key_id", "approved_at", "expires_at", "network", "intent_hash", "binding")
    if authority_domain_id is not None:
        from .rotation import registry_sha256
        approval_names += ("authority_domain_id", "registry_sha256")
        if approval.get("authority_domain_id") != authority_domain_id or approval.get("registry_sha256") != registry_sha256(registry):
            raise ContractError("AUTHORITY_DOMAIN_BINDING_INVALID", "operator approval does not bind the selected fresh domain and registry")
    approval_fields = {key: approval[key] for key in approval_names}
    from .protocol import FRESH_APPROVAL_DOMAIN
    approval_domain = FRESH_APPROVAL_DOMAIN if authority_domain_id is not None else DOMAINS["approval"]
    verify_object(operator["public_key"], approval_domain, approval_fields, approval["approval_hash"], approval["signature"])
    from .rotation import registry_sha256 as _registry_sha256
    issued = issue_grant(intent, approval, authority_key, authority_record, now=utc_now(), grant_seconds=grant_seconds,
                         authority_domain_id=authority_domain_id,
                         registry_sha256=_registry_sha256(registry) if authority_domain_id else None)
    bundle = {"profile": "thronos-regtest-integrated-settlement-bundle-v0.5.5.0-fresh" if authority_domain_id else "thronos-regtest-integrated-settlement-bundle-v0.5.4.8", "schema_version": 1,
              "network": "regtest", "intent": dict(intent), "operator_approval": issued["operator_approval"], "grant": issued["grant"]}
    verify_bundle(bundle, registry, now=utc_now(), expected_executor_id=intent["single_executor_id"], expected_fence=intent["fence_token"],
                  expected_authority_domain_id=authority_domain_id)
    return bundle


def sign_psbt(config: Mapping[str, Any], bundle: Mapping[str, Any], psbt_path: str | Path,
              receipt_key: Ed25519PrivateKey, registry: Mapping[str, Any], *, explicit_confirmation: str,
              witness: CheckpointWitness) -> dict[str, Any]:
    from .security import utc_now
    now = utc_now()
    intent = verify_bundle(bundle, registry, now=now, expected_executor_id=config["single_executor_id"], expected_fence=int(config["fence_token"]),
                           expected_authority_domain_id=config.get("authority_id") if config.get("authority_id") == "thronos-earn-regtest-v0550-fresh" else None)
    expected_confirmation = f"SIGN REGTEST {intent['unsigned_txid']}"
    if explicit_confirmation != expected_confirmation:
        raise ContractError("OPERATOR_CONFIRMATION_MISMATCH", f"type exactly: {expected_confirmation}")
    receipt_record = key_for_role(registry, "receipt", now)
    assert_private_matches(receipt_key, receipt_record)
    signer_wallet = validate_signer_wallet_identity(config)
    psbt = Path(psbt_path).read_bytes()
    parsed = verify_psbt(psbt, intent)
    rpc = make_rpc(config, wallet=signer_wallet)
    core_evidence = verify_core_state(rpc, intent)
    for address_field, script_field in (("destination_address", "destination_script_hex"), ("change_address", "change_script_hex")):
        address_info = rpc.call("getaddressinfo", intent[address_field])
        if address_info.get("scriptPubKey") != intent[script_field]:
            raise ContractError("CORE_ADDRESS_SCRIPT_MISMATCH", f"local Core address decoder rejected {address_field} script binding")
    decoded = rpc.call("decodepsbt", base64.b64encode(psbt).decode("ascii"))
    verify_core_decoded_psbt(decoded, parsed, intent)
    journal_config = {**config, "_trusted_registry": registry}
    journal = make_journal(journal_config, witness)
    try:
        # Durable reservation and external witness CAS precede the one-time signing claim.
        journal.reserve(bundle, registry, now=now, executor_id=config["single_executor_id"], fence=int(config["fence_token"]), request_id="reserve:" + bundle["grant"]["grant_id"])
        claim = journal.claim_signing(intent["authorization_ref"], request_id="sign:" + bundle["grant"]["grant_id"])
        if claim["status"] != "signing_started": raise ContractError("SIGNING_CLAIM_INVALID", "one-time signing claim was not committed")
        # finalize=false ensures the signed PSBT is durably staged before the
        # separate finalizepsbt call. Recovery can therefore finalize without
        # invoking walletprocesspsbt a second time.
        signed = rpc.call("walletprocesspsbt", base64.b64encode(psbt).decode("ascii"), True, "ALL", True, False)
        if not isinstance(signed, dict) or not signed.get("psbt"):
            raise ContractError("WALLET_SIGNING_FAILED", "Bitcoin Core did not return a signed PSBT")
        try:
            signed_psbt = base64.b64decode(signed["psbt"], validate=True)
        except Exception as exc:
            raise ContractError("SIGNED_PSBT_ENCODING_INVALID", "Bitcoin Core returned invalid PSBT encoding") from exc
        verify_signed_stage(signed_psbt, intent)
        journal.persist_signing_stage(intent["authorization_ref"], signed_psbt)
        finalized = rpc.call("finalizepsbt", signed["psbt"], True)
        if not finalized.get("complete") or not finalized.get("hex"):
            raise ContractError("PSBT_FINALIZATION_INCOMPLETE", "Bitcoin Core did not completely finalize the authorized PSBT")
        raw_tx = bytes.fromhex(finalized["hex"])
        raw_evidence = verify_signed_raw(raw_tx, intent)
        receipt = make_receipt(bundle, receipt_key, receipt_record, raw_tx=raw_tx, now=utc_now())
        persisted = journal.persist_signed_transaction(intent["authorization_ref"], raw_tx, receipt, registry)
        return {"status": "signed", "network": "regtest", "txid": raw_evidence["txid"],
                "raw_tx_sha256": raw_evidence["raw_tx_sha256"], "receipt": receipt,
                "artifact": persisted["artifact"], "checkpoint": persisted["checkpoint"],
                "core_evidence": core_evidence, "signing_command_exposed_to_backend": False}
    finally:
        journal.close()


def recover_signing(config: Mapping[str, Any], bundle: Mapping[str, Any], receipt_key: Ed25519PrivateKey,
                    registry: Mapping[str, Any], *, explicit_confirmation: str,
                    witness: CheckpointWitness) -> dict[str, Any]:
    """Finalize an already durable signed-PSBT stage without asking Core to sign again."""
    from .security import utc_now
    now = utc_now()
    intent = verify_bundle(bundle, registry, now=now, expected_executor_id=config["single_executor_id"],
                           expected_fence=int(config["fence_token"]), allow_expired=True,
                           expected_authority_domain_id=config.get("authority_id") if config.get("authority_id") == "thronos-earn-regtest-v0550-fresh" else None)
    phrase = f"RECOVER SIGN REGTEST {intent['unsigned_txid']}"
    if explicit_confirmation != phrase:
        raise ContractError("RECOVERY_CONFIRMATION_MISMATCH", f"type exactly: {phrase}")
    receipt_record = key_for_role(registry, "receipt", now); assert_private_matches(receipt_key, receipt_record)
    signer_wallet = validate_signer_wallet_identity(config)
    journal = make_journal({**config, "_trusted_registry": registry}, witness)
    try:
        row = journal.get_reservation(intent["authorization_ref"])
        if row["status"] != "signing_started":
            raise ContractError("RECOVERY_STATE_INVALID", "only an unresolved signing_started reservation can be recovered")
        stage = journal.read_signing_stage(intent["authorization_ref"])
        verify_signed_stage(stage, intent)
        rpc = make_rpc(config, wallet=signer_wallet)
        finalized = rpc.call("finalizepsbt", base64.b64encode(stage).decode("ascii"), True)
        if not finalized.get("complete") or not finalized.get("hex"):
            raise ContractError("PSBT_FINALIZATION_INCOMPLETE", "durable signed stage cannot be finalized; do not retry signing")
        raw_tx = bytes.fromhex(finalized["hex"]); raw_evidence = verify_signed_raw(raw_tx, intent)
        receipt = make_receipt(bundle, receipt_key, receipt_record, raw_tx=raw_tx, now=utc_now())
        persisted = journal.persist_signed_transaction(intent["authorization_ref"], raw_tx, receipt, registry)
        return {"status": "recovered_without_resigning", "txid": raw_evidence["txid"],
                "raw_tx_sha256": raw_evidence["raw_tx_sha256"], "receipt": receipt,
                "artifact": persisted["artifact"], "checkpoint": persisted["checkpoint"]}
    finally:
        journal.close()


def _read_outbox(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    if not p.exists(): return {"profile": "thronos-regtest-event-outbox-v0.5.4.8", "events": []}
    value = load_json(p)
    if value.get("profile") != "thronos-regtest-event-outbox-v0.5.4.8" or not isinstance(value.get("events"), list):
        raise ContractError("OUTBOX_INVALID", "settlement event outbox has invalid profile")
    return value


def _append_outbox(path: str | Path, event: Mapping[str, Any]) -> dict[str, Any]:
    outbox = _read_outbox(path)
    for existing in outbox["events"]:
        if existing.get("event_id") == event.get("event_id"):
            if existing.get("event_hash") != event.get("event_hash"):
                raise ContractError("EVENT_REPLAY_CONFLICT", "outbox event ID conflicts with existing signed evidence")
            return {**existing, "replayed": True}
    outbox["events"].append(dict(event)); write_json_atomic(path, outbox)
    return dict(event)


def _next_event_version(outbox: Mapping[str, Any], grant_id: str) -> int:
    versions = [int(e["event_version"]) for e in outbox["events"] if e.get("event_id", "").startswith(grant_id + ":")]
    return max(versions, default=1) + 1  # signer receipt occupies event version 1


def _verify_receipt_signing_window(receipt: Mapping[str, Any], bundle: Mapping[str, Any], *, now) -> None:
    grant = bundle["grant"]
    issued = parse_time(receipt["issued_at"])
    grant_start = parse_time(grant["issued_at"])
    grant_end = parse_time(grant["expires_at"])
    lease_end = parse_time(grant["lease_expires_at"])
    if issued < grant_start or issued >= grant_end or issued >= lease_end or issued > now:
        raise ContractError("SIGNED_RECEIPT_OUTSIDE_GRANT_WINDOW", "receipt does not prove signing within the original active grant and lease interval")
    expected = {
        "grant_hash": grant["grant_hash"], "binding_hash": grant["binding_hash"],
        "authorization_ref": bundle["intent"]["authorization_ref"],
        "fence_token": grant["fence_token"], "signer_identity": grant["signer_identity"],
        "signer_key_id": grant["signer_key_id"], "receipt_key_id": grant["receipt_key_id"],
        "network": "regtest", "unsigned_txid": bundle["intent"]["unsigned_txid"],
        "signed_txid": bundle["intent"]["unsigned_txid"], "event_state": "signed",
    }
    if any(receipt.get(field) != value for field, value in expected.items()):
        raise ContractError("SIGNED_RECEIPT_BINDING_MISMATCH", "signed receipt does not match the authorized transaction, roles, fence, and network")


def _verified_transaction_events(bundle: Mapping[str, Any], receipt: Mapping[str, Any], raw_meta: Mapping[str, Any],
                                 registry: Mapping[str, Any], outbox: Mapping[str, Any]) -> list[dict[str, Any]]:
    intent, grant = bundle["intent"], bundle["grant"]
    matches: list[dict[str, Any]] = []
    ids: set[str] = set()
    versions: set[int] = set()
    for row in outbox["events"]:
        if not isinstance(row, dict):
            raise ContractError("OUTBOX_INVALID", "settlement outbox entries must be objects")
        same_auth = row.get("authorization_ref") == intent["authorization_ref"]
        same_grant = row.get("grant_hash") == grant["grant_hash"]
        if not (same_auth or same_grant):
            continue
        verify_settlement_event(row, registry)
        if not (same_auth and same_grant
                and row.get("binding_hash") == grant["binding_hash"]
                and row.get("receipt_hash") == receipt["receipt_hash"]
                and row.get("txid") == raw_meta["txid"]
                and row.get("raw_tx_sha256") == raw_meta["raw_tx_sha256"]
                and row.get("fence_token") == grant["fence_token"]
                and row.get("reserve_domain") == grant["reserve_domain"]):
            raise ContractError("SETTLEMENT_EVENT_BINDING_MISMATCH", "existing event conflicts with the signed transaction evidence")
        event_id, version = row["event_id"], int(row["event_version"])
        if event_id in ids or version in versions:
            raise ContractError("SETTLEMENT_EVENT_REPLAY_CONFLICT", "outbox has duplicate event IDs or versions for this authorization")
        ids.add(event_id); versions.add(version); matches.append(dict(row))
    matches.sort(key=lambda event: int(event["event_version"]))
    allowed = {"broadcast": {"confirmed", "reconciliation_required"},
               "reconciliation_required": {"broadcast", "confirmed"},
               "confirmed": {"reconciliation_required"}}
    previous_state = None
    previous_version = 1  # receipt is event version 1
    for event in matches:
        if int(event["event_version"]) != previous_version + 1:
            raise ContractError("SETTLEMENT_EVENT_VERSION_GAP", "outbox settlement versions are not contiguous")
        if previous_state is None:
            if event["event_state"] != "broadcast":
                raise ContractError("SETTLEMENT_EVENT_STATE_INVALID", "first post-signing event must be broadcast")
        elif event["event_state"] not in allowed[previous_state]:
            raise ContractError("SETTLEMENT_EVENT_STATE_INVALID", "outbox contains an invalid settlement transition")
        previous_state = event["event_state"]
        previous_version = int(event["event_version"])
    return matches


def _verify_broadcast_witness_checkpoint(config: Mapping[str, Any], bundle: Mapping[str, Any], receipt: Mapping[str, Any],
                                         checkpoint: Mapping[str, Any], registry: Mapping[str, Any],
                                         events: list[dict[str, Any]]) -> None:
    if not isinstance(checkpoint, Mapping):
        raise ContractError("WITNESS_CHECKPOINT_MISSING", "a read-only independent witness checkpoint is required")
    if (checkpoint.get("profile") != "thronos-independent-regtest-rollback-witness-v0.5.4.8"
            or checkpoint.get("authority_id") != config["authority_id"]
            or checkpoint.get("epoch") != int(config.get("epoch", 1))
            or not isinstance(checkpoint.get("sequence"), int) or checkpoint["sequence"] < 1):
        raise ContractError("WITNESS_CHECKPOINT_BINDING_INVALID", "witness checkpoint profile, authority, epoch, or sequence is invalid")
    checkpoint_fields = {key: value for key, value in checkpoint.items() if key != "checkpoint_hash"}
    if digest_object(JOURNAL_DOMAIN, checkpoint_fields) != checkpoint.get("checkpoint_hash"):
        raise ContractError("WITNESS_CHECKPOINT_HASH_INVALID", "independent witness checkpoint hash is invalid")
    grant = bundle["grant"]
    from .bootstrap import FRESH_AUTHORITY_ID, FRESH_GENESIS_PROFILE
    if config["authority_id"] == FRESH_AUTHORITY_ID:
        from .rotation import registry_sha256
        expected_digest = registry_sha256(registry)
        if (checkpoint.get("authority_domain_id") != FRESH_AUTHORITY_ID
                or checkpoint.get("genesis_profile") != FRESH_GENESIS_PROFILE
                or not checkpoint.get("genesis_id")
                or checkpoint.get("registry_sha256") != expected_digest
                or grant.get("authority_domain_id") != FRESH_AUTHORITY_ID
                or grant.get("registry_sha256") != expected_digest):
            raise ContractError("WITNESS_GENESIS_BINDING_INVALID", "witness genesis domain and registry do not match the signed grant")
        minimum_signing_sequence = 5  # genesis binding, reserve, claim, signed-PSBT stage, signed receipt
    else:
        minimum_signing_sequence = 4  # legacy genesis, reserve, claim, signed-PSBT stage, signed receipt
    if checkpoint["sequence"] < minimum_signing_sequence:
        raise ContractError("WITNESS_CHECKPOINT_ROLLBACK", "witness sequence predates the minimum durable signed-transaction lifecycle")
    if checkpoint.get("status") == "signed" and checkpoint.get("event_id") == receipt.get("receipt_id"):
        expected_journal_hash = digest_object(JOURNAL_DOMAIN, {
            "operation": "signed", "authorization_ref": bundle["intent"]["authorization_ref"],
            "receipt_hash": receipt["receipt_hash"], "raw_tx_sha256": receipt["raw_tx_sha256"],
            "previous": checkpoint.get("previous_checkpoint_hash"),
        })
        if checkpoint.get("journal_hash") != expected_journal_hash:
            raise ContractError("DURABLE_SIGNING_EVIDENCE_INVALID", "witness checkpoint does not commit the exact signed receipt and transaction digest")
        return
    latest = max(events, key=lambda event: int(event["event_version"]), default=None)
    if (latest is None or latest.get("event_id") != checkpoint.get("event_id")
            or latest.get("event_state") != checkpoint.get("status")):
        raise ContractError("DURABLE_SIGNING_EVIDENCE_MISSING", "witness is no longer at the signing checkpoint and has no matching committed settlement event")
    expected_journal_hash = digest_object(JOURNAL_DOMAIN, {
        "operation": latest["event_state"], "event_hash": latest["event_hash"],
        "previous": checkpoint.get("previous_checkpoint_hash"),
    })
    if checkpoint.get("journal_hash") != expected_journal_hash:
        raise ContractError("WITNESS_EVENT_CHECKPOINT_INVALID", "witness checkpoint does not commit the exact signed settlement event")


def broadcast_transaction(config: Mapping[str, Any], bundle: Mapping[str, Any], receipt: Mapping[str, Any], raw_tx: bytes,
                          authority_key: Ed25519PrivateKey, registry: Mapping[str, Any], *, explicit_confirmation: str,
                          witness_checkpoint: Mapping[str, Any], outbox_path: str | Path) -> dict[str, Any]:
    from .security import utc_now
    now = utc_now()
    intent = verify_bundle(bundle, registry, now=now, expected_executor_id=config["single_executor_id"], expected_fence=int(config["fence_token"]),
                           allow_expired=True,
                           expected_authority_domain_id=config.get("authority_id") if config.get("authority_id") == "thronos-earn-regtest-v0550-fresh" else None)
    verify_signed_receipt(receipt, registry, bundle)
    _verify_receipt_signing_window(receipt, bundle, now=now)
    raw_meta = verify_signed_raw(raw_tx, intent)
    if receipt["raw_tx_sha256"] != raw_meta["raw_tx_sha256"]:
        raise ContractError("RECEIPT_RAW_TX_MISMATCH", "receipt does not bind supplied signed transaction")
    outbox = _read_outbox(outbox_path)
    transaction_events = _verified_transaction_events(bundle, receipt, raw_meta, registry, outbox)
    _verify_broadcast_witness_checkpoint(config, bundle, receipt, witness_checkpoint, registry, transaction_events)
    authority = key_for_role(registry, "authority", now)
    assert_private_matches(authority_key, authority)
    rpc = make_rpc(config, wallet=None, broadcast=True)
    chain = rpc.call("getblockchaininfo")
    if chain.get("chain") != "regtest": raise ContractError("CORE_NETWORK_MISMATCH", "Windows broadcaster is not on Regtest")
    existing = [e for e in transaction_events if e.get("event_state") == "broadcast"]
    if existing: return {"status": "broadcast", "txid": raw_meta["txid"], "event": existing[-1], "replayed": True}
    already_present = False
    try:
        already_raw = bytes.fromhex(rpc.call("getrawtransaction", raw_meta["txid"], False))
        if already_raw != raw_tx: raise ContractError("CHAIN_TRANSACTION_MISMATCH", "Core already has different raw bytes for the authorized txid")
        already_present = True
    except ContractError as exc:
        if exc.code != "RPC_REJECTED": raise
    if not already_present:
        try:
            rpc.call("getmempoolentry", raw_meta["txid"])
            already_present = True
        except ContractError as exc:
            if exc.code != "RPC_REJECTED": raise
    if not already_present:
        accepted = rpc.call("testmempoolaccept", [raw_tx.hex()])
        if not isinstance(accepted, list) or len(accepted) != 1 or accepted[0].get("allowed") is not True:
            raise ContractError("MEMPOOL_POLICY_REJECTED", "Windows Bitcoin Core rejected transaction in testmempoolaccept")
        if explicit_confirmation != f"BROADCAST REGTEST {raw_meta['txid']}":
            raise ContractError("OPERATOR_CONFIRMATION_MISMATCH", f"type exactly: BROADCAST REGTEST {raw_meta['txid']}")
        sent = rpc.call("sendrawtransaction", raw_tx.hex())
        if sent != raw_meta["txid"]: raise ContractError("BROADCAST_TXID_MISMATCH", "Bitcoin Core returned a different txid")
        rpc.call("getmempoolentry", raw_meta["txid"])
    version = _next_event_version(outbox, bundle["grant"]["grant_id"])
    event = make_settlement_event(bundle, receipt, authority_key, authority, state="broadcast", version=version,
                                  now=now, txid=raw_meta["txid"], raw_tx_sha256=raw_meta["raw_tx_sha256"])
    stored = _append_outbox(outbox_path, event)
    return {"status": "broadcast", "txid": raw_meta["txid"], "event": stored, "already_in_mempool": already_present}


def reconcile_transaction(config: Mapping[str, Any], bundle: Mapping[str, Any], receipt: Mapping[str, Any], raw_tx: bytes,
                          authority_key: Ed25519PrivateKey, registry: Mapping[str, Any], *, outbox_path: str | Path) -> dict[str, Any]:
    from .security import utc_now
    now = utc_now(); intent = verify_bundle(bundle, registry, now=now,
        expected_executor_id=config["single_executor_id"], expected_fence=int(config["fence_token"]), allow_expired=True,
        expected_authority_domain_id=config.get("authority_id") if config.get("authority_id") == "thronos-earn-regtest-v0550-fresh" else None)
    verify_signed_receipt(receipt, registry, bundle); _verify_receipt_signing_window(receipt, bundle, now=now)
    evidence = verify_signed_raw(raw_tx, intent)
    if receipt["raw_tx_sha256"] != evidence["raw_tx_sha256"]:
        raise ContractError("RECEIPT_RAW_TX_MISMATCH", "receipt does not bind supplied signed transaction")
    authority = key_for_role(registry, "authority", now); assert_private_matches(authority_key, authority)
    rpc = make_rpc(config, wallet=None, broadcast=True); chain = rpc.call("getblockchaininfo")
    if chain.get("chain") != "regtest": raise ContractError("CORE_NETWORK_MISMATCH", "Windows reconciler is not on Regtest")
    outbox = _read_outbox(outbox_path)
    _verified_transaction_events(bundle, receipt, evidence, registry, outbox)
    try:
        returned_raw = bytes.fromhex(rpc.call("getrawtransaction", evidence["txid"], False))
    except ContractError as exc:
        if exc.code == "RPC_REJECTED":
            previous = [e for e in outbox["events"] if e.get("grant_hash") == bundle["grant"]["grant_hash"]
                        and e.get("event_state") in {"broadcast", "confirmed"}]
            if not previous: return {"status": "not_observed", "txid": evidence["txid"]}
            tip = rpc.call("getblockchaininfo")
            prior_reconciliation = [e for e in outbox["events"] if e.get("grant_hash") == bundle["grant"]["grant_hash"]
                                    and e.get("event_state") == "reconciliation_required"]
            if prior_reconciliation:
                last = max(prior_reconciliation, key=lambda row: row["event_version"])
                if last.get("block_hash") is None and last.get("confirmations") == 0 and last.get("tip_hash") == tip["bestblockhash"] and last.get("tip_height") == int(tip["blocks"]):
                    return {"status": "reconciliation_required", "event": last, "replayed": True}
            event = make_settlement_event(bundle, receipt, authority_key, authority, state="reconciliation_required",
                version=_next_event_version(outbox, bundle["grant"]["grant_id"]), now=now,
                txid=evidence["txid"], raw_tx_sha256=evidence["raw_tx_sha256"], tip_hash=tip["bestblockhash"], tip_height=int(tip["blocks"]))
            stored = _append_outbox(outbox_path, event)
            return {"status": "reconciliation_required", "event": stored, "replayed": False}
        raise
    if returned_raw != raw_tx: raise ContractError("CHAIN_TRANSACTION_MISMATCH", "observed transaction bytes differ from durable signed artifact")
    verbose = rpc.call("getrawtransaction", evidence["txid"], True)
    if verbose.get("txid") != evidence["txid"]: raise ContractError("CHAIN_TXID_MISMATCH", "Core verbose transaction txid differs")
    confirmations = int(verbose.get("confirmations", 0))
    prior_confirmed = [e for e in outbox["events"] if e.get("event_state") == "confirmed" and e.get("grant_hash") == bundle["grant"]["grant_hash"]]
    if prior_confirmed:
        prior = prior_confirmed[-1]
        if confirmations >= 6 and verbose.get("blockhash") == prior.get("block_hash"):
            return {"status": "confirmed", "confirmations": confirmations, "event": prior, "replayed": True}
        tip = rpc.call("getblockchaininfo")
        prior_reconciliation = [e for e in outbox["events"] if e.get("grant_hash") == bundle["grant"]["grant_hash"]
                                and e.get("event_state") == "reconciliation_required"]
        if prior_reconciliation:
            last = max(prior_reconciliation, key=lambda row: row["event_version"])
            if (last.get("block_hash") == verbose.get("blockhash")
                    and last.get("confirmations") == confirmations
                    and last.get("tip_hash") == tip["bestblockhash"]
                    and last.get("tip_height") == int(tip["blocks"])):
                return {"status": "reconciliation_required", "confirmations": confirmations, "event": last, "replayed": True}
        event = make_settlement_event(bundle, receipt, authority_key, authority, state="reconciliation_required",
            version=_next_event_version(outbox, bundle["grant"]["grant_id"]), now=now,
            txid=evidence["txid"], raw_tx_sha256=evidence["raw_tx_sha256"],
            block_hash=verbose.get("blockhash"), block_height=int(verbose["height"]) if verbose.get("height") is not None else None,
            confirmations=confirmations, tip_hash=tip["bestblockhash"], tip_height=int(tip["blocks"]))
        stored = _append_outbox(outbox_path, event)
        return {"status": "reconciliation_required", "confirmations": confirmations, "event": stored, "replayed": False}
    if confirmations < 6:
        state = "broadcast"
        existing = [e for e in outbox["events"] if e.get("event_state") == "broadcast" and e.get("grant_hash") == bundle["grant"]["grant_hash"]]
        latest_reconciliation = max((e["event_version"] for e in outbox["events"] if e.get("event_state") == "reconciliation_required" and e.get("grant_hash") == bundle["grant"]["grant_hash"]), default=0)
        latest_broadcast = max((e["event_version"] for e in existing), default=0)
        if existing and latest_reconciliation <= latest_broadcast:
            return {"status": "broadcast", "confirmations": confirmations, "event": existing[-1], "replayed": True}
        version = _next_event_version(outbox, bundle["grant"]["grant_id"])
        event = make_settlement_event(bundle, receipt, authority_key, authority, state=state,
            version=version, now=now, txid=evidence["txid"], raw_tx_sha256=evidence["raw_tx_sha256"])
    else:
        block_hash = verbose.get("blockhash")
        if not block_hash: raise ContractError("BLOCK_EVIDENCE_MISSING", "confirmed transaction lacks block hash")
        header = rpc.call("getblockheader", block_hash)
        tip = rpc.call("getblockchaininfo")
        height = int(header["height"]); tip_height = int(tip["blocks"])
        if height + confirmations - 1 != tip_height: raise ContractError("CONFIRMATION_EVIDENCE_INVALID", "Core block/confirmation evidence is inconsistent")
        existing_broadcast = [e for e in outbox["events"] if e.get("event_state") == "broadcast" and e.get("grant_hash") == bundle["grant"]["grant_hash"]]
        if not existing_broadcast:
            broadcast_event = make_settlement_event(bundle, receipt, authority_key, authority, state="broadcast",
                version=_next_event_version(outbox, bundle["grant"]["grant_id"]), now=now,
                txid=evidence["txid"], raw_tx_sha256=evidence["raw_tx_sha256"])
            _append_outbox(outbox_path, broadcast_event)
            outbox = _read_outbox(outbox_path)
        event = make_settlement_event(bundle, receipt, authority_key, authority, state="confirmed",
            version=_next_event_version(outbox, bundle["grant"]["grant_id"]), now=now, txid=evidence["txid"],
            raw_tx_sha256=evidence["raw_tx_sha256"], block_hash=block_hash, block_height=height,
            confirmations=confirmations, tip_hash=tip["bestblockhash"], tip_height=tip_height)
    stored = _append_outbox(outbox_path, event)
    return {"status": event["event_state"], "confirmations": confirmations, "event": stored, "replayed": False}


def import_events(config: Mapping[str, Any], outbox_path: str | Path, registry: Mapping[str, Any], witness: CheckpointWitness) -> list[dict[str, Any]]:
    outbox = _read_outbox(outbox_path); journal = make_journal({**config, "_trusted_registry": registry}, witness)
    results = []
    try:
        for event in outbox["events"]:
            reservation = journal.get_reservation(event["authorization_ref"])
            result = journal.append_event(event, registry)
            results.append(result)
    finally:
        journal.close()
    return results
