"""Independent, read-only Regtest observer evidence publisher.

Bitcoin state is obtained through an injected allowlisted RPC client. Signing
is delegated to an OS/hardware key handle; this module never loads a private
key. Publication sequences and envelope digests are atomically persisted in the
existing BTC observer database.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import base64
import json
import re
import time
from typing import Any, Mapping, Protocol

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from services.btc_observer import BtcObserverError, BtcObserverStore
from services.settlement_intent_m1 import (
    EvidenceKey, M1Error, SignedEvidenceEnvelope, ZERO_DIGEST,
)

_TXID = re.compile(r"^[0-9a-f]{64}$")
_ALLOWED_RPC_METHODS = frozenset({"getblockchaininfo", "getblockcount", "getblockhash", "gettxout", "scantxoutset"})


class EvidencePublisherError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class ReadOnlyBitcoinRpc(Protocol):
    def call(self, method: str, params: list[Any]) -> Any: ...


class ObserverSignerHandle(Protocol):
    """OS/hardware signer interface; implementations expose public key only."""
    def public_key_bytes(self) -> bytes: ...
    def sign(self, message: bytes) -> bytes: ...


class AccountingEvidenceSource(Protocol):
    def read(self, *, tip_height: int, tip_hash: str) -> Mapping[str, Any]: ...


class BitcoinCoreRegtestSnapshotSource:
    """Read exact UTXO and descriptor reserve state from Bitcoin Core Regtest."""

    def __init__(self, rpc: ReadOnlyBitcoinRpc, *, service_id: str,
                 reserve_domain: str, accounting_domain: str,
                 reserve_descriptor: str, input_txid: str, input_vout: int,
                 reserve_state_source: AccountingEvidenceSource,
                 accounting_source: AccountingEvidenceSource):
        if not service_id or not reserve_domain or not accounting_domain or reserve_domain == accounting_domain:
            raise EvidencePublisherError("evidence_domain_config_invalid")
        if not reserve_descriptor or len(reserve_descriptor) > 1024:
            raise EvidencePublisherError("reserve_descriptor_invalid")
        if (not isinstance(input_txid, str) or not _TXID.fullmatch(input_txid)
                or isinstance(input_vout, bool) or not isinstance(input_vout, int) or input_vout < 0):
            raise EvidencePublisherError("evidence_outpoint_invalid")
        self.rpc = rpc
        self.service_id = service_id
        self.reserve_domain = reserve_domain
        self.accounting_domain = accounting_domain
        self.reserve_descriptor = reserve_descriptor
        self.input_txid = input_txid
        self.input_vout = input_vout
        self.reserve_state_source = reserve_state_source
        self.accounting_source = accounting_source

    def _call(self, method: str, params: list[Any]) -> Any:
        if method not in _ALLOWED_RPC_METHODS:
            raise EvidencePublisherError("rpc_method_not_allowlisted")
        try:
            return self.rpc.call(method, params)
        except Exception as exc:
            raise EvidencePublisherError("bitcoin_observer_unavailable") from exc

    @staticmethod
    def _sats(value: object, code: str, *, allow_zero: bool = True) -> int:
        try:
            btc = Decimal(str(value))
            sats = btc * Decimal(100_000_000)
            if not btc.is_finite() or sats != sats.to_integral_value() or sats < 0 or (not allow_zero and sats == 0):
                raise ValueError
            return int(sats)
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise EvidencePublisherError(code) from exc

    def snapshot(self) -> dict[str, Any]:
        info = self._call("getblockchaininfo", [])
        if not isinstance(info, dict) or info.get("chain") != "regtest" or info.get("initialblockdownload") is True:
            raise EvidencePublisherError("bitcoin_network_or_sync_invalid")
        height = self._call("getblockcount", [])
        if isinstance(height, bool) or not isinstance(height, int) or height < 1:
            raise EvidencePublisherError("bitcoin_tip_invalid")
        tip_hash = str(self._call("getblockhash", [height]) or "").lower()
        anchor_height = height - 1
        anchor_hash = str(self._call("getblockhash", [anchor_height]) or "").lower()
        if not _TXID.fullmatch(tip_hash) or not _TXID.fullmatch(anchor_hash):
            raise EvidencePublisherError("bitcoin_chain_anchor_invalid")

        raw_utxo = self._call("gettxout", [self.input_txid, self.input_vout, False])
        if not isinstance(raw_utxo, dict):
            raise EvidencePublisherError("reserve_outpoint_unavailable")
        confirmations = raw_utxo.get("confirmations")
        if isinstance(confirmations, bool) or not isinstance(confirmations, int) or confirmations < 1 or confirmations > height:
            raise EvidencePublisherError("reserve_outpoint_confirmations_invalid")
        if str(raw_utxo.get("bestblock", "")).lower() != tip_hash:
            raise EvidencePublisherError("reserve_outpoint_tip_mismatch")
        script = raw_utxo.get("scriptPubKey")
        input_script = script.get("hex") if isinstance(script, dict) else None
        if not isinstance(input_script, str) or not re.fullmatch(r"(?:[0-9a-f]{2})+", input_script):
            raise EvidencePublisherError("reserve_outpoint_script_invalid")
        input_amount = self._sats(raw_utxo.get("value"), "reserve_outpoint_amount_invalid", allow_zero=False)
        block_height = height - confirmations + 1
        block_hash = str(self._call("getblockhash", [block_height]) or "").lower()
        if not _TXID.fullmatch(block_hash):
            raise EvidencePublisherError("reserve_outpoint_block_invalid")

        scan = self._call("scantxoutset", ["start", [self.reserve_descriptor]])
        if (not isinstance(scan, dict) or scan.get("success") is not True
                or scan.get("height") != height or str(scan.get("bestblock", "")).lower() != tip_hash):
            raise EvidencePublisherError("reserve_scan_stale_or_incomplete")
        unspents = scan.get("unspents")
        if not isinstance(unspents, list) or any(not isinstance(row, dict) for row in unspents):
            raise EvidencePublisherError("reserve_scan_invalid")
        # A scan total alone cannot establish that the authorized input belongs
        # to this reserve. Validate every outpoint before counting it once.
        seen = set()
        confirmed_sats = 0
        input_found = False
        for row in unspents:
            txid, vout, row_height = row.get("txid"), row.get("vout"), row.get("height")
            script_hex = row.get("scriptPubKey")
            if (not isinstance(txid, str) or not _TXID.fullmatch(txid)
                    or isinstance(vout, bool) or not isinstance(vout, int) or not 0 <= vout <= 0xffffffff
                    or isinstance(row_height, bool) or not isinstance(row_height, int)
                    or not 0 <= row_height <= height
                    or not isinstance(script_hex, str) or not re.fullmatch(r"(?:[0-9a-f]{2})+", script_hex)):
                raise EvidencePublisherError("reserve_scan_outpoint_invalid")
            outpoint = (txid, vout)
            if outpoint in seen:
                raise EvidencePublisherError("reserve_scan_duplicate_outpoint")
            seen.add(outpoint)
            amount = self._sats(row.get("amount"), "reserve_scan_amount_invalid", allow_zero=False)
            confirmed_sats += amount
            if outpoint == (self.input_txid, self.input_vout):
                if (amount != input_amount or row_height != block_height
                        or script_hex != input_script):
                    raise EvidencePublisherError("reserve_scan_input_mismatch")
                input_found = True
        if not input_found:
            raise EvidencePublisherError("reserve_scan_input_not_in_domain")
        if self._sats(scan.get("total_amount"), "reserve_scan_total_invalid") != confirmed_sats:
            raise EvidencePublisherError("reserve_scan_total_mismatch")

        reserve_state = self.reserve_state_source.read(tip_height=height, tip_hash=tip_hash)
        if not isinstance(reserve_state, Mapping):
            raise EvidencePublisherError("reserve_state_evidence_invalid")
        if reserve_state.get("domain_id") != self.reserve_domain or reserve_state.get("observed_tip_hash") != tip_hash:
            raise EvidencePublisherError("reserve_state_scope_or_tip_mismatch")
        reserved_sats = reserve_state.get("reserved_sats")
        if isinstance(reserved_sats, bool) or not isinstance(reserved_sats, int) or reserved_sats < 0 or reserved_sats > confirmed_sats:
            raise EvidencePublisherError("reserve_state_amount_invalid")

        accounting = self.accounting_source.read(tip_height=height, tip_hash=tip_hash)
        if not isinstance(accounting, Mapping):
            raise EvidencePublisherError("accounting_evidence_invalid")
        if accounting.get("domain_id") != self.accounting_domain or accounting.get("observed_tip_hash") != tip_hash:
            raise EvidencePublisherError("accounting_evidence_scope_or_tip_mismatch")
        for name in ("payable_sats", "reserved_sats", "version"):
            value = accounting.get(name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise EvidencePublisherError("accounting_evidence_value_invalid")

        return {
            "service_id": self.service_id,
            "network": "regtest",
            "chain": {"tip_height": height, "tip_hash": tip_hash,
                      "anchor_height": anchor_height, "anchor_hash": anchor_hash},
            "outpoint": {"txid": self.input_txid, "vout": self.input_vout,
                         "amount_sats": input_amount, "confirmations": confirmations,
                         "block_height": block_height, "block_hash": block_hash},
            "reserve": {"domain_id": self.reserve_domain, "confirmed_sats": confirmed_sats,
                        "reserved_sats": reserved_sats, "observed_tip_hash": tip_hash},
            "accounting": {"domain_id": self.accounting_domain,
                           "payable_sats": accounting["payable_sats"],
                           "reserved_sats": accounting["reserved_sats"],
                           "version": accounting["version"],
                           "observed_tip_hash": tip_hash},
        }


class IndependentEvidencePublisher:
    """Publish and serve strictly monotonic independently signed envelopes."""

    def __init__(self, *, source_id: str, key_id: str, service_id: str,
                 evidence_key: EvidenceKey, signer: ObserverSignerHandle,
                 snapshot_source: BitcoinCoreRegtestSnapshotSource,
                 store: BtcObserverStore, ttl_seconds: int = 45,
                 clock=time.time):
        if (evidence_key.source_id != source_id or evidence_key.key_id != key_id
                or service_id not in evidence_key.service_ids or evidence_key.network != "regtest"):
            raise EvidencePublisherError("evidence_signer_identity_mismatch")
        if not 1 <= ttl_seconds <= 600:
            raise EvidencePublisherError("evidence_ttl_invalid")
        try:
            public = signer.public_key_bytes()
        except Exception as exc:
            raise EvidencePublisherError("evidence_signer_unavailable") from exc
        expected = base64.b64decode(evidence_key.public_key_b64, validate=True)
        if public != expected or __import__("hashlib").sha256(public).hexdigest() != evidence_key.fingerprint:
            raise EvidencePublisherError("evidence_signer_public_key_mismatch")
        self.source_id, self.key_id, self.service_id = source_id, key_id, service_id
        self.evidence_key, self.signer = evidence_key, signer
        self.snapshot_source, self.store = snapshot_source, store
        self.ttl_seconds, self.clock = ttl_seconds, clock

    def publish(self, *, now: int | None = None) -> SignedEvidenceEnvelope:
        observed_at = int(self.clock()) if now is None else int(now)
        if observed_at < self.evidence_key.not_before or observed_at >= self.evidence_key.not_after:
            raise EvidencePublisherError("evidence_signer_key_expired")
        head = self.store.m1_observer_head(self.source_id)
        previous_sequence = int(head["sequence"]) if head else 0
        previous_digest = str(head["evidence_digest"]) if head else ZERO_DIGEST
        sequence = previous_sequence + 1
        try:
            payload = self.snapshot_source.snapshot()
            placeholder = SignedEvidenceEnvelope.create(
                source_id=self.source_id, key_id=self.key_id, network="regtest",
                service_id=self.service_id, sequence=sequence,
                previous_digest=previous_digest, observed_at=observed_at,
                expires_at=observed_at + self.ttl_seconds, payload=payload,
                signature_b64=base64.b64encode(bytes(64)).decode("ascii"),
            )
            signature = self.signer.sign(placeholder.signing_bytes())
            if not isinstance(signature, bytes) or len(signature) != 64:
                raise EvidencePublisherError("evidence_signer_signature_invalid")
            Ed25519PublicKey.from_public_bytes(self.signer.public_key_bytes()).verify(signature, placeholder.signing_bytes())
            envelope = SignedEvidenceEnvelope.create(
                source_id=self.source_id, key_id=self.key_id, network="regtest",
                service_id=self.service_id, sequence=sequence,
                previous_digest=previous_digest, observed_at=observed_at,
                expires_at=observed_at + self.ttl_seconds, payload=payload,
                signature_b64=base64.b64encode(signature).decode("ascii"),
            )
            self.store.commit_m1_observer_publication(
                source_id=self.source_id, sequence=sequence,
                expected_sequence=previous_sequence, expected_digest=previous_digest,
                previous_digest=previous_digest, evidence_digest=envelope.digest,
                tip_height=payload["chain"]["tip_height"], tip_hash=payload["chain"]["tip_hash"],
                envelope_json=json.dumps(envelope.as_dict(), sort_keys=True, separators=(",", ":")),
            )
            return envelope
        except EvidencePublisherError:
            raise
        except (InvalidSignature, KeyError, TypeError, ValueError, BtcObserverError, M1Error) as exc:
            raise EvidencePublisherError("evidence_publication_failed_closed") from exc
        except Exception as exc:
            raise EvidencePublisherError("evidence_publication_failed_closed") from exc

    def read_latest(self, *, service_id: str, after_sequence: int) -> SignedEvidenceEnvelope:
        if service_id != self.service_id:
            raise EvidencePublisherError("evidence_service_scope_mismatch")
        head = self.store.m1_observer_head(self.source_id)
        if not head or int(head["sequence"]) <= after_sequence:
            raise EvidencePublisherError("evidence_no_new_sequence")
        publication = self.store.m1_observer_publication(self.source_id, int(head["sequence"]))
        if not publication:
            raise EvidencePublisherError("evidence_publication_missing")
        try:
            value = json.loads(publication["envelope_json"])
            envelope = SignedEvidenceEnvelope.create(
                source_id=value["source_id"], key_id=value["key_id"], network=value["network"],
                service_id=value["service_id"], sequence=value["sequence"],
                previous_digest=value["previous_digest"], observed_at=value["observed_at"],
                expires_at=value["expires_at"], payload=value["payload"],
                signature_b64=value["signature_b64"],
            )
        except Exception as exc:
            raise EvidencePublisherError("evidence_publication_corrupt") from exc
        if (envelope.sequence != int(head["sequence"]) or envelope.digest != head["evidence_digest"]
                or envelope.payload["chain"]["tip_hash"] != head["tip_hash"]):
            raise EvidencePublisherError("evidence_publication_corrupt")
        return envelope
