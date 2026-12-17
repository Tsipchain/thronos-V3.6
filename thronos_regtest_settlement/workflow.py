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
from .witness import CheckpointWitness, HttpsWitnessClient, read_checkpoint_readonly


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
    if not isinstance(bundle, Mapping):
        raise ContractError(
            "SETTLEMENT_BUNDLE_INVALID",
            "Invalid settlement bundle",
        )
    m2_intent = bundle.get("intent")
    if not isinstance(m2_intent, Mapping):
        raise ContractError(
            "SETTLEMENT_INTENT_INVALID",
            "Invalid settlement intent",
        )
    m2_ref = m2_intent.get("authorization_ref")
    if not isinstance(m2_ref, str) or not m2_ref:
        raise ContractError(
            "AUTHORIZATION_REFERENCE_INVALID",
            "Invalid authorization reference",
        )
    if m2_ref.startswith("m2:"):
        raise ContractError(
            "M2_EXECUTION_INTERLOCK",
            "M2 execution requires signer-side integration",
        )
    return _sign_psbt_impl(config, bundle, psbt_path, receipt_key, registry, explicit_confirmation=explicit_confirmation, witness=witness)


def _sign_psbt_impl(config, bundle, psbt_path, receipt_key, registry, *, explicit_confirmation,
                    witness, m2_handoff=None):
    from .security import utc_now
    _assert_execution_path(bundle, m2_handoff)
    now = utc_now()
    intent = verify_bundle(bundle, registry, now=now, expected_executor_id=config["single_executor_id"], expected_fence=int(config["fence_token"]),
                           expected_authority_domain_id=config.get("authority_id") if config.get("authority_id") == "thronos-earn-regtest-v0550-fresh" else None)
    expected_confirmation = f"SIGN REGTEST {intent['unsigned_txid']}"
    if explicit_confirmation != expected_confirmation:
        raise ContractError("OPERATOR_CONFIRMATION_MISMATCH", f"type exactly: {expected_confirmation}")
    receipt_record = key_for_role(registry, "receipt", now)
    assert_private_matches(receipt_key, receipt_record)
    signer_wallet = validate_signer_wallet_identity(config)
    psbt = _bounded_m2_psbt(psbt_path) if m2_handoff is not None else Path(psbt_path).read_bytes()
    if m2_handoff is not None:
        _verify_m2_current(config, bundle, registry, m2_handoff, psbt, operation="signing")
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
        if m2_handoff is not None:
            _verify_m2_current(config, bundle, registry, m2_handoff, psbt, operation="signing")
            verify_core_state(rpc, intent)
            now = utc_now()
        journal.reserve(bundle, registry, now=now, executor_id=config["single_executor_id"], fence=int(config["fence_token"]), request_id="reserve:" + bundle["grant"]["grant_id"])
        if m2_handoff is not None:
            _verify_m2_current(config, bundle, registry, m2_handoff, psbt, operation="signing")
        claim = journal.claim_signing(intent["authorization_ref"], request_id="sign:" + bundle["grant"]["grant_id"])
        if claim["status"] != "signing_started": raise ContractError("SIGNING_CLAIM_INVALID", "one-time signing claim was not committed")
        # finalize=false ensures the signed PSBT is durably staged before the
        # separate finalizepsbt call. Recovery can therefore finalize without
        # invoking walletprocesspsbt a second time.
        if m2_handoff is not None:
            verify_core_state(rpc, intent)
            journal.assert_synchronized()
            _verify_m2_current(config, bundle, registry, m2_handoff, psbt, operation="signing")
            verify_bundle(bundle, registry, now=utc_now(), expected_executor_id=config["single_executor_id"],
                          expected_fence=config["fence_token"], expected_authority_domain_id=config["authority_id"])
        signed = rpc.call("walletprocesspsbt", base64.b64encode(psbt).decode("ascii"), True, "ALL", True, False)
        if not isinstance(signed, dict) or not signed.get("psbt"):
            raise ContractError("WALLET_SIGNING_FAILED", "Bitcoin Core did not return a signed PSBT")
        try:
            signed_psbt = base64.b64decode(signed["psbt"], validate=True)
        except Exception as exc:
            raise ContractError("SIGNED_PSBT_ENCODING_INVALID", "Bitcoin Core returned invalid PSBT encoding") from exc
        verify_signed_stage(signed_psbt, intent)
        if m2_handoff is not None and signed_psbt == psbt:
            raise ContractError("M2_SIGNED_PSBT_UNCHANGED", "wallet did not produce a signed stage")
        journal.persist_signing_stage(intent["authorization_ref"], signed_psbt)
        finalized = rpc.call("finalizepsbt", signed["psbt"], True)
        if not finalized.get("complete") or not finalized.get("hex"):
            raise ContractError("PSBT_FINALIZATION_INCOMPLETE", "Bitcoin Core did not completely finalize the authorized PSBT")
        raw_tx = bytes.fromhex(finalized["hex"])
        raw_evidence = verify_signed_raw(raw_tx, intent)
        receipt = make_receipt(bundle, receipt_key, receipt_record, raw_tx=raw_tx, now=utc_now())
        if m2_handoff is not None:
            _verify_receipt_signing_window(receipt, bundle, now=utc_now())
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
    if not isinstance(bundle, Mapping):
        raise ContractError(
            "SETTLEMENT_BUNDLE_INVALID",
            "Invalid settlement bundle",
        )
    m2_intent = bundle.get("intent")
    if not isinstance(m2_intent, Mapping):
        raise ContractError(
            "SETTLEMENT_INTENT_INVALID",
            "Invalid settlement intent",
        )
    m2_ref = m2_intent.get("authorization_ref")
    if not isinstance(m2_ref, str) or not m2_ref:
        raise ContractError(
            "AUTHORIZATION_REFERENCE_INVALID",
            "Invalid authorization reference",
        )
    if m2_ref.startswith("m2:"):
        raise ContractError(
            "M2_EXECUTION_INTERLOCK",
            "M2 execution requires signer-side integration",
        )
    return _recover_signing_impl(config, bundle, receipt_key, registry, explicit_confirmation=explicit_confirmation, witness=witness)


