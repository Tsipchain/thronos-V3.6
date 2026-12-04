"""Pinned public-key registry and correspondence checks."""
from __future__ import annotations

import hashlib
import base64
import csv
import io
import zipfile
from datetime import datetime
from pathlib import PureWindowsPath
from pathlib import Path
from typing import Any, Mapping

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .security import ContractError, b64u, canonical_json, parse_time, public_key_bytes, strict_json

ROLES = {"authority", "operator", "receipt"}
PINNED_REGISTRY_SHA256 = "sha256:842f72c6ed0a2cddb45785a459383e6aba2be5a2730ac9881013616efe052fb4"
PINNED_MANIFEST_SHA256 = "sha256:1f335c6006e165543a202ecb338d0c49f46b47ecf4349385dd081b28964cb36e"
PINNED_ARCHIVE_SHA256 = "sha256:4978438be97cf1b03e5d35be95f4a1f69f607ab2e41e1160e5333f2235ecdb27"
ROLE_IDENTITIES = {
    "authority": ("thronos-regtest-authority-v0547", "Thronos Regtest Authority v0.5.4.7"),
    "operator": ("thronos-regtest-operator-v0547", "Thronos Regtest Operator v0.5.4.7"),
    "receipt": ("thronos-regtest-receipt-v0547", "Thronos Regtest Signer Receipt v0.5.4.7"),
}


