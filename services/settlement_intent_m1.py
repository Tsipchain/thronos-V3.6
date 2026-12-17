"""Read-only, authenticated M1 settlement intent proposals.

This module verifies public-key-signed observer snapshots and runs a fixed
policy. It cannot reserve funds, access Bitcoin RPC, read wallet files, sign,
broadcast, or change a ledger. Proposals are immutable records in the existing
BTC observer database; they are not approvals or execution grants.
"""
from __future__ import annotations

from dataclasses import dataclass
import base64
import binascii
import hashlib
import json
import re
from typing import Any, Mapping, Protocol, Sequence

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from services.btc_observer import BtcObserverError, BtcObserverStore

EVIDENCE_SCHEMA = "thronos/settlement-evidence/v0.5.6.0-m1"
TRUST_REGISTRY_SCHEMA = "thronos/m1-evidence-key-registry/v1"
TRUST_REGISTRY_DOMAIN = b"thronos/m1-evidence-key-registry/v1\n"
CIRCUIT_BREAKER_SCHEMA = "thronos/m1-circuit-breaker/v1"
CIRCUIT_BREAKER_DOMAIN = b"thronos/m1-circuit-breaker/v1\n"
INTENT_DOMAIN = b"thronos/settlement-intent/v0.5.6.0-m1\n"
PROPOSAL_DOMAIN = b"thronos/settlement-intent-proposal/v0.5.6.0-m1\n"
ZERO_DIGEST = "0" * 64
_HEX = re.compile(r"^[0-9a-f]+$")
_ID = re.compile(r"^[a-z0-9][a-z0-9._:-]{1,95}$")


