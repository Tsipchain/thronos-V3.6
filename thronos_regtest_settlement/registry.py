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
V0549_AUTHORITY_FINGERPRINT = "sha256:67d60ed91cf8f74d5cc563454dcfd738db9911aec3b56718ccce43db63ba96ec"
V0550_OPERATOR_FINGERPRINT = "sha256:a8b2b21997a085b4149d17db8f467a9eee9c45eb7d0f1a98c04119afcae6478a"
V0550_RECEIPT_FINGERPRINT = "sha256:2220387edc8457e92546a5b526b75161be9ed6d8f16d8fae70fa1dcf13027ec6"
V0547_ROLE_FINGERPRINTS = {
    "operator": "sha256:0c1a896e0f1fe387b13c070ad4204f25d392625952fd29f23f796f926f10b941",
    "receipt": "sha256:2220387edc8457e92546a5b526b75161be9ed6d8f16d8fae70fa1dcf13027ec6",
}
ROLE_IDENTITIES_V0549 = {
    "authority": ("thronos-regtest-authority-v0549", "Thronos Regtest Authority v0.5.4.9"),
    "operator": ROLE_IDENTITIES["operator"],
    "receipt": ROLE_IDENTITIES["receipt"],
}
ROLE_IDENTITIES_V0550 = {
    "authority": ROLE_IDENTITIES_V0549["authority"],
    "operator": ("thronos-regtest-operator-v0550", "Thronos Regtest Operator v0.5.5.0"),
    "receipt": ROLE_IDENTITIES["receipt"],
}
PINNED_V0549_REGISTRY_SHA256 = "sha256:8b3d6f4d5e67dfb5b4a32e5fbb2831498359d9df1547facb74cff48a5225f992"
PINNED_V0549_MANIFEST_SHA256 = "sha256:71edf7334116542fe0beefed37dd4f8d1cc31772e0b1cd313dabb82b44faa4d4"
PINNED_V0549_ARCHIVE_SHA256 = "sha256:4611076f2abae7107ab5c2239741ca4dd782d7f55587c9c08f593a257d5ecb9b"
PINNED_V0550_REGISTRY_SHA256 = "sha256:da09c45e69f7126441103512a2753a59b21583dc3e142faa03af5da5f74fe874"
PINNED_V0550_MANIFEST_SHA256 = "sha256:0f99b3fbbd2e970d2e88e88bdf9dcbfa21a168101ef5516d26cae20698a1bfe6"
PINNED_V0550_ARCHIVE_SHA256 = "sha256:849297294208b33c8da925ff3b738ee557f5bebe19da6427e7a5fca9c42d07fd"


def registry_release(registry: Mapping[str, Any]) -> str:
    profile = registry.get("profile")
    if profile == "thronos-regtest-public-key-registry-v0.5.4.8":
        return "v0547"
    if profile == "thronos-regtest-public-key-registry-v0.5.4.9":
        return "v0549"
    if profile == "thronos-regtest-public-key-registry-v0.5.5.0":
        return "v0550"
    raise ContractError("REGISTRY_SCOPE_INVALID", "unsupported registry profile")


