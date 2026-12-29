"""Private, one-shot signer for Pythia's Earn service-account proof.

The encrypted Pythia key is decrypted only in process. This module returns the
public key and compact signature for the exact, expiring Earn challenge; it
never returns or persists plaintext key material.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Mapping


_SECP256K1_ORDER = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
_ADDRESS_RE = re.compile(r"^THR[0-9A-F]{40}$")


class PythiaEarnSignerError(RuntimeError):
    """Stable, non-secret error code for a failed Pythia service proof."""


def sign_service_account_challenge(
    *,
    wallet_path: str | os.PathLike[str],
    expected_wallet_address: str,
    challenge: Mapping[str, object],
    key_secret: str,
) -> tuple[str, str]:
    """Return (compressed public key hex, compact r||s signature hex).

    The stored key must derive to the explicitly configured Earn service
    wallet address and match the public key recorded at Pythia key creation.
    The existing funded treasury address is never inferred or changed here.
    """
    expected = str(expected_wallet_address or "").strip().upper()
    if not _ADDRESS_RE.fullmatch(expected):
        raise PythiaEarnSignerError("invalid_pythia_service_wallet_address")
    if len(str(key_secret or "")) < 32:
        raise PythiaEarnSignerError("pythia_key_encryption_secret_unavailable")

    path = Path(wallet_path)
    if path.is_symlink() or not path.is_file():
        raise PythiaEarnSignerError("pythia_signer_wallet_record_unavailable")
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise PythiaEarnSignerError("pythia_signer_wallet_record_unavailable") from None
    if not isinstance(record, dict):
        raise PythiaEarnSignerError("pythia_signer_wallet_record_invalid")

    envelope = record.get("evm_private_key_encrypted")
    if not isinstance(envelope, dict) or (
        envelope.get("v") != 1
        or envelope.get("alg") != "aes256gcm"
        or envelope.get("kdf") != "pbkdf2-sha256-250k"
    ):
        raise PythiaEarnSignerError("pythia_signer_key_envelope_invalid")
    try:
        salt = bytes.fromhex(str(envelope["salt"]))
        iv = bytes.fromhex(str(envelope["iv"]))
        ciphertext = bytes.fromhex(str(envelope["ct"]))
    except (KeyError, TypeError, ValueError):
        raise PythiaEarnSignerError("pythia_signer_key_envelope_invalid") from None
    if len(salt) != 16 or len(iv) != 12 or not ciphertext or len(ciphertext) > 128:
        raise PythiaEarnSignerError("pythia_signer_key_envelope_invalid")

    try:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec, utils
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        from wallet_v1_address_derivation import derive_thronos_address
    except ImportError:
        raise PythiaEarnSignerError("pythia_signer_crypto_unavailable") from None

    try:
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(), length=32, salt=salt, iterations=250_000,
        )
        aes_key = kdf.derive(str(key_secret).encode("utf-8"))
        plaintext = bytearray(AESGCM(aes_key).decrypt(iv, ciphertext, None))
    except Exception:
        raise PythiaEarnSignerError("pythia_signer_key_decryption_failed") from None

    try:
        if len(plaintext) != 32:
            raise PythiaEarnSignerError("pythia_signer_key_invalid")
        private_scalar = int.from_bytes(plaintext, "big")
        if not 1 <= private_scalar < _SECP256K1_ORDER:
            raise PythiaEarnSignerError("pythia_signer_key_invalid")

        private_key = ec.derive_private_key(private_scalar, ec.SECP256K1())
        public_key = private_key.public_key().public_bytes(
            Encoding.X962, PublicFormat.CompressedPoint,
        ).hex()
        derived_address = derive_thronos_address(public_key).upper()
        if derived_address != expected:
            raise PythiaEarnSignerError("pythia_signer_address_mismatch")
        stored_public_key = str(record.get("evm_public_key") or "").strip().lower()
        if stored_public_key != public_key:
            raise PythiaEarnSignerError("pythia_signer_public_key_mismatch")

        required = ("action", "challenge_id", "expires_at", "nonce", "wallet_address")
        if not isinstance(challenge, Mapping) or any(
            not isinstance(challenge.get(name), str) or not challenge.get(name)
            for name in required
        ):
            raise PythiaEarnSignerError("invalid_pythia_service_challenge")
        if challenge["action"] != "earn_pythia_service_account_enroll":
            raise PythiaEarnSignerError("invalid_pythia_service_challenge")
        if str(challenge["wallet_address"]).strip().upper() != expected:
            raise PythiaEarnSignerError("pythia_signer_challenge_address_mismatch")

        payload = {
            "action": challenge["action"],
            "challenge_id": challenge["challenge_id"],
            "expires_at": challenge["expires_at"],
            "nonce": challenge["nonce"],
            "wallet_address": expected,
        }
        message = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        digest = hashlib.sha256(message).digest()
        der_signature = private_key.sign(
            digest, ec.ECDSA(utils.Prehashed(hashes.SHA256())),
        )
        r, s = utils.decode_dss_signature(der_signature)
        if s > _SECP256K1_ORDER // 2:
            s = _SECP256K1_ORDER - s
        compact_signature = r.to_bytes(32, "big").hex() + s.to_bytes(32, "big").hex()
        return public_key, compact_signature
    finally:
        for index in range(len(plaintext)):
            plaintext[index] = 0
