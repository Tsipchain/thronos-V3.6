"""Independent signer-side M2 authorization verification (Regtest, read-only).

No journal, wallet RPC, transaction private key, reservation, grant issuance,
signing, recovery or broadcast capability is exposed by this module.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import ssl
import time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener
from urllib.error import HTTPError, URLError

from services.settlement_intent_m1 import (
    M1Error, PinnedSettlementPolicyProvider, IndependentSettlementEvidenceVerifier,
    EvidenceTrustRegistry, CircuitBreakerState, load_local_pinned_settlement_policy,
    _canonical, _sha256, _require_hash,
)
from services.m1_verified_coordinator import _PinnedHTTPSHandler
from services.m1_independent_verification_client import _NoRedirect
from services.m2_execution_lifecycle import M2ExecutionLifecycle
from services.m2_execution_admission import ADMISSION_DOMAIN
from services.m2_authorization_binding import build_authorization_context
from services.m2_signer_bridge import verify_signer_intent_evidence
from thronos_regtest_settlement.bootstrap import FRESH_AUTHORITY_ID
from thronos_regtest_settlement.protocol import verify_bundle, intent_hash
from thronos_regtest_settlement.registry import load_current_pinned_registry
from thronos_regtest_settlement.security import ContractError, strict_json, utc_now, parse_time

MAX_BODY = 2 * 1048576
REQUEST_FIELDS = {
    "request_version", "policy_identity", "proposal_hash", "proposal_payload",
    "signed_envelopes", "signed_manifest", "signed_breaker", "expected", "target",
}


class M2WitnessAdmissionClient:
    """Only one endpoint, with a separate pinned mTLS read-only identity."""

    def __init__(self, *, base_url, ca_file, ca_sha256, server_cert_sha256,
                 client_cert, client_key, timeout=10, private_link=None):
        parsed = urlsplit(base_url)
        source_ip = None
        expected_host = "127.0.0.1"
        if private_link is not None:
            from services.m2_private_admission_transport import validate_pair_a
            expected_host, source_ip = validate_pair_a(private_link)
        if (parsed.scheme != "https" or parsed.hostname != expected_host
                or parsed.port is None or not 1 <= parsed.port <= 65535
                or parsed.username is not None or parsed.password is not None
                or parsed.query or parsed.fragment or parsed.path not in ("", "/")):
            raise M1Error("M2_WITNESS_LOOPBACK_REQUIRED")
        if type(timeout) is not int or not 1 <= timeout <= 30:
            raise M1Error("M2_WITNESS_TIMEOUT_INVALID")
        _require_hash(ca_sha256, "M2_CA_PIN_INVALID")
        _require_hash(server_cert_sha256, "M2_SERVER_PIN_INVALID")
        ca = Path(ca_file).read_bytes()
        if not hmac.compare_digest(hashlib.sha256(ca).hexdigest(), ca_sha256):
            raise M1Error("M2_CA_PIN_MISMATCH")
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        tls.minimum_version = tls.maximum_version = ssl.TLSVersion.TLSv1_3
        tls.check_hostname = True
        tls.verify_mode = ssl.CERT_REQUIRED
        tls.load_verify_locations(cadata=ca.decode("ascii"))
        tls.load_cert_chain(certfile=str(client_cert), keyfile=str(client_key))
        if source_ip is None:
            handler = _PinnedHTTPSHandler(tls, server_cert_sha256)
        else:
            from services.m2_private_admission_transport import PairAPinnedHTTPSHandler
            if parsed.port == 9443:
                raise M1Error("M2_PRIVATE_PORT_INVALID")
            handler = PairAPinnedHTTPSHandler(tls, server_cert_sha256, source_ip)
        self._opener = build_opener(ProxyHandler({}), _NoRedirect(), handler)
        self._url = base_url.rstrip("/") + "/m2/v1/committed-admission"
        self._timeout = timeout

    def read_current(self, *, proposal_hash, request_digest):
        _require_hash(proposal_hash, "M2_PROPOSAL_HASH_INVALID")
        _require_hash(request_digest, "M2_REQUEST_DIGEST_INVALID")
        nonce = secrets.token_hex(32)
        query = {"proposal_hash": proposal_hash, "request_digest": request_digest, "nonce": nonce}
        req = Request(self._url, data=_canonical(query), method="POST",
                      headers={"Content-Type": "application/json", "Accept": "application/json"})
        start = int(time.time())
        try:
            with self._opener.open(req, timeout=self._timeout) as response:
                if (response.status != 200 or response.geturl() != self._url
                        or response.headers.get_content_type() != "application/json"):
                    raise M1Error("M2_WITNESS_RESPONSE_INVALID")
                raw = response.read(MAX_BODY + 1)
        except HTTPError as exc:
            exc.close()
            raise M1Error("M2_WITNESS_ADMISSION_REJECTED") from exc
        except (URLError, OSError, TimeoutError) as exc:
            raise M1Error("M2_WITNESS_UNAVAILABLE") from exc
        end = int(time.time())
        if end < start or not 1 <= len(raw) <= MAX_BODY:
            raise M1Error("M2_WITNESS_RESPONSE_INVALID")
        outer = strict_json(raw)
        if type(outer) is not dict or set(outer) != {"ok", "admission"} or outer["ok"] is not True:
            raise M1Error("M2_WITNESS_RESPONSE_INVALID")
        result = outer["admission"]
        if (type(result) is not dict or set(result) != {
            "schema", "network", "nonce", "receipt", "registry_state", "verification", "execution_enabled"
        } or result["schema"] != "thronos/m2/committed-admission/v1"
                or result["network"] != "regtest" or result["nonce"] != nonce
                or result["execution_enabled"] is not False):
            raise M1Error("M2_WITNESS_RESPONSE_INVALID")
        receipt = result["receipt"]
        verification = result["verification"]
        if (type(receipt) is not dict or receipt.get("proposal_hash") != proposal_hash
                or receipt.get("request_digest") != request_digest or type(verification) is not dict
                or type(verification.get("verified_at")) is not int
                or not start - 5 <= verification["verified_at"] <= end + 5):
            raise M1Error("M2_WITNESS_QUERY_BINDING_MISMATCH")
        return result


def verify_signer_handoff(*, handoff, bundle, psbt_bytes, provider, signer_registry,
                          root_public_key_b64, root_fingerprint, witness,
                          expected_executor_id, expected_fence):
    """Verify local signatures, immutable M1 evidence and current witness state.

    provider, signer_registry, root, witness and executor context are trusted
    local provisioning, never taken from handoff. This result is advisory only.
    """
    if type(provider) is not PinnedSettlementPolicyProvider or type(witness) is not M2WitnessAdmissionClient:
        raise M1Error("M2_INDEPENDENT_PROVISIONING_REQUIRED")
    if type(expected_executor_id) is not str or not expected_executor_id or type(expected_fence) is not int or expected_fence < 1:
        raise M1Error("M2_EXECUTOR_CONTEXT_INVALID")
    _require_hash(root_fingerprint, "M2_ROOT_PIN_INVALID")
    if type(handoff) is not dict or type(bundle) is not dict:
        raise M1Error("M2_HANDOFF_INVALID")
    hraw, braw = _canonical(handoff), _canonical(bundle)
    if not 1 <= len(hraw) <= MAX_BODY or not 1 <= len(braw) <= MAX_BODY:
        raise M1Error("M2_HANDOFF_SIZE_INVALID")
    handoff, bundle = strict_json(hraw), strict_json(braw)
    if (set(handoff) != {"schema", "network", "request", "receipt", "historical_admission"}
            or handoff["schema"] != "thronos/m2/signer-handoff/v1" or handoff["network"] != "regtest"):
        raise M1Error("M2_HANDOFF_INVALID")
    request = handoff["request"]
    if (type(request) is not dict or set(request) != REQUEST_FIELDS
            or type(request["request_version"]) is not int or request["request_version"] != 3):
        raise M1Error("M2_HANDOFF_REQUEST_INVALID")
    if _canonical(request["policy_identity"]) != _canonical(provider.policy_identity()):
        raise M1Error("M2_POLICY_IDENTITY_MISMATCH")
    proposal_hash = _require_hash(request["proposal_hash"], "M2_PROPOSAL_HASH_INVALID")
    digest = _sha256(b"thronos/m1/evidence-commit-request/v3\n" + _canonical(request))
    payload, receipt = request["proposal_payload"], handoff["receipt"]

    start = utc_now()
    intent = verify_bundle(bundle, signer_registry, now=start, expected_executor_id=expected_executor_id,
                           expected_fence=expected_fence, expected_authority_domain_id=FRESH_AUTHORITY_ID)
    if type(intent["authorization_ref"]) is not str or not intent["authorization_ref"].startswith("m2:"):
        raise M1Error("M2_AUTHORIZATION_REF_REQUIRED")
    _require_hash(intent["authorization_ref"][3:], "M2_AUTHORIZATION_REF_INVALID")

    if type(payload) is not dict or type(receipt) is not dict:
        raise M1Error("M2_HANDOFF_INVALID")
    expected = {
        "proposal_hash": proposal_hash, "request_digest": digest,
        "registry_revision": payload["trust_registry_revision"],
        "registry_digest": payload["trust_registry_digest"],
        "root_fingerprint": root_fingerprint,
        "breaker_version": payload["circuit_breaker_version"],
        "breaker_digest": payload["circuit_breaker_digest"],
    }
    if (set(receipt) != set(expected) | {"committed_at"}
            or _canonical({k: receipt[k] for k in expected}) != _canonical(expected)
            or type(receipt["committed_at"]) is not int
            or not payload["created_at"] <= receipt["committed_at"] <= int(start.timestamp())):
        raise M1Error("M2_RECEIPT_BINDING_MISMATCH")

    historical = handoff["historical_admission"]
    M2ExecutionLifecycle._validate_record(historical)
    expected_history = {
        "proposal_hash": proposal_hash, "intent_hash": payload["intent_hash"],
        "request_digest": digest, "policy_fingerprint": provider.fingerprint,
        "registry_digest": expected["registry_digest"], "breaker_digest": expected["breaker_digest"],
        "receipt_digest": _sha256(_canonical(receipt)),
    }
    if (any(historical[k] != v for k, v in expected_history.items())
            or not receipt["committed_at"] <= historical["checked_at"] <= int(start.timestamp())):
        raise M1Error("M2_HISTORICAL_ADMISSION_BINDING_MISMATCH")
    historical_hash = _sha256(ADMISSION_DOMAIN + _canonical(historical))
    _, context_hash = build_authorization_context(
        intent=intent, registry=signer_registry, proposal_hash=proposal_hash,
        m1_intent_hash=payload["intent_hash"], request_digest=digest,
        receipt_digest=expected_history["receipt_digest"], policy_fingerprint=provider.fingerprint,
        registry_digest=expected["registry_digest"], breaker_digest=expected["breaker_digest"],
        historical_admission_hash=historical_hash,
    )
    if intent["authorization_ref"] != "m2:" + context_hash:
        raise M1Error("M2_SIGNED_CONTEXT_MISMATCH")

    # Read-only confirmation of this exact committed archive and the current
    # governance/current source heads. The endpoint cannot recover by writing.
    remote = witness.read_current(proposal_hash=proposal_hash, request_digest=digest)
    if _canonical(remote["receipt"]) != _canonical(receipt):
        raise M1Error("M2_WITNESS_RECEIPT_CONFLICT")
    current_registry = remote["registry_state"]
    if (type(current_registry) is not dict or set(current_registry) != {
        "revision", "digest", "root_fingerprint", "previous_digest"
    } or _canonical({k: current_registry[k] for k in ("revision", "digest", "root_fingerprint")})
        != _canonical({"revision": expected["registry_revision"], "digest": expected["registry_digest"],
                       "root_fingerprint": root_fingerprint})):
        raise M1Error("M2_WITNESS_REGISTRY_CONFLICT")
    now = utc_now()
    if now < start:
        raise M1Error("M2_CLOCK_ROLLBACK")
    epoch = int(now.timestamp())
    registry = EvidenceTrustRegistry.from_signed_manifest(
        request["signed_manifest"], root_public_key_b64=root_public_key_b64,
        pinned_root_fingerprint=root_fingerprint, now=epoch,
        minimum_revision=current_registry["revision"],
        expected_previous_digest=current_registry["previous_digest"],
    )
    if registry.manifest_digest != current_registry["digest"] or registry.revision != current_registry["revision"]:
        raise M1Error("M2_LOCAL_REGISTRY_CONFLICT")
    recorded_breaker = request["signed_breaker"]
    breaker = CircuitBreakerState(
        state=recorded_breaker["state"], version=recorded_breaker["version"],
        changed_at=recorded_breaker["changed_at"], expires_at=recorded_breaker["expires_at"],
        previous_digest=recorded_breaker["previous_digest"], reason=recorded_breaker["reason"],
        signatures=tuple(recorded_breaker["signatures"]),
    )
    if _canonical(breaker.as_record()) != _canonical(recorded_breaker):
        raise M1Error("M2_BREAKER_RECORD_INVALID")
    verifier = IndependentSettlementEvidenceVerifier(provider, request["policy_identity"])
    verification = verifier.verify(
        proposal_hash=proposal_hash, proposal_payload=payload, signed_envelopes=request["signed_envelopes"],
        current_checkpoints=request["expected"], registry=registry, breaker=breaker, now=epoch,
    )
    remote_verification = remote["verification"]
    if (_canonical({k: v for k, v in verification.items() if k != "verified_at"})
            != _canonical({k: v for k, v in remote_verification.items() if k != "verified_at"})):
        raise M1Error("M2_INDEPENDENT_VERIFICATION_CONFLICT")
    verify_signer_intent_evidence(intent, payload, request, psbt_bytes)
    final = utc_now()
    if (final < now or final >= parse_time(bundle["grant"]["expires_at"])
            or final >= parse_time(intent["lease_expires_at"])
            or int(final.timestamp()) >= min(
                registry.expires_at, breaker.expires_at,
                *(e["expires_at"] for e in request["signed_envelopes"])
            )):
        raise M1Error("M2_AUTHORIZATION_NO_LONGER_CURRENT")
    # Recheck full policy freshness (not only the evidence expiration time).
    # This still does not constitute a reservation or execution claim.
    verifier.verify(
        proposal_hash=proposal_hash, proposal_payload=payload, signed_envelopes=request["signed_envelopes"],
        current_checkpoints=request["expected"], registry=registry, breaker=breaker,
        now=int(final.timestamp()),
    )
    final = utc_now()
    if final < now or abs(
        int(final.timestamp()) - remote_verification["verified_at"]
    ) > 5:
        raise M1Error("M2_WITNESS_VERIFICATION_TOO_OLD")
    # Repeat local grant verification after all independent checks.
    verify_bundle(bundle, signer_registry, now=final, expected_executor_id=expected_executor_id,
                  expected_fence=expected_fence, expected_authority_domain_id=FRESH_AUTHORITY_ID)
    return {
        "schema": "thronos/m2/independent-signer-verification/v1",
        "state": "independent_authorization_verified_only", "network": "regtest",
        "proposal_hash": proposal_hash, "request_digest": digest, "context_hash": context_hash,
        "authorization_ref": intent["authorization_ref"], "grant_hash": bundle["grant"]["grant_hash"],
        "signer_intent_hash": intent_hash(intent), "checked_at": int(final.timestamp()),
        "reservation": None, "execution_enabled": False, "signing_enabled": False, "broadcast_enabled": False,
    }


def verify_from_local_config(*, config, handoff, bundle, psbt_bytes):
    """Signer CLI boundary. Registry and pins are loaded from local provisioning."""
    if type(config) is not dict or config.get("authority_id") != FRESH_AUTHORITY_ID:
        raise M1Error("M2_FRESH_AUTHORITY_REQUIRED")
    cfg = config.get("m2_verification")
    if type(cfg) is not dict or set(cfg) != {
        "policy_path", "policy_fingerprint", "root_public_key_b64", "root_fingerprint", "witness",
    }:
        raise M1Error("M2_LOCAL_VERIFICATION_CONFIG_REQUIRED")
    provider = load_local_pinned_settlement_policy(
        cfg["policy_path"], independently_pinned_fingerprint=cfg["policy_fingerprint"])
    registry = load_current_pinned_registry(config["registry_file"], config["registry_pin_file"])
    witness = M2WitnessAdmissionClient(**cfg["witness"])
    return verify_signer_handoff(
        handoff=handoff, bundle=bundle, psbt_bytes=psbt_bytes, provider=provider, signer_registry=registry,
        root_public_key_b64=cfg["root_public_key_b64"], root_fingerprint=cfg["root_fingerprint"],
        witness=witness, expected_executor_id=config["single_executor_id"], expected_fence=config["fence_token"],
    )
