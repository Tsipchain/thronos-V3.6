"""Fail-closed, read-only Pair A checks. Never opens an execution journal for writing."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from thronos_regtest_settlement.bitcoin import CoreRpc, verify_signed_raw
from thronos_regtest_settlement.protocol import verify_signed_receipt, verify_bundle, verify_settlement_event
from thronos_regtest_settlement.recovery import _local_checkpoint
from thronos_regtest_settlement.rotation import registry_sha256
from thronos_regtest_settlement.security import ContractError, JOURNAL_CHECKPOINT_DOMAIN, digest_object, strict_json, utc_now
from thronos_regtest_settlement.workflow import (
    make_registry, make_witness, validate_signer_wallet_identity,
    _verify_broadcast_witness_checkpoint, _verify_receipt_signing_window,
)
from thronos_regtest_settlement.witness import read_checkpoint_readonly

# Reference schema generated from the pinned v0550 SQLiteWitness in an empty
# disposable database. A different schema needs a separately reviewed migration.
WITNESS_SCHEMA_SHA256 = "3861bb41130ad50517b8bd4b972a44891bac6356cdfc7c7a4be672e0fac997d6"
JOURNAL_SCHEMA_SHA256 = "ea3abccb32a95020edb04ae1ce8850952ca837ef4ad3998f79490655bdbbf6b3"


def require(condition, code):
    if not condition:
        raise ContractError(code, "operational check failed")


def readonly(path):
    path = Path(path)
    require(path.is_file(), "DATABASE_MISSING")
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    return db


def schema_digest(path):
    with closing(readonly(path)) as db:
        rows = [tuple(row) for row in db.execute(
            "SELECT type,name,tbl_name,sql FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name")]
        return hashlib.sha256(json.dumps(rows, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()


def checkpoint_valid(cp, cfg, registry):
    require(cp.get("authority_id") == cfg["authority_id"] and cp.get("epoch") == cfg["epoch"], "DOMAIN_MISMATCH")
    require(cp.get("registry_sha256") == registry_sha256(registry), "REGISTRY_MISMATCH")
    require(cp.get("genesis_id") and cp.get("authority_domain_id") == cfg["authority_id"], "GENESIS_MISMATCH")
    require(type(cp.get("sequence")) is int and cp["sequence"] >= 1, "CHECKPOINT_INVALID")
    fields = {k: v for k, v in cp.items() if k != "checkpoint_hash"}
    require(digest_object(JOURNAL_CHECKPOINT_DOMAIN, fields) == cp.get("checkpoint_hash"), "CHECKPOINT_INVALID")


def check_chain(cfg):
    if "ops1b" in cfg:
        from .tip import current_anchor
        current_anchor(cfg)
    rpc = CoreRpc(cfg["bitcoin_rpc_url"], cfg["bitcoin_cookie_file"],
                  allowed_methods=frozenset({"getblockchaininfo", "getblockhash"}), timeout=5)
    info = rpc.call("getblockchaininfo")
    require(info.get("chain") == "regtest", "CHAIN_NOT_REGTEST")
    require(not info.get("initialblockdownload", True) and info["blocks"] == info["headers"], "CHAIN_NOT_READY")
    anchor = cfg["chain_anchor"]
    require(info["blocks"] >= anchor["height"] and rpc.call("getblockhash", anchor["height"]) == anchor["hash"], "CHAIN_ANCHOR_MISMATCH")
    tip = cfg["chain_tip"]
    require(info["blocks"] == tip["height"] and info.get("bestblockhash") == tip["hash"]
            and rpc.call("getblockhash", tip["height"]) == tip["hash"], "CHAIN_TIP_CHANGED")
    return {"height": info["blocks"]}


def check_controls(cfg):
    # This identity must have read-only M1 endpoints on the existing witness.
    from .transport import ReadOnlyWitnessClient
    from services.settlement_intent_m1 import EvidenceTrustRegistry, CircuitBreakerState
    c = cfg["m1"]
    client = ReadOnlyWitnessClient(**cfg["reader"])
    now = int(time.time())
    reg = EvidenceTrustRegistry.from_signed_manifest(
        strict_json(Path(c["manifest_file"]).read_bytes()),
        root_public_key_b64=c["root_public_key_b64"],
        pinned_root_fingerprint=c["root_fingerprint"], now=now,
        minimum_revision=c["minimum_revision"])
    remote = client.read_m1_registry_state()
    require(remote and remote.get("revision") == reg.revision and remote.get("digest") == reg.manifest_digest
            and remote.get("root_fingerprint") == reg.root_fingerprint,
            "M1_REGISTRY_MISMATCH")
    remote_breaker = client.read_m1_circuit_breaker()
    require(remote_breaker and isinstance(remote_breaker.get("payload"), dict), "BREAKER_MISSING")
    body = dict(remote_breaker["payload"])
    require(body.pop("domain", None) == "thronos/m1/circuit-breaker/v1", "BREAKER_INVALID")
    body["signatures"] = tuple(body.get("signatures", ()))
    breaker = CircuitBreakerState(**body)
    require(reg.verify_circuit_breaker(breaker, now=now) == remote_breaker.get("digest")
            and breaker.version == remote_breaker.get("version"), "BREAKER_MISMATCH")
    require(breaker.state == "closed", "BREAKER_OPEN")


def check_pending(db, cfg, registry, cp):
    rows = db.execute("SELECT * FROM reservations WHERE status IN "
                      "('reserved','signing_started','signed','broadcast','reconciliation_required')").fetchall()
    for row in rows:
        # A claimed signing operation is ambiguous after interruption. Never retry it here.
        require(row["status"] in ("signed", "broadcast"), "MANUAL_RECOVERY_REQUIRED")
        require(row["raw_tx_path"] and row["receipt_json"], "SIGNED_ARTIFACT_MISSING")
        bundle = strict_json(row["bundle_json"])
        receipt = strict_json(row["receipt_json"])
        verify_bundle(bundle, registry, now=utc_now(), allow_expired=True)
        verify_signed_receipt(receipt, registry, bundle, historical=True)
        _verify_receipt_signing_window(receipt, bundle, now=utc_now())
        events = [strict_json(event[0]) for event in db.execute(
            "SELECT event_json FROM events WHERE authorization_ref=? AND event_state != 'signed'",
            (row["authorization_ref"],))]
        for event in events:
            verify_settlement_event(event, registry, historical=True)
        _verify_broadcast_witness_checkpoint(cfg, bundle, receipt, cp, registry, events)
        path = Path(row["raw_tx_path"]).resolve()
        root = Path(cfg["signed_transaction_dir"]).resolve()
        require(path.is_relative_to(root) and path.is_file(), "SIGNED_ARTIFACT_PATH_INVALID")
        require(path.stat().st_size <= 4_000_000, "SIGNED_ARTIFACT_TOO_LARGE")
        raw = path.read_bytes()
        require(hashlib.sha256(raw).hexdigest() == receipt["raw_tx_sha256"], "SIGNED_ARTIFACT_DIGEST_INVALID")
        verify_signed_raw(raw, bundle["intent"])
    return len(rows)


def inspect(cfg, role):
    require(role in ("signer", "witness"), "ROLE_INVALID")
    require(cfg.get("network") == "regtest" and cfg.get("epoch") == 1, "SCOPE_INVALID")
    registry = make_registry(cfg)
    check_controls(cfg)
    chain = check_chain(cfg)
    if role == "witness":
        cp = read_checkpoint_readonly(cfg["witness_database"])
        checkpoint_valid(cp, cfg, registry)
        require(schema_digest(cfg["witness_database"]) == WITNESS_SCHEMA_SHA256, "WITNESS_SCHEMA_MISMATCH")
        from .peer import JournalPeerClient
        peer = JournalPeerClient(**cfg["journal_peer"])
        require(peer.read() == cp, "PEER_CHECKPOINT_MISMATCH")
        if "ops1b" in cfg:
            from .tip import current_anchor
            require(peer.read_tip() == current_anchor(cfg), "INDEPENDENT_ANCHOR_MISMATCH")
        return {"role": role, "sequence": cp["sequence"], **chain}
    validate_signer_wallet_identity(cfg)
    require(schema_digest(cfg["journal_file"]) == JOURNAL_SCHEMA_SHA256, "JOURNAL_SCHEMA_MISMATCH")
    with closing(readonly(cfg["journal_file"])) as db:
        cp, _ = _local_checkpoint(db)
        pending = check_pending(db, cfg, registry, cp)
    checkpoint_valid(cp, cfg, registry)
    anchor = strict_json(Path(str(cfg["journal_file"]) + ".anchor.json").read_bytes())
    expected = {k: cp[k] for k in ("authority_id", "epoch", "sequence", "checkpoint_hash", "previous_checkpoint_hash")}
    expected.update({k: cp[k] for k in ("authority_domain_id", "genesis_profile", "genesis_id", "registry_sha256", "bootstrap_authorization_hash")})
    require(anchor == expected, "LOCAL_ANCHOR_MISMATCH")
    from .transport import ReadOnlyWitnessClient
    require(ReadOnlyWitnessClient(**cfg["reader"]).read() == cp, "WITNESS_MISMATCH")
    return {"role": role, "sequence": cp["sequence"], "pending": pending, **chain}


def witness_preflight(cfg):
    """Local check only: the witness cannot query its own listener before boot."""
    require(cfg.get("network") == "regtest" and cfg.get("epoch") == 1, "SCOPE_INVALID")
    registry = make_registry(cfg)
    cp = read_checkpoint_readonly(cfg["witness_database"])
    checkpoint_valid(cp, cfg, registry)
    require(schema_digest(cfg["witness_database"]) == WITNESS_SCHEMA_SHA256, "WITNESS_SCHEMA_MISMATCH")
    check_chain(cfg)
    from .peer import JournalPeerClient
    peer = JournalPeerClient(**cfg["journal_peer"])
    require(peer.read() == cp, "PEER_CHECKPOINT_MISMATCH")
    if "ops1b" in cfg:
        from .tip import current_anchor
        require(peer.read_tip() == current_anchor(cfg), "INDEPENDENT_ANCHOR_MISMATCH")
    return cp


def redacted_status(cfg, role):
    """Locally retainable evidence; excludes wallet, credential and transaction data."""
    result = inspect(cfg, role)
    if role == "witness":
        cp = read_checkpoint_readonly(cfg["witness_database"])
    else:
        from .peer import local_checkpoint
        cp = local_checkpoint(cfg)
    from .tip import current_anchor
    require(result["sequence"] == cp["sequence"], "CHECKPOINT_CHANGED_DURING_READ")
    return dict(ok=True, role=role, network="regtest", epoch=cp["epoch"],
                sequence=cp["sequence"], checkpoint_hash=cp["checkpoint_hash"],
                anchor_hash=current_anchor(cfg)["hash"], height=result["height"],
                pending=result.get("pending"))


def verify_reboot(before, after):
    fields = {"ok", "role", "network", "epoch", "sequence", "checkpoint_hash",
              "anchor_hash", "height", "pending"}
    require(type(before) is dict and type(after) is dict and set(before) == set(after) == fields
            and before["ok"] is True and before["network"] == "regtest"
            and before["role"] in ("signer", "witness") and before == after,
            "REBOOT_STATE_CHANGED")
    return {"ok": True, "state": "unchanged"}
