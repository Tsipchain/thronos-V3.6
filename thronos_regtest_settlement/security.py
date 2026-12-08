"""Local-only cryptographic primitives for the v0.5.4.8 Regtest package.

This module deliberately has no environment-variable private-key loader.  Key
material is opened from an operator-selected encrypted PEM at the terminal.
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey


PROFILE = "thronos-regtest-integrated-settlement-v0.5.4.8"
NETWORK = "regtest"
SCHEMA_VERSION = 1
PRODUCTION_FINANCIAL_FLAGS = {
    "EARN_BTC_EXTERNAL_CASHOUT_ENABLED": "0",
    "EARN_BTC_AUTOMATIC_PAYOUT_ENABLED": "0",
    "BTC_DEPOSIT_DELIVERY_ENABLED": "0",
    "CREDIT_ENABLED": "0",
}
DOMAINS = {
    "intent": b"thronos/regtest-settlement-intent/v0.5.4.8\n",
    "approval": b"thronos/regtest-settlement-operator-approval/v0.5.4.8\n",
    "grant": b"thronos/regtest-settlement-authority-grant/v0.5.4.8\n",
    "receipt": b"thronos/regtest-settlement-execution-receipt/v0.5.4.8\n",
    "event": b"thronos/regtest-settlement-event/v0.5.4.8\n",
}
JOURNAL_CHECKPOINT_DOMAIN = b"thronos/regtest-settlement-journal-checkpoint/v0.5.4.8\n"


class ContractError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _normalize(value: Any) -> Any:
    if isinstance(value, str):
        return unicodedata.normalize("NFC", value)
    if isinstance(value, list):
        return [_normalize(item) for item in value]
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise ContractError("CANONICAL_JSON_INVALID", "object keys must be strings")
            normalized = unicodedata.normalize("NFC", key)
            if normalized in out:
                raise ContractError("CANONICAL_JSON_DUPLICATE", "duplicate key after Unicode normalization")
            out[normalized] = _normalize(item)
        return dict(sorted(out.items(), key=lambda pair: pair[0].encode("utf-8")))
    if isinstance(value, bool) or value is None or isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            raise ContractError("CANONICAL_JSON_INVALID", "only finite integer-valued numbers are permitted")
        return int(value)
    raise ContractError("CANONICAL_JSON_INVALID", f"unsupported value type: {type(value).__name__}")


def canonical_json(value: Any) -> bytes:
    return json.dumps(_normalize(value), ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def strict_json(data: str | bytes) -> Any:
    def object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key, value in pairs:
            normalized = unicodedata.normalize("NFC", key)
            if normalized in out:
                raise ContractError("JSON_DUPLICATE_KEY", "duplicate JSON object key")
            out[normalized] = value
        return out
    return json.loads(data, object_pairs_hook=object_pairs,
                      parse_constant=lambda value: (_ for _ in ()).throw(ContractError("JSON_NONFINITE", value)))


def digest_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def digest_object(domain: bytes, value: Mapping[str, Any]) -> str:
    return digest_bytes(domain + canonical_json(dict(value)))


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def b64u_decode(value: str) -> bytes:
    if not value or any(char not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-" for char in value):
        raise ContractError("BASE64URL_INVALID", "invalid unpadded base64url")
    try:
        return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except Exception as exc:
        raise ContractError("BASE64URL_INVALID", "invalid unpadded base64url") from exc


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_time(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("timezone required")
        return parsed.astimezone(timezone.utc)
    except Exception as exc:
        raise ContractError("TIME_INVALID", "timestamp must be ISO-8601 with timezone") from exc


def public_key_bytes(key: Ed25519PublicKey) -> bytes:
    return key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def load_encrypted_private_key(path: str | Path, passphrase: bytes) -> Ed25519PrivateKey:
    try:
        key = serialization.load_pem_private_key(Path(path).read_bytes(), password=passphrase)
    except Exception as exc:
        raise ContractError("PRIVATE_KEY_LOAD_FAILED", "encrypted local key could not be opened") from exc
    if not isinstance(key, Ed25519PrivateKey):
        raise ContractError("PRIVATE_KEY_TYPE_INVALID", "local key must be Ed25519")
    return key


def verify_signature(public_b64: str, message: bytes, signature_b64: str) -> None:
    raw = b64u_decode(public_b64)
    if len(raw) != 32:
        raise ContractError("PUBLIC_KEY_INVALID", "Ed25519 public key must be 32 bytes")
    try:
        Ed25519PublicKey.from_public_bytes(raw).verify(b64u_decode(signature_b64), message)
    except InvalidSignature as exc:
        raise ContractError("SIGNATURE_INVALID", "Ed25519 signature verification failed") from exc


def sign_object(key: Ed25519PrivateKey, domain: bytes, payload: Mapping[str, Any]) -> tuple[str, str]:
    value_hash = digest_object(domain, payload)
    signature = b64u(key.sign(domain + value_hash.encode("ascii")))
    return value_hash, signature


def verify_object(public_b64: str, domain: bytes, payload: Mapping[str, Any], value_hash: str, signature: str) -> None:
    expected = digest_object(domain, payload)
    if expected != value_hash:
        raise ContractError("SIGNED_HASH_MISMATCH", "signed object hash does not match canonical fields")
    verify_signature(public_b64, domain + expected.encode("ascii"), signature)
