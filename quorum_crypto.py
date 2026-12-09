"""Strict BLS12-381 adapter backed by Chia's maintained ``chia_rs`` bindings.

The AugSchemeMPL scheme augments each signed message with its public key,
which is the rogue-key-resistant variant for aggregate verification. This
module does not generate or persist validator private keys except in the
caller process; key custody belongs to an independently provisioned signer.
"""
from __future__ import annotations

import secrets
from typing import Dict, List, Optional, Tuple

try:
    from chia_rs import AugSchemeMPL, G1Element, G2Element, PrivateKey
    HAS_BLS = True
except Exception:  # no hash-only or length-only fallback is permitted
    AugSchemeMPL = G1Element = G2Element = PrivateKey = None
    HAS_BLS = False

try:
    import coincurve
    HAS_SCHNORR = hasattr(coincurve, "PublicKey")
except Exception:
    coincurve = None
    HAS_SCHNORR = False


class BLS:
    name = "BLS12-381-AUG-CHIA_RS"
    PUBLIC_KEY_BYTES = 48
    PRIVATE_KEY_BYTES = 32
    SIGNATURE_BYTES = 96

    @staticmethod
    def available() -> bool:
        return HAS_BLS

    @staticmethod
    def _hex_bytes(value: str, expected_len: int, code: str) -> bytes:
        if not isinstance(value, str) or len(value) != expected_len * 2:
            raise ValueError(code)
        try:
            result = bytes.fromhex(value)
        except ValueError as exc:
            raise ValueError(code) from exc
        if len(result) != expected_len:
            raise ValueError(code)
        return result

    @staticmethod
    def generate_key() -> Tuple[str, str]:
        if not HAS_BLS:
            raise RuntimeError("maintained chia_rs BLS implementation unavailable")
        secret = AugSchemeMPL.key_gen(secrets.token_bytes(32))
        return secret.to_bytes().hex(), secret.get_g1().to_bytes().hex()

    @staticmethod
    def public_key_from_private(sk_hex: str) -> str:
        if not HAS_BLS:
            raise RuntimeError("maintained chia_rs BLS implementation unavailable")
        raw = BLS._hex_bytes(sk_hex, BLS.PRIVATE_KEY_BYTES, "BLS_PRIVATE_KEY_ENCODING_INVALID")
        secret = PrivateKey.from_bytes(raw)
        return secret.get_g1().to_bytes().hex()

    @staticmethod
    def validate_public_key(pk_hex: str) -> bool:
        if not HAS_BLS:
            return False
        try:
            raw = BLS._hex_bytes(pk_hex, BLS.PUBLIC_KEY_BYTES, "BLS_PUBLIC_KEY_ENCODING_INVALID")
            G1Element.from_bytes(raw)  # library rejects invalid encodings/subgroups
            return True
        except Exception:
            return False

    @staticmethod
    def sign(message: bytes, sk_hex: str) -> str:
        if not HAS_BLS:
            raise RuntimeError("maintained chia_rs BLS implementation unavailable")
        if not isinstance(message, bytes) or not message:
            raise ValueError("BLS_MESSAGE_INVALID")
        raw = BLS._hex_bytes(sk_hex, BLS.PRIVATE_KEY_BYTES, "BLS_PRIVATE_KEY_ENCODING_INVALID")
        signature = AugSchemeMPL.sign(PrivateKey.from_bytes(raw), message)
        return signature.to_bytes().hex()

    @staticmethod
    def verify(message: bytes, pk_hex: str, sig_hex: str) -> bool:
        if not HAS_BLS or not isinstance(message, bytes) or not message:
            return False
        try:
            pk = G1Element.from_bytes(BLS._hex_bytes(pk_hex, BLS.PUBLIC_KEY_BYTES, "BLS_PUBLIC_KEY_ENCODING_INVALID"))
            sig = G2Element.from_bytes(BLS._hex_bytes(sig_hex, BLS.SIGNATURE_BYTES, "BLS_SIGNATURE_ENCODING_INVALID"))
            return bool(AugSchemeMPL.verify(pk, message, sig))
        except Exception:
            return False

    @staticmethod
    def aggregate_sigs(sig_hex_list: List[str]) -> str:
        if not HAS_BLS:
            raise RuntimeError("maintained chia_rs BLS implementation unavailable")
        if not sig_hex_list:
            raise ValueError("BLS_AGGREGATE_EMPTY")
        signatures = [G2Element.from_bytes(BLS._hex_bytes(value, BLS.SIGNATURE_BYTES, "BLS_SIGNATURE_ENCODING_INVALID")) for value in sig_hex_list]
        return AugSchemeMPL.aggregate(signatures).to_bytes().hex()

    @staticmethod
    def aggregate_verify(message: bytes, pk_hex_list: List[str], agg_sig_hex: str) -> bool:
        if not HAS_BLS or not isinstance(message, bytes) or not message or not pk_hex_list:
            return False
        if len(set(pk_hex_list)) != len(pk_hex_list):
            return False
        try:
            public_keys = [G1Element.from_bytes(BLS._hex_bytes(value, BLS.PUBLIC_KEY_BYTES, "BLS_PUBLIC_KEY_ENCODING_INVALID")) for value in pk_hex_list]
            signature = G2Element.from_bytes(BLS._hex_bytes(agg_sig_hex, BLS.SIGNATURE_BYTES, "BLS_SIGNATURE_ENCODING_INVALID"))
            return bool(AugSchemeMPL.aggregate_verify(public_keys, [message] * len(public_keys), signature))
        except Exception:
            return False


