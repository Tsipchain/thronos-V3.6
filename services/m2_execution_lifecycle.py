
"""Durable M2 preflight lifecycle.

This milestone cannot authorize, reserve, sign or broadcast.
Future execution transitions require a separate security contract.
"""

from __future__ import annotations

import json
import time

from services.settlement_intent_m1 import (
    M1Error,
    PROPOSAL_DOMAIN,
    _canonical,
    _sha256,
    _require_hash,
)

from services.m2_execution_admission import (
    M2ExecutionAdmissionController,
    ADMISSION_DOMAIN,
)

from services.m1_verified_coordinator import (
    VerifiedSettlementCoordinator,
)


SCHEMA = """
CREATE TABLE IF NOT EXISTS btc_m2_preflight_records (
    proposal_hash TEXT PRIMARY KEY
        REFERENCES btc_m1_v3_outbox(proposal_hash),
    admission_hash TEXT NOT NULL UNIQUE,
    admission_json TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    intent_hash TEXT NOT NULL,
    policy_fingerprint TEXT NOT NULL,
    recorded_at INTEGER NOT NULL CHECK(recorded_at > 0),
    state TEXT NOT NULL CHECK(state = 'preflight_only'),
    CHECK(length(proposal_hash) = 64),
    CHECK(length(admission_hash) = 64),
    CHECK(length(request_digest) = 64),
    CHECK(length(intent_hash) = 64),
    CHECK(length(policy_fingerprint) = 64)
);

CREATE TRIGGER IF NOT EXISTS btc_m2_preflight_no_update
BEFORE UPDATE ON btc_m2_preflight_records
BEGIN
    SELECT RAISE(ABORT, 'm2_preflight_immutable');
END;

CREATE TRIGGER IF NOT EXISTS btc_m2_preflight_no_delete
BEFORE DELETE ON btc_m2_preflight_records
BEGIN
    SELECT RAISE(ABORT, 'm2_preflight_immutable');
END;

CREATE TRIGGER IF NOT EXISTS btc_m2_preflight_no_replace
BEFORE INSERT ON btc_m2_preflight_records
WHEN EXISTS (
    SELECT 1 FROM btc_m2_preflight_records
    WHERE proposal_hash = NEW.proposal_hash
       OR admission_hash = NEW.admission_hash
)
BEGIN
    SELECT RAISE(ABORT, 'm2_preflight_immutable');
END;
"""