def key_fingerprint(public_key_b64: str) -> str:
    from .security import b64u_decode
    raw = b64u_decode(public_key_b64)
    if len(raw) != 32:
        raise ContractError("PUBLIC_KEY_INVALID", "Ed25519 public key must be 32 bytes")
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def normalize_registry(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize a public-only v0547 manifest into the strict v0548 shape.

    The accepted form is intentionally explicit, preventing an ambiguous
    import from silently assigning a key to a different role.
    """
    if manifest.get("network") != "regtest" or manifest.get("schema_version") != 1:
        raise ContractError("REGISTRY_SCOPE_INVALID", "manifest must declare schema_version=1 and network=regtest")
    raw_keys = manifest.get("keys")
    if not isinstance(raw_keys, list) or len(raw_keys) != 3:
        raise ContractError("REGISTRY_KEYS_INCOMPLETE", "exactly three public key records are required")
    keys: list[dict[str, Any]] = []
    roles: set[str] = set()
    ids: set[str] = set()
    public_values: set[str] = set()
    for row in raw_keys:
        if not isinstance(row, Mapping):
            raise ContractError("REGISTRY_KEY_INVALID", "each public key must be an object")
        forbidden = {"private_key", "private_key_pem", "seed", "seed_b64", "passphrase", "encrypted_private_key", "secret"} & set(row)
        if forbidden:
            raise ContractError("PRIVATE_MATERIAL_FORBIDDEN", "public registry importer refuses private or encrypted key material")
        role = row.get("role")
        if role not in ROLES or role in roles:
            raise ContractError("REGISTRY_ROLE_INVALID", "authority, operator, and receipt roles must each occur once")
        record = {
            "role": role,
            "key_id": row.get("key_id"),
            "identity": row.get("identity"),
            "algorithm": row.get("algorithm"),
            "network": row.get("network", manifest["network"]),
            "public_key": row.get("public_key"),
            "fingerprint": row.get("fingerprint"),
            "not_before": row.get("not_before"),
            "not_after": row.get("not_after"),
            "status": row.get("status"),
        }
        if not all(isinstance(record[field], str) and record[field] for field in ("key_id", "identity", "public_key", "not_before", "not_after")):
            raise ContractError("REGISTRY_KEY_INVALID", "identity, id, public key and validity bounds are required")
        if record["algorithm"] != "Ed25519" or record["network"] != "regtest" or record["status"] != "active":
            raise ContractError("REGISTRY_KEY_SCOPE_INVALID", "key must be active Ed25519 scoped to Regtest")
        fingerprint = key_fingerprint(record["public_key"])
        if record["fingerprint"] != fingerprint:
            raise ContractError("REGISTRY_FINGERPRINT_MISMATCH", f"fingerprint mismatch for role {role}")
        if record["key_id"] in ids or record["public_key"] in public_values:
            raise ContractError("REGISTRY_KEY_REUSE", "key IDs and public keys must be distinct across roles")
        if parse_time(record["not_after"]) <= parse_time(record["not_before"]):
            raise ContractError("REGISTRY_VALIDITY_INVALID", "not_after must follow not_before")
        roles.add(role)
        ids.add(record["key_id"])
        public_values.add(record["public_key"])
        keys.append(record)
    if roles != ROLES:
        raise ContractError("REGISTRY_KEYS_INCOMPLETE", "all three trusted roles are required")
    keys.sort(key=lambda item: item["role"])
    return {
        "profile": "thronos-regtest-public-key-registry-v0.5.4.8",
        "schema_version": 1,
        "network": "regtest",
        "source_manifest_sha256": manifest.get("source_manifest_sha256"),
        "keys": keys,
    }


def import_public_registry_zip(zip_path: str | Path) -> dict[str, Any]:
    """Verify the v0547 SHA256 CSV manifest and import public keys only."""
    expected_names = {"authority.b64", "operator.b64", "receipt.b64", "registry-manifest.csv"}
    try:
        with zipfile.ZipFile(zip_path) as archive:
            infos = archive.infolist()
            names = [PureWindowsPath(info.filename).name for info in infos]
            if len(names) != 4 or set(names) != expected_names or len(set(names)) != 4:
                raise ContractError("REGISTRY_ARCHIVE_CONTENTS_INVALID", "registry ZIP must contain only three public .b64 files and registry-manifest.csv")
            by_name = {PureWindowsPath(info.filename).name: info for info in infos}
            for name, info in by_name.items():
                if info.file_size > 8192 or info.is_dir():
                    raise ContractError("REGISTRY_ARCHIVE_CONTENTS_INVALID", "registry archive contains an invalid entry")
                if name.endswith(".b64") and info.file_size > 128:
                    raise ContractError("REGISTRY_KEY_FILE_INVALID", "public Ed25519 key file exceeds size limit")
            manifest_bytes = archive.read(by_name["registry-manifest.csv"])
            rows = list(csv.DictReader(io.StringIO(manifest_bytes.decode("utf-8-sig"))))
            if len(rows) != 3 or set(rows[0]) != {"Algorithm", "Hash", "Path"}:
                raise ContractError("REGISTRY_MANIFEST_INVALID", "manifest must list three SHA256 paths")
            hashes: dict[str, str] = {}
            for row in rows:
                name = PureWindowsPath(row["Path"]).name
                if row["Algorithm"].upper() != "SHA256" or name not in {"authority.b64", "operator.b64", "receipt.b64"} or name in hashes:
                    raise ContractError("REGISTRY_MANIFEST_INVALID", "manifest paths or algorithms are invalid")
                hashes[name] = row["Hash"].lower()
            records = []
            for role in sorted(ROLES):
                name = role + ".b64"
                key_file = archive.read(by_name[name])
                if hashlib.sha256(key_file).hexdigest() != hashes.get(name):
                    raise ContractError("REGISTRY_SOURCE_HASH_MISMATCH", f"source SHA256 does not match manifest for {name}")
                encoded = key_file.decode("ascii").strip()
                try:
                    public = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
                except Exception as exc:
                    raise ContractError("PUBLIC_KEY_ENCODING_INVALID", f"public key encoding invalid for {name}") from exc
                if len(public) != 32 or base64.urlsafe_b64encode(public).decode("ascii").rstrip("=") != encoded:
                    raise ContractError("PUBLIC_KEY_ENCODING_INVALID", f"public key must be canonical Ed25519 base64url in {name}")
                key_id, identity = ROLE_IDENTITIES[role]
                public_b64 = base64.urlsafe_b64encode(public).decode("ascii").rstrip("=")
                records.append({"role": role, "key_id": key_id, "identity": identity,
                    "algorithm": "Ed25519", "network": "regtest", "public_key": public_b64,
                    "fingerprint": "sha256:" + hashlib.sha256(public).hexdigest(),
                    "not_before": "2026-12-04T00:00:00Z", "not_after": "2027-12-04T00:00:00Z", "status": "active"})
    except ContractError:
        raise
    except Exception as exc:
        raise ContractError("REGISTRY_ARCHIVE_INVALID", "public registry ZIP could not be verified") from exc
    return {"profile": "thronos-regtest-public-key-registry-v0.5.4.8", "schema_version": 1,
            "network": "regtest", "source_manifest_sha256": "sha256:" + hashlib.sha256(manifest_bytes).hexdigest(),
            "source_archive_sha256": "sha256:" + hashlib.sha256(Path(zip_path).read_bytes()).hexdigest(),
            "keys": sorted(records, key=lambda row: row["role"])}


def load_pinned_registry(registry_path: str | Path, pin_path: str | Path) -> dict[str, Any]:
    registry_bytes = Path(registry_path).read_bytes()
    pin = strict_json(Path(pin_path).read_bytes())
    actual = "sha256:" + hashlib.sha256(canonical_json(strict_json(registry_bytes))).hexdigest()
    if pin.get("registry_sha256") != actual or actual != PINNED_REGISTRY_SHA256:
        raise ContractError("REGISTRY_PIN_MISMATCH", "registry differs from the installed trusted pin")
    registry = strict_json(registry_bytes)
    if registry.get("profile") != "thronos-regtest-public-key-registry-v0.5.4.8" or registry.get("network") != "regtest":
        raise ContractError("REGISTRY_SCOPE_INVALID", "unsupported registry profile")
    if (registry.get("source_manifest_sha256") != PINNED_MANIFEST_SHA256
            or registry.get("source_archive_sha256") != PINNED_ARCHIVE_SHA256
            or pin.get("source_manifest_sha256") != PINNED_MANIFEST_SHA256
            or pin.get("source_archive_sha256") != PINNED_ARCHIVE_SHA256):
        raise ContractError("REGISTRY_SOURCE_PIN_MISMATCH", "registry source files differ from package-pinned v0547 evidence")
    roles = {row.get("role") for row in registry.get("keys", [])}
    if roles != ROLES or len(registry.get("keys", [])) != 3:
        raise ContractError("REGISTRY_KEYS_INCOMPLETE", "registry must contain exactly the three pinned roles")
    for row in registry["keys"]:
        if row.get("fingerprint") != key_fingerprint(row.get("public_key", "")):
            raise ContractError("REGISTRY_FINGERPRINT_MISMATCH", "registry key fingerprint mismatch")
    return registry


def key_for_role(registry: Mapping[str, Any], role: str, now: datetime | None = None) -> dict[str, Any]:
    rows = [row for row in registry.get("keys", []) if row.get("role") == role]
    if len(rows) != 1:
        raise ContractError("REGISTRY_ROLE_MISSING", f"no unique trusted {role} key")
    row = dict(rows[0])
    instant = now or datetime.now().astimezone()
    if row.get("status") != "active" or parse_time(row["not_before"]) > instant or parse_time(row["not_after"]) <= instant:
        raise ContractError("REGISTRY_KEY_NOT_ACTIVE", f"trusted {role} key is expired or revoked")
    return row


def assert_private_matches(private_key: Ed25519PrivateKey, trusted_record: Mapping[str, Any]) -> None:
    actual = b64u(public_key_bytes(private_key.public_key()))
    if actual != trusted_record.get("public_key") or key_fingerprint(actual) != trusted_record.get("fingerprint"):
        raise ContractError("PRIVATE_PUBLIC_KEY_MISMATCH", f"local private key does not correspond to pinned {trusted_record.get('role')} identity")