def _recover_signing_impl(config, bundle, receipt_key, registry, *, explicit_confirmation,
                          witness, m2_handoff=None, m2_psbt=None):
    from .security import utc_now
    _assert_execution_path(bundle, m2_handoff)
    now = utc_now()
    intent = verify_bundle(bundle, registry, now=now, expected_executor_id=config["single_executor_id"],
                           expected_fence=int(config["fence_token"]), allow_expired=m2_handoff is None,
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
        if m2_handoff is not None:
            if row["bundle"] != bundle:
                raise ContractError("M2_RECOVERY_BUNDLE_MISMATCH", "recovery requires the exact durable signed bundle")
            _verify_m2_current(config, bundle, registry, m2_handoff, m2_psbt, operation="signing")
        stage = journal.read_signing_stage(intent["authorization_ref"])
        verify_signed_stage(stage, intent)
        rpc = make_rpc(config, wallet=signer_wallet)
        if m2_handoff is not None:
            verify_core_state(rpc, intent)
            journal.assert_synchronized()
            _verify_m2_current(config, bundle, registry, m2_handoff, m2_psbt, operation="signing")
            verify_bundle(bundle, registry, now=utc_now(), expected_executor_id=config["single_executor_id"],
                          expected_fence=config["fence_token"], expected_authority_domain_id=config["authority_id"])
        finalized = rpc.call("finalizepsbt", base64.b64encode(stage).decode("ascii"), True)
        if not finalized.get("complete") or not finalized.get("hex"):
            raise ContractError("PSBT_FINALIZATION_INCOMPLETE", "durable signed stage cannot be finalized; do not retry signing")
        raw_tx = bytes.fromhex(finalized["hex"]); raw_evidence = verify_signed_raw(raw_tx, intent)
        receipt = make_receipt(bundle, receipt_key, receipt_record, raw_tx=raw_tx, now=utc_now())
        if m2_handoff is not None:
            _verify_receipt_signing_window(receipt, bundle, now=utc_now())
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
    if not isinstance(bundle, Mapping):
        raise ContractError(
            "SETTLEMENT_BUNDLE_INVALID",
            "Invalid settlement bundle",
        )
    m2_intent = bundle.get("intent")
    if not isinstance(m2_intent, Mapping):
        raise ContractError(
            "SETTLEMENT_INTENT_INVALID",
            "Invalid settlement intent",
        )
    m2_ref = m2_intent.get("authorization_ref")
    if not isinstance(m2_ref, str) or not m2_ref:
        raise ContractError(
            "AUTHORIZATION_REFERENCE_INVALID",
            "Invalid authorization reference",
        )
    if m2_ref.startswith("m2:"):
        raise ContractError(
            "M2_EXECUTION_INTERLOCK",
            "M2 execution requires signer-side integration",
        )
    return _broadcast_transaction_impl(config, bundle, receipt, raw_tx, authority_key, registry, explicit_confirmation=explicit_confirmation, witness_checkpoint=witness_checkpoint, outbox_path=outbox_path)


def _broadcast_transaction_impl(config, bundle, receipt, raw_tx, authority_key, registry, *,
                                explicit_confirmation, witness_checkpoint, outbox_path,
                                m2_handoff=None, m2_psbt=None):
    from .security import utc_now
    _assert_execution_path(bundle, m2_handoff)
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
    if not already_present and m2_handoff is None:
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
        if m2_handoff is not None:
            current_checkpoint = read_checkpoint_readonly(config["witness_database"])
            if current_checkpoint != witness_checkpoint or current_checkpoint.get("status") != "signed":
                raise ContractError("M2_EXECUTION_CHECKPOINT_CHANGED", "new broadcast requires unchanged signed checkpoint")
            _verify_broadcast_witness_checkpoint(config, bundle, receipt, current_checkpoint, registry, transaction_events)
            read_rpc = CoreRpc(config["bitcoin_rpc_url"], config["bitcoin_cookie_file"], None,
                               frozenset({"getblockchaininfo", "getblockhash", "gettxout"}))
            verify_core_state(read_rpc, intent)
            if accepted[0].get("txid") != raw_meta["txid"]:
                raise ContractError("MEMPOOL_TXID_MISMATCH", "mempool response txid differs from signed receipt")
            _verify_m2_current(config, bundle, registry, m2_handoff, m2_psbt, operation="broadcast")
            now = utc_now()
            verify_bundle(bundle, registry, now=now, expected_executor_id=config["single_executor_id"],
                          expected_fence=config["fence_token"], expected_authority_domain_id=config["authority_id"])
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
    events = _verified_transaction_events(bundle, receipt, evidence, registry, outbox)
    if intent["authorization_ref"].startswith("m2:"):
        return _reconcile_m2_observation(config,bundle,receipt,raw_tx,authority_key,authority,registry,
                                         outbox_path,rpc,evidence,events,now)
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


def _reconcile_m2_observation(config,bundle,receipt,raw_tx,authority_key,authority,registry,
                              outbox_path,rpc,evidence,events,now):
    """Observe an already signed and broadcast M2 transaction; never sign/send.

    Reconfirmation is a NEW monotonic event after a committed reconciliation
    checkpoint, not a replay of a historical confirmed event. Require the exact
    current witness and active-chain block before any new observation event.
    """
    _check_m2_regtest_mode(config,"broadcast")
    if make_registry(config)!=registry:
        raise ContractError("M2_SIGNER_REGISTRY_CHANGED","current pinned registry changed")
    if not events:
        raise ContractError("M2_RECONCILIATION_BROADCAST_REQUIRED","durable broadcast event required")
    checkpoint=read_checkpoint_readonly(config["witness_database"])
    _verify_broadcast_witness_checkpoint(config,bundle,receipt,checkpoint,registry,events)
    latest=events[-1]
    if checkpoint.get("event_id")!=latest["event_id"] or checkpoint.get("status")!=latest["event_state"]:
        raise ContractError("M2_RECONCILIATION_PENDING_IMPORT","latest event must be committed to independent witness before observing again")
    tip=rpc.call("getblockchaininfo")
    if tip.get("chain")!="regtest":
        raise ContractError("CORE_NETWORK_MISMATCH","reconciler requires Regtest")
    txid=evidence["txid"]
    observed=True
    try:
        returned=bytes.fromhex(rpc.call("getrawtransaction",txid,False))
    except ContractError as exc:
        if exc.code!="RPC_REJECTED":raise
        observed=False
    confirmations=0;block_hash=None;height=None
    if observed:
        if returned!=raw_tx:raise ContractError("CHAIN_TRANSACTION_MISMATCH","Core bytes differ from durable signed artifact")
        verbose=rpc.call("getrawtransaction",txid,True)
        if verbose.get("txid")!=txid or verbose.get("hex")!=raw_tx.hex():
            raise ContractError("CHAIN_TRANSACTION_MISMATCH","verbose Core evidence differs from durable artifact")
        confirmations=max(0,int(verbose.get("confirmations",0)))
        if confirmations:
            block_hash=verbose.get("blockhash")
            if not block_hash:raise ContractError("BLOCK_EVIDENCE_MISSING","confirmed observation lacks a block hash")
            header=rpc.call("getblockheader",block_hash)
            height=int(header["height"])
            if (rpc.call("getblockhash",height)!=block_hash or header.get("confirmations")!=confirmations
                or height+confirmations-1!=int(tip["blocks"])):
                raise ContractError("CONFIRMATION_EVIDENCE_INVALID","observation is not on the active chain at the reported depth")
    tip_after=rpc.call("getblockchaininfo")
    if any(tip_after.get(k)!=tip.get(k) for k in ("chain","blocks","bestblockhash")):
        raise ContractError("M2_RECONCILIATION_TIP_CHANGED","Core tip changed during observation; retry read only")
    if read_checkpoint_readonly(config["witness_database"])!=checkpoint:
        raise ContractError("M2_EXECUTION_CHECKPOINT_CHANGED","witness changed during observation")
    state=latest["event_state"]
    if state=="reconciliation_required":
        if confirmations<6:
            return {"status":state,"confirmations":confirmations,"event":latest,"replayed":True}
        new_state="confirmed"
    elif state=="confirmed":
        if confirmations>=6 and block_hash==latest["block_hash"]:
            return {"status":state,"confirmations":confirmations,"event":latest,"replayed":True}
        # Even if the new block is six-deep, first commit the rollback event.
        new_state="reconciliation_required"
    elif state=="broadcast":
        if observed and confirmations<6:
            return {"status":state,"confirmations":confirmations,"event":latest,"replayed":True}
        new_state="confirmed" if confirmations>=6 else "reconciliation_required"
    else:
        raise ContractError("SETTLEMENT_EVENT_STATE_INVALID","unexpected prior settlement state")
    event=make_settlement_event(bundle,receipt,authority_key,authority,state=new_state,
       version=latest["event_version"]+1,now=now,txid=txid,raw_tx_sha256=evidence["raw_tx_sha256"],
       block_hash=block_hash,block_height=height,confirmations=confirmations,
       tip_hash=tip["bestblockhash"],tip_height=int(tip["blocks"]))
    stored=_append_outbox(outbox_path,event)
    return {"status":new_state,"confirmations":confirmations,"event":stored,"replayed":False}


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


def _assert_execution_path(bundle, handoff):
    ref = bundle.get("intent", {}).get("authorization_ref")
    if not isinstance(ref, str) or not ref or ref.startswith("m2:") != (handoff is not None):
        raise ContractError("M2_EXECUTION_INTERLOCK", "M2 path and authorization reference must match")


def _bounded_m2_psbt(path):
    with Path(path).open("rb") as stream:
        raw = stream.read(1048577)
    if not 1 <= len(raw) <= 1048576:
        raise ContractError("M2_PSBT_SIZE_INVALID", "invalid original PSBT size")
    return raw


def _check_m2_regtest_mode(config, operation):
    from .bootstrap import FRESH_AUTHORITY_ID
    mode = config.get("m2_regtest_execution")
    if (type(mode) is not dict or set(mode) != {"signing", "broadcast"}
            or any(type(value) is not bool for value in mode.values())
            or operation not in mode or mode[operation] is not True
            or config.get("authority_id") != FRESH_AUTHORITY_ID):
        raise ContractError("M2_REGTEST_EXECUTION_DISABLED", "explicit local Regtest execution permission required")
    for flag in ("EARN_BTC_EXTERNAL_CASHOUT_ENABLED", "EARN_BTC_AUTOMATIC_PAYOUT_ENABLED",
                 "BTC_DEPOSIT_DELIVERY_ENABLED", "CREDIT_ENABLED"):
        if os.getenv(flag, "0").strip().lower() not in ("0", "false", "no", ""):
            raise ContractError("PRODUCTION_FLAGS_MUST_BE_DISABLED", "production flag must remain off")
    cfg = config.get("m2_verification")
    if type(cfg) is not dict or type(cfg.get("witness")) is not dict:
        raise ContractError("M2_VERIFICATION_CONFIG_REQUIRED", "local independent verifier configuration required")
    if operation == "signing":
        execution = config.get("witness")
        admission = cfg["witness"]
        if (type(execution) is not dict or
                str(execution.get("url", "")).rstrip("/") == str(admission.get("base_url", "")).rstrip("/") or
                not execution.get("client_cert") or not admission.get("client_cert") or
                Path(execution["client_cert"]).read_bytes() == Path(admission["client_cert"]).read_bytes()):
            raise ContractError("M2_WITNESS_ROLE_SEPARATION_REQUIRED", "execution and admission witnesses must use separate endpoints and certificates")


def _verify_m2_current(config, bundle, registry, handoff, psbt, *, operation):
    from services.m2_independent_signer_gate import verify_from_local_config
    from services.settlement_intent_m1 import M1Error
    from .protocol import intent_hash
    _assert_execution_path(bundle, handoff)
    _check_m2_regtest_mode(config, operation)
    if make_registry(config) != registry:
        raise ContractError("M2_SIGNER_REGISTRY_CHANGED", "current pinned registry changed")
    try:
        result = verify_from_local_config(config=dict(config), handoff=handoff, bundle=bundle, psbt_bytes=psbt)
    except M1Error as exc:
        raise ContractError("M2_INDEPENDENT_VERIFICATION_REJECTED", exc.code) from exc
    intent = bundle["intent"]
    if (result.get("schema") != "thronos/m2/independent-signer-verification/v1"
            or result.get("state") != "independent_authorization_verified_only"
            or result.get("network") != "regtest"
            or result.get("authorization_ref") != intent["authorization_ref"]
            or result.get("context_hash") != intent["authorization_ref"][3:]
            or result.get("grant_hash") != bundle["grant"]["grant_hash"]
            or result.get("signer_intent_hash") != intent_hash(intent)
            or result.get("reservation") is not None
            or any(result.get(key) is not False for key in ("execution_enabled", "signing_enabled", "broadcast_enabled"))):
        raise ContractError("M2_ADMISSION_BINDING_INVALID", "independent verification did not bind this grant and intent")
    return result


def sign_m2_psbt(config, handoff, bundle, psbt_path, receipt_key, *, explicit_confirmation):
    if handoff is None:
        raise ContractError("M2_HANDOFF_REQUIRED", "M2 execution requires signed handoff")
    _assert_execution_path(bundle, handoff)
    _check_m2_regtest_mode(config, "signing")
    registry = make_registry(config)
    return _sign_psbt_impl(config, bundle, psbt_path, receipt_key, registry,
                           explicit_confirmation=explicit_confirmation, witness=make_witness(config),
                           m2_handoff=handoff)


def recover_m2_signing(config, handoff, bundle, psbt_path, receipt_key, *, explicit_confirmation):
    if handoff is None:
        raise ContractError("M2_HANDOFF_REQUIRED", "M2 execution requires signed handoff")
    _assert_execution_path(bundle, handoff)
    _check_m2_regtest_mode(config, "signing")
    registry = make_registry(config)
    return _recover_signing_impl(config, bundle, receipt_key, registry, explicit_confirmation=explicit_confirmation,
                                  witness=make_witness(config), m2_handoff=handoff, m2_psbt=_bounded_m2_psbt(psbt_path))


def broadcast_m2_transaction(config, handoff, bundle, psbt_path, receipt, raw_tx, authority_key, *,
                             explicit_confirmation, outbox_path):
    if handoff is None:
        raise ContractError("M2_HANDOFF_REQUIRED", "M2 execution requires signed handoff")
    _assert_execution_path(bundle, handoff)
    _check_m2_regtest_mode(config, "broadcast")
    registry = make_registry(config)
    checkpoint = read_checkpoint_readonly(config["witness_database"])
    return _broadcast_transaction_impl(config, bundle, receipt, raw_tx, authority_key, registry,
        explicit_confirmation=explicit_confirmation, witness_checkpoint=checkpoint, outbox_path=outbox_path,
        m2_handoff=handoff, m2_psbt=_bounded_m2_psbt(psbt_path))


def export_m2_signed(config, bundle):
    """Recover exact already-committed signed bytes and receipt; never sign/send.

    Historical grant expiration does not invalidate already-issued evidence.
    A successful export is NOT current admission or broadcast authorization.
    Only the installed current registry and synchronized execution journal
    may be used. No new receipt or transaction is created.
    """
    from .security import utc_now
    _check_m2_regtest_mode(config, "signing")
    registry = make_registry(config)
    now = utc_now()
    intent = verify_bundle(bundle, registry, now=now,
                           expected_executor_id=config["single_executor_id"],
                           expected_fence=config["fence_token"], allow_expired=True,
                           expected_authority_domain_id=config["authority_id"])
    ref = intent["authorization_ref"]
    if (not isinstance(ref, str) or not ref.startswith("m2:") or len(ref) != 67
            or any(c not in "0123456789abcdef" for c in ref[3:])):
        raise ContractError("M2_AUTHORIZATION_REF_REQUIRED", "historical export requires an M2 authorization")
    journal = make_journal({**config, "_trusted_registry": registry}, make_witness(config))
    try:
        # Keep the read of receipt, artifact and checkpoint in one local
        # cross-process lock. The witness is consulted, never updated.
        with journal.lock, journal._exclusive_process_lock():
            checkpoint = journal.assert_synchronized()
            row = journal.get_reservation(ref)
            if row["bundle"] != bundle:
                raise ContractError("M2_EXPORT_BUNDLE_MISMATCH", "export requires the exact durable signed bundle")
            if row["status"] not in {"signed", "broadcast", "confirmed"} or not row["receipt_json"]:
                raise ContractError("M2_EXPORT_NOT_SIGNED", "no complete durable signed receipt available")
            receipt = strict_json(row["receipt_json"].encode("utf-8"))
            verify_signed_receipt(receipt, registry, bundle, historical=True)
            _verify_receipt_signing_window(receipt, bundle, now=now)
            event = journal.db.execute("SELECT event_hash,event_json FROM events WHERE event_id=? AND authorization_ref=? AND event_state='signed' AND event_version=1",
                                       (receipt["receipt_id"], ref)).fetchone()
            if (event is None or event["event_hash"] != receipt["receipt_hash"]
                    or strict_json(event["event_json"].encode("utf-8")) != receipt):
                raise ContractError("M2_EXPORT_RECEIPT_HISTORY_MISMATCH", "stored receipt differs from the signed journal event")
            path = journal.artifact_dir / (hashlib.sha256(ref.encode()).hexdigest() + ".tx")
            if not row["raw_tx_path"] or Path(row["raw_tx_path"]).resolve() != path.resolve():
                raise ContractError("M2_EXPORT_ARTIFACT_PATH_MISMATCH", "stored transaction path differs from the expected journal artifact")
            with path.open("rb") as stream:
                raw = stream.read(1048577)
            if not 1 <= len(raw) <= 1048576:
                raise ContractError("M2_EXPORT_ARTIFACT_SIZE_INVALID", "invalid signed transaction size")
            meta = verify_signed_raw(raw, intent)
            if meta["raw_tx_sha256"] != receipt["raw_tx_sha256"]:
                raise ContractError("M2_EXPORT_ARTIFACT_HASH_MISMATCH", "signed bytes differ from receipt")
            if journal.assert_synchronized() != checkpoint or make_registry(config) != registry:
                raise ContractError("M2_EXPORT_STATE_CHANGED", "journal or registry changed during export")
            return {"status": "already_signed_export_only", "receipt": receipt, "raw_tx": raw,
                    "txid": meta["txid"], "checkpoint": checkpoint,
                    "reservation_state": row["status"], "broadcast_authorized": False}
    finally:
        journal.close()