class M1Error(ValueError):
    """Stable fail-closed M1 contract error."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _canonical(value: Any) -> bytes:
    try:
        return json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
            allow_nan=False,
        ).encode("ascii")
    except (TypeError, ValueError, UnicodeEncodeError) as exc:
        raise M1Error("CANONICAL_JSON_INVALID") from exc


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _require_id(value: object, code: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise M1Error(code)
    return value


def _require_int(value: object, code: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise M1Error(code)
    return value


def _require_hash(value: object, code: str) -> str:
    if not isinstance(value, str) or len(value) != 64 or not _HEX.fullmatch(value):
        raise M1Error(code)
    return value


def _require_script(value: object, code: str) -> str:
    if (not isinstance(value, str) or not value or len(value) > 20_000
            or len(value) % 2 or not _HEX.fullmatch(value)):
        raise M1Error(code)
    return value


@dataclass(frozen=True)
class EvidenceKey:
    source_id: str
    key_id: str
    independence_domain: str
    public_key_b64: str
    fingerprint: str
    network: str
    service_ids: tuple[str, ...]
    not_before: int
    not_after: int
    status: str = "active"

    def __post_init__(self) -> None:
        _require_id(self.source_id, "EVIDENCE_SOURCE_ID_INVALID")
        _require_id(self.key_id, "EVIDENCE_KEY_ID_INVALID")
        _require_id(self.independence_domain, "EVIDENCE_INDEPENDENCE_DOMAIN_INVALID")
        if self.network != "regtest" or not self.service_ids:
            raise M1Error("EVIDENCE_KEY_SCOPE_INVALID")
        _require_int(self.not_before, "EVIDENCE_KEY_VALIDITY_INVALID")
        _require_int(self.not_after, "EVIDENCE_KEY_VALIDITY_INVALID")
        if self.status not in {"active", "revoked", "retired"} or self.not_after <= self.not_before:
            raise M1Error("EVIDENCE_KEY_VALIDITY_INVALID")
        try:
            public = base64.b64decode(self.public_key_b64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise M1Error("EVIDENCE_PUBLIC_KEY_INVALID") from exc
        if len(public) != 32 or self.fingerprint != _sha256(public):
            raise M1Error("EVIDENCE_PUBLIC_KEY_FINGERPRINT_MISMATCH")
        if len(set(self.service_ids)) != len(self.service_ids):
            raise M1Error("EVIDENCE_KEY_SCOPE_INVALID")
        for service_id in self.service_ids:
            _require_id(service_id, "EVIDENCE_SERVICE_ID_INVALID")


@dataclass(frozen=True)
class GovernanceKey:
    key_id: str
    independence_domain: str
    public_key_b64: str
    fingerprint: str
    status: str = "active"

    def __post_init__(self) -> None:
        _require_id(self.key_id, "GOVERNANCE_KEY_ID_INVALID")
        _require_id(self.independence_domain, "GOVERNANCE_KEY_DOMAIN_INVALID")
        if self.status not in {"active", "revoked", "retired"}:
            raise M1Error("GOVERNANCE_KEY_STATUS_INVALID")
        try:
            public = base64.b64decode(self.public_key_b64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise M1Error("GOVERNANCE_KEY_ENCODING_INVALID") from exc
        if len(public) != 32 or _sha256(public) != self.fingerprint:
            raise M1Error("GOVERNANCE_KEY_FINGERPRINT_MISMATCH")


class EvidenceTrustRegistry:
    """Public-only source pins, rooted in an independently pinned Ed25519 key."""

    def __init__(self, keys: Sequence[EvidenceKey], *, governance_keys: Sequence[GovernanceKey] = (), revision: int = 0,
                 manifest_digest: str = "", root_fingerprint: str = "",
                 not_before: int = 0, expires_at: int = 0, previous_digest: str = ZERO_DIGEST,
                 authenticated: bool = False):
        if len(keys) < 2:
            raise M1Error("EVIDENCE_TRUST_REGISTRY_INCOMPLETE")
        by_source: dict[str, EvidenceKey] = {}
        key_ids: set[str] = set()
        fingerprints: set[str] = set()
        for key in keys:
            if key.source_id in by_source or key.key_id in key_ids or key.fingerprint in fingerprints:
                raise M1Error("EVIDENCE_TRUST_KEY_REUSE")
            by_source[key.source_id] = key
            key_ids.add(key.key_id)
            fingerprints.add(key.fingerprint)
        self._by_source = by_source
        governance_by_id: dict[str, GovernanceKey] = {}
        fingerprints = {key.fingerprint for key in keys}
        for key in governance_keys:
            if key.key_id in governance_by_id or key.fingerprint in fingerprints:
                raise M1Error("GOVERNANCE_KEY_REUSE")
            governance_by_id[key.key_id] = key
            fingerprints.add(key.fingerprint)
        self._governance_by_id = governance_by_id
        self.revision = revision
        self.manifest_digest = manifest_digest
        self.root_fingerprint = root_fingerprint
        self.not_before = not_before
        self.expires_at = expires_at
        self.previous_digest = previous_digest
        self.authenticated = authenticated
        self._signed_manifest_bytes: bytes | None = None

    def export_signed_manifest(self) -> dict[str, Any]:
        import json
        if not self.authenticated or self._signed_manifest_bytes is None:
            raise M1Error("EVIDENCE_TRUST_SIGNED_MANIFEST_REQUIRED")
        if _sha256(self._signed_manifest_bytes) != self.manifest_digest:
            raise M1Error("EVIDENCE_TRUST_MANIFEST_DIGEST_MISMATCH")
        return json.loads(self._signed_manifest_bytes)

    @classmethod
    def from_signed_manifest(cls, manifest: Mapping[str, Any], *,
                             root_public_key_b64: str, pinned_root_fingerprint: str,
                             now: int, minimum_revision: int = 1,
                             expected_previous_digest: str | None = None) -> "EvidenceTrustRegistry":
        """Verify a registry with an out-of-band root fingerprint and high-water.

        The manifest signer is provisioned separately from Pythia and observer
        keys. Callers must store ``revision`` and ``manifest_digest`` at the
        independent witness, then supply those values as the next-call floors.
        """
        if not isinstance(manifest, Mapping):
            raise M1Error("EVIDENCE_TRUST_MANIFEST_INVALID")
        import json
        manifest_bytes = _canonical(dict(manifest))
        manifest = json.loads(manifest_bytes)
        required = {"schema", "revision", "not_before", "expires_at", "previous_digest", "keys", "governance_keys", "signature_b64"}
        if set(manifest) != required or manifest.get("schema") != TRUST_REGISTRY_SCHEMA:
            raise M1Error("EVIDENCE_TRUST_MANIFEST_INVALID")
        revision = _require_int(manifest.get("revision"), "EVIDENCE_TRUST_REVISION_INVALID", minimum=1)
        not_before = _require_int(manifest.get("not_before"), "EVIDENCE_TRUST_TIME_INVALID", minimum=1)
        expires_at = _require_int(manifest.get("expires_at"), "EVIDENCE_TRUST_TIME_INVALID", minimum=1)
        if revision < minimum_revision or expires_at <= now or now < not_before or expires_at <= not_before or expires_at - not_before > 90 * 86400:
            raise M1Error("EVIDENCE_TRUST_MANIFEST_STALE_OR_DOWNGRADED")
        previous_digest = _require_hash(manifest.get("previous_digest"), "EVIDENCE_TRUST_PREVIOUS_DIGEST_INVALID")
        if expected_previous_digest is not None and previous_digest != expected_previous_digest:
            raise M1Error("EVIDENCE_TRUST_REGISTRY_CHAIN_MISMATCH")
        if revision > 1 and expected_previous_digest is None:
            raise M1Error("EVIDENCE_TRUST_REGISTRY_HIGH_WATER_REQUIRED")
        if revision == 1 and previous_digest != ZERO_DIGEST:
            raise M1Error("EVIDENCE_TRUST_REGISTRY_CHAIN_MISMATCH")
        try:
            root_public = base64.b64decode(root_public_key_b64, validate=True)
            signature = base64.b64decode(str(manifest.get("signature_b64", "")), validate=True)
        except (binascii.Error, ValueError) as exc:
            raise M1Error("EVIDENCE_TRUST_ROOT_ENCODING_INVALID") from exc
        actual_fingerprint = _sha256(root_public)
        pinned = pinned_root_fingerprint.removeprefix("sha256:").lower()
        if len(root_public) != 32 or actual_fingerprint != pinned:
            raise M1Error("EVIDENCE_TRUST_ROOT_PIN_MISMATCH")
        body = {key: value for key, value in manifest.items() if key != "signature_b64"}
        try:
            Ed25519PublicKey.from_public_bytes(root_public).verify(signature, TRUST_REGISTRY_DOMAIN + _canonical(body))
        except (InvalidSignature, ValueError) as exc:
            raise M1Error("EVIDENCE_TRUST_MANIFEST_SIGNATURE_INVALID") from exc
        if not isinstance(manifest.get("keys"), list):
            raise M1Error("EVIDENCE_TRUST_MANIFEST_INVALID")
        keys = []
        try:
            for item in manifest["keys"]:
                keys.append(EvidenceKey(
                    source_id=item["source_id"], key_id=item["key_id"],
                    independence_domain=item["independence_domain"],
                    public_key_b64=item["public_key_b64"], fingerprint=item["fingerprint"],
                    network=item["network"], service_ids=tuple(item["service_ids"]),
                    not_before=item["not_before"], not_after=item["not_after"],
                    status=item.get("status", "active"),
                ))
        except (KeyError, TypeError) as exc:
            raise M1Error("EVIDENCE_TRUST_MANIFEST_INVALID") from exc
        digest = _sha256(_canonical(dict(manifest)))
        if not isinstance(manifest.get("governance_keys"), list):
            raise M1Error("EVIDENCE_TRUST_MANIFEST_INVALID")
        governance_keys = []
        try:
            for item in manifest["governance_keys"]:
                governance_keys.append(GovernanceKey(
                    key_id=item["key_id"], independence_domain=item["independence_domain"],
                    public_key_b64=item["public_key_b64"], fingerprint=item["fingerprint"],
                    status=item.get("status", "active"),
                ))
        except (KeyError, TypeError) as exc:
            raise M1Error("EVIDENCE_TRUST_MANIFEST_INVALID") from exc
        if len(governance_keys) < 2:
            raise M1Error("GOVERNANCE_TRUST_REGISTRY_INCOMPLETE")
        digest = _sha256(_canonical(dict(manifest)))
        registry = cls(keys, governance_keys=governance_keys, revision=revision, manifest_digest=digest,
                       root_fingerprint=actual_fingerprint, not_before=not_before, previous_digest=previous_digest,
                       expires_at=expires_at, authenticated=True)
        if _sha256(manifest_bytes) != digest:
            raise M1Error("EVIDENCE_TRUST_MANIFEST_DIGEST_MISMATCH")
        registry._signed_manifest_bytes = manifest_bytes
        return registry

    def verify_circuit_breaker(self, state: "CircuitBreakerState", *, now: int) -> str:
        if (state.expires_at <= now or now < state.changed_at
                or state.expires_at - state.changed_at > 300):
            raise M1Error("CIRCUIT_BREAKER_STALE")
        minimum = 2 if state.state == "closed" else 1
        if len(state.signatures) < minimum:
            raise M1Error("CIRCUIT_BREAKER_APPROVALS_INSUFFICIENT")
        signer_ids: set[str] = set()
        domains: set[str] = set()
        for item in state.signatures:
            if set(item) != {"key_id", "signature_b64"} or item["key_id"] in signer_ids:
                raise M1Error("CIRCUIT_BREAKER_SIGNER_INVALID")
            signer = self._governance_by_id.get(item["key_id"])
            if signer is None or signer.status != "active" or signer.independence_domain in domains:
                raise M1Error("CIRCUIT_BREAKER_SIGNER_REVOKED_OR_CONFLICTING")
            try:
                public = base64.b64decode(signer.public_key_b64, validate=True)
                signature = base64.b64decode(item["signature_b64"], validate=True)
                Ed25519PublicKey.from_public_bytes(public).verify(signature, state.signing_bytes())
            except (InvalidSignature, ValueError, binascii.Error) as exc:
                raise M1Error("CIRCUIT_BREAKER_SIGNATURE_INVALID") from exc
            signer_ids.add(item["key_id"])
            domains.add(signer.independence_domain)
        return state.digest

    def require_current(self, *, now: int) -> None:
        if not self.authenticated or not self.manifest_digest or not self.root_fingerprint:
            raise M1Error("EVIDENCE_TRUST_REGISTRY_UNAUTHENTICATED")
        if now < self.not_before or now >= self.expires_at:
            raise M1Error("EVIDENCE_TRUST_MANIFEST_STALE_OR_DOWNGRADED")

    def verify(self, envelope: "SignedEvidenceEnvelope", *, now: int, service_id: str) -> EvidenceKey:
        key = self._by_source.get(envelope.source_id)
        if key is None or envelope.key_id != key.key_id:
            raise M1Error("EVIDENCE_SOURCE_NOT_PINNED")
        if (key.status != "active" or key.network != envelope.network
                or service_id not in key.service_ids):
            raise M1Error("EVIDENCE_SOURCE_SCOPE_REJECTED")
        if now < key.not_before or now >= key.not_after:
            raise M1Error("EVIDENCE_SOURCE_KEY_EXPIRED")
        if (envelope.observed_at < key.not_before or envelope.observed_at >= key.not_after
                or envelope.expires_at > key.not_after):
            raise M1Error("EVIDENCE_SIGNATURE_TIME_OUTSIDE_KEY_VALIDITY")
        try:
            public = base64.b64decode(key.public_key_b64, validate=True)
            signature = base64.b64decode(envelope.signature_b64, validate=True)
            Ed25519PublicKey.from_public_bytes(public).verify(signature, envelope.signing_bytes())
        except (InvalidSignature, ValueError, binascii.Error) as exc:
            raise M1Error("EVIDENCE_SIGNATURE_INVALID") from exc
        return key


@dataclass(frozen=True)
class SignedEvidenceEnvelope:
    source_id: str
    key_id: str
    network: str
    service_id: str
    sequence: int
    previous_digest: str
    observed_at: int
    expires_at: int
    payload_json: str
    signature_b64: str
    schema: str = EVIDENCE_SCHEMA

    @classmethod
    def create(cls, *, source_id: str, key_id: str, network: str,
               service_id: str, sequence: int, previous_digest: str,
               observed_at: int, expires_at: int, payload: Mapping[str, Any],
               signature_b64: str) -> "SignedEvidenceEnvelope":
        return cls(
            source_id=source_id, key_id=key_id, network=network,
            service_id=service_id, sequence=sequence,
            previous_digest=previous_digest, observed_at=observed_at,
            expires_at=expires_at, payload_json=_canonical(dict(payload)).decode("ascii"),
            signature_b64=signature_b64,
        )

    def __post_init__(self) -> None:
        _require_id(self.source_id, "EVIDENCE_SOURCE_ID_INVALID")
        _require_id(self.key_id, "EVIDENCE_KEY_ID_INVALID")
        _require_id(self.service_id, "EVIDENCE_SERVICE_ID_INVALID")
        if self.schema != EVIDENCE_SCHEMA or self.network != "regtest":
            raise M1Error("EVIDENCE_SCHEMA_OR_NETWORK_INVALID")
        _require_int(self.sequence, "EVIDENCE_SEQUENCE_INVALID", minimum=1)
        _require_hash(self.previous_digest, "EVIDENCE_PREVIOUS_DIGEST_INVALID")
        _require_int(self.observed_at, "EVIDENCE_TIME_INVALID", minimum=1)
        _require_int(self.expires_at, "EVIDENCE_TIME_INVALID", minimum=1)
        if self.expires_at <= self.observed_at:
            raise M1Error("EVIDENCE_EXPIRY_INVALID")
        try:
            decoded = json.loads(self.payload_json)
        except (json.JSONDecodeError, TypeError) as exc:
            raise M1Error("EVIDENCE_PAYLOAD_INVALID") from exc
        if not isinstance(decoded, dict) or _canonical(decoded).decode("ascii") != self.payload_json:
            raise M1Error("EVIDENCE_PAYLOAD_NOT_CANONICAL")
        try:
            signature = base64.b64decode(self.signature_b64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise M1Error("EVIDENCE_SIGNATURE_ENCODING_INVALID") from exc
        if len(signature) != 64:
            raise M1Error("EVIDENCE_SIGNATURE_ENCODING_INVALID")

    @property
    def payload(self) -> dict[str, Any]:
        return json.loads(self.payload_json)

    def signing_body(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "source_id": self.source_id,
            "key_id": self.key_id,
            "network": self.network,
            "service_id": self.service_id,
            "sequence": self.sequence,
            "previous_digest": self.previous_digest,
            "observed_at": self.observed_at,
            "expires_at": self.expires_at,
            "payload": self.payload,
        }

    def signing_bytes(self) -> bytes:
        return _canonical(self.signing_body())

    def as_dict(self) -> dict[str, Any]:
        return {**self.signing_body(), "signature_b64": self.signature_b64}

    @property
    def digest(self) -> str:
        return _sha256(_canonical({**self.signing_body(), "signature_b64": self.signature_b64}))


@dataclass(frozen=True)
class SettlementIntentCandidate:
    service_id: str
    network: str
    reserve_domain: str
    accounting_domain: str
    input_txid: str
    input_vout: int
    input_amount_sats: int
    payout_sats: int
    change_sats: int
    fee_sats: int
    max_fee_sats: int
    destination_script_hex: str
    change_script_hex: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "service_id": self.service_id,
            "network": self.network,
            "reserve_domain": self.reserve_domain,
            "accounting_domain": self.accounting_domain,
            "input_outpoint": {"txid": self.input_txid, "vout": self.input_vout},
            "input_amount_sats": self.input_amount_sats,
            "payout_sats": self.payout_sats,
            "change_sats": self.change_sats,
            "fee_sats": self.fee_sats,
            "max_fee_sats": self.max_fee_sats,
            "destination_script_hex": self.destination_script_hex,
            "change_script_hex": self.change_script_hex,
        }


@dataclass(frozen=True)
class ServiceSettlementPolicy:
    policy_id: str
    version: str
    service_id: str
    network: str
    reserve_domain: str
    accounting_domain: str
    destination_script_allowlist: tuple[str, ...]
    change_script_allowlist: tuple[str, ...]
    trusted_bootstrap_tip_height: int
    trusted_bootstrap_tip_hash: str
    min_confirmations: int = 6
    min_independent_sources: int = 2
    max_evidence_age_seconds: int = 60
    max_evidence_ttl_seconds: int = 120
    max_payout_sats: int = 1_000_000
    max_fee_sats: int = 2_000
    min_reserve_after_sats: int = 0

    def __post_init__(self) -> None:
        _require_id(self.policy_id, "POLICY_ID_INVALID")
        _require_id(self.version, "POLICY_VERSION_INVALID")
        _require_id(self.service_id, "POLICY_SERVICE_ID_INVALID")
        _require_id(self.reserve_domain, "POLICY_RESERVE_DOMAIN_INVALID")
        _require_id(self.accounting_domain, "POLICY_ACCOUNTING_DOMAIN_INVALID")
        if self.network != "regtest" or self.reserve_domain == self.accounting_domain:
            raise M1Error("POLICY_DOMAIN_SEPARATION_INVALID")
        if not self.destination_script_allowlist or not self.change_script_allowlist:
            raise M1Error("POLICY_SCRIPT_ALLOWLIST_EMPTY")
        for script in self.destination_script_allowlist:
            _require_script(script, "POLICY_DESTINATION_SCRIPT_INVALID")
        for script in self.change_script_allowlist:
            _require_script(script, "POLICY_CHANGE_SCRIPT_INVALID")
        _require_hash(self.trusted_bootstrap_tip_hash, "POLICY_BOOTSTRAP_TIP_INVALID")
        _require_int(self.trusted_bootstrap_tip_height, "POLICY_BOOTSTRAP_TIP_INVALID")
        for value in (self.min_confirmations, self.min_independent_sources,
                      self.max_evidence_age_seconds, self.max_evidence_ttl_seconds,
                      self.max_payout_sats, self.max_fee_sats, self.min_reserve_after_sats):
            _require_int(value, "POLICY_LIMIT_INVALID")
        if self.min_confirmations < 1 or self.min_independent_sources < 2:
            raise M1Error("POLICY_SOURCE_THRESHOLD_INVALID")
        if not 1 <= self.max_evidence_age_seconds <= 600:
            raise M1Error("POLICY_EVIDENCE_AGE_INVALID")
        if not 1 <= self.max_evidence_ttl_seconds <= 600:
            raise M1Error("POLICY_EVIDENCE_TTL_INVALID")
        for amount in (self.max_payout_sats, self.max_fee_sats, self.min_reserve_after_sats):
            _require_int(amount, "POLICY_AMOUNT_INVALID")


@dataclass(frozen=True)
class CircuitBreakerState:
    state: str
    version: int
    changed_at: int
    expires_at: int
    previous_digest: str
    reason: str = ""
    signatures: tuple[Mapping[str, str], ...] = ()

    def __post_init__(self) -> None:
        _require_int(self.version, "CIRCUIT_BREAKER_STATE_INVALID", minimum=1)
        _require_int(self.changed_at, "CIRCUIT_BREAKER_STATE_INVALID", minimum=1)
        _require_int(self.expires_at, "CIRCUIT_BREAKER_STATE_INVALID", minimum=1)
        _require_hash(self.previous_digest, "CIRCUIT_BREAKER_STATE_INVALID")
        if self.state not in {"closed", "open"}:
            raise M1Error("CIRCUIT_BREAKER_STATE_INVALID")
        if not isinstance(self.reason, str) or len(self.reason.encode("utf-8")) > 256:
            raise M1Error("CIRCUIT_BREAKER_STATE_INVALID")

    def body(self) -> dict[str, Any]:
        return {"domain": "thronos/m1/circuit-breaker/v1", "state": self.state,
                "version": self.version, "changed_at": self.changed_at,
                "expires_at": self.expires_at, "previous_digest": self.previous_digest,
                "reason": self.reason}

    def signing_bytes(self) -> bytes:
        return _canonical(self.body())

    @property
    def digest(self) -> str:
        return _sha256(self.signing_bytes())

    def as_record(self) -> dict[str, Any]:
        return {**self.body(), "signatures": [dict(item) for item in self.signatures]}


@dataclass(frozen=True)
class SettlementIntentProposal:
    proposal_hash: str
    intent_hash: str
    evidence_bundle_hash: str
    payload_json: str
    created_at: int

    @property
    def payload(self) -> dict[str, Any]:
        return json.loads(self.payload_json)


class ReadOnlyEvidenceSource(Protocol):
    source_id: str

    def read_latest(self, *, service_id: str, after_sequence: int) -> SignedEvidenceEnvelope:
        """Read one signed snapshot. Implementations must not expose writes."""
        ...


@dataclass(frozen=True)
class WitnessCheckpoint:
    sequence: int
    evidence_digest: str
    tip_height: int
    tip_hash: str
    proposal_hash: str


class EvidenceCheckpointWitness(Protocol):
    """Adapter to the separately administered, monotonic v0550 witness.

    Implementations must authenticate the endpoint (mTLS plus pinned identity),
    durably preserve high-water state, and provide atomic batch CAS. This API
    carries evidence checkpoints only; it cannot grant execution authority.
    """

    def source_ids(self) -> Sequence[str]:
        ...

    def read_checkpoint(self, source_id: str) -> WitnessCheckpoint | None:
        ...

    def compare_and_advance_batch(
        self, expected: Mapping[str, WitnessCheckpoint | None],
        target: Mapping[str, WitnessCheckpoint], *, proposal_hash: str,
    ) -> bool:
        """Atomically advance all target checkpoints, idempotent for exact retry."""
        ...

    def read_m1_registry_state(self) -> Mapping[str, Any] | None: ...

    def compare_and_set_m1_signed_registry(
        self, expected: Mapping[str, Any] | None,
        target: Mapping[str, Any], *,
        signed_manifest: Mapping[str, Any],
    ) -> bool: ...

    def read_m1_circuit_breaker(self) -> Mapping[str, Any] | None: ...

    def compare_and_set_m1_signed_circuit_breaker(
        self, expected: Mapping[str, Any] | None,
        target: Mapping[str, Any], *,
        signed_manifest: Mapping[str, Any],
    ) -> bool: ...


class SettlementIntentMonitor:
    def __init__(self, *, policy: ServiceSettlementPolicy,
                 trust_registry: EvidenceTrustRegistry,
                 store: BtcObserverStore,
                 witness: EvidenceCheckpointWitness):
        self.policy = policy
        self.trust_registry = trust_registry
        self.store = store
        self.witness = witness

    def propose_from_sources(self, candidate: SettlementIntentCandidate,
                             sources: Sequence[ReadOnlyEvidenceSource], *,
                             circuit_breaker: CircuitBreakerState,
                             now: int) -> SettlementIntentProposal:
        if len(sources) < self.policy.min_independent_sources:
            raise M1Error("EVIDENCE_SOURCE_THRESHOLD_NOT_MET")
        envelopes: list[SignedEvidenceEnvelope] = []
        seen: set[str] = set()
        for source in sources:
            source_id = _require_id(source.source_id, "EVIDENCE_SOURCE_ID_INVALID")
            if source_id in seen:
                raise M1Error("EVIDENCE_SOURCE_DUPLICATE")
            seen.add(source_id)
            cursor = self.store.m1_evidence_cursor(source_id)
            after_sequence = int(cursor["sequence"]) if cursor else 0
            try:
                envelope = source.read_latest(service_id=candidate.service_id,
                                              after_sequence=after_sequence)
            except Exception as exc:
                # Do not log/include exception text; RPC clients may include URLs or auth metadata.
                raise M1Error("EVIDENCE_SOURCE_UNAVAILABLE") from exc
            if envelope.source_id != source_id:
                raise M1Error("EVIDENCE_SOURCE_IDENTITY_MISMATCH")
            envelopes.append(envelope)
        return self.propose(candidate, envelopes, circuit_breaker=circuit_breaker, now=now)

    def propose(self, candidate: SettlementIntentCandidate,
                envelopes: Sequence[SignedEvidenceEnvelope], *,
                circuit_breaker: CircuitBreakerState,
                now: int) -> SettlementIntentProposal:
        self._synchronize_witness()
        _require_int(now, "CLOCK_INVALID", minimum=1)
        self.trust_registry.require_current(now=now)
        breaker_digest = self.trust_registry.verify_circuit_breaker(circuit_breaker, now=now)
        self._synchronize_control_state(circuit_breaker, breaker_digest)
        if circuit_breaker.state != "closed":
            raise M1Error("CIRCUIT_BREAKER_OPEN")
        self._validate_candidate(candidate)
        if len(envelopes) < self.policy.min_independent_sources:
            raise M1Error("EVIDENCE_SOURCE_THRESHOLD_NOT_MET")

        keys: list[EvidenceKey] = []
        source_ids: set[str] = set()
        payloads: list[dict[str, Any]] = []
        advances: list[dict[str, Any]] = []
        envelope_digests: list[tuple[str, str]] = []
        for envelope in envelopes:
            if envelope.source_id in source_ids:
                raise M1Error("EVIDENCE_SOURCE_DUPLICATE")
            source_ids.add(envelope.source_id)
            if envelope.service_id != self.policy.service_id or envelope.network != self.policy.network:
                raise M1Error("EVIDENCE_ENVELOPE_SCOPE_MISMATCH")
            if envelope.expires_at <= now or now - envelope.observed_at > self.policy.max_evidence_age_seconds:
                raise M1Error("EVIDENCE_STALE")
            if envelope.observed_at > now + 5:
                raise M1Error("EVIDENCE_FROM_FUTURE")
            if envelope.expires_at - envelope.observed_at > self.policy.max_evidence_ttl_seconds:
                raise M1Error("EVIDENCE_TTL_TOO_LONG")
            key = self.trust_registry.verify(envelope, now=now, service_id=self.policy.service_id)
            keys.append(key)
            payload = envelope.payload
            self._validate_snapshot_shape(payload)
            payloads.append(payload)
            cursor = self.store.m1_evidence_cursor(envelope.source_id)
            advances.append(self._cursor_advance(envelope, payload, cursor))
            envelope_digests.append((envelope.source_id, envelope.digest))

        if (len({key.fingerprint for key in keys}) != len(keys)
                or len({key.independence_domain for key in keys}) != len(keys)):
            raise M1Error("EVIDENCE_SOURCES_NOT_INDEPENDENT")
        canonical_snapshots = {_canonical(payload) for payload in payloads}
        if len(canonical_snapshots) != 1:
            raise M1Error("EVIDENCE_SOURCE_DISAGREEMENT")
        snapshot = payloads[0]
        self._validate_snapshot(candidate, snapshot)

        evidence_bundle_hash = _sha256(_canonical(sorted(envelope_digests)))
        intent = candidate.as_dict()
        intent_hash = _sha256(INTENT_DOMAIN + _canonical(intent))
        proposal_payload = {
            "schema": "thronos/settlement-intent-proposal/v0.5.6.0-m1",
            "proposal_state": "proposed_only",
            "intent_hash": intent_hash,
            "policy_id": self.policy.policy_id,
            "policy_version": self.policy.version,
            "service_id": self.policy.service_id,
            "network": self.policy.network,
            "reserve_domain": self.policy.reserve_domain,
            "accounting_domain": self.policy.accounting_domain,
            "evidence_bundle_hash": evidence_bundle_hash,
            "trust_registry_revision": self.trust_registry.revision,
            "trust_registry_digest": self.trust_registry.manifest_digest,
            "trust_root_fingerprint": self.trust_registry.root_fingerprint,
            "circuit_breaker_version": circuit_breaker.version,
            "circuit_breaker_digest": breaker_digest,
            "evidence_sources": sorted(source_ids),
            "tip_height": snapshot["chain"]["tip_height"],
            "tip_hash": snapshot["chain"]["tip_hash"],
            "source_checkpoints": [self._checkpoint_record(item) for item in advances],
            "created_at": now,
            "intent": intent,
            "authorization_grant": None,
            "reservation": None,
            "execution": None,
        }
        payload_json = _canonical(proposal_payload).decode("ascii")
        proposal_hash = _sha256(PROPOSAL_DOMAIN + payload_json.encode("ascii"))
        record = {
            "proposal_hash": proposal_hash,
            "intent_hash": intent_hash,
            "evidence_bundle_hash": evidence_bundle_hash,
            "payload_json": payload_json,
            "created_at": now,
        }
        self._persist_proposal(
            advances, record, envelopes, circuit_breaker,
        )
        return SettlementIntentProposal(
            proposal_hash=proposal_hash,
            intent_hash=intent_hash,
            evidence_bundle_hash=evidence_bundle_hash,
            payload_json=payload_json,
            created_at=now,
        )


    def _persist_proposal(self, advances, record, envelopes, circuit_breaker):
        proposal_hash = record['proposal_hash']
        try:
            self.store.commit_m1_settlement_proposal(advances, record)
        except BtcObserverError as exc:
            if str(exc) == "m1_evidence_cursor_cas_conflict":
                raise M1Error("EVIDENCE_CONCURRENT_REPLAY_OR_ROLLBACK") from exc
            raise M1Error("EVIDENCE_DURABLE_COMMIT_FAILED") from exc
        expected = {
            item["source_id"]: self._witness_checkpoint_from_expected(item)
            for item in advances
        }
        target = {
            item["source_id"]: self._witness_checkpoint_from_target(item, proposal_hash)
            for item in advances
        }
        try:
            acknowledged = self.witness.compare_and_advance_batch(
                expected, target, proposal_hash=proposal_hash,
            )
            if not acknowledged:
                raise M1Error("EVIDENCE_WITNESS_CAS_REJECTED")
        except M1Error:
            raise
        except Exception as exc:
            # Local proposal/cursors are durable. A retry first reconciles this
            # exact pending proposal with the witness; it never becomes a grant.
            raise M1Error("EVIDENCE_WITNESS_UNAVAILABLE") from exc
    @staticmethod
    def _checkpoint_record(advance: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "source_id": advance["source_id"],
            "expected_sequence": advance["expected_sequence"],
            "expected_digest": advance["expected_digest"],
            "expected_proposal_hash": advance["expected_proposal_hash"],
            "sequence": advance["sequence"],
            "evidence_digest": advance["evidence_digest"],
            "tip_height": advance["tip_height"],
            "tip_hash": advance["tip_hash"],
            "anchor_height": advance["anchor_height"],
            "anchor_hash": advance["anchor_hash"],
            "observed_at": advance["observed_at"],
        }

    @staticmethod
    def _witness_checkpoint_from_expected(
        advance: Mapping[str, Any],
    ) -> WitnessCheckpoint | None:
        if advance["expected_sequence"] is None:
            return None
        return WitnessCheckpoint(
            sequence=int(advance["expected_sequence"]),
            evidence_digest=str(advance["expected_digest"]),
            tip_height=int(advance["anchor_height"]),
            tip_hash=str(advance["anchor_hash"]),
            proposal_hash=str(advance["expected_proposal_hash"]),
        )

    @staticmethod
    def _witness_checkpoint_from_target(
        advance: Mapping[str, Any], proposal_hash: str,
    ) -> WitnessCheckpoint:
        return WitnessCheckpoint(
            sequence=int(advance["sequence"]),
            evidence_digest=str(advance["evidence_digest"]),
            tip_height=int(advance["tip_height"]),
            tip_hash=str(advance["tip_hash"]),
            proposal_hash=proposal_hash,
        )

    @staticmethod
    def _checkpoint_matches(actual: WitnessCheckpoint | None,
                            expected: WitnessCheckpoint | None) -> bool:
        if actual is None or expected is None:
            return actual is None and expected is None
        return (actual.sequence == expected.sequence
                and actual.evidence_digest == expected.evidence_digest
                and actual.tip_height == expected.tip_height
                and actual.tip_hash == expected.tip_hash
                and actual.proposal_hash == expected.proposal_hash)

    def _synchronize_witness(self) -> None:
        """Reject local/external rollback; finish an interrupted exact CAS."""
        try:
            local_rows = {row["source_id"]: row for row in self.store.all_m1_evidence_cursors()}
            external_ids = set(self.witness.source_ids())
            source_ids = set(local_rows) | external_ids
            latest = self.store.latest_m1_settlement_proposal()
            latest_payload = json.loads(latest["payload_json"]) if latest else {}
            pending_records = {
                item["source_id"]: item
                for item in latest_payload.get("source_checkpoints", [])
            }
            recover_expected: dict[str, WitnessCheckpoint | None] = {}
            recover_target: dict[str, WitnessCheckpoint] = {}
            for source_id in source_ids:
                local = local_rows.get(source_id)
                external = self.witness.read_checkpoint(source_id)
                if local is None:
                    if external is not None:
                        raise M1Error("EVIDENCE_WITNESS_ROLLBACK_OR_CONFLICT")
                    continue
                local_checkpoint = WitnessCheckpoint(
                    sequence=int(local["sequence"]),
                    evidence_digest=str(local["evidence_digest"]),
                    tip_height=int(local["tip_height"]),
                    tip_hash=str(local["tip_hash"]),
                    proposal_hash=str(local["proposal_hash"]),
                )
                if self._checkpoint_matches(external, local_checkpoint):
                    continue
                pending = pending_records.get(source_id)
                if pending is None or (int(pending["sequence"]) != local_checkpoint.sequence
                        or str(pending["evidence_digest"]) != local_checkpoint.evidence_digest
                        or int(pending["tip_height"]) != local_checkpoint.tip_height
                        or str(pending["tip_hash"]) != local_checkpoint.tip_hash):
                    raise M1Error("EVIDENCE_WITNESS_ROLLBACK_OR_CONFLICT")
                expected = self._witness_checkpoint_from_expected(pending)
                target = self._witness_checkpoint_from_target(
                    pending, str(latest["proposal_hash"]),
                )
                if external is not None and external.proposal_hash == target.proposal_hash:
                    if self._checkpoint_matches(external, target):
                        continue
                if not self._checkpoint_matches(external, expected):
                    raise M1Error("EVIDENCE_WITNESS_ROLLBACK_OR_CONFLICT")
                recover_expected[source_id] = expected
                recover_target[source_id] = target
            if recover_target:
                if not self.witness.compare_and_advance_batch(
                        recover_expected, recover_target,
                        proposal_hash=str(latest["proposal_hash"])):
                    raise M1Error("EVIDENCE_WITNESS_RECOVERY_REJECTED")
        except M1Error:
            raise
        except Exception as exc:
            raise M1Error("EVIDENCE_WITNESS_UNAVAILABLE") from exc

    def _synchronize_control_state(self, breaker: CircuitBreakerState,
                                   breaker_digest: str) -> None:
        """Pin registry and signed breaker high-water in separate M1 witness tables."""
        try:
            target_registry = {
                "version": self.trust_registry.revision,
                "digest": self.trust_registry.manifest_digest,
                "payload": {"root_fingerprint": self.trust_registry.root_fingerprint,
                            "previous_digest": self.trust_registry.previous_digest},
            }
            signed_manifest = self.trust_registry.export_signed_manifest()

            signed_registry_writer = getattr(
                self.witness,
                "compare_and_set_m1_signed_registry",
                None,
            )

            if not callable(signed_registry_writer):
                raise M1Error("EVIDENCE_SIGNED_REGISTRY_WITNESS_REQUIRED")

            signed_breaker_writer = getattr(
                self.witness,
                "compare_and_set_m1_signed_circuit_breaker",
                None,
            )

            if not callable(signed_breaker_writer):
                raise M1Error(
                    "CIRCUIT_BREAKER_SIGNED_WITNESS_REQUIRED"
                )

            registry_remote = self.witness.read_m1_registry_state()
            registry_normalized = self._normalize_control_remote("evidence_registry", registry_remote)
            self._synchronize_one_control(
                "evidence_registry", target_registry, registry_normalized,
                lambda expected: signed_registry_writer(
                    registry_remote if expected is None else self._registry_remote_from_normalized(expected),
                    self._registry_remote_from_normalized(target_registry),
                    signed_manifest=signed_manifest),
                rollback_code="EVIDENCE_TRUST_REGISTRY_ROLLBACK_OR_CONFLICT",
            )

            target_breaker = {
                "version": breaker.version,
                "digest": breaker_digest,
                "payload": breaker.as_record(),
            }
            breaker_remote = self.witness.read_m1_circuit_breaker()
            breaker_normalized = self._normalize_control_remote("circuit_breaker", breaker_remote)
            self._synchronize_one_control(
                "circuit_breaker", target_breaker, breaker_normalized,
                lambda expected: signed_breaker_writer(
                    breaker_remote if expected is None else dict(expected),
                    target_breaker,
                    signed_manifest=signed_manifest),
                rollback_code="CIRCUIT_BREAKER_ROLLBACK_OR_CONFLICT",
            )
        except M1Error:
            raise
        except BtcObserverError as exc:
            raise M1Error("EVIDENCE_CONTROL_HIGH_WATER_CONFLICT") from exc
        except Exception as exc:
            raise M1Error("EVIDENCE_WITNESS_UNAVAILABLE") from exc

    @staticmethod
    def _normalize_control_remote(control_id: str, remote: Mapping[str, Any] | None) -> dict[str, Any] | None:
        if remote is None:
            return None
        if control_id == "evidence_registry":
            try:
                return {"version": int(remote["revision"]), "digest": str(remote["digest"]),
                        "payload": {"root_fingerprint": str(remote["root_fingerprint"]),
                                    "previous_digest": str(remote["previous_digest"])} }
            except (KeyError, TypeError, ValueError) as exc:
                raise M1Error("EVIDENCE_TRUST_REGISTRY_WITNESS_INVALID") from exc
        if set(remote) != {"version", "digest", "payload"} or not isinstance(remote.get("payload"), Mapping):
            raise M1Error("CIRCUIT_BREAKER_WITNESS_INVALID")
        return {"version": int(remote["version"]), "digest": str(remote["digest"]),
                "payload": dict(remote["payload"])}

    @staticmethod
    def _registry_remote_from_normalized(value: Mapping[str, Any]) -> dict[str, Any]:
        return {"revision": int(value["version"]), "digest": str(value["digest"]),
                "root_fingerprint": str(value["payload"]["root_fingerprint"]),
                "previous_digest": str(value["payload"]["previous_digest"])}

    def _synchronize_one_control(self, control_id: str, target: Mapping[str, Any],
                                 remote: Mapping[str, Any] | None, write_witness,
                                 *, rollback_code: str) -> None:
        target = {"version": int(target["version"]), "digest": str(target["digest"]),
                  "payload": dict(target["payload"])}
        local_record = self.store.m1_control_state(control_id)
        local = None if local_record is None else {
            "version": int(local_record["version"]), "digest": str(local_record["digest"]),
            "payload": dict(local_record["payload"]),
        }
        parent_digest = str(target["payload"].get("previous_digest", ""))
        if not parent_digest:
            raise M1Error("EVIDENCE_CONTROL_STATE_INVALID")

        def is_parent(value: Mapping[str, Any] | None) -> bool:
            if target["version"] == 1:
                return value is None and parent_digest == ZERO_DIGEST
            return (value is not None and int(value["version"]) == target["version"] - 1
                    and str(value["digest"]) == parent_digest)

        if control_id == "evidence_registry" and local is not None:
            old_root = local["payload"].get("root_fingerprint")
            new_root = target["payload"].get("root_fingerprint")
            if old_root != new_root:
                raise M1Error("EVIDENCE_TRUST_ROOT_ROTATION_REQUIRES_OUT_OF_BAND_PIN")

        # If both stores already have this exact signed state, it is idempotent.
        if local == target and remote == target:
            if control_id in {"evidence_registry", "circuit_breaker"}:
                if write_witness(remote) is not True:
                    raise M1Error(rollback_code)

            if local_record is not None and not local_record["witness_acked"]:
                self.store.acknowledge_m1_control_state(control_id, target["version"], target["digest"])
            return

        # A local append can precede a witness CAS. Recover only the exact pending
        # signed state, and only while the witness remains at its immediate parent.
        if local == target and is_parent(remote):
            if local_record is not None and local_record["witness_acked"]:
                raise M1Error(rollback_code)
            if write_witness(remote) is not True:
                raise M1Error(rollback_code)
            self.store.acknowledge_m1_control_state(control_id, target["version"], target["digest"])
            return

        # A witness CAS can complete just before local persistence. Re-import only
        # the exact current signed target, with an immediate local predecessor.
        if remote == target and (local == target or is_parent(local)):
            if control_id in {"evidence_registry", "circuit_breaker"}:
                if write_witness(remote) is not True:
                    raise M1Error(rollback_code)

            self.store.commit_m1_control_state(control_id, local_record, target)
            self.store.acknowledge_m1_control_state(control_id, target["version"], target["digest"])
            return

        # A fresh transition must extend the exact state observed by both stores.
        if local == remote and is_parent(local):
            self.store.commit_m1_control_state(control_id, local_record, target)
            if write_witness(local) is not True:
                raise M1Error(rollback_code)
            self.store.acknowledge_m1_control_state(control_id, target["version"], target["digest"])
            return

        raise M1Error(rollback_code)

    def load_proposal(self, proposal_hash: str) -> SettlementIntentProposal:
        _require_hash(proposal_hash, "PROPOSAL_HASH_INVALID")
        self._synchronize_witness()
        row = self.store.get_m1_settlement_proposal(proposal_hash)
        if row is None:
            raise M1Error("PROPOSAL_NOT_FOUND")
        payload = row["payload_json"]
        expected = _sha256(PROPOSAL_DOMAIN + payload.encode("ascii"))
        if expected != proposal_hash or row["proposal_hash"] != proposal_hash:
            raise M1Error("PROPOSAL_IMMUTABLE_HASH_MISMATCH")
        return SettlementIntentProposal(
            proposal_hash=proposal_hash,
            intent_hash=row["intent_hash"],
            evidence_bundle_hash=row["evidence_bundle_hash"],
            payload_json=payload,
            created_at=int(row["created_at"]),
        )

    def recover_pending_evidence_checkpoints(self) -> None:
        """Repair the exact local-commit/witness-CAS crash window, or fail closed."""
        self._synchronize_witness()

    def _validate_candidate(self, candidate: SettlementIntentCandidate) -> None:
        if (candidate.service_id != self.policy.service_id or candidate.network != self.policy.network
                or candidate.reserve_domain != self.policy.reserve_domain
                or candidate.accounting_domain != self.policy.accounting_domain):
            raise M1Error("INTENT_POLICY_SCOPE_MISMATCH")
        if candidate.reserve_domain == candidate.accounting_domain:
            raise M1Error("INTENT_ACCOUNTING_DOMAIN_ALIAS")
        _require_hash(candidate.input_txid, "INTENT_OUTPOINT_INVALID")
        _require_int(candidate.input_vout, "INTENT_OUTPOINT_INVALID")
        for value in (candidate.input_amount_sats, candidate.payout_sats,
                      candidate.change_sats, candidate.fee_sats, candidate.max_fee_sats):
            _require_int(value, "INTENT_AMOUNT_INVALID")
        if candidate.input_amount_sats <= 0 or candidate.payout_sats <= 0:
            raise M1Error("INTENT_AMOUNT_INVALID")
        if candidate.input_amount_sats != candidate.payout_sats + candidate.change_sats + candidate.fee_sats:
            raise M1Error("INTENT_AMOUNT_CONSERVATION_FAILED")
        if (candidate.fee_sats > candidate.max_fee_sats
                or candidate.max_fee_sats > self.policy.max_fee_sats
                or candidate.payout_sats > self.policy.max_payout_sats):
            raise M1Error("INTENT_LIMIT_EXCEEDED")
        if candidate.destination_script_hex not in self.policy.destination_script_allowlist:
            raise M1Error("INTENT_DESTINATION_NOT_ALLOWED")
        if candidate.change_script_hex not in self.policy.change_script_allowlist:
            raise M1Error("INTENT_CHANGE_NOT_ALLOWED")
        _require_script(candidate.destination_script_hex, "INTENT_DESTINATION_INVALID")
        _require_script(candidate.change_script_hex, "INTENT_CHANGE_INVALID")

    @staticmethod
    def _validate_snapshot_shape(snapshot: Mapping[str, Any]) -> None:
        if set(snapshot) != {"service_id", "network", "chain", "outpoint", "reserve", "accounting"}:
            raise M1Error("EVIDENCE_PAYLOAD_FIELDS_INVALID")
        expected = {
            "chain": {"tip_height", "tip_hash", "anchor_height", "anchor_hash"},
            "outpoint": {"txid", "vout", "amount_sats", "confirmations", "block_height", "block_hash"},
            "reserve": {"domain_id", "confirmed_sats", "reserved_sats", "observed_tip_hash"},
            "accounting": {"domain_id", "payable_sats", "reserved_sats", "version", "observed_tip_hash"},
        }
        if any(not isinstance(snapshot.get(key), dict) or set(snapshot[key]) != fields
               for key, fields in expected.items()):
            raise M1Error("EVIDENCE_PAYLOAD_FIELDS_INVALID")

    def _cursor_advance(self, envelope: SignedEvidenceEnvelope,
                        snapshot: Mapping[str, Any], cursor: Mapping[str, Any] | None) -> dict[str, Any]:
        chain = snapshot["chain"]
        tip_height = _require_int(chain["tip_height"], "EVIDENCE_TIP_INVALID")
        tip_hash = _require_hash(chain["tip_hash"], "EVIDENCE_TIP_INVALID")
        anchor_height = _require_int(chain["anchor_height"], "EVIDENCE_ANCHOR_INVALID")
        anchor_hash = _require_hash(chain["anchor_hash"], "EVIDENCE_ANCHOR_INVALID")
        if cursor is None:
            if (envelope.sequence != 1 or envelope.previous_digest != ZERO_DIGEST
                    or anchor_height != self.policy.trusted_bootstrap_tip_height
                    or anchor_hash != self.policy.trusted_bootstrap_tip_hash
                    or tip_height < anchor_height):
                raise M1Error("EVIDENCE_BOOTSTRAP_ANCHOR_MISMATCH")
            expected_sequence = None
            expected_digest = None
            expected_proposal_hash = None
        else:
            old_height = int(cursor["tip_height"])
            old_hash = str(cursor["tip_hash"])
            if (envelope.sequence != int(cursor["sequence"]) + 1
                    or envelope.previous_digest != str(cursor["evidence_digest"])):
                raise M1Error("EVIDENCE_REPLAY_OR_SEQUENCE_GAP")
            if (anchor_height != old_height or anchor_hash != old_hash
                    or tip_height < old_height or (tip_height == old_height and tip_hash != old_hash)):
                raise M1Error("EVIDENCE_CHAIN_REORG_OR_ROLLBACK")
            expected_sequence = int(cursor["sequence"])
            expected_digest = str(cursor["evidence_digest"])
            expected_proposal_hash = str(cursor["proposal_hash"])
        return {
            "source_id": envelope.source_id,
            "expected_sequence": expected_sequence,
            "expected_digest": expected_digest,
            "expected_proposal_hash": expected_proposal_hash,
            "sequence": envelope.sequence,
            "previous_digest": envelope.previous_digest,
            "evidence_digest": envelope.digest,
            "tip_height": tip_height,
            "tip_hash": tip_hash,
            "anchor_height": anchor_height,
            "anchor_hash": anchor_hash,
            "observed_at": envelope.observed_at,
        }

    def _validate_snapshot(self, candidate: SettlementIntentCandidate,
                          snapshot: Mapping[str, Any]) -> None:
        if snapshot["service_id"] != self.policy.service_id or snapshot["network"] != "regtest":
            raise M1Error("EVIDENCE_SNAPSHOT_SCOPE_MISMATCH")
        chain = snapshot["chain"]
        tip_height = _require_int(chain["tip_height"], "EVIDENCE_TIP_INVALID")
        tip_hash = _require_hash(chain["tip_hash"], "EVIDENCE_TIP_INVALID")
        anchor_height = _require_int(chain["anchor_height"], "EVIDENCE_ANCHOR_INVALID")
        _require_hash(chain["anchor_hash"], "EVIDENCE_ANCHOR_INVALID")
        if tip_height < anchor_height:
            raise M1Error("EVIDENCE_TIP_INVALID")

        point = snapshot["outpoint"]
        if (_require_hash(point["txid"], "EVIDENCE_OUTPOINT_INVALID") != candidate.input_txid
                or _require_int(point["vout"], "EVIDENCE_OUTPOINT_INVALID") != candidate.input_vout
                or _require_int(point["amount_sats"], "EVIDENCE_OUTPOINT_INVALID") != candidate.input_amount_sats):
            raise M1Error("EVIDENCE_OUTPOINT_MISMATCH")
        confirmations = _require_int(point["confirmations"], "EVIDENCE_CONFIRMATIONS_INVALID")
        block_height = _require_int(point["block_height"], "EVIDENCE_BLOCK_INVALID")
        _require_hash(point["block_hash"], "EVIDENCE_BLOCK_INVALID")
        if (confirmations < self.policy.min_confirmations or block_height > tip_height
                or confirmations != tip_height - block_height + 1):
            raise M1Error("EVIDENCE_CONFIRMATIONS_INSUFFICIENT")

        reserve = snapshot["reserve"]
        if reserve["domain_id"] != self.policy.reserve_domain:
            raise M1Error("EVIDENCE_RESERVE_DOMAIN_MISMATCH")
        if _require_hash(reserve["observed_tip_hash"], "EVIDENCE_RESERVE_TIP_INVALID") != tip_hash:
            raise M1Error("EVIDENCE_RESERVE_TIP_MISMATCH")
        reserve_confirmed = _require_int(reserve["confirmed_sats"], "EVIDENCE_RESERVE_AMOUNT_INVALID")
        reserve_held = _require_int(reserve["reserved_sats"], "EVIDENCE_RESERVE_AMOUNT_INVALID")
        if reserve_confirmed - reserve_held - candidate.input_amount_sats < self.policy.min_reserve_after_sats:
            raise M1Error("EVIDENCE_RESERVE_CAPACITY_INSUFFICIENT")

        accounting = snapshot["accounting"]
        if accounting["domain_id"] != self.policy.accounting_domain:
            raise M1Error("EVIDENCE_ACCOUNTING_DOMAIN_MISMATCH")
        if accounting["domain_id"] == reserve["domain_id"]:
            raise M1Error("EVIDENCE_ACCOUNTING_DOMAIN_ALIAS")
        if _require_hash(accounting["observed_tip_hash"], "EVIDENCE_ACCOUNTING_TIP_INVALID") != tip_hash:
            raise M1Error("EVIDENCE_ACCOUNTING_TIP_MISMATCH")
        payable = _require_int(accounting["payable_sats"], "EVIDENCE_ACCOUNTING_AMOUNT_INVALID")
        accounting_reserved = _require_int(accounting["reserved_sats"], "EVIDENCE_ACCOUNTING_AMOUNT_INVALID")
        _require_int(accounting["version"], "EVIDENCE_ACCOUNTING_VERSION_INVALID", minimum=1)
        if payable - accounting_reserved < candidate.payout_sats:
            raise M1Error("EVIDENCE_ACCOUNTING_CAPACITY_INSUFFICIENT")


def canonical_envelope_body(envelope: SignedEvidenceEnvelope) -> bytes:
    """Public helper for external source implementations; contains no signer."""
    return envelope.signing_bytes()


def verify_pinned_settlement_policy(
    document: Mapping[str, Any],
    *,
    pinned_policy_fingerprint: str,
) -> ServiceSettlementPolicy:
    """Decode a strict M1 policy and require an independent content pin.

    The caller of this internal verifier must obtain the pin from
    trusted local provisioning, never from an untrusted request.

    This function performs no database, network, wallet or RPC access.
    It does not grant settlement execution authority.
    """
    import hmac
    import re
    from dataclasses import fields

    def reject(code):
        raise M1Error(code)

    if (
        not isinstance(pinned_policy_fingerprint, str)
        or re.fullmatch(
            "[0-9a-f]{64}",
            pinned_policy_fingerprint,
        ) is None
    ):
        reject("POLICY_INDEPENDENT_PIN_INVALID")

    if type(document) is not dict:
        reject("POLICY_DOCUMENT_INVALID")

    # Detach the policy from mutable caller-owned objects.
    canonical_bytes = _canonical(document)

    record = json.loads(canonical_bytes)

    required = {
        "policy_id",
        "version",
        "service_id",
        "network",
        "reserve_domain",
        "accounting_domain",
        "destination_script_allowlist",
        "change_script_allowlist",
        "trusted_bootstrap_tip_height",
        "trusted_bootstrap_tip_hash",
        "min_confirmations",
        "min_independent_sources",
        "max_evidence_age_seconds",
        "max_evidence_ttl_seconds",
        "max_payout_sats",
        "max_fee_sats",
        "min_reserve_after_sats",
    }

    if set(record) != required:
        reject("POLICY_DOCUMENT_FIELDS_INVALID")

    if {
        field.name
        for field in fields(ServiceSettlementPolicy)
    } != required:
        reject("POLICY_IMPLEMENTATION_SCHEMA_MISMATCH")

    string_fields = (
        "policy_id",
        "version",
        "service_id",
        "network",
        "reserve_domain",
        "accounting_domain",
        "trusted_bootstrap_tip_hash",
    )

    for field in string_fields:

        if type(record[field]) is not str:
            reject("POLICY_DOCUMENT_STRING_INVALID")

    for field in (
        "policy_id",
        "version",
        "service_id",
        "reserve_domain",
        "accounting_domain",
    ):

        if re.fullmatch(
            "[a-z0-9][a-z0-9._:-]{1,95}",
            record[field],
        ) is None:
            reject("POLICY_DOCUMENT_ID_INVALID")

    if record["network"] != "regtest":
        reject("POLICY_DOCUMENT_NETWORK_INVALID")

    if re.fullmatch(
        "[0-9a-f]{64}",
        record["trusted_bootstrap_tip_hash"],
    ) is None:
        reject("POLICY_DOCUMENT_ANCHOR_INVALID")

    integer_fields = (
        "trusted_bootstrap_tip_height",
        "min_confirmations",
        "min_independent_sources",
        "max_evidence_age_seconds",
        "max_evidence_ttl_seconds",
        "max_payout_sats",
        "max_fee_sats",
        "min_reserve_after_sats",
    )

    for field in integer_fields:

        if type(record[field]) is not int:
            reject("POLICY_DOCUMENT_INTEGER_INVALID")

        if record[field] < 0:
            reject("POLICY_DOCUMENT_INTEGER_INVALID")

    allowlists = (
        "destination_script_allowlist",
        "change_script_allowlist",
    )

    for field in allowlists:

        scripts = record[field]

        if type(scripts) is not list or not scripts:
            reject("POLICY_DOCUMENT_ALLOWLIST_INVALID")

        for script in scripts:

            if (
                type(script) is not str
                or len(script) > 20_000
                or re.fullmatch(
                    "(?:[0-9a-f]{2})+",
                    script,
                ) is None
            ):
                reject("POLICY_DOCUMENT_SCRIPT_INVALID")

        if len(set(scripts)) != len(scripts):
            reject("POLICY_DOCUMENT_ALLOWLIST_DUPLICATE")

    # Reuse the existing policy validation implementation.
    # Convert the allowlists to immutable tuples.

    arguments = dict(record)

    for field in allowlists:
        arguments[field] = tuple(record[field])

    policy = ServiceSettlementPolicy(**arguments)

    reconstructed = {
        field: getattr(policy, field)
        for field in required
    }

    for field in allowlists:
        reconstructed[field] = list(reconstructed[field])

    if _canonical(reconstructed) != canonical_bytes:
        reject("POLICY_DOCUMENT_ROUNDTRIP_MISMATCH")

    calculated_fingerprint = _sha256(
        b"thronos/m1/settlement-policy/v1"
        + bytes([10])
        + canonical_bytes
    )

    if not hmac.compare_digest(
        calculated_fingerprint,
        pinned_policy_fingerprint,
    ):
        reject("POLICY_INDEPENDENT_PIN_MISMATCH")

    return policy


@dataclass(frozen=True, init=False)
class PinnedSettlementPolicyProvider:
    """Immutable, single-policy M1 provisioning boundary.

    Instantiate only from trusted local configuration.

    Neither the policy document nor the independent pin may
    originate from an untrusted Coordinator request.

    Request processing may resolve the provisioned policy,
    but must never instantiate or replace this provider.

    This component has no database, network, wallet,
    signing or execution capabilities.
    """

    _policy: ServiceSettlementPolicy
    _fingerprint: str
    _canonical_document: bytes

    def __init__(
        self,
        *,
        trusted_policy_json: bytes,
        independently_pinned_fingerprint: str,
    ) -> None:

        # A provisioned provider cannot be initialized
        # again through its constructor interface.
        if (
            hasattr(self, "_policy")
            or hasattr(self, "_fingerprint")
            or hasattr(self, "_canonical_document")
        ):
            raise M1Error(
                "POLICY_PROVIDER_ALREADY_INITIALIZED"
            )

        import json

        if type(trusted_policy_json) is not bytes:
            raise M1Error(
                "POLICY_PROVISIONING_BYTES_REQUIRED"
            )

        if (
            not trusted_policy_json
            or len(trusted_policy_json) > 262144
        ):
            raise M1Error(
                "POLICY_PROVISIONING_SIZE_INVALID"
            )

        def unique_object(pairs):

            record = {}

            for key, value in pairs:

                if key in record:
                    raise M1Error(
                        "POLICY_PROVISIONING_DUPLICATE_FIELD"
                    )

                record[key] = value

            return record

        def reject_constant(value):

            raise M1Error(
                "POLICY_PROVISIONING_NONFINITE_VALUE"
            )

        try:

            text = trusted_policy_json.decode(
                "utf-8",
                errors="strict",
            )

            document = json.loads(
                text,
                object_pairs_hook=unique_object,
                parse_constant=reject_constant,
            )

        except (
            UnicodeDecodeError,
            json.JSONDecodeError,
            ValueError,
            RecursionError,
        ) as exc:

            if isinstance(exc, M1Error):
                raise

            raise M1Error(
                "POLICY_PROVISIONING_JSON_INVALID"
            ) from exc

        if type(document) is not dict:
            raise M1Error(
                "POLICY_PROVISIONING_OBJECT_REQUIRED"
            )

        policy = verify_pinned_settlement_policy(
            document,
            pinned_policy_fingerprint=(
                independently_pinned_fingerprint
            ),
        )

        canonical_document = _canonical(document)

        object.__setattr__(
            self,
            "_policy",
            policy,
        )

        object.__setattr__(
            self,
            "_fingerprint",
            independently_pinned_fingerprint,
        )

        object.__setattr__(
            self,
            "_canonical_document",
            canonical_document,
        )

    @property
    def fingerprint(self) -> str:

        return self._fingerprint

    def policy_identity(self) -> dict[str, Any]:

        return {
            "policy_id": self._policy.policy_id,
            "policy_version": self._policy.version,
            "policy_fingerprint": self._fingerprint,
            "service_id": self._policy.service_id,
            "network": self._policy.network,
        }

    def export_policy_document(self) -> dict[str, Any]:

        import json

        return json.loads(
            self._canonical_document
        )

    def resolve(
        self,
        *,
        policy_id: str,
        policy_version: str,
        policy_fingerprint: str,
        service_id: str,
        network: str,
    ) -> ServiceSettlementPolicy:

        import hmac
        import re

        identity = (
            policy_id,
            policy_version,
            policy_fingerprint,
            service_id,
            network,
        )

        if any(
            type(value) is not str
            for value in identity
        ):
            raise M1Error(
                "POLICY_REQUEST_IDENTITY_INVALID"
            )

        if re.fullmatch(
            "[0-9a-f]{64}",
            policy_fingerprint,
        ) is None:
            raise M1Error(
                "POLICY_REQUEST_FINGERPRINT_INVALID"
            )

        if (
            policy_id != self._policy.policy_id
            or policy_version != self._policy.version
            or service_id != self._policy.service_id
            or network != self._policy.network
        ):
            raise M1Error(
                "POLICY_REQUEST_SCOPE_MISMATCH"
            )

        if not hmac.compare_digest(
            policy_fingerprint,
            self._fingerprint,
        ):
            raise M1Error(
                "POLICY_REQUEST_FINGERPRINT_MISMATCH"
            )

        return self._policy


def load_local_pinned_settlement_policy(
    policy_path,
    *,
    independently_pinned_fingerprint: str,
) -> PinnedSettlementPolicyProvider:
    """Load a pinned policy from trusted startup configuration.

    The path and pin must originate from local operator provisioning.
    Neither value may be taken from a remote request.

    File checks supplement content pinning. They do not establish
    operating-system ownership or ACL security.

    No database, wallet, RPC or execution authority is involved.
    """
    import os
    import re
    import stat
    from pathlib import Path

    limit = 262144

    if (
        type(independently_pinned_fingerprint) is not str
        or re.fullmatch(
            "[0-9a-f]{64}",
            independently_pinned_fingerprint,
        ) is None
    ):
        raise M1Error(
            "POLICY_INDEPENDENT_PIN_INVALID"
        )

    if not isinstance(
        policy_path,
        (str, Path),
    ):
        raise M1Error(
            "POLICY_LOCAL_PATH_INVALID"
        )

    try:

        path = Path(policy_path)

    except (TypeError, ValueError) as exc:

        raise M1Error(
            "POLICY_LOCAL_PATH_INVALID"
        ) from exc

    if not path.is_absolute():

        raise M1Error(
            "POLICY_LOCAL_ABSOLUTE_PATH_REQUIRED"
        )

    if ".." in path.parts:

        raise M1Error(
            "POLICY_LOCAL_PATH_INVALID"
        )

    # Reject Windows network and device namespaces.
    # This is not a general filesystem locality guarantee.

    if os.name == "nt":

        if (
            path.drive.startswith(chr(92))
            or ":" in str(path)[len(path.drive):]
        ):

            raise M1Error(
                "POLICY_LOCAL_PATH_INVALID"
            )

    def reject_link(metadata):

        if stat.S_ISLNK(metadata.st_mode):

            raise M1Error(
                "POLICY_LOCAL_LINK_REJECTED"
            )

        attributes = getattr(
            metadata,
            "st_file_attributes",
            0,
        )

        reparse_flag = getattr(
            stat,
            "FILE_ATTRIBUTE_REPARSE_POINT",
            0x400,
        )

        if attributes & reparse_flag:

            raise M1Error(
                "POLICY_LOCAL_REPARSE_POINT_REJECTED"
            )

    def identity(metadata):

        return (
            metadata.st_dev,
            metadata.st_ino,
        )

    def state(metadata):

        # Windows and POSIX do not provide equivalent
        # semantics for st_ctime_ns.
        #
        # On Windows, Python 3.12 deprecates st_ctime
        # and path-based and descriptor-based metadata
        # may disagree for a newly created file.
        #
        # Retain exact identity, mode, size and mtime
        # checks on all platforms. Retain ctime checks
        # on POSIX. Content pinning remains mandatory.

        common = (
            metadata.st_dev,
            metadata.st_ino,
            metadata.st_mode,
            metadata.st_size,
            metadata.st_mtime_ns,
        )

        if os.name == "nt":

            return common

        return common + (
            metadata.st_ctime_ns,
        )

    def require_single_link(metadata):

        links = getattr(
            metadata,
            "st_nlink",
            None,
        )

        if type(links) is not int or links != 1:

            raise M1Error(
                "POLICY_LOCAL_HARDLINK_REJECTED"
            )

    def inspect_path():

        parent_states = []

        for parent in reversed(path.parents):

            metadata = parent.lstat()

            reject_link(metadata)

            if not stat.S_ISDIR(metadata.st_mode):

                raise M1Error(
                    "POLICY_LOCAL_PARENT_INVALID"
                )

            parent_states.append(
                identity(metadata)
            )

        metadata = path.lstat()

        reject_link(metadata)

        if not stat.S_ISREG(metadata.st_mode):

            raise M1Error(
                "POLICY_LOCAL_REGULAR_FILE_REQUIRED"
            )

        require_single_link(metadata)

        return tuple(parent_states), metadata

    descriptor = None

    try:

        parents_before, before = inspect_path()

        if not 1 <= before.st_size <= limit:

            raise M1Error(
                "POLICY_LOCAL_SIZE_INVALID"
            )

        flags = os.O_RDONLY

        flags |= getattr(os, "O_BINARY", 0)

        flags |= getattr(os, "O_CLOEXEC", 0)

        flags |= getattr(os, "O_NOINHERIT", 0)

        flags |= getattr(os, "O_NOFOLLOW", 0)

        flags |= getattr(os, "O_NONBLOCK", 0)

        descriptor = os.open(
            path,
            flags,
        )

        opened = os.fstat(descriptor)

        reject_link(opened)

        if not stat.S_ISREG(opened.st_mode):

            raise M1Error(
                "POLICY_LOCAL_REGULAR_FILE_REQUIRED"
            )

        require_single_link(opened)

        if state(opened) != state(before):

            raise M1Error(
                "POLICY_LOCAL_FILE_CHANGED"
            )

        chunks = []

        remaining = limit + 1

        while remaining:

            chunk = os.read(
                descriptor,
                min(65536, remaining),
            )

            if not chunk:
                break

            chunks.append(chunk)

            remaining -= len(chunk)

        data = b"".join(chunks)

        if not 1 <= len(data) <= limit:

            raise M1Error(
                "POLICY_LOCAL_SIZE_INVALID"
            )

        after = os.fstat(descriptor)

        require_single_link(after)

        parents_after, current = inspect_path()

        if (
            state(after) != state(opened)
            or state(current) != state(after)
            or parents_before != parents_after
            or len(data) != after.st_size
        ):

            raise M1Error(
                "POLICY_LOCAL_FILE_CHANGED"
            )

    except OSError as exc:

        raise M1Error(
            "POLICY_LOCAL_FILE_UNAVAILABLE"
        ) from exc

    except ValueError as exc:

        if isinstance(exc, M1Error):
            raise

        raise M1Error(
            "POLICY_LOCAL_PATH_INVALID"
        ) from exc

    finally:

        if descriptor is not None:

            os.close(descriptor)

    return PinnedSettlementPolicyProvider(
        trusted_policy_json=data,
        independently_pinned_fingerprint=(
            independently_pinned_fingerprint
        ),
    )


class IndependentSettlementEvidenceVerifier:
    """Read-only reconstruction of an M1 proposal under a pinned policy.

    No store, wallet, signer, RPC or execution interface is available.
    The caller supplies independently verified current governance controls
    and independently observed witness checkpoints.
    """

    _validate_candidate = SettlementIntentMonitor._validate_candidate
    _validate_snapshot = SettlementIntentMonitor._validate_snapshot
    _cursor_advance = SettlementIntentMonitor._cursor_advance

    _validate_snapshot_shape = staticmethod(
        SettlementIntentMonitor._validate_snapshot_shape
    )

    _checkpoint_record = staticmethod(
        SettlementIntentMonitor._checkpoint_record
    )

    def __init__(self, provider, policy_identity):
        if type(provider) is not PinnedSettlementPolicyProvider:
            raise M1Error("INDEPENDENT_POLICY_PROVIDER_REQUIRED")

        if type(policy_identity) is not dict:
            raise M1Error("POLICY_REQUEST_IDENTITY_INVALID")

        if set(policy_identity) != {
            "policy_id", "policy_version", "policy_fingerprint",
            "service_id", "network",
        }:
            raise M1Error("POLICY_REQUEST_IDENTITY_INVALID")

        self.policy = provider.resolve(**policy_identity)
        self.policy_fingerprint = provider.fingerprint

    @staticmethod
    def decode_envelope(record):
        required = {
            "schema", "source_id", "key_id", "network",
            "service_id", "sequence", "previous_digest",
            "observed_at", "expires_at", "payload",
            "signature_b64",
        }

        if type(record) is not dict or set(record) != required:
            raise M1Error("EVIDENCE_ENVELOPE_FIELDS_INVALID")

        for field in required - {
            "sequence", "observed_at", "expires_at", "payload",
        }:
            if type(record[field]) is not str:
                raise M1Error("EVIDENCE_ENVELOPE_TYPE_INVALID")

        for field in ("sequence", "observed_at", "expires_at"):
            if type(record[field]) is not int:
                raise M1Error("EVIDENCE_ENVELOPE_TYPE_INVALID")

        if type(record["payload"]) is not dict:
            raise M1Error("EVIDENCE_PAYLOAD_INVALID")

        signature = base64.b64decode(
            record["signature_b64"],
            validate=True,
        )

        if len(signature) != 64 or (
            base64.b64encode(signature).decode("ascii")
            != record["signature_b64"]
        ):
            raise M1Error("EVIDENCE_SIGNATURE_ENCODING_INVALID")

        envelope = SignedEvidenceEnvelope(
            source_id=record["source_id"],
            key_id=record["key_id"],
            network=record["network"],
            service_id=record["service_id"],
            sequence=record["sequence"],
            previous_digest=record["previous_digest"],
            observed_at=record["observed_at"],
            expires_at=record["expires_at"],
            payload_json=_canonical(record["payload"]).decode("ascii"),
            signature_b64=record["signature_b64"],
            schema=record["schema"],
        )

        if _canonical(envelope.as_dict()) != _canonical(record):
            raise M1Error("EVIDENCE_ENVELOPE_ROUNDTRIP_MISMATCH")

        return envelope

    @staticmethod
    def decode_candidate(intent):
        required = {
            "service_id", "network", "reserve_domain",
            "accounting_domain", "input_outpoint",
            "input_amount_sats", "payout_sats", "change_sats",
            "fee_sats", "max_fee_sats",
            "destination_script_hex", "change_script_hex",
        }

        if type(intent) is not dict or set(intent) != required:
            raise M1Error("INTENT_FIELDS_INVALID")

        point = intent["input_outpoint"]

        if type(point) is not dict or set(point) != {"txid", "vout"}:
            raise M1Error("INTENT_OUTPOINT_INVALID")

        arguments = {
            key: value
            for key, value in intent.items()
            if key != "input_outpoint"
        }

        candidate = SettlementIntentCandidate(
            **arguments,
            input_txid=point["txid"],
            input_vout=point["vout"],
        )

        if _canonical(candidate.as_dict()) != _canonical(intent):
            raise M1Error("INTENT_ROUNDTRIP_MISMATCH")

        return candidate

    def verify(
        self, *,
        proposal_hash,
        proposal_payload,
        signed_envelopes,
        current_checkpoints,
        registry,
        breaker,
        now,
    ):
        _require_int(now, "CLOCK_INVALID", minimum=1)
        _require_hash(proposal_hash, "PROPOSAL_HASH_INVALID")

        registry.require_current(now=now)

        breaker_digest = registry.verify_circuit_breaker(
            breaker, now=now,
        )

        if breaker.state != "closed":
            raise M1Error("CIRCUIT_BREAKER_OPEN")

        if type(proposal_payload) is not dict:
            raise M1Error("PROPOSAL_FIELDS_INVALID")

        if type(signed_envelopes) is not list:
            raise M1Error("EVIDENCE_ENVELOPE_LIST_INVALID")

        if not (
            self.policy.min_independent_sources
            <= len(signed_envelopes)
            <= 64
        ):
            raise M1Error("EVIDENCE_SOURCE_THRESHOLD_NOT_MET")

        created_at = _require_int(
            proposal_payload.get("created_at"),
            "PROPOSAL_TIME_INVALID",
            minimum=1,
        )

        if (
            created_at > now
            or now - created_at > self.policy.max_evidence_age_seconds
            or created_at < registry.not_before
            or created_at < breaker.changed_at
        ):
            raise M1Error("PROPOSAL_TIME_INVALID")

        candidate = self.decode_candidate(
            proposal_payload.get("intent")
        )

        self._validate_candidate(candidate)

        keys = []
        sources = set()
        snapshots = []
        advances = []
        digests = []

        for record in signed_envelopes:
            envelope = self.decode_envelope(record)

            if envelope.source_id in sources:
                raise M1Error("EVIDENCE_SOURCE_DUPLICATE")

            sources.add(envelope.source_id)

            if (
                envelope.network != self.policy.network
                or envelope.service_id != self.policy.service_id
            ):
                raise M1Error("EVIDENCE_ENVELOPE_SCOPE_MISMATCH")

            if (
                envelope.expires_at <= now
                or now - envelope.observed_at
                    > self.policy.max_evidence_age_seconds
            ):
                raise M1Error("EVIDENCE_STALE")

            if envelope.observed_at > created_at + 5:
                raise M1Error("EVIDENCE_FROM_FUTURE")

            if (
                envelope.expires_at - envelope.observed_at
                > self.policy.max_evidence_ttl_seconds
            ):
                raise M1Error("EVIDENCE_TTL_TOO_LONG")

            key = registry.verify(
                envelope,
                now=now,
                service_id=self.policy.service_id,
            )

            keys.append(key)

            snapshot = envelope.payload
            self._validate_snapshot_shape(snapshot)
            snapshots.append(snapshot)

            advance = self._cursor_advance(
                envelope,
                snapshot,
                current_checkpoints.get(envelope.source_id),
            )

            advances.append(advance)
            digests.append((envelope.source_id, envelope.digest))

        if (
            len({key.fingerprint for key in keys}) != len(keys)
            or len({key.independence_domain for key in keys}) != len(keys)
        ):
            raise M1Error("EVIDENCE_SOURCES_NOT_INDEPENDENT")

        if len({_canonical(item) for item in snapshots}) != 1:
            raise M1Error("EVIDENCE_SOURCE_DISAGREEMENT")

        snapshot = snapshots[0]

        self._validate_snapshot(candidate, snapshot)

        intent = candidate.as_dict()
        intent_hash = _sha256(INTENT_DOMAIN + _canonical(intent))
        bundle_hash = _sha256(_canonical(sorted(digests)))

        reconstructed = {
            "schema": "thronos/settlement-intent-proposal/v0.5.6.0-m1",
            "proposal_state": "proposed_only",
            "intent_hash": intent_hash,
            "policy_id": self.policy.policy_id,
            "policy_version": self.policy.version,
            "service_id": self.policy.service_id,
            "network": self.policy.network,
            "reserve_domain": self.policy.reserve_domain,
            "accounting_domain": self.policy.accounting_domain,
            "evidence_bundle_hash": bundle_hash,
            "trust_registry_revision": registry.revision,
            "trust_registry_digest": registry.manifest_digest,
            "trust_root_fingerprint": registry.root_fingerprint,
            "circuit_breaker_version": breaker.version,
            "circuit_breaker_digest": breaker_digest,
            "evidence_sources": sorted(sources),
            "tip_height": snapshot["chain"]["tip_height"],
            "tip_hash": snapshot["chain"]["tip_hash"],
            "source_checkpoints": [
                self._checkpoint_record(item)
                for item in advances
            ],
            "created_at": created_at,
            "intent": intent,
            "authorization_grant": None,
            "reservation": None,
            "execution": None,
        }

        if _canonical(reconstructed) != _canonical(proposal_payload):
            raise M1Error("INDEPENDENT_PROPOSAL_MISMATCH")

        calculated = _sha256(
            PROPOSAL_DOMAIN + _canonical(reconstructed)
        )

        if calculated != proposal_hash:
            raise M1Error("PROPOSAL_IMMUTABLE_HASH_MISMATCH")

        return {
            "verified": True,
            "committed": False,
            "proposal_hash": proposal_hash,
            "policy_fingerprint": self.policy_fingerprint,
            "intent_hash": intent_hash,
            "evidence_bundle_hash": bundle_hash,
            "evidence_sources": sorted(sources),
            "verified_at": now,
            "authorization_grant": None,
            "reservation": None,
            "execution": None,
        }
