"""Verify externally approved Regtest tip transitions; never write a chain or state."""
import base64
import hashlib
from pathlib import Path

from thronos_regtest_settlement.bitcoin import CoreRpc
from thronos_regtest_settlement.registry import key_for_role
from thronos_regtest_settlement.rotation import registry_sha256
from thronos_regtest_settlement.security import (
    parse_time, strict_json, utc_now, verify_object, b64u_decode,
)
from thronos_regtest_settlement.workflow import make_registry
from .health import require

ANCHOR_DOMAIN = b"thronos/pair-a/ops1b/chain-anchor/v1\n"
APPROVAL_DOMAIN = b"thronos/pair-a/ops1b/tip-approval/v1\n"


def signed_record(record, public, domain):
    require(type(record) is dict and set(record) == {"body", "hash", "signature"}, "RECORD_INVALID")
    verify_object(public, domain, record["body"], record["hash"], record["signature"])
    return record["body"]


def anchor(cfg, record):
    control = cfg["tip_control"]
    public = control["attestor_public_key_b64"]
    raw = b64u_decode(public)
    require(len(raw) == 32 and hashlib.sha256(raw).hexdigest() == control["attestor_sha256"], "ANCHOR_KEY_INVALID")
    b = signed_record(record, public, ANCHOR_DOMAIN)
    require(set(b) == {"profile", "network", "authority_id", "version", "previous_hash", "height", "block_hash"},
            "ANCHOR_FIELDS_INVALID")
    require(b["profile"] == "thronos-pair-a-chain-anchor-v1" and b["network"] == "regtest"
            and b["authority_id"] == cfg["authority_id"] and type(b["version"]) is int and b["version"] >= 1
            and type(b["height"]) is int and b["height"] >= 0
            and len(b["block_hash"]) == 64 and all(c in "0123456789abcdef" for c in b["block_hash"]),
            "ANCHOR_SCOPE_INVALID")
    require((b["version"] == 1 and b["previous_hash"] is None) or
            (b["version"] > 1 and isinstance(b["previous_hash"], str) and
             len(b["previous_hash"]) == 71 and b["previous_hash"].startswith("sha256:")), "ANCHOR_PARENT_INVALID")
    return b


def current_anchor(cfg):
    record = strict_json(Path(cfg["tip_control"]["anchor_file"]).read_bytes())
    body = anchor(cfg, record)
    require(record["hash"] == cfg["tip_control"]["pinned_anchor_hash"], "ANCHOR_PIN_MISMATCH")
    require({"height": body["height"], "hash": body["block_hash"]} == cfg["chain_tip"], "TIP_PIN_MISMATCH")
    if body["version"] > 1:
        approval = strict_json(Path(cfg["tip_control"]["approval_file"]).read_bytes())
        require(approval["hash"] == cfg["tip_control"]["pinned_approval_hash"], "APPROVAL_PIN_MISMATCH")
        verify_approval(cfg, approval, body["previous_hash"], record["hash"], historical=True)
    return record


def verify_approval(cfg, approval, previous_hash, next_hash, historical=False):
    registry = make_registry(cfg)
    # Verify the key at approval time for historical records.
    start = parse_time(approval["body"]["approved_at"])
    op = key_for_role(registry, "operator", start if historical else None)
    b = signed_record(approval, op["public_key"], APPROVAL_DOMAIN)
    require(set(b) == {"profile", "network", "authority_id", "registry_sha256", "operator_key_id",
                       "previous_anchor_hash", "next_anchor_hash", "approved_at", "expires_at"},
            "APPROVAL_FIELDS_INVALID")
    end = parse_time(b["expires_at"])
    require(b["profile"] == "thronos-pair-a-tip-approval-v1" and b["network"] == "regtest"
            and b["authority_id"] == cfg["authority_id"] and b["registry_sha256"] == registry_sha256(registry)
            and b["operator_key_id"] == op["key_id"] and b["previous_anchor_hash"] == previous_hash
            and b["next_anchor_hash"] == next_hash, "APPROVAL_BINDING_INVALID")
    now = utc_now()
    require(start <= now and 0 < (end-start).total_seconds() <= 300 and (historical or now < end), "APPROVAL_EXPIRED")


def verify_advance(cfg, proposed, approval, independent):
    """Return a reviewable candidate. An operator must separately update protected config."""
    old = current_anchor(cfg)
    new = anchor(cfg, proposed)
    anchor(cfg, independent)
    require(proposed == independent, "INDEPENDENT_ANCHOR_MISMATCH")
    previous = old["body"]
    require(new["version"] == previous["version"] + 1 and new["previous_hash"] == old["hash"]
            and new["height"] > previous["height"], "ANCHOR_NOT_MONOTONIC")
    verify_approval(cfg, approval, old["hash"], proposed["hash"])
    rpc = CoreRpc(cfg["bitcoin_rpc_url"], cfg["bitcoin_cookie_file"],
                  allowed_methods=frozenset({"getblockchaininfo", "getblockhash"}), timeout=5)
    info = rpc.call("getblockchaininfo")
    require(info.get("chain") == "regtest" and not info.get("initialblockdownload", True)
            and info["blocks"] == info["headers"] == new["height"]
            and info["bestblockhash"] == new["block_hash"], "TIP_NOT_CURRENT")
    require(rpc.call("getblockhash", previous["height"]) == previous["block_hash"]
            and rpc.call("getblockhash", new["height"]) == new["block_hash"], "REORG_DETECTED")
    return {"height": new["height"], "hash": new["block_hash"], "anchor_hash": proposed["hash"],
            "version": new["version"]}