class M2ExecutionLifecycle:

    def __init__(self, *, coordinator):

        if type(coordinator) is not VerifiedSettlementCoordinator:
            raise M1Error("M2_VERIFIED_COORDINATOR_REQUIRED")

        if coordinator.policy.network != "regtest":
            raise M1Error("M2_REGTEST_REQUIRED")

        self._coordinator = coordinator
        self._store = coordinator.store

        self._admission = M2ExecutionAdmissionController(
            coordinator=coordinator
        )

        with self._store._connect() as con:
            con.executescript(
                "BEGIN IMMEDIATE;" + SCHEMA + "COMMIT;"
            )

    @staticmethod
    def _validate_record(record):

        required = {
            "schema", "network", "state",
            "proposal_hash", "intent_hash",
            "request_digest", "policy_fingerprint",
            "registry_digest", "breaker_digest",
            "receipt_digest", "checked_at",
            "authorization_grant", "reservation",
            "signing_enabled", "broadcast_enabled",
            "execution_enabled",
        }

        if type(record) is not dict or set(record) != required:
            raise M1Error("M2_PREFLIGHT_SCHEMA_INVALID")

        if (
            record["schema"] != "thronos/m2/execution-admission/v1"
            or record["network"] != "regtest"
            or record["state"] != "preflight_only"
        ):
            raise M1Error("M2_PREFLIGHT_SCOPE_INVALID")

        for key in (
            "authorization_grant",
            "reservation",
        ):
            if record[key] is not None:
                raise M1Error("M2_AUTHORITY_FORBIDDEN")

        for key in (
            "signing_enabled",
            "broadcast_enabled",
            "execution_enabled",
        ):
            if record[key] is not False:
                raise M1Error("M2_EXECUTION_FORBIDDEN")

        for key in (
            "proposal_hash",
            "intent_hash",
            "request_digest",
            "policy_fingerprint",
            "registry_digest",
            "breaker_digest",
            "receipt_digest",
        ):
            _require_hash(
                record[key],
                "M2_PREFLIGHT_DIGEST_INVALID",
            )

        if (
            type(record["checked_at"]) is not int
            or record["checked_at"] < 1
        ):
            raise M1Error("M2_PREFLIGHT_TIME_INVALID")

    @staticmethod
    def _verify_local_binding(con, record):

        row = con.execute(
            "SELECT o.*, p.payload_json "
            "FROM btc_m1_v3_outbox o "
            "JOIN btc_m1_settlement_proposals p "
            "ON o.proposal_hash=p.proposal_hash "
            "WHERE o.proposal_hash=?",
            (record["proposal_hash"],),
        ).fetchone()

        if row is None or row["receipt_json"] is None:
            raise M1Error("M2_ACKNOWLEDGED_M1_REQUIRED")

        request = json.loads(row["request_json"])
        receipt = json.loads(row["receipt_json"])
        payload = json.loads(row["payload_json"])

        if (
            _canonical(request).decode("ascii") != row["request_json"]
            or _canonical(receipt).decode("ascii") != row["receipt_json"]
            or _canonical(payload).decode("ascii") != row["payload_json"]
        ):
            raise M1Error("M2_NONCANONICAL_M1_RECORD")

        if _sha256(
            PROPOSAL_DOMAIN + _canonical(payload)
        ) != record["proposal_hash"]:
            raise M1Error("M2_PROPOSAL_BINDING_MISMATCH")

        if (
            request.get("request_version") != 3
            or request["proposal_hash"] != record["proposal_hash"]
            or _canonical(request["proposal_payload"])
                != _canonical(payload)
        ):
            raise M1Error("M2_REQUEST_BINDING_MISMATCH")

        digest = _sha256(
            b"thronos/m1/evidence-commit-request/v3"
            + bytes([10])
            + _canonical(request)
        )

        if (
            digest != row["request_digest"]
            or digest != record["request_digest"]
            or digest != receipt["request_digest"]
            or receipt["proposal_hash"] != record["proposal_hash"]
            or _sha256(_canonical(receipt))
                != record["receipt_digest"]
            or payload["intent_hash"] != record["intent_hash"]
            or request["policy_identity"]["policy_fingerprint"]
                != record["policy_fingerprint"]
            or payload["trust_registry_digest"]
                != record["registry_digest"]
            or payload["circuit_breaker_digest"]
                != record["breaker_digest"]
        ):
            raise M1Error("M2_DURABLE_BINDING_MISMATCH")

        return request

    @staticmethod
    def _verify_local_heads(con, request):

        if con.execute(
            "SELECT 1 FROM btc_m1_v3_outbox "
            "WHERE receipt_json IS NULL LIMIT 1"
        ).fetchone() is not None:
            raise M1Error("M2_PENDING_M1_REQUEST")

        for source_id, target in request["target"].items():

            actual = con.execute(
                "SELECT sequence,evidence_digest,"
                "tip_height,tip_hash,proposal_hash "
                "FROM btc_m1_evidence_cursor "
                "WHERE source_id=?",
                (source_id,),
            ).fetchone()

            if actual is None or _canonical(
                dict(actual)
            ) != _canonical(target):
                raise M1Error("M2_LOCAL_HEAD_CHANGED")

    @classmethod
    def _decode_row(cls, row):

        record = json.loads(row["admission_json"])

        cls._validate_record(record)

        digest = _sha256(
            ADMISSION_DOMAIN + _canonical(record)
        )

        if (
            digest != row["admission_hash"]
            or _canonical(record).decode("ascii")
                != row["admission_json"]
            or record["proposal_hash"] != row["proposal_hash"]
            or record["intent_hash"] != row["intent_hash"]
            or record["request_digest"] != row["request_digest"]
            or record["policy_fingerprint"] != row["policy_fingerprint"]
            or row["state"] != "preflight_only"
            or row["recorded_at"] < record["checked_at"]
        ):
            raise M1Error("M2_PERSISTED_PREFLIGHT_CONFLICT")

        return {
            "admission_hash": digest,
            "admission": record,
            "recorded_at": row["recorded_at"],
            "historical_only": True,
            "execution_enabled": False,
        }

    def get_record(self, proposal_hash):

        _require_hash(
            proposal_hash,
            "M2_PROPOSAL_HASH_INVALID",
        )

        with self._store._connect() as con:

            con.execute("BEGIN")

            row = con.execute(
                "SELECT * FROM btc_m2_preflight_records "
                "WHERE proposal_hash=?",
                (proposal_hash,),
            ).fetchone()

            if row is None:
                return None

            result = self._decode_row(row)

            self._verify_local_binding(
                con,
                result["admission"],
            )

            return result

    def record_preflight(self, proposal_hash):

        _require_hash(
            proposal_hash,
            "M2_PROPOSAL_HASH_INVALID",
        )

        existing = self.get_record(proposal_hash)

        if existing is not None:
            return existing

        prepared = self._admission.prepare_admission(
            proposal_hash
        )

        record = prepared["admission"]

        self._validate_record(record)

        if record["proposal_hash"] != proposal_hash:
            raise M1Error("M2_PROPOSAL_BINDING_MISMATCH")

        canonical = _canonical(record)

        digest = _sha256(
            ADMISSION_DOMAIN + canonical
        )

        if digest != prepared["admission_hash"]:
            raise M1Error("M2_ADMISSION_HASH_MISMATCH")

        with self._store._connect() as con:

            con.execute("BEGIN IMMEDIATE")

            existing = con.execute(
                "SELECT * FROM btc_m2_preflight_records "
                "WHERE proposal_hash=?",
                (proposal_hash,),
            ).fetchone()

            request = self._verify_local_binding(
                con,
                record,
            )

            if existing is not None:

                result = self._decode_row(existing)

                self._verify_local_binding(
                    con,
                    result["admission"],
                )

                return result

            self._verify_local_heads(con, request)

            now = int(time.time())

            if now < record["checked_at"]:
                raise M1Error("M2_CLOCK_ROLLBACK")

            if now - record["checked_at"] > 5:
                raise M1Error("M2_PREFLIGHT_EXPIRED")

            identity = self._coordinator._provider.policy_identity()

            policy = self._coordinator._provider.resolve(
                **identity
            )

            if identity["policy_fingerprint"] != record["policy_fingerprint"]:
                raise M1Error("M2_POLICY_CHANGED")

            payload = request["proposal_payload"]

            if now - payload["created_at"] > policy.max_evidence_age_seconds:
                raise M1Error("M2_PROPOSAL_STALE")

            if now >= request["signed_breaker"]["expires_at"]:
                raise M1Error("M2_BREAKER_EXPIRED")

            for envelope in request["signed_envelopes"]:

                if (
                    now >= envelope["expires_at"]
                    or now - envelope["observed_at"]
                        > policy.max_evidence_age_seconds
                ):
                    raise M1Error("M2_EVIDENCE_STALE")

            con.execute(
                "INSERT INTO btc_m2_preflight_records "
                "(proposal_hash,admission_hash,admission_json,"
                "request_digest,intent_hash,policy_fingerprint,"
                "recorded_at,state) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    proposal_hash,
                    digest,
                    canonical.decode("ascii"),
                    record["request_digest"],
                    record["intent_hash"],
                    record["policy_fingerprint"],
                    now,
                    "preflight_only",
                ),
            )

            row = con.execute(
                "SELECT * FROM btc_m2_preflight_records "
                "WHERE proposal_hash=?",
                (proposal_hash,),
            ).fetchone()

            result = self._decode_row(row)

            con.commit()

            return result

    def execution_status(self, proposal_hash):

        recorded = self.get_record(proposal_hash)

        return {
            "proposal_hash": proposal_hash,
            "network": "regtest",
            "state": (
                "PREFLIGHT_RECORDED"
                if recorded is not None
                else "PREFLIGHT_NOT_RECORDED"
            ),
            "historical_only": True,
            "authorization_grant": None,
            "reservation": None,
            "signing_enabled": False,
            "broadcast_enabled": False,
            "execution_enabled": False,
        }
