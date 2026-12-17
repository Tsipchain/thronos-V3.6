
"""Isolated regtest v3 coordinator with a durable proposal outbox."""

from __future__ import annotations

import hashlib
import hmac
import http.client
import json

from urllib.request import HTTPSHandler, ProxyHandler, build_opener

from services.btc_observer import BtcObserverStore, BtcObserverError

from services.settlement_intent_m1 import (
    SettlementIntentMonitor,
    PinnedSettlementPolicyProvider,
    M1Error,
    PROPOSAL_DOMAIN,
    _canonical,
    _sha256,
    _require_hash,
)

from services.m1_s1_witness import M1HttpsWitnessClient

from services.m1_independent_verification_client import (
    M1IndependentVerificationClient,
    _NoRedirect,
)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):

    def __init__(self, host, *, server_pin, **kwargs):
        self._server_pin = server_pin
        super().__init__(host, **kwargs)

    def connect(self):

        super().connect()

        try:

            cert = self.sock.getpeercert(binary_form=True)

            if not cert or not hmac.compare_digest(
                hashlib.sha256(cert).hexdigest(),
                self._server_pin,
            ):
                raise M1Error("M1_WITNESS_SERVER_PIN_MISMATCH")

            if self.sock.version() != "TLSv1.3":
                raise M1Error("M1_WITNESS_TLS_VERSION_INVALID")

        except BaseException:
            self.close()
            raise


class _PinnedHTTPSHandler(HTTPSHandler):

    def __init__(self, context, server_pin):
        super().__init__(context=context)
        self._server_pin = server_pin

    def https_open(self, request):

        def factory(host, **kwargs):
            return _PinnedHTTPSConnection(
                host,
                server_pin=self._server_pin,
                **kwargs,
            )

        return self.do_open(
            factory,
            request,
            context=self._context,
        )


class M1V3WitnessClient(
    M1IndependentVerificationClient,
    M1HttpsWitnessClient,
):

    def __init__(
        self, *,
        base_url,
        ca_file,
        ca_sha256,
        server_cert_sha256,
        client_cert,
        client_key,
        policy_identity,
        timeout=10,
    ):

        _require_hash(
            server_cert_sha256,
            "M1_WITNESS_SERVER_PIN_INVALID",
        )

        M1IndependentVerificationClient.__init__(
            self,
            base_url=base_url,
            ca_file=ca_file,
            ca_sha256=ca_sha256,
            client_cert=client_cert,
            client_key=client_key,
            policy_identity=policy_identity,
            timeout=timeout,
        )

        from urllib.parse import urlsplit

        parsed = urlsplit(base_url)

        self.host = parsed.hostname
        self.port = parsed.port
        self.context = self._tls_context
        self.server_pin = server_cert_sha256
        self.timeout = timeout

        self._opener = build_opener(
            ProxyHandler({}),
            _NoRedirect(),
            _PinnedHTTPSHandler(
                self._tls_context,
                server_cert_sha256,
            ),
        )

    def compare_and_advance_batch(self, *args, **kwargs):
        raise M1Error("M1_V3_LEGACY_CAS_FORBIDDEN")

    def read_all_checkpoints(self):

        response = self._request("GET", "/m1/v1/evidence")

        if set(response) != {"ok", "checkpoints"}:
            raise M1Error("M1_V3_CHECKPOINT_RESPONSE_INVALID")

        heads = response["checkpoints"]

        if type(heads) is not dict:
            raise M1Error("M1_V3_CHECKPOINT_RESPONSE_INVALID")

        for sid, row in heads.items():

            if type(sid) is not str or not sid:
                raise M1Error("M1_V3_CHECKPOINT_RESPONSE_INVALID")

            if type(row) is not dict or set(row) != {
                "sequence", "evidence_digest",
                "tip_height", "tip_hash", "proposal_hash",
            }:
                raise M1Error("M1_V3_CHECKPOINT_RESPONSE_INVALID")

            if (
                type(row["sequence"]) is not int
                or row["sequence"] < 1
                or type(row["tip_height"]) is not int
                or row["tip_height"] < 0
            ):
                raise M1Error("M1_V3_CHECKPOINT_RESPONSE_INVALID")

            for key in ("evidence_digest", "tip_hash", "proposal_hash"):
                _require_hash(
                    row[key],
                    "M1_V3_CHECKPOINT_RESPONSE_INVALID",
                )

        return heads