def assert_registry_role_pins(registry: Mapping[str, Any], release: str) -> None:
    rows = registry.get("keys", [])
    by_role = {row.get("role"): row for row in rows if isinstance(row, Mapping)}
    if len(rows) != 3 or set(by_role) != ROLES:
        raise ContractError("REGISTRY_KEYS_INCOMPLETE", "registry must contain exactly the authority, operator and receipt roles")
    expected = {"v0547": ROLE_IDENTITIES, "v0549": ROLE_IDENTITIES_V0549, "v0550": ROLE_IDENTITIES_V0550}.get(release)
    if expected is None:
        raise ContractError("REGISTRY_RELEASE_UNSUPPORTED", "registry release is not supported")
    for role, (key_id, identity) in expected.items():
        row = by_role[role]
        if row.get("key_id") != key_id or row.get("identity") != identity:
            raise ContractError("REGISTRY_IDENTITY_PIN_MISMATCH", f"{release} {role} key ID or identity differs from the release pin")
        if row.get("algorithm") != "Ed25519" or row.get("network") != "regtest" or row.get("status") != "active":
            raise ContractError("REGISTRY_KEY_SCOPE_INVALID", f"{release} {role} key is not active Ed25519 Regtest")
        if row.get("fingerprint") != key_fingerprint(row.get("public_key", "")):
            raise ContractError("REGISTRY_FINGERPRINT_MISMATCH", f"{release} {role} public-key fingerprint is invalid")
    if release == "v0549":
        if by_role["authority"].get("fingerprint") != V0549_AUTHORITY_FINGERPRINT:
            raise ContractError("AUTHORITY_ROTATION_FINGERPRINT_MISMATCH", "new Authority key differs from the out-of-band v0549 fingerprint")
        for role, fingerprint in V0547_ROLE_FINGERPRINTS.items():
            if by_role[role].get("fingerprint") != fingerprint:
                raise ContractError("PRESERVED_ROLE_IDENTITY_MISMATCH", f"v0549 must preserve the v0547 {role} public key")
    if release == "v0550":
        if by_role["authority"].get("fingerprint") != V0549_AUTHORITY_FINGERPRINT:
            raise ContractError("AUTHORITY_PRESERVATION_MISMATCH", "v0550 must preserve the verified v0549 Authority public key")
        if by_role["operator"].get("fingerprint") != V0550_OPERATOR_FINGERPRINT:
            raise ContractError("OPERATOR_ROTATION_FINGERPRINT_MISMATCH", "v0550 Operator differs from the supplied out-of-band fingerprint")
        if by_role["receipt"].get("fingerprint") != V0550_RECEIPT_FINGERPRINT:
            raise ContractError("PRESERVED_RECEIPT_IDENTITY_MISMATCH", "v0550 must preserve the verified Receipt public key")


