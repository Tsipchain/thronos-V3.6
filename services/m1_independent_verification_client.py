
"""Independent M1 proposal verification over authenticated loopback TLS.

This interface provides verification only. It cannot commit, reserve,
authorize, sign or broadcast a transaction.
"""

from __future__ import annotations

import hashlib
import hmac
import ssl
import time

from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import (
    Request,
    HTTPSHandler,
    HTTPRedirectHandler,
    ProxyHandler,
    build_opener,
)
from urllib.error import URLError, HTTPError

from services.settlement_intent_m1 import (
    M1Error,
    PROPOSAL_DOMAIN,
    INTENT_DOMAIN,
    _canonical,
    _sha256,
    _require_hash,
)

from thronos_regtest_settlement.security import strict_json


MAX_BODY = 1048576


class _NoRedirect(HTTPRedirectHandler):

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise M1Error("M1_VERIFICATION_REDIRECT_REJECTED")


class M1IndependentVerificationClient:

    def __init__(
        self,
        *,
        base_url,
        ca_file,
        ca_sha256,
        client_cert,
        client_key,
        policy_identity,
        timeout=10,
    ):
        parsed = urlsplit(base_url)

        if (
            parsed.scheme != "https"
            or parsed.hostname != "127.0.0.1"
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or parsed.path not in ("", "/")
            or parsed.port is None
            or not 1 <= parsed.port <= 65535
        ):
            raise M1Error("M1_VERIFICATION_LOOPBACK_URL_REQUIRED")

        if type(timeout) is not int or not 1 <= timeout <= 30:
            raise M1Error("M1_VERIFICATION_TIMEOUT_INVALID")

        _require_hash(ca_sha256, "M1_CA_PIN_INVALID")

        ca_bytes = Path(ca_file).read_bytes()

        if not hmac.compare_digest(
            hashlib.sha256(ca_bytes).hexdigest(),
            ca_sha256,
        ):
            raise M1Error("M1_CA_PIN_MISMATCH")

        required = {
            "policy_id",
            "policy_version",
            "policy_fingerprint",
            "service_id",
            "network",
        }

        if (
            type(policy_identity) is not dict
            or set(policy_identity) != required
            or any(
                type(value) is not str
                or not value
                for value in policy_identity.values()
            )
            or policy_identity["network"] != "regtest"
        ):
            raise M1Error("POLICY_REQUEST_IDENTITY_INVALID")

        _require_hash(
            policy_identity["policy_fingerprint"],
            "POLICY_REQUEST_FINGERPRINT_INVALID",
        )

        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)

        context.minimum_version = ssl.TLSVersion.TLSv1_3
        context.maximum_version = ssl.TLSVersion.TLSv1_3

        context.check_hostname = True
        context.verify_mode = ssl.CERT_REQUIRED

        context.load_verify_locations(
            cadata=ca_bytes.decode("ascii")
        )

        context.load_cert_chain(
            certfile=str(client_cert),
            keyfile=str(client_key),
        )

        self._tls_context = context
        self._opener = build_opener(
            ProxyHandler({}),
            _NoRedirect(),
            HTTPSHandler(context=context),
        )

        self._url = (
            base_url.rstrip("/")
            + "/m1/v3/evidence/verify"
        )

        self._identity = dict(policy_identity)
        self._timeout = timeout

    def verify_proposal(
        self,
        *,
        proposal_hash,
        proposal_payload,
        signed_envelopes,
        signed_manifest,
        signed_breaker,
    ):
        _require_hash(
            proposal_hash,
            "PROPOSAL_HASH_INVALID",
        )

        if type(proposal_payload) is not dict:
            raise M1Error("PROPOSAL_FIELDS_INVALID")

        if type(signed_envelopes) is not list:
            raise M1Error("EVIDENCE_ENVELOPE_LIST_INVALID")

        if (
            type(signed_manifest) is not dict
            or type(signed_breaker) is not dict
        ):
            raise M1Error("M1_GOVERNANCE_RECORD_INVALID")

        request = {
            "policy_identity": dict(self._identity),
            "proposal_hash": proposal_hash,
            "proposal_payload": proposal_payload,
            "signed_envelopes": signed_envelopes,
            "signed_manifest": signed_manifest,
            "signed_breaker": signed_breaker,
        }

        body = _canonical(request)

        if not 1 <= len(body) <= MAX_BODY:
            raise M1Error("M1_VERIFICATION_REQUEST_SIZE_INVALID")

        # Detach caller-owned mutable records.
        request = strict_json(body)
        payload = request["proposal_payload"]

        if (
            payload.get("schema")
            != "thronos/settlement-intent-proposal/v0.5.6.0-m1"
            or payload.get("proposal_state") != "proposed_only"
            or payload.get("network") != "regtest"
        ):
            raise M1Error("M1_PROPOSAL_SCOPE_INVALID")

        for field in (
            "authorization_grant",
            "reservation",
            "execution",
        ):
            if field not in payload or payload[field] is not None:
                raise M1Error("M1_EXECUTION_AUTHORITY_FORBIDDEN")

        for field in (
            "policy_id",
            "policy_version",
            "service_id",
            "network",
        ):
            if payload.get(field) != self._identity[field]:
                raise M1Error("POLICY_REQUEST_SCOPE_MISMATCH")

        if not hmac.compare_digest(
            _sha256(PROPOSAL_DOMAIN + _canonical(payload)),
            proposal_hash,
        ):
            raise M1Error("PROPOSAL_IMMUTABLE_HASH_MISMATCH")

        intent = payload.get("intent")

        if type(intent) is not dict:
            raise M1Error("INTENT_FIELDS_INVALID")

        intent_hash = _sha256(
            INTENT_DOMAIN + _canonical(intent)
        )

        if payload.get("intent_hash") != intent_hash:
            raise M1Error("INTENT_HASH_MISMATCH")

        envelopes = request["signed_envelopes"]

        if not 2 <= len(envelopes) <= 64:
            raise M1Error("EVIDENCE_SOURCE_THRESHOLD_NOT_MET")

        digests = []
        seen = set()

        for envelope in envelopes:
            if type(envelope) is not dict:
                raise M1Error("EVIDENCE_ENVELOPE_FIELDS_INVALID")

            sid = envelope.get("source_id")

            if type(sid) is not str or not sid or sid in seen:
                raise M1Error("EVIDENCE_SOURCE_ID_INVALID")

            seen.add(sid)

            digests.append(
                (sid, _sha256(_canonical(envelope)))
            )

        bundle_hash = _sha256(
            _canonical(sorted(digests))
        )

        if (
            payload.get("evidence_bundle_hash") != bundle_hash
            or payload.get("evidence_sources") != sorted(seen)
        ):
            raise M1Error("EVIDENCE_BUNDLE_MISMATCH")

        req = Request(
            self._url,
            data=body,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )

        started_at = int(time.time())

        try:
            with self._opener.open(
                req,
                timeout=self._timeout,
            ) as response:

                if response.status != 200:
                    raise M1Error("M1_VERIFICATION_REJECTED")

                if response.geturl() != self._url:
                    raise M1Error("M1_VERIFICATION_REDIRECT_REJECTED")

                if response.headers.get_content_type() != "application/json":
                    raise M1Error("M1_VERIFICATION_RESPONSE_INVALID")

                result_bytes = response.read(MAX_BODY + 1)

        except HTTPError as exc:
            exc.close()
            raise M1Error("M1_VERIFICATION_REJECTED") from exc

        except (URLError, TimeoutError, OSError) as exc:
            raise M1Error("M1_VERIFICATION_UNAVAILABLE") from exc

        finished_at = int(time.time())

        if finished_at < started_at:
            raise M1Error("M1_VERIFICATION_CLOCK_ROLLBACK")

        if not 1 <= len(result_bytes) <= MAX_BODY:
            raise M1Error("M1_VERIFICATION_RESPONSE_SIZE_INVALID")

        try:
            result = strict_json(result_bytes)
        except (ValueError, TypeError) as exc:
            raise M1Error("M1_VERIFICATION_RESPONSE_INVALID") from exc

        if (
            type(result) is not dict
            or set(result) != {"ok", "verification"}
            or result["ok"] is not True
        ):
            raise M1Error("M1_VERIFICATION_RESPONSE_INVALID")

        verification = result["verification"]

        expected = {
            "verified": True,
            "committed": False,
            "proposal_hash": proposal_hash,
            "policy_fingerprint": self._identity["policy_fingerprint"],
            "intent_hash": intent_hash,
            "evidence_bundle_hash": bundle_hash,
            "evidence_sources": sorted(seen),
            "authorization_grant": None,
            "reservation": None,
            "execution": None,
        }

        if (
            type(verification) is not dict
            or set(verification) != set(expected) | {"verified_at"}
        ):
            raise M1Error("M1_VERIFICATION_RESPONSE_INVALID")

        actual = {
            key: value
            for key, value in verification.items()
            if key != "verified_at"
        }

        if _canonical(actual) != _canonical(expected):
            raise M1Error("M1_VERIFICATION_ACK_BINDING_MISMATCH")

        verified_at = verification["verified_at"]

        if (
            type(verified_at) is not int
            or not started_at - 5 <= verified_at <= finished_at + 5
        ):
            raise M1Error("M1_VERIFICATION_ACK_TIME_INVALID")

        return dict(verification)


    def prepare_commit_request(
        self,
        *,
        proposal_hash,
        proposal_payload,
        signed_envelopes,
        signed_manifest,
        signed_breaker,
    ):
        """Commit an M1 evidence proposal, never a financial transaction.

        An exact retry is permitted to recover a durable historical
        receipt. A receipt is not a current authorization.
        """

        _require_hash(
            proposal_hash,
            "PROPOSAL_HASH_INVALID",
        )

        if type(proposal_payload) is not dict:
            raise M1Error("PROPOSAL_FIELDS_INVALID")

        if type(signed_envelopes) is not list:
            raise M1Error("EVIDENCE_ENVELOPE_LIST_INVALID")

        if (
            type(signed_manifest) is not dict
            or type(signed_breaker) is not dict
        ):
            raise M1Error("M1_GOVERNANCE_RECORD_INVALID")

        request = strict_json(_canonical({
            "request_version": 3,
            "policy_identity": dict(self._identity),
            "proposal_hash": proposal_hash,
            "proposal_payload": proposal_payload,
            "signed_envelopes": signed_envelopes,
            "signed_manifest": signed_manifest,
            "signed_breaker": signed_breaker,
        }))

        payload = request["proposal_payload"]

        if (
            payload.get("schema")
            != "thronos/settlement-intent-proposal/v0.5.6.0-m1"
            or payload.get("proposal_state") != "proposed_only"
            or payload.get("network") != "regtest"
        ):
            raise M1Error("M1_PROPOSAL_SCOPE_INVALID")

        for field in (
            "authorization_grant",
            "reservation",
            "execution",
        ):
            if field not in payload or payload[field] is not None:
                raise M1Error("M1_EXECUTION_AUTHORITY_FORBIDDEN")

        for field in (
            "policy_id",
            "policy_version",
            "service_id",
            "network",
        ):
            if payload.get(field) != self._identity[field]:
                raise M1Error("POLICY_REQUEST_SCOPE_MISMATCH")

        if not hmac.compare_digest(
            _sha256(PROPOSAL_DOMAIN + _canonical(payload)),
            proposal_hash,
        ):
            raise M1Error("PROPOSAL_IMMUTABLE_HASH_MISMATCH")

        intent = payload.get("intent")

        if type(intent) is not dict:
            raise M1Error("INTENT_FIELDS_INVALID")

        if payload.get("intent_hash") != _sha256(
            INTENT_DOMAIN + _canonical(intent)
        ):
            raise M1Error("INTENT_HASH_MISMATCH")

        from services.settlement_intent_m1 import (
            IndependentSettlementEvidenceVerifier,
        )

        decoder = IndependentSettlementEvidenceVerifier

        envelopes = request["signed_envelopes"]

        if not 2 <= len(envelopes) <= 64:
            raise M1Error("EVIDENCE_SOURCE_THRESHOLD_NOT_MET")

        digests = []
        seen = set()

        for record in envelopes:

            envelope = decoder.decode_envelope(record)

            if envelope.source_id in seen:
                raise M1Error("EVIDENCE_SOURCE_DUPLICATE")

            seen.add(envelope.source_id)

            digests.append(
                (envelope.source_id, envelope.digest)
            )

        if (
            payload.get("evidence_sources") != sorted(seen)
            or payload.get("evidence_bundle_hash")
            != _sha256(_canonical(sorted(digests)))
        ):
            raise M1Error("EVIDENCE_BUNDLE_MISMATCH")

        records = payload.get("source_checkpoints")

        if type(records) is not list or len(records) != len(seen):
            raise M1Error("M1_CHECKPOINT_FIELDS_INVALID")

        required = {
            "source_id",
            "expected_sequence",
            "expected_digest",
            "expected_proposal_hash",
            "sequence",
            "evidence_digest",
            "tip_height",
            "tip_hash",
            "anchor_height",
            "anchor_hash",
            "observed_at",
        }

        expected = {}
        target = {}

        for record in records:

            if type(record) is not dict or set(record) != required:
                raise M1Error("M1_CHECKPOINT_FIELDS_INVALID")

            sid = record["source_id"]

            if type(sid) is not str:
                raise M1Error("M1_CHECKPOINT_SOURCE_INVALID")

            if sid not in seen or sid in target:
                raise M1Error("M1_CHECKPOINT_SOURCE_INVALID")

            for field in (
                "sequence",
                "tip_height",
                "anchor_height",
                "observed_at",
            ):
                if type(record[field]) is not int:
                    raise M1Error("M1_CHECKPOINT_INTEGER_INVALID")

            for field in (
                "evidence_digest",
                "tip_hash",
                "anchor_hash",
            ):
                _require_hash(
                    record[field],
                    "M1_CHECKPOINT_DIGEST_INVALID",
                )

            previous = record["expected_sequence"]

            if previous is None:

                if (
                    record["sequence"] != 1
                    or record["expected_digest"] is not None
                    or record["expected_proposal_hash"] is not None
                ):
                    raise M1Error("M1_CHECKPOINT_GENESIS_INVALID")

                expected[sid] = None

            else:

                if (
                    type(previous) is not int
                    or previous < 1
                    or record["sequence"] != previous + 1
                ):
                    raise M1Error("M1_CHECKPOINT_SEQUENCE_INVALID")

                _require_hash(
                    record["expected_digest"],
                    "M1_CHECKPOINT_DIGEST_INVALID",
                )

                _require_hash(
                    record["expected_proposal_hash"],
                    "M1_CHECKPOINT_DIGEST_INVALID",
                )

                expected[sid] = {
                    "sequence": previous,
                    "evidence_digest": record["expected_digest"],
                    "tip_height": record["anchor_height"],
                    "tip_hash": record["anchor_hash"],
                    "proposal_hash": record["expected_proposal_hash"],
                }

            target[sid] = {
                "sequence": record["sequence"],
                "evidence_digest": record["evidence_digest"],
                "tip_height": record["tip_height"],
                "tip_hash": record["tip_hash"],
                "proposal_hash": proposal_hash,
            }

        if set(target) != seen:
            raise M1Error("M1_CHECKPOINT_COVERAGE_INVALID")

        request["expected"] = expected
        request["target"] = target

        body = _canonical(request)

        if not 1 <= len(body) <= MAX_BODY:
            raise M1Error("M1_COMMIT_REQUEST_SIZE_INVALID")

        request_digest = _sha256(
            b"thronos/m1/evidence-commit-request/v3"
            + bytes([10])
            + body
        )

        return request

    def commit_proposal(
        self, *,
        proposal_hash,
        proposal_payload,
        signed_envelopes,
        signed_manifest,
        signed_breaker,
    ):

        request = self.prepare_commit_request(
            proposal_hash=proposal_hash,
            proposal_payload=proposal_payload,
            signed_envelopes=signed_envelopes,
            signed_manifest=signed_manifest,
            signed_breaker=signed_breaker,
        )

        return self.submit_commit_request(request)

    def submit_commit_request(self, request):

        if type(request) is not dict:
            raise M1Error("M1_COMMIT_REQUEST_INVALID")

        request = strict_json(_canonical(request))

        fields = (
            "proposal_hash",
            "proposal_payload",
            "signed_envelopes",
            "signed_manifest",
            "signed_breaker",
        )

        if any(field not in request for field in fields):
            raise M1Error("M1_COMMIT_REQUEST_INVALID")

        rebuilt = self.prepare_commit_request(
            **{field: request[field] for field in fields}
        )

        if _canonical(rebuilt) != _canonical(request):
            raise M1Error("M1_COMMIT_REQUEST_BINDING_MISMATCH")

        body = _canonical(request)
        payload = request["proposal_payload"]
        proposal_hash = request["proposal_hash"]

        request_digest = _sha256(
            b"thronos/m1/evidence-commit-request/v3"
            + bytes([10])
            + body
        )


        suffix = "/m1/v3/evidence/verify"

        if not self._url.endswith(suffix):
            raise M1Error("M1_COMMIT_URL_INVALID")

        commit_url = (
            self._url[:-len(suffix)]
            + "/m1/v3/evidence/commit"
        )

        req = Request(
            commit_url,
            data=body,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )

        started_at = int(time.time())

        try:

            with self._opener.open(
                req,
                timeout=self._timeout,
            ) as response:

                if response.status != 200:
                    raise M1Error("M1_COMMIT_REJECTED")

                if response.geturl() != commit_url:
                    raise M1Error("M1_VERIFICATION_REDIRECT_REJECTED")

                if (
                    response.headers.get_content_type()
                    != "application/json"
                ):
                    raise M1Error("M1_COMMIT_RESPONSE_INVALID")

                response_bytes = response.read(MAX_BODY + 1)

        except HTTPError as exc:

            exc.close()

            raise M1Error("M1_COMMIT_REJECTED") from exc

        except (URLError, TimeoutError, OSError) as exc:

            # Commit may already have succeeded remotely.
            # Only an exact request retry is safe for recovery.

            raise M1Error(
                "M1_COMMIT_OUTCOME_UNCERTAIN"
            ) from exc

        finished_at = int(time.time())

        if finished_at < started_at:
            raise M1Error("M1_COMMIT_CLOCK_ROLLBACK")

        if not 1 <= len(response_bytes) <= MAX_BODY:
            raise M1Error("M1_COMMIT_RESPONSE_SIZE_INVALID")

        try:
            result = strict_json(response_bytes)

        except (ValueError, TypeError) as exc:
            raise M1Error(
                "M1_COMMIT_RESPONSE_INVALID"
            ) from exc

        required_response = {
            "ok",
            "committed",
            "request_version",
            "policy_fingerprint",
            "receipt",
            "authorization_grant",
            "reservation",
            "execution",
        }

        if (
            type(result) is not dict
            or set(result) != required_response
            or result["ok"] is not True
            or result["committed"] is not True
            or type(result["request_version"]) is not int
            or result["request_version"] != 3
            or result["policy_fingerprint"]
                != self._identity["policy_fingerprint"]
        ):
            raise M1Error("M1_COMMIT_RESPONSE_INVALID")

        for field in (
            "authorization_grant",
            "reservation",
            "execution",
        ):
            if result[field] is not None:
                raise M1Error("M1_EXECUTION_AUTHORITY_FORBIDDEN")

        receipt = result["receipt"]

        expected_receipt = {
            "proposal_hash": proposal_hash,
            "request_digest": request_digest,
            "registry_revision": payload.get(
                "trust_registry_revision"
            ),
            "registry_digest": payload.get(
                "trust_registry_digest"
            ),
            "root_fingerprint": payload.get(
                "trust_root_fingerprint"
            ),
            "breaker_version": payload.get(
                "circuit_breaker_version"
            ),
            "breaker_digest": payload.get(
                "circuit_breaker_digest"
            ),
        }

        if (
            type(receipt) is not dict
            or set(receipt)
                != set(expected_receipt) | {"committed_at"}
        ):
            raise M1Error("M1_COMMIT_RECEIPT_INVALID")

        for field in (
            "registry_revision",
            "breaker_version",
        ):
            if type(receipt[field]) is not int or receipt[field] < 1:
                raise M1Error("M1_COMMIT_RECEIPT_INVALID")

        for field in (
            "proposal_hash",
            "request_digest",
            "registry_digest",
            "root_fingerprint",
            "breaker_digest",
        ):
            _require_hash(
                receipt[field],
                "M1_COMMIT_RECEIPT_INVALID",
            )

        actual = {
            key: value
            for key, value in receipt.items()
            if key != "committed_at"
        }

        if _canonical(actual) != _canonical(expected_receipt):
            raise M1Error("M1_COMMIT_RECEIPT_BINDING_MISMATCH")

        committed_at = receipt["committed_at"]
        created_at = payload.get("created_at")

        if (
            type(created_at) is not int
            or created_at < 1
            or type(committed_at) is not int
            or committed_at < created_at
            or committed_at > finished_at + 5
        ):
            raise M1Error("M1_COMMIT_RECEIPT_TIME_INVALID")

        return dict(receipt)