class VerifiedSettlementCoordinator(SettlementIntentMonitor):

    def __init__(self, *, provider, trust_registry, store, witness):

        if type(provider) is not PinnedSettlementPolicyProvider:
            raise M1Error("INDEPENDENT_POLICY_PROVIDER_REQUIRED")

        if type(store) is not BtcObserverStore:
            raise M1Error("M1_V3_STORE_REQUIRED")

        if type(witness) is not M1V3WitnessClient:
            raise M1Error("M1_V3_WITNESS_REQUIRED")

        identity = provider.policy_identity()

        if _canonical(identity) != _canonical(witness._identity):
            raise M1Error("M1_V3_POLICY_IDENTITY_MISMATCH")

        policy = provider.resolve(**identity)

        super().__init__(
            policy=policy,
            trust_registry=trust_registry,
            store=store,
            witness=witness,
        )

        self._provider = provider

    def propose_from_sources(self, *args, **kwargs):

        # Recover before selecting the next observer sequence.
        self._synchronize_witness()

        return super().propose_from_sources(*args, **kwargs)

    def _persist_proposal(
        self, advances, record, envelopes, circuit_breaker,
    ):

        request = self.witness.prepare_commit_request(
            proposal_hash=record["proposal_hash"],
            proposal_payload=json.loads(record["payload_json"]),
            signed_envelopes=[
                envelope.as_dict()
                for envelope in envelopes
            ],
            signed_manifest=self.trust_registry.export_signed_manifest(),
            signed_breaker=circuit_breaker.as_record(),
        )

        try:

            self.store.commit_m1_settlement_proposal(
                advances,
                record,
                v3_request=request,
            )

        except BtcObserverError as exc:
            raise M1Error("M1_V3_LOCAL_COMMIT_FAILED") from exc

        self._synchronize_witness()

        outbox = self.store.m1_v3_get_outbox(
            record["proposal_hash"]
        )

        if outbox is None or outbox["receipt_json"] is None:
            raise M1Error("M1_V3_DURABLE_ACK_REQUIRED")

    def _synchronize_witness(self):

        try:

            local, pending = self.store.m1_v3_snapshot()
            remote = self.witness.read_all_checkpoints()

            if pending is None:

                if _canonical(local) != _canonical(remote):
                    raise M1Error("M1_V3_WITNESS_HEAD_CONFLICT")

                return

            request = json.loads(pending["request_json"])

            if (
                _canonical(request).decode("ascii")
                    != pending["request_json"]
                or request["proposal_hash"] != pending["proposal_hash"]
                or _canonical(request["proposal_payload"]).decode("ascii")
                    != pending["payload_json"]
                or _sha256(
                    PROPOSAL_DOMAIN
                    + pending["payload_json"].encode("ascii")
                ) != pending["proposal_hash"]
                or _sha256(
                    b"thronos/m1/evidence-commit-request/v3"
                    + bytes([10])
                    + _canonical(request)
                ) != pending["request_digest"]
            ):
                raise M1Error("M1_V3_OUTBOX_INTEGRITY_FAILURE")

            if _canonical(request["policy_identity"]) != _canonical(
                self._provider.policy_identity()
            ):
                raise M1Error("M1_V3_POLICY_IDENTITY_MISMATCH")

            expected = request["expected"]
            target = request["target"]

            if not target or set(expected) != set(target):
                raise M1Error("M1_V3_OUTBOX_CHECKPOINT_CONFLICT")

            before = dict(local)

            for sid, checkpoint in target.items():

                if _canonical(local.get(sid)) != _canonical(checkpoint):
                    raise M1Error("M1_V3_LOCAL_HEAD_CONFLICT")

                if expected[sid] is None:
                    before.pop(sid, None)
                else:
                    before[sid] = expected[sid]

            # Only a complete predecessor or complete target is valid.
            if _canonical(remote) not in (
                _canonical(before),
                _canonical(local),
            ):
                raise M1Error("M1_V3_WITNESS_HEAD_CONFLICT")

            receipt = self.witness.submit_commit_request(request)

            confirmed = self.witness.read_all_checkpoints()

            if _canonical(confirmed) != _canonical(local):
                raise M1Error("M1_V3_WITNESS_ACK_HEAD_CONFLICT")

            self.store.m1_v3_acknowledge(
                pending["proposal_hash"],
                receipt,
            )

        except M1Error:
            raise

        except Exception as exc:
            raise M1Error("M1_V3_RECOVERY_REQUIRED") from exc

    def durable_receipt(self, proposal_hash):

        _require_hash(proposal_hash, "PROPOSAL_HASH_INVALID")

        self._synchronize_witness()

        row = self.store.m1_v3_get_outbox(proposal_hash)

        if row is None or row["receipt_json"] is None:
            raise M1Error("M1_V3_DURABLE_ACK_REQUIRED")

        return json.loads(row["receipt_json"])
