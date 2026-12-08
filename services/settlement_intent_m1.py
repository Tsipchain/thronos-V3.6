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


class EvidenceTrustRegistry:
    """Explicit public-only source pins supplied by an independent trust owner."""

    def __init__(self, keys: Sequence[EvidenceKey]):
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
    reason: str = ""

    def __post_init__(self) -> None:
        _require_int(self.version, "CIRCUIT_BREAKER_STATE_INVALID", minimum=1)
        _require_int(self.changed_at, "CIRCUIT_BREAKER_STATE_INVALID", minimum=1)
        if self.state not in {"closed", "open"}:
            raise M1Error("CIRCUIT_BREAKER_STATE_INVALID")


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
        self._synchronize_witness()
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
        return SettlementIntentProposal(
            proposal_hash=proposal_hash,
            intent_hash=intent_hash,
            evidence_bundle_hash=evidence_bundle_hash,
            payload_json=payload_json,
            created_at=now,
        )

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
