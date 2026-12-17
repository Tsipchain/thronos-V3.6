"""TLS 1.3 mTLS adapter for M1 evidence-only witness endpoints.

This client is deliberately separate from the v0550 execution witness client.
It can read and advance M1 observer checkpoints, registry high-water, and
circuit-breaker state only; it has no methods for execution authorization.
"""
from __future__ import annotations

import hashlib
import http.client
import ssl
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit

from thronos_regtest_settlement.security import canonical_json, strict_json

from .settlement_intent_m1 import WitnessCheckpoint


class M1WitnessError(RuntimeError):
    pass


class M1HttpsWitnessClient:
    _GET_PATHS = {"/m1/v1/evidence", "/m1/v1/registry", "/m1/v1/circuit-breaker"}
    _POST_PATHS = _GET_PATHS | {
        "/m1/v2/registry",
        "/m1/v2/circuit-breaker",
    }

    def __init__(self, base_url: str, *, ca_file: str | Path, ca_sha256: str,
                 server_cert_sha256: str, client_cert: str | Path, client_key: str | Path,
                 timeout: float = 5.0):
        parts = urlsplit(base_url)
        if (parts.scheme != "https" or not parts.hostname or parts.username or parts.password
                or parts.path not in {"", "/"} or parts.query or parts.fragment):
            raise M1WitnessError("m1_witness_url_invalid")
        ca_path = Path(ca_file)
        try:
            ca_digest = hashlib.sha256(ca_path.read_bytes()).hexdigest()
        except OSError as exc:
            raise M1WitnessError("m1_witness_ca_unavailable") from exc
        if ca_digest != ca_sha256.lower().removeprefix("sha256:"):
            raise M1WitnessError("m1_witness_ca_pin_mismatch")
        server_pin = server_cert_sha256.lower().removeprefix("sha256:")
        if len(server_pin) != 64 or any(c not in "0123456789abcdef" for c in server_pin):
            raise M1WitnessError("m1_witness_server_pin_invalid")
        context = ssl.create_default_context(cafile=str(ca_path))
        context.load_cert_chain(certfile=str(client_cert), keyfile=str(client_key))
        if not getattr(ssl, "HAS_TLSv1_3", False) or not hasattr(ssl.TLSVersion, "TLSv1_3"):
            raise M1WitnessError("m1_tls13_unavailable")
        context.minimum_version = ssl.TLSVersion.TLSv1_3
        self.host = parts.hostname
        self.port = parts.port or 443
        self.context = context
        self.server_pin = server_pin
        self.timeout = timeout

    def _request(self, method: str, path: str, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        allowed = self._GET_PATHS if method == "GET" else self._POST_PATHS
        if method not in {"GET", "POST"} or path not in allowed:
            raise M1WitnessError("m1_witness_endpoint_forbidden")
        body = canonical_json(dict(payload)) if payload is not None else None
        connection = http.client.HTTPSConnection(self.host, self.port, context=self.context, timeout=self.timeout)
        try:
            connection.connect()
            if connection.sock is None:
                raise M1WitnessError("m1_witness_tls_unavailable")
            certificate = connection.sock.getpeercert(binary_form=True)
            if hashlib.sha256(certificate).hexdigest() != self.server_pin:
                raise M1WitnessError("m1_witness_server_pin_mismatch")
            headers = {"Accept": "application/json"}
            if body is not None:
                headers["Content-Type"] = "application/json"
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                raise M1WitnessError("m1_witness_response_too_large")
            result = strict_json(raw)
            if not isinstance(result, dict):
                raise M1WitnessError("m1_witness_rejected")
            if response.status == 409 and method == "POST":
                if result.get("ok") is not False:
                    raise M1WitnessError("m1_witness_response_invalid")
                return result
            if response.status in {401, 403}:
                raise M1WitnessError("m1_witness_rejected")
            if response.status != 200:
                raise M1WitnessError("m1_witness_cas_conflict")
            if result.get("ok") is not True:
                raise M1WitnessError("m1_witness_rejected")
            return result
        except M1WitnessError:
            raise
        except (OSError, ssl.SSLError, http.client.HTTPException, ValueError) as exc:
            raise M1WitnessError("m1_witness_unavailable") from exc
        finally:
            connection.close()

    @staticmethod
    def _checkpoint(value: Mapping[str, Any] | None) -> WitnessCheckpoint | None:
        if value is None:
            return None
        try:
            return WitnessCheckpoint(
                sequence=int(value["sequence"]), evidence_digest=str(value["evidence_digest"]),
                tip_height=int(value["tip_height"]), tip_hash=str(value["tip_hash"]),
                proposal_hash=str(value["proposal_hash"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise M1WitnessError("m1_witness_response_invalid") from exc

    def source_ids(self) -> tuple[str, ...]:
        result = self._request("GET", "/m1/v1/evidence")
        checkpoints = result.get("checkpoints")
        if not isinstance(checkpoints, dict):
            raise M1WitnessError("m1_witness_response_invalid")
        return tuple(sorted(checkpoints))

    def read_checkpoint(self, source_id: str) -> WitnessCheckpoint | None:
        result = self._request("GET", "/m1/v1/evidence")
        checkpoints = result.get("checkpoints")
        if not isinstance(checkpoints, dict):
            raise M1WitnessError("m1_witness_response_invalid")
        return self._checkpoint(checkpoints.get(source_id))

    def compare_and_advance_batch(self, expected: Mapping[str, WitnessCheckpoint | None],
                                  target: Mapping[str, WitnessCheckpoint], *, proposal_hash: str) -> bool:
        def encode(checkpoint: WitnessCheckpoint | None) -> dict[str, Any] | None:
            if checkpoint is None:
                return None
            return {
                "sequence": checkpoint.sequence, "evidence_digest": checkpoint.evidence_digest,
                "tip_height": checkpoint.tip_height, "tip_hash": checkpoint.tip_hash,
                "proposal_hash": checkpoint.proposal_hash,
            }
        try:
            result = self._request("POST", "/m1/v1/evidence", {
                "expected": {key: encode(value) for key, value in expected.items()},
                "target": {key: encode(value) for key, value in target.items()},
                "proposal_hash": proposal_hash,
            })
        except M1WitnessError as exc:
            if str(exc) == "m1_witness_cas_conflict":
                return False
            raise
        return result.get("ok") is True

    def read_m1_registry_state(self) -> Mapping[str, Any] | None:
        result = self._request("GET", "/m1/v1/registry")
        state = result.get("state")
        if state is not None and not isinstance(state, dict):
            raise M1WitnessError("m1_witness_response_invalid")
        return state

    def compare_and_set_m1_registry(self, expected: Mapping[str, Any] | None,
                                    target: Mapping[str, Any]) -> bool:
        try:
            result = self._request("POST", "/m1/v1/registry", {"expected": expected, "target": dict(target)})
            return result.get("ok") is True
        except M1WitnessError as exc:
            if str(exc) == "m1_witness_cas_conflict":
                return False
            raise

    def compare_and_set_m1_signed_registry(
        self, expected: Mapping[str, Any] | None,
        target: Mapping[str, Any], *,
        signed_manifest: Mapping[str, Any],
    ) -> bool:
        if not isinstance(signed_manifest, Mapping):
            raise M1WitnessError("m1_signed_manifest_required")
        if not signed_manifest.get("signature_b64"):
            raise M1WitnessError("m1_signed_manifest_required")

        result = self._request("POST", "/m1/v2/registry", {
            "expected": expected,
            "target": dict(target),
            "signed_manifest": dict(signed_manifest),
        })

        if result.get("ok") is False:
            return False
        if result.get("manifest_verified") is not True:
            raise M1WitnessError("m1_manifest_verification_unconfirmed")
        return result.get("ok") is True

    def read_m1_circuit_breaker(self) -> Mapping[str, Any] | None:
        result = self._request("GET", "/m1/v1/circuit-breaker")
        state = result.get("state")
        if state is not None and not isinstance(state, dict):
            raise M1WitnessError("m1_witness_response_invalid")
        return state

    def compare_and_set_m1_signed_circuit_breaker(
        self, expected: Mapping[str, Any] | None,
        target: Mapping[str, Any], *,
        signed_manifest: Mapping[str, Any],
    ) -> bool:
        if not isinstance(signed_manifest, Mapping):
            raise M1WitnessError("m1_signed_manifest_required")

        signature = signed_manifest.get("signature_b64")

        if not isinstance(signature, str) or not signature:
            raise M1WitnessError("m1_signed_manifest_required")

        if not isinstance(target, Mapping):
            raise M1WitnessError("m1_signed_breaker_required")

        payload = target.get("payload")

        if not isinstance(payload, Mapping):
            raise M1WitnessError("m1_signed_breaker_required")

        signatures = payload.get("signatures")

        if not isinstance(signatures, list) or not signatures:
            raise M1WitnessError("m1_signed_breaker_required")

        result = self._request(
            "POST",
            "/m1/v2/circuit-breaker",
            {
                "expected": expected,
                "target": dict(target),
                "signed_manifest": dict(signed_manifest),
            },
        )

        if result.get("ok") is False:
            return False

        if (
            result.get("ok") is not True
            or result.get("breaker_verified") is not True
        ):
            raise M1WitnessError(
                "m1_breaker_verification_unconfirmed"
            )

        return True

    def compare_and_set_m1_circuit_breaker(self, expected: Mapping[str, Any] | None,
                                           target: Mapping[str, Any]) -> bool:
        try:
            result = self._request("POST", "/m1/v1/circuit-breaker", {"expected": expected, "target": dict(target)})
            return result.get("ok") is True
        except M1WitnessError as exc:
            if str(exc) == "m1_witness_cas_conflict":
                return False
            raise
