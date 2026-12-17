"""Signed operator, authority, signer receipt and settlement contracts."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Mapping

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .security import ContractError, DOMAINS, b64u_decode, digest_object, iso, parse_time, verify_object
from .registry import key_for_role, registry_release

INTENT_FIELDS = {
    "authorization_ref", "cashout_id", "network", "tip_height", "tip_hash",
    "input_outpoint", "input_amount_sat", "input_confirmations", "destination_address",
    "destination_script_hex", "payout_sat", "change_address", "change_script_hex",
    "change_amount_sat", "fee_sat", "max_fee_sat", "fee_policy_id",
    "prepared_psbt_sha256", "unsigned_transaction_sha256", "unsigned_txid",
    "reserve_domain", "reserve_sat", "protected_earn_reserve_sat", "protected_earn_delta_sat",
    "signer_identity", "signer_key_id", "operator_identity", "operator_key_id",
    "authority_key_id", "receipt_key_id", "lease_id", "lease_expires_at",
    "fence_token", "single_executor_id",
}
INTENT_HASH_FIELDS = tuple(sorted(INTENT_FIELDS))
FRESH_APPROVAL_DOMAIN = b"thronos/regtest-settlement-operator-approval/v0.5.5.0-fresh\n"
FRESH_GRANT_DOMAIN = b"thronos/regtest-settlement-authority-grant/v0.5.5.0-fresh\n"


def validate_intent(intent: Mapping[str, Any]) -> dict[str, Any]:
    if set(intent) != INTENT_FIELDS:
        missing, extra = sorted(INTENT_FIELDS - set(intent)), sorted(set(intent) - INTENT_FIELDS)
        raise ContractError("INTENT_FIELDS_INVALID", f"intent fields differ (missing={missing}, extra={extra})")
    if intent["network"] != "regtest":
        raise ContractError("NETWORK_FORBIDDEN", "execution package accepts Regtest only")
    if intent["protected_earn_reserve_sat"] != 999_599_154 or intent["protected_earn_delta_sat"] != 0:
        raise ContractError("EARN_RESERVE_ISOLATION_VIOLATION", "protected Earn reserve baseline and zero delta are mandatory")
    ints = ("tip_height", "input_amount_sat", "input_confirmations", "payout_sat", "change_amount_sat", "fee_sat", "max_fee_sat", "reserve_sat", "fence_token")
    if any(not isinstance(intent[k], int) or isinstance(intent[k], bool) for k in ints):
        raise ContractError("INTENT_AMOUNT_INVALID", "heights, amounts, fees and fence must be integers")
    if intent["tip_height"] < 0 or intent["input_confirmations"] < 6 or intent["fence_token"] <= 0:
        raise ContractError("INTENT_STATE_INVALID", "tip, six-confirmation input and positive fencing token are required")
    if intent["payout_sat"] <= 0 or intent["input_amount_sat"] != intent["payout_sat"] + intent["change_amount_sat"] + intent["fee_sat"]:
        raise ContractError("TRANSACTION_AMOUNT_MISMATCH", "input amount must equal payout + change + fee")
    if intent["fee_sat"] > intent["max_fee_sat"] or intent["max_fee_sat"] < 0:
        raise ContractError("FEE_POLICY_VIOLATION", "transaction fee exceeds the bound fee cap")
    if intent["reserve_sat"] < intent["payout_sat"] + intent["max_fee_sat"]:
        raise ContractError("RESERVE_NOT_COVERED", "signer reserve must cover payout and maximum fee")
    if not isinstance(intent["input_outpoint"], Mapping) or set(intent["input_outpoint"]) != {"txid", "vout"}:
        raise ContractError("OUTPOINT_INVALID", "one exact txid/vout input outpoint is required")
    for k in ("tip_hash", "unsigned_txid"):
        if not isinstance(intent[k], str) or len(intent[k]) != 64 or any(c not in "0123456789abcdef" for c in intent[k]):
            raise ContractError("HEX_INVALID", f"{k} must be lower-case 32-byte hex")
    for k in ("prepared_psbt_sha256", "unsigned_transaction_sha256"):
        if not isinstance(intent[k], str) or not intent[k].startswith("sha256:") or len(intent[k]) != 71:
            raise ContractError("HASH_INVALID", f"{k} must be sha256:<64 lowercase hex>")
    for k in ("lease_expires_at",):
        parse_time(intent[k])
    for k in ("destination_script_hex", "change_script_hex"):
        if not isinstance(intent[k], str) or not intent[k] or len(intent[k]) % 2 or any(c not in "0123456789abcdef" for c in intent[k]):
            raise ContractError("SCRIPT_INVALID", f"{k} must be lower-case script hex")
    return dict(intent)


def intent_hash(intent: Mapping[str, Any]) -> str:
    normalized = validate_intent(intent)
    return digest_object(DOMAINS["intent"], {key: normalized[key] for key in INTENT_HASH_FIELDS})


def approve_intent(intent: Mapping[str, Any], operator_key: Ed25519PrivateKey, operator_record: Mapping[str, Any], *, now: datetime, expires_at: datetime,
                   authority_domain_id: str | None = None, registry_sha256: str | None = None) -> dict[str, Any]:
    normalized = validate_intent(intent)
    if operator_record.get("key_id") != normalized["operator_key_id"] or operator_record.get("identity") != normalized["operator_identity"]:
        raise ContractError("OPERATOR_IDENTITY_MISMATCH", "operator private key identity does not match intent")
    ihash = intent_hash(normalized)
    fields = {
        "profile": "thronos-regtest-operator-approval-v0.5.5.0" if authority_domain_id else "thronos-regtest-operator-approval-v0.5.4.8",
        "approval_id": f"approval:{normalized['authorization_ref']}:{ihash[7:23]}",
        "decision": "approved",
        "operator_identity": normalized["operator_identity"],
        "operator_key_id": normalized["operator_key_id"],
        "approved_at": iso(now),
        "expires_at": iso(expires_at),
        "network": "regtest",
        "intent_hash": ihash,
        "binding": {key: normalized[key] for key in INTENT_HASH_FIELDS},
    }
    if authority_domain_id is not None:
        if authority_domain_id != "thronos-earn-regtest-v0550-fresh" or not registry_sha256:
            raise ContractError("AUTHORITY_DOMAIN_BINDING_INVALID", "v0550 fresh approvals require the pinned fresh domain and registry digest")
        fields["authority_domain_id"] = authority_domain_id
        fields["registry_sha256"] = registry_sha256
    if parse_time(fields["expires_at"]) <= now or parse_time(fields["approved_at"]) >= parse_time(fields["expires_at"]):
        raise ContractError("OPERATOR_APPROVAL_EXPIRED", "operator approval must expire in the future")
    approval_domain = FRESH_APPROVAL_DOMAIN if authority_domain_id else DOMAINS["approval"]
    value_hash = digest_object(approval_domain, fields)
    from .security import b64u
    return {**fields, "approval_hash": value_hash,
            "signature": b64u(operator_key.sign(approval_domain + value_hash.encode("ascii")))}


def issue_grant(intent: Mapping[str, Any], approval: Mapping[str, Any], authority_key: Ed25519PrivateKey,
                authority_record: Mapping[str, Any], *, now: datetime, grant_seconds: int = 120,
                authority_domain_id: str | None = None, registry_sha256: str | None = None) -> dict[str, Any]:
    normalized = validate_intent(intent)
    if grant_seconds <= 0 or grant_seconds > 120:
        raise ContractError("GRANT_LIFETIME_INVALID", "Regtest grants may last at most 120 seconds")
    ihash = intent_hash(normalized)
    if approval.get("intent_hash") != ihash or approval.get("decision") != "approved":
        raise ContractError("OPERATOR_APPROVAL_BINDING_MISMATCH", "signed operator approval is not for this exact intent")
    if approval.get("binding") != {key: normalized[key] for key in INTENT_HASH_FIELDS}:
        raise ContractError("OPERATOR_APPROVAL_BINDING_MISMATCH", "operator approval field set differs from intent")
    if authority_domain_id is not None:
        if (authority_domain_id != "thronos-earn-regtest-v0550-fresh" or not registry_sha256
                or approval.get("authority_domain_id") != authority_domain_id
                or approval.get("registry_sha256") != registry_sha256):
            raise ContractError("AUTHORITY_DOMAIN_BINDING_INVALID", "grant must preserve the operator-approved fresh domain and registry digest")
    elif "authority_domain_id" in approval or "registry_sha256" in approval:
        raise ContractError("AUTHORITY_DOMAIN_BINDING_INVALID", "domain-bound approval requires a domain-bound authority grant")
    if parse_time(approval["expires_at"]) <= now:
        raise ContractError("OPERATOR_APPROVAL_EXPIRED", "operator approval has expired")
    if parse_time(normalized["lease_expires_at"]) <= now + timedelta(seconds=grant_seconds):
        raise ContractError("LEASE_EXPIRES_TOO_SOON", "lease must outlive the authorization grant")
    if authority_record.get("key_id") != normalized["authority_key_id"]:
        raise ContractError("AUTHORITY_IDENTITY_MISMATCH", "authority key does not match intent")
    if normalized["operator_key_id"] == normalized["authority_key_id"] or normalized["receipt_key_id"] in {normalized["authority_key_id"], normalized["operator_key_id"]}:
        raise ContractError("KEY_ROLE_REUSE", "authority, operator and receipt identities must be distinct")
    grant_fields = {
        "profile": "thronos-regtest-authority-grant-v0.5.5.0-fresh" if authority_domain_id else "thronos-regtest-authority-grant-v0.5.4.8",
        "grant_id": f"grant:{normalized['authorization_ref']}:{ihash[7:23]}",
        "authority_identity": authority_record["identity"],
        "authority_key_id": authority_record["key_id"],
        "operator_approval_hash": approval["approval_hash"],
        "intent_hash": ihash,
        "binding_hash": digest_object(DOMAINS["intent"], {key: normalized[key] for key in INTENT_HASH_FIELDS}),
        "issued_at": iso(now),
        "expires_at": iso(now + timedelta(seconds=grant_seconds)),
        "lease_expires_at": normalized["lease_expires_at"],
        "lease_id": normalized["lease_id"],
        "fence_token": normalized["fence_token"],
        "single_executor_id": normalized["single_executor_id"],
        "reserve_domain": normalized["reserve_domain"],
        "signer_identity": normalized["signer_identity"],
        "signer_key_id": normalized["signer_key_id"],
        "receipt_key_id": normalized["receipt_key_id"],
        "transaction": normalized,
    }
    if authority_domain_id is not None:
        grant_fields["authority_domain_id"] = authority_domain_id
        grant_fields["registry_sha256"] = registry_sha256
    grant_domain = FRESH_GRANT_DOMAIN if authority_domain_id else DOMAINS["grant"]
    value_hash = digest_object(grant_domain, grant_fields)
    from .security import b64u
    return {"operator_approval": dict(approval), "grant": {**grant_fields, "grant_hash": value_hash,
            "signature": b64u(authority_key.sign(grant_domain + value_hash.encode("ascii")))}}


def verify_bundle(bundle: Mapping[str, Any], registry: Mapping[str, Any], *, now: datetime,
                  expected_executor_id: str | None = None, expected_fence: int | None = None,
                  allow_expired: bool = False, expected_authority_domain_id: str | None = None) -> dict[str, Any]:
    fresh_profile = bundle.get("profile") == "thronos-regtest-integrated-settlement-bundle-v0.5.5.0-fresh"
    if bundle.get("profile") not in {"thronos-regtest-integrated-settlement-bundle-v0.5.4.8", "thronos-regtest-integrated-settlement-bundle-v0.5.5.0-fresh"} or bundle.get("network") != "regtest":
        raise ContractError("BUNDLE_PROFILE_INVALID", "unsupported settlement profile or network")
    intent = validate_intent(bundle["intent"])
    approval, grant = bundle["operator_approval"], bundle["grant"]
    if type(bundle.get("schema_version")) is not int or bundle["schema_version"] != 1:
        raise ContractError("BUNDLE_SCHEMA_INVALID", "unsupported settlement bundle schema")
    if not isinstance(approval, Mapping) or not isinstance(grant, Mapping):
        raise ContractError("BUNDLE_SCHEMA_INVALID", "operator approval and authority grant must be objects")
    grant_issued_at = parse_time(grant["issued_at"])
    approval_issued_at = parse_time(approval["approved_at"])
    operator = key_for_role(registry, "operator", approval_issued_at if allow_expired else now)
    authority = key_for_role(registry, "authority", grant_issued_at if allow_expired else now)
    receipt = key_for_role(registry, "receipt", grant_issued_at if allow_expired else now)
    if operator["key_id"] != intent["operator_key_id"] or authority["key_id"] != intent["authority_key_id"] or receipt["key_id"] != intent["receipt_key_id"]:
        raise ContractError("REGISTRY_BINDING_MISMATCH", "intent key identities differ from installed pinned registry")
    if (operator["identity"] != intent["operator_identity"] or authority["identity"] != intent.get("authority_identity", authority["identity"])
            or receipt["identity"] != intent["signer_identity"] or receipt["key_id"] != intent["signer_key_id"]):
        raise ContractError("REGISTRY_IDENTITY_MISMATCH", "operator, authority, signer and receipt identities differ from pinned registry")
    if approval.get("operator_key_id") != operator["key_id"] or approval.get("intent_hash") != intent_hash(intent):
        raise ContractError("OPERATOR_APPROVAL_BINDING_MISMATCH", "operator approval is not bound to exact intent")
    if fresh_profile:
        from .bootstrap import FRESH_AUTHORITY_ID
        from .rotation import registry_sha256 as _registry_sha256
        if (registry_release(registry) != "v0550"
                or approval.get("profile") != "thronos-regtest-operator-approval-v0.5.5.0"
                or grant.get("profile") != "thronos-regtest-authority-grant-v0.5.5.0-fresh"
                or approval.get("authority_domain_id") != FRESH_AUTHORITY_ID
                or approval.get("registry_sha256") != _registry_sha256(registry)
                or grant.get("authority_domain_id") != FRESH_AUTHORITY_ID
                or grant.get("registry_sha256") != _registry_sha256(registry)
                or expected_authority_domain_id not in {None, FRESH_AUTHORITY_ID}):
            raise ContractError("AUTHORITY_DOMAIN_BINDING_INVALID", "fresh execution grant is not bound to the active v0550 registry and domain")
        approve_names = ("profile", "approval_id", "decision", "operator_identity", "operator_key_id", "approved_at", "expires_at", "network", "intent_hash", "binding", "authority_domain_id", "registry_sha256")
    else:
        if expected_authority_domain_id == "thronos-earn-regtest-v0550-fresh" or "authority_domain_id" in approval or "authority_domain_id" in grant:
            raise ContractError("AUTHORITY_DOMAIN_BINDING_INVALID", "historical settlement bundle cannot execute in a fresh v0550 authority domain")
        approve_names = ("profile", "approval_id", "decision", "operator_identity", "operator_key_id", "approved_at", "expires_at", "network", "intent_hash", "binding")
    if set(approval) != set(approve_names) | {"approval_hash", "signature"}:
        raise ContractError("APPROVAL_FIELDS_INVALID", "operator approval must contain exactly the signed contract fields")
    if not fresh_profile and (approval.get("profile") != "thronos-regtest-operator-approval-v0.5.4.8"
                              or grant.get("profile") != "thronos-regtest-authority-grant-v0.5.4.8"):
        raise ContractError("BUNDLE_PROFILE_INVALID", "legacy bundle approval and grant profiles must agree")
    approve_fields = {key: approval[key] for key in approve_names}
    approval_domain = FRESH_APPROVAL_DOMAIN if fresh_profile else DOMAINS["approval"]
    verify_object(operator["public_key"], approval_domain, approve_fields, approval["approval_hash"], approval["signature"])
    # The operator signature must cover the exact transaction, not just an
    # intent hash alongside a contradictory display/binding object.
    if (approval["operator_identity"] != intent["operator_identity"]
            or approval["network"] != intent["network"]
            or not isinstance(approval["binding"], Mapping)
            or approval["binding"] != intent
            or any(type(approval["binding"][k]) is not type(intent[k]) for k in INTENT_HASH_FIELDS)):
        raise ContractError("OPERATOR_APPROVAL_BINDING_MISMATCH", "signed operator binding differs from the exact intent")
    approval_expiry = parse_time(approval["expires_at"])
    if approval["decision"] != "approved" or approval_issued_at > now:
        raise ContractError("OPERATOR_APPROVAL_EXPIRED", "operator approval is revoked or not yet valid")
    if allow_expired:
        if not (approval_issued_at <= grant_issued_at < approval_expiry):
            raise ContractError("OPERATOR_APPROVAL_EXPIRED", "operator approval was not valid when the grant was issued")
    elif approval_expiry <= now:
        raise ContractError("OPERATOR_APPROVAL_EXPIRED", "operator approval has expired")
    grant_fields = {key: value for key, value in grant.items() if key not in {"grant_hash", "signature"}}
    grant_domain = FRESH_GRANT_DOMAIN if fresh_profile else DOMAINS["grant"]
    verify_object(authority["public_key"], grant_domain, grant_fields, grant["grant_hash"], grant["signature"])
    if grant.get("authority_identity") != authority["identity"] or grant.get("authority_key_id") != authority["key_id"]:
        raise ContractError("AUTHORITY_IDENTITY_MISMATCH", "grant authority identity differs from pinned registry")
    if grant["intent_hash"] != intent_hash(intent) or grant["operator_approval_hash"] != approval["approval_hash"] or grant["transaction"] != intent:
        raise ContractError("GRANT_BINDING_MISMATCH", "authority grant does not bind the exact approved intent")
    # These fields are consumed separately by the journal, receipt and
    # broadcaster. A valid authority signature is not sufficient if they
    # contradict the immutable operator-approved transaction.
    for field in ("lease_expires_at", "lease_id", "fence_token", "single_executor_id",
                  "reserve_domain", "signer_identity", "signer_key_id", "receipt_key_id"):
        if (type(grant.get(field)) is not type(intent[field])
                or grant.get(field) != intent[field]):
            raise ContractError("GRANT_BINDING_MISMATCH", f"signed grant {field} differs from the exact intent")
    if grant.get("binding_hash") != intent_hash(intent):
        raise ContractError("GRANT_BINDING_MISMATCH", "signed grant binding hash differs from the exact intent")
    if (not isinstance(grant["transaction"], Mapping)
            or any(type(grant["transaction"][k]) is not type(intent[k]) for k in INTENT_HASH_FIELDS)):
        raise ContractError("GRANT_BINDING_MISMATCH", "signed grant transaction field types differ from intent")
    # Role records must describe independent keys, not only different aliases.
    if (len({operator["key_id"], authority["key_id"], receipt["key_id"]}) != 3
            or len({b64u_decode(row["public_key"]) for row in (operator, authority, receipt)}) != 3):
        raise ContractError("KEY_ROLE_REUSE", "operator, authority and receipt keys must be distinct")
    grant_expiry = parse_time(grant["expires_at"]); lease_expiry = parse_time(grant["lease_expires_at"])
    if grant_expiry - grant_issued_at > timedelta(seconds=120):
        raise ContractError("GRANT_LIFETIME_INVALID", "verified Regtest grants may last at most 120 seconds")
    if not approval_issued_at <= grant_issued_at < approval_expiry:
        raise ContractError("OPERATOR_APPROVAL_EXPIRED", "operator approval must be valid when the grant is issued")
    if grant_issued_at > now or grant_expiry <= grant_issued_at or lease_expiry <= grant_expiry:
        raise ContractError("GRANT_TIME_INVALID", "grant and lease validity intervals are malformed")
    if approval_expiry < grant_expiry:
        raise ContractError("APPROVAL_DOES_NOT_COVER_GRANT", "operator approval must remain valid through grant expiry")
    if allow_expired:
        if approval_expiry < grant_expiry:
            raise ContractError("OPERATOR_APPROVAL_EXPIRED", "approval did not cover grant expiry")
    elif grant_expiry <= now or lease_expiry <= now:
        raise ContractError("GRANT_EXPIRED", "grant or lease is outside its validity interval")
    if expected_executor_id is not None and grant["single_executor_id"] != expected_executor_id:
        raise ContractError("EXECUTOR_ID_MISMATCH", "grant is bound to another single executor")
    if expected_fence is not None and grant["fence_token"] != expected_fence:
        raise ContractError("STALE_FENCE", "grant fence is stale")
    if expected_authority_domain_id is not None:
        if not fresh_profile or grant.get("authority_domain_id") != expected_authority_domain_id:
            raise ContractError("AUTHORITY_DOMAIN_MISMATCH", "signed execution grant belongs to another authority domain")
    return intent


def make_receipt(bundle: Mapping[str, Any], receipt_key: Ed25519PrivateKey, receipt_record: Mapping[str, Any], *, raw_tx: bytes, now: datetime) -> dict[str, Any]:
    grant = bundle["grant"]
    if receipt_record["key_id"] != grant["receipt_key_id"]:
        raise ContractError("RECEIPT_KEY_MISMATCH", "receipt key differs from grant")
    fields = {
        "profile": "thronos-regtest-signed-execution-receipt-v0.5.4.8",
        "receipt_id": f"receipt:{grant['grant_id']}:{__import__('hashlib').sha256(raw_tx).hexdigest()[:16]}",
        "grant_hash": grant["grant_hash"], "binding_hash": grant["binding_hash"],
        "authorization_ref": grant["transaction"]["authorization_ref"],
        "fence_token": grant["fence_token"], "signer_identity": grant["signer_identity"],
        "signer_key_id": grant["signer_key_id"], "receipt_key_id": receipt_record["key_id"],
        "network": "regtest", "unsigned_txid": grant["transaction"]["unsigned_txid"],
        "signed_txid": txid_from_raw(raw_tx), "raw_tx_sha256": __import__('hashlib').sha256(raw_tx).hexdigest(),
        "issued_at": iso(now), "event_state": "signed",
    }
    if fields["signed_txid"] != fields["unsigned_txid"]:
        raise ContractError("SIGNED_TXID_CHANGED", "signed witness transaction changed the bound txid")
    h = digest_object(DOMAINS["receipt"], fields)
    from .security import b64u
    return {**fields, "receipt_hash": h, "signature": b64u(receipt_key.sign(DOMAINS["receipt"] + h.encode("ascii")))}


def txid_from_raw(raw_tx: bytes) -> str:
    import hashlib
    # Strip the SegWit marker/flag and witness stacks for the txid.
    version = raw_tx[:4]
    if len(raw_tx) > 6 and raw_tx[4:6] == b"\x00\x01":
        offset = 6
        vin_count, n = read_varint(raw_tx, offset); offset += n
        inputs_start = offset
        for _ in range(vin_count):
            offset += 36
            script_len, n = read_varint(raw_tx, offset); offset += n + script_len + 4
        inputs = raw_tx[inputs_start:offset]
        outputs_start = offset
        vout_count, n = read_varint(raw_tx, offset); offset += n
        for _ in range(vout_count):
            offset += 8
            script_len, n = read_varint(raw_tx, offset); offset += n + script_len
        outputs = raw_tx[outputs_start:offset]
        witness_start = offset
        for _ in range(vin_count):
            count, n = read_varint(raw_tx, offset); offset += n
            for _ in range(count):
                size, n = read_varint(raw_tx, offset); offset += n + size
        locktime = raw_tx[offset:offset + 4]
        stripped = version + encode_varint(vin_count) + inputs + outputs + locktime
    else:
        stripped = raw_tx
    return hashlib.sha256(hashlib.sha256(stripped).digest()).digest()[::-1].hex()


def read_varint(data: bytes, offset: int) -> tuple[int, int]:
    if offset >= len(data):
        raise ContractError("TRANSACTION_TRUNCATED", "unexpected end of transaction")
    first = data[offset]
    if first < 0xfd:
        return first, 1
    size = {0xfd: 2, 0xfe: 4, 0xff: 8}[first]
    if offset + 1 + size > len(data):
        raise ContractError("TRANSACTION_TRUNCATED", "unexpected end of compact size")
    value = int.from_bytes(data[offset + 1:offset + 1 + size], "little")
    if value < {2: 0xfd, 4: 0x10000, 8: 0x100000000}[size]:
        raise ContractError("TRANSACTION_NONCANONICAL", "noncanonical compact size")
    return value, size + 1


def encode_varint(value: int) -> bytes:
    if value < 0xfd:
        return bytes([value])
    if value <= 0xffff:
        return b"\xfd" + value.to_bytes(2, "little")
    if value <= 0xffffffff:
        return b"\xfe" + value.to_bytes(4, "little")
    return b"\xff" + value.to_bytes(8, "little")


def verify_signed_receipt(receipt: Mapping[str, Any], registry: Mapping[str, Any], bundle: Mapping[str, Any], *, historical: bool = False) -> None:
    key_time = parse_time(receipt["issued_at"]) if historical else None
    key = key_for_role(registry, "receipt", key_time)
    fields = {k: v for k, v in receipt.items() if k not in {"receipt_hash", "signature"}}
    verify_object(key["public_key"], DOMAINS["receipt"], fields, receipt["receipt_hash"], receipt["signature"])
    if receipt["grant_hash"] != bundle["grant"]["grant_hash"] or receipt["signed_txid"] != bundle["intent"]["unsigned_txid"]:
        raise ContractError("RECEIPT_BINDING_MISMATCH", "receipt does not bind exact authorized transaction")
    if receipt.get("profile") != "thronos-regtest-signed-execution-receipt-v0.5.4.8" or receipt.get("network") != "regtest" or receipt.get("event_state") != "signed" or receipt.get("receipt_key_id") != key["key_id"]:
        raise ContractError("RECEIPT_SCOPE_INVALID", "receipt profile, network, state or key identity is invalid")


def make_settlement_event(bundle: Mapping[str, Any], receipt: Mapping[str, Any], authority_key: Ed25519PrivateKey,
                          authority_record: Mapping[str, Any], *, state: str, version: int, now: datetime,
                          txid: str | None = None, raw_tx_sha256: str | None = None,
                          block_hash: str | None = None, block_height: int | None = None,
                          confirmations: int = 0, tip_hash: str | None = None, tip_height: int | None = None) -> dict[str, Any]:
    if state not in {"broadcast", "confirmed", "reconciliation_required"}:
        raise ContractError("SETTLEMENT_STATE_INVALID", "unsupported settlement event state")
    grant = bundle["grant"]
    fields = {
        "profile": "thronos-regtest-settlement-event-v0.5.4.8", "event_id": f"{grant['grant_id']}:{state}:{version}",
        "event_state": state, "event_version": version, "network": "regtest",
        "authorization_ref": grant["transaction"]["authorization_ref"], "grant_hash": grant["grant_hash"],
        "binding_hash": grant["binding_hash"], "receipt_hash": receipt["receipt_hash"],
        "fence_token": grant["fence_token"], "reserve_domain": grant["reserve_domain"],
        "txid": txid or receipt["signed_txid"], "raw_tx_sha256": raw_tx_sha256 or receipt["raw_tx_sha256"],
        "block_hash": block_hash, "block_height": block_height, "confirmations": confirmations,
        "tip_hash": tip_hash, "tip_height": tip_height, "observed_at": iso(now),
        "authority_identity": authority_record["identity"], "authority_key_id": authority_record["key_id"],
    }
    if state == "confirmed":
        if confirmations < 6 or not block_hash or block_height is None or not tip_hash or tip_height is None:
            raise ContractError("SIX_CONFIRMATION_GATE", "confirmed event requires six confirmations and block/tip evidence")
        if block_height + confirmations - 1 != tip_height:
            raise ContractError("CONFIRMATION_EVIDENCE_INVALID", "block height, confirmations and tip height disagree")
    h = digest_object(DOMAINS["event"], fields)
    from .security import b64u
    return {**fields, "event_hash": h, "signature": b64u(authority_key.sign(DOMAINS["event"] + h.encode("ascii")))}


def verify_settlement_event(event: Mapping[str, Any], registry: Mapping[str, Any], *, historical: bool = False) -> None:
    key_time = parse_time(event["observed_at"]) if historical else None
    authority = key_for_role(registry, "authority", key_time)
    if event.get("profile") != "thronos-regtest-settlement-event-v0.5.4.8" or event.get("network") != "regtest":
        raise ContractError("SETTLEMENT_PROFILE_INVALID", "unsupported event profile or network")
    if event.get("authority_key_id") != authority["key_id"] or event.get("authority_identity") != authority["identity"]:
        raise ContractError("SETTLEMENT_AUTHORITY_MISMATCH", "settlement authority differs from pinned identity")
    if event.get("event_state") not in {"broadcast", "confirmed", "reconciliation_required"}:
        raise ContractError("SETTLEMENT_STATE_INVALID", "unsupported event state")
    if event.get("event_state") == "confirmed":
        if int(event.get("confirmations", 0)) < 6 or not event.get("block_hash") or not event.get("tip_hash"):
            raise ContractError("SIX_CONFIRMATION_GATE", "confirmed event requires six confirmations and block evidence")
        if int(event["block_height"]) + int(event["confirmations"]) - 1 != int(event["tip_height"]):
            raise ContractError("CONFIRMATION_EVIDENCE_INVALID", "confirmation count does not match block and tip heights")
    fields = {k: v for k, v in event.items() if k not in {"event_hash", "signature"}}
    verify_object(authority["public_key"], DOMAINS["event"], fields, event["event_hash"], event["signature"])