class SchnorrBIP340:
    """Independent single-signature verification only; no aggregate fallback."""
    name = "SCHNORR-BIP340"

    @staticmethod
    def available() -> bool:
        return HAS_SCHNORR and hasattr(coincurve, "PublicKeyXOnly")

    @staticmethod
    def verify(message: bytes, pk_hex: str, sig_hex: str) -> bool:
        if not SchnorrBIP340.available() or len(message) != 32:
            return False
        try:
            key = coincurve.PublicKeyXOnly(bytes.fromhex(pk_hex))
            return bool(key.verify(bytes.fromhex(sig_hex), message))
        except Exception:
            return False

    @staticmethod
    def aggregate_sigs(_sig_hex_list: List[str]) -> str:
        raise NotImplementedError("BIP-340 aggregation requires a separately reviewed MuSig2 protocol")


def verify_item(scheme: str, message: bytes, pk_hex: str, sig_hex: str) -> bool:
    scheme = (scheme or "BLS").upper()
    if scheme in {"BLS", "BLS12-381-AUG-CHIA_RS"}:
        return BLS.verify(message, pk_hex, sig_hex)
    if scheme in {"SCHNORR", "BIP340"}:
        return SchnorrBIP340.verify(message, pk_hex, sig_hex)
    return False


def aggregate(items: List[Dict], scheme: str, message: bytes) -> Optional[Dict]:
    """Validate every partial; malformed or invalid members reject the aggregate."""
    if (scheme or "BLS").upper() != "BLS" or not items:
        return None
    signers = [item.get("signer") for item in items]
    pubkeys = [item.get("pubkey", item.get("public_key")) for item in items]
    if any(not isinstance(value, str) or not value for value in signers + pubkeys):
        return None
    if len(set(signers)) != len(signers) or len(set(pubkeys)) != len(pubkeys):
        return None
    signatures = []
    for item, public_key in zip(items, pubkeys):
        signature = item.get("sig", item.get("signature"))
        if not isinstance(signature, str) or not BLS.verify(message, public_key, signature):
            return None
        signatures.append(signature)
    try:
        aggregate_signature = BLS.aggregate_sigs(signatures)
    except (ValueError, RuntimeError):
        return None
    if not BLS.aggregate_verify(message, pubkeys, aggregate_signature):
        return None
    return {"agg_sig": aggregate_signature, "signers": signers, "pubkeys": pubkeys,
            "scheme": "BLS12-381-AUG-CHIA_RS"}


def verify(pubkeys: List[str], message: bytes, agg_sig_hex: str, scheme: str) -> bool:
    if (scheme or "BLS").upper() in {"BLS", "BLS12-381-AUG-CHIA_RS"}:
        return BLS.aggregate_verify(message, pubkeys, agg_sig_hex)
    # No deterministic hash or length-only substitute is ever accepted.
    return False