def key_fingerprint(public_key_b64: str) -> str:
    from .security import b64u_decode
    raw = b64u_decode(public_key_b64)
    if len(raw) != 32:
        raise ContractError("PUBLIC_KEY_INVALID", "Ed25519 public key must be 32 bytes")
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def normalize_registry(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize a public-only role manifest into the strict registry shape.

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


def import_public_registry_zip(zip_path: str | Path, *, release: str = "v0547") -> dict[str, Any]:
    """Verify a public-only three-key ZIP and normalize it for a pinned release."""
    if release not in {"v0547", "v0549", "v0550"}:
        raise ContractError("REGISTRY_RELEASE_UNSUPPORTED", "only pinned v0547/v0549 history and v0550 current release are supported")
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
                identities = {"v0547": ROLE_IDENTITIES, "v0549": ROLE_IDENTITIES_V0549, "v0550": ROLE_IDENTITIES_V0550}[release]
                key_id, identity = identities[role]
                public_b64 = base64.urlsafe_b64encode(public).decode("ascii").rstrip("=")
                if release == "v0550":
                    validity = {"authority": ("2026-12-04T00:00:00Z", "2027-12-04T00:00:00Z"),
                                "operator": ("2026-12-05T00:00:00Z", "2027-12-05T00:00:00Z"),
                                "receipt": ("2026-12-04T00:00:00Z", "2027-12-04T00:00:00Z")}[role]
                else:
                    validity = ("2026-12-04T00:00:00Z", "2027-12-04T00:00:00Z")
                records.append({"role": role, "key_id": key_id, "identity": identity,
                    "algorithm": "Ed25519", "network": "regtest", "public_key": public_b64,
                    "fingerprint": "sha256:" + hashlib.sha256(public).hexdigest(),
                    "not_before": validity[0], "not_after": validity[1], "status": "active"})
    except ContractError:
        raise
    except Exception as exc:
        raise ContractError("REGISTRY_ARCHIVE_INVALID", "public registry ZIP could not be verified") from exc
    profile_version = {"v0547": "0.5.4.8", "v0549": "0.5.4.9", "v0550": "0.5.5.0"}[release]
    registry = {"profile": f"thronos-regtest-public-key-registry-v{profile_version}", "schema_version": 1,
                "network": "regtest", "source_manifest_sha256": "sha256:" + hashlib.sha256(manifest_bytes).hexdigest(),
                "source_archive_sha256": "sha256:" + hashlib.sha256(Path(zip_path).read_bytes()).hexdigest(),
                "keys": sorted(records, key=lambda row: row["role"])}
    assert_registry_role_pins(registry, release)
    return registry


def load_pinned_registry(registry_path: str | Path, pin_path: str | Path) -> dict[str, Any]:
    registry_bytes = Path(registry_path).read_bytes()
    pin = strict_json(Path(pin_path).read_bytes())
    registry = strict_json(registry_bytes)
    release = registry_release(registry)
    if release == "v0547":
        pinned_registry, pinned_manifest, pinned_archive = PINNED_REGISTRY_SHA256, PINNED_MANIFEST_SHA256, PINNED_ARCHIVE_SHA256
        expected_profile = "thronos-regtest-registry-pin-v0.5.4.8"
    elif release == "v0549":
        pinned_registry, pinned_manifest, pinned_archive = PINNED_V0549_REGISTRY_SHA256, PINNED_V0549_MANIFEST_SHA256, PINNED_V0549_ARCHIVE_SHA256
        expected_profile = "thronos-regtest-registry-pin-v0.5.4.9"
        if not all((pinned_registry, pinned_manifest, pinned_archive)):
            raise ContractError("REGISTRY_RELEASE_NOT_PINNED", "v0549 release hashes have not been pinned from the verified public archive")
    else:
        pinned_registry, pinned_manifest, pinned_archive = PINNED_V0550_REGISTRY_SHA256, PINNED_V0550_MANIFEST_SHA256, PINNED_V0550_ARCHIVE_SHA256
        expected_profile = "thronos-regtest-registry-pin-v0.5.5.0"
        if not all((pinned_registry, pinned_manifest, pinned_archive)) or "TO_BE_GENERATED" in pinned_registry:
            raise ContractError("REGISTRY_RELEASE_NOT_PINNED", "v0550 registry hash must be generated from the verified public archive")
    actual = "sha256:" + hashlib.sha256(canonical_json(registry)).hexdigest()
    if pin.get("profile") != expected_profile or pin.get("registry_sha256") != actual or actual != pinned_registry:
        raise ContractError("REGISTRY_PIN_MISMATCH", "registry differs from the installed trusted pin")
    expected_registry_profile = {"v0547": "thronos-regtest-public-key-registry-v0.5.4.8", "v0549": "thronos-regtest-public-key-registry-v0.5.4.9", "v0550": "thronos-regtest-public-key-registry-v0.5.5.0"}[release]
    if registry.get("profile") != expected_registry_profile or registry.get("network") != "regtest":
        raise ContractError("REGISTRY_SCOPE_INVALID", "unsupported registry profile")
    if release == "v0547" and (registry.get("source_manifest_sha256") != PINNED_MANIFEST_SHA256
            or registry.get("source_archive_sha256") != PINNED_ARCHIVE_SHA256
            or pin.get("source_manifest_sha256") != PINNED_MANIFEST_SHA256
            or pin.get("source_archive_sha256") != PINNED_ARCHIVE_SHA256):
        raise ContractError("REGISTRY_SOURCE_PIN_MISMATCH", "registry source files differ from package-pinned v0547 evidence")
    if release in {"v0549", "v0550"} and (registry.get("source_manifest_sha256") != pinned_manifest
                               or registry.get("source_archive_sha256") != pinned_archive
                               or pin.get("source_manifest_sha256") != pinned_manifest
                               or pin.get("source_archive_sha256") != pinned_archive):
        raise ContractError("REGISTRY_SOURCE_PIN_MISMATCH", f"registry source files differ from package-pinned {release} evidence")
    assert_registry_role_pins(registry, release)
    return registry


def load_current_pinned_registry(registry_path: str | Path, pin_path: str | Path) -> dict[str, Any]:
    registry = load_pinned_registry(registry_path, pin_path)
    if registry_release(registry) != "v0550":
        raise ContractError("REGISTRY_DOWNGRADE_REJECTED", "only the v0550 registry is current for active execution")
    return registry


def load_historical_pinned_registry(registry_path: str | Path, pin_path: str | Path) -> dict[str, Any]:
    """Load an immutable, package-pinned registry for historical signature audits."""
    registry = load_pinned_registry(registry_path, pin_path)
    if registry_release(registry) not in {"v0547", "v0549"}:
        raise ContractError("HISTORICAL_REGISTRY_SCOPE_INVALID", "audit history requires a pinned v0547 or v0549 registry")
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
