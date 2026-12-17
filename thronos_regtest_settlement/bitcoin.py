"""Local loopback Bitcoin Core RPC allowlist and strict PSBT/transaction checks."""
from __future__ import annotations

import base64
import hashlib
import http.client
import ipaddress
import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Mapping

from .protocol import encode_varint, read_varint, txid_from_raw
from .security import ContractError, digest_bytes

SIGNER_METHODS = frozenset({"getblockchaininfo", "getblockhash", "gettxout", "getaddressinfo", "decodepsbt", "walletprocesspsbt", "finalizepsbt"})
BROADCAST_METHODS = frozenset({"getblockchaininfo", "testmempoolaccept", "sendrawtransaction", "getmempoolentry", "getrawtransaction", "getblockheader", "getblockhash"})


def _read_compact(data: bytes, offset: int) -> tuple[int, int]:
    return read_varint(data, offset)


def _read_psbt_map(data: bytes, offset: int) -> tuple[list[tuple[bytes, bytes]], int]:
    pairs: list[tuple[bytes, bytes]] = []
    seen: set[bytes] = set()
    while True:
        key_len, n = _read_compact(data, offset); offset += n
        if key_len == 0:
            return pairs, offset
        if offset + key_len > len(data):
            raise ContractError("PSBT_TRUNCATED", "PSBT key is truncated")
        key = data[offset:offset + key_len]; offset += key_len
        value_len, n = _read_compact(data, offset); offset += n
        if offset + value_len > len(data):
            raise ContractError("PSBT_TRUNCATED", "PSBT value is truncated")
        value = data[offset:offset + value_len]; offset += value_len
        if key in seen:
            raise ContractError("PSBT_DUPLICATE_KEY", "duplicate PSBT key")
        seen.add(key); pairs.append((key, value))


def parse_unsigned_tx(raw: bytes) -> dict[str, Any]:
    if len(raw) < 10:
        raise ContractError("TRANSACTION_TRUNCATED", "unsigned transaction is too short")
    offset = 0
    version = int.from_bytes(raw[offset:offset + 4], "little", signed=True); offset += 4
    if raw[offset:offset + 2] == b"\x00\x01":
        raise ContractError("PSBT_UNSIGNED_TX_WITNESS", "PSBT global unsigned transaction must be non-witness serialization")
    input_count, n = read_varint(raw, offset); offset += n
    if input_count < 1 or input_count > 100:
        raise ContractError("TRANSACTION_INPUT_COUNT", "transaction input count is outside supported bound")
    inputs = []
    for _ in range(input_count):
        if offset + 36 > len(raw):
            raise ContractError("TRANSACTION_TRUNCATED", "transaction input is truncated")
        txid = raw[offset:offset + 32][::-1].hex(); vout = int.from_bytes(raw[offset + 32:offset + 36], "little"); offset += 36
        size, n = read_varint(raw, offset); offset += n
        if offset + size + 4 > len(raw):
            raise ContractError("TRANSACTION_TRUNCATED", "input script or sequence is truncated")
        script_sig = raw[offset:offset + size].hex(); offset += size
        sequence = int.from_bytes(raw[offset:offset + 4], "little"); offset += 4
        inputs.append({"txid": txid, "vout": vout, "script_sig": script_sig, "sequence": sequence})
    output_count, n = read_varint(raw, offset); offset += n
    if output_count < 1 or output_count > 100:
        raise ContractError("TRANSACTION_OUTPUT_COUNT", "transaction output count is outside supported bound")
    outputs = []
    for _ in range(output_count):
        if offset + 8 > len(raw):
            raise ContractError("TRANSACTION_TRUNCATED", "transaction output value is truncated")
        amount = int.from_bytes(raw[offset:offset + 8], "little"); offset += 8
        size, n = read_varint(raw, offset); offset += n
        if offset + size > len(raw):
            raise ContractError("TRANSACTION_TRUNCATED", "transaction output script is truncated")
        script = raw[offset:offset + size].hex(); offset += size
        outputs.append({"amount_sat": amount, "script_hex": script})
    if offset + 4 != len(raw):
        raise ContractError("TRANSACTION_TRAILING_DATA", "unsigned transaction has trailing or missing locktime bytes")
    locktime = int.from_bytes(raw[offset:offset + 4], "little")
    return {"version": version, "inputs": inputs, "outputs": outputs, "locktime": locktime}


def unsigned_tx_from_psbt(psbt: bytes) -> tuple[bytes, dict[str, Any]]:
    if not psbt.startswith(b"psbt\xff"):
        raise ContractError("PSBT_MAGIC_INVALID", "file is not a binary PSBT")
    global_map, offset = _read_psbt_map(psbt, 5)
    unsigned = [value for key, value in global_map if key == b"\x00"]
    if len(unsigned) != 1 or any(key[0] == 0 and key != b"\x00" for key, _ in global_map):
        raise ContractError("PSBT_UNSIGNED_TX_MISSING", "PSBT must contain exactly one v0 unsigned transaction")
    tx = parse_unsigned_tx(unsigned[0])
    for _ in tx["inputs"]:
        _, offset = _read_psbt_map(psbt, offset)
    for _ in tx["outputs"]:
        _, offset = _read_psbt_map(psbt, offset)
    if offset != len(psbt):
        raise ContractError("PSBT_TRAILING_DATA", "PSBT contains extra trailing data")
    return unsigned[0], tx


def verify_psbt(psbt_bytes: bytes, intent: Mapping[str, Any]) -> dict[str, Any]:
    if digest_bytes(psbt_bytes) != intent["prepared_psbt_sha256"]:
        raise ContractError("PSBT_DIGEST_MISMATCH", "PSBT bytes do not match approved digest")
    unsigned, tx = unsigned_tx_from_psbt(psbt_bytes)
    if digest_bytes(unsigned) != intent["unsigned_transaction_sha256"]:
        raise ContractError("UNSIGNED_TX_DIGEST_MISMATCH", "unsigned transaction bytes differ from approved digest")
    return verify_unsigned_binding(unsigned, tx, intent)


def verify_signed_stage(signed_psbt: bytes, intent: Mapping[str, Any]) -> dict[str, Any]:
    if not signed_psbt.startswith(b"psbt\xff"):
        raise ContractError("PSBT_MAGIC_INVALID", "signed stage is not a binary PSBT")
    unsigned, tx = unsigned_tx_from_psbt(signed_psbt)
    if digest_bytes(unsigned) != intent["unsigned_transaction_sha256"]:
        raise ContractError("UNSIGNED_TX_DIGEST_MISMATCH", "signed PSBT stage changes the approved unsigned transaction")
    return verify_unsigned_binding(unsigned, tx, intent)


def verify_unsigned_binding(unsigned: bytes, tx: Mapping[str, Any], intent: Mapping[str, Any]) -> dict[str, Any]:
    if digest_bytes(unsigned) != intent["unsigned_transaction_sha256"]:
        raise ContractError("UNSIGNED_TX_DIGEST_MISMATCH", "unsigned transaction bytes differ from approved digest")
    if txid_from_raw(unsigned) != intent["unsigned_txid"]:
        raise ContractError("UNSIGNED_TXID_MISMATCH", "unsigned transaction txid differs from approval")
    if len(tx["inputs"]) != 1 or tx["inputs"][0]["txid"] != intent["input_outpoint"]["txid"] or tx["inputs"][0]["vout"] != intent["input_outpoint"]["vout"]:
        raise ContractError("INPUT_OUTPOINT_MISMATCH", "PSBT must spend exactly the approved outpoint")
    if tx["inputs"][0]["script_sig"]:
        raise ContractError("UNSIGNED_INPUT_SCRIPT_PRESENT", "unsigned transaction input scriptSig must be empty")
    wanted = sorted([(intent["payout_sat"], intent["destination_script_hex"]), (intent["change_amount_sat"], intent["change_script_hex"])])
    got = sorted((row["amount_sat"], row["script_hex"]) for row in tx["outputs"])
    if got != wanted:
        raise ContractError("OUTPUTS_MISMATCH", "PSBT outputs do not exactly match approved scripts and amounts")
    if intent["input_amount_sat"] - sum(row["amount_sat"] for row in tx["outputs"]) != intent["fee_sat"]:
        raise ContractError("FEE_MISMATCH", "input minus outputs differs from approved fee")
    if intent["fee_sat"] > intent["max_fee_sat"]:
        raise ContractError("FEE_POLICY_VIOLATION", "fee exceeds approved cap")
    return {**dict(tx), "unsigned_tx_hex": unsigned.hex(), "unsigned_txid": intent["unsigned_txid"],
            "unsigned_transaction_sha256": intent["unsigned_transaction_sha256"],
            "prepared_psbt_sha256": intent["prepared_psbt_sha256"]}


def _satoshis(core_btc_value: Any) -> int:
    try:
        return int(Decimal(str(core_btc_value)) * Decimal(100_000_000))
    except Exception as exc:
        raise ContractError("CORE_AMOUNT_INVALID", "Bitcoin Core returned an invalid BTC amount") from exc


@dataclass
class CoreRpc:
    url: str
    cookie_file: str | Path
    wallet: str | None = None
    allowed_methods: frozenset[str] = SIGNER_METHODS
    timeout: int = 10

    def __post_init__(self) -> None:
        parsed = urllib.parse.urlsplit(self.url)
        if parsed.scheme != "http" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ContractError("RPC_URL_INVALID", "Bitcoin RPC must be plain HTTP on a literal local address")
        try:
            address = ipaddress.ip_address(parsed.hostname)
        except ValueError as exc:
            raise ContractError("RPC_URL_INVALID", "Bitcoin RPC hostname must be a literal loopback IP") from exc
        if not address.is_loopback:
            raise ContractError("RPC_NOT_LOOPBACK", "Bitcoin RPC is restricted to loopback")
        self._parsed = parsed

    def call(self, method: str, *params: Any) -> Any:
        if method not in self.allowed_methods:
            raise ContractError("RPC_METHOD_FORBIDDEN", f"Bitcoin RPC method {method} is not allowed in this adapter")
        cookie = Path(self.cookie_file).read_text(encoding="utf-8").strip()
        if ":" not in cookie:
            raise ContractError("RPC_COOKIE_INVALID", "Bitcoin Core cookie file is malformed")
        path = self._parsed.path or "/"
        if self.wallet:
            path = "/wallet/" + urllib.parse.quote(self.wallet, safe="")
        body = json.dumps({"jsonrpc": "2.0", "id": "thronos-v0548", "method": method, "params": list(params)}, separators=(",", ":")).encode()
        base = urllib.parse.urlunsplit((self._parsed.scheme, self._parsed.netloc, "", "", ""))
        request = urllib.request.Request(base + path, data=body,
            headers={"Authorization": "Basic " + base64.b64encode(cookie.encode("utf-8")).decode("ascii"), "Content-Type": "application/json"}, method="POST")
        try:
            class NoRedirect(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, req, fp, code, msg, headers, newurl):
                    return None
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
            with opener.open(request, timeout=self.timeout) as response:
                raw = response.read(16777217)
                if len(raw) > 16777216:
                    raise ContractError("RPC_RESPONSE_TOO_LARGE", "local Core response exceeded bound")
                payload = json.loads(raw)
        except (urllib.error.URLError, TimeoutError, socket.timeout, OSError) as exc:
            raise ContractError("RPC_UNAVAILABLE", f"local Bitcoin Core RPC unavailable ({type(exc).__name__})") from exc
        if payload.get("error"):
            # Do not echo Core error.data: it can contain wallet or operational details.
            raise ContractError("RPC_REJECTED", f"Bitcoin Core rejected {method}")
        return payload.get("result")


def verify_core_state(rpc: CoreRpc, intent: Mapping[str, Any]) -> dict[str, Any]:
    info = rpc.call("getblockchaininfo")
    if info.get("chain") != "regtest":
        raise ContractError("CORE_NETWORK_MISMATCH", "Bitcoin Core is not on Regtest")
    height, tip_hash = int(info["blocks"]), info["bestblockhash"]
    expected_hash = rpc.call("getblockhash", intent["tip_height"])
    if height != intent["tip_height"] or tip_hash != intent["tip_hash"] or expected_hash != intent["tip_hash"]:
        raise ContractError("CORE_TIP_MISMATCH", "local Regtest tip differs from the exact tip bound in the authorization")
    outpoint = intent["input_outpoint"]
    utxo = rpc.call("gettxout", outpoint["txid"], outpoint["vout"], True)
    if not utxo or _satoshis(utxo["value"]) != intent["input_amount_sat"] or int(utxo["confirmations"]) < 6:
        raise ContractError("CORE_UTXO_MISMATCH", "local Core does not report the approved six-confirmation UTXO")
    if int(utxo["confirmations"]) != intent["input_confirmations"]:
        raise ContractError("CORE_CONFIRMATION_MISMATCH", "UTXO confirmation count differs from the signed intent")
    return {"chain": info["chain"], "height": height, "tip_hash": tip_hash,
            "bound_tip_height": intent["tip_height"], "bound_tip_hash": expected_hash,
            "utxo_confirmations": int(utxo["confirmations"]), "utxo_amount_sat": _satoshis(utxo["value"])}


def verify_core_decoded_psbt(decoded: Mapping[str, Any], parsed: Mapping[str, Any], intent: Mapping[str, Any]) -> None:
    tx = decoded.get("tx")
    if not isinstance(tx, Mapping) or tx.get("txid") != intent["unsigned_txid"]:
        raise ContractError("CORE_PSBT_DECODE_MISMATCH", "Core decodepsbt did not return the authorized txid")
    vin = tx.get("vin", [])
    if len(vin) != 1 or vin[0].get("txid") != intent["input_outpoint"]["txid"] or int(vin[0].get("vout", -1)) != intent["input_outpoint"]["vout"]:
        raise ContractError("CORE_PSBT_INPUT_MISMATCH", "Core decoded a different input outpoint")
    decoded_outputs = []
    for row in tx.get("vout", []):
        script_pubkey = row.get("scriptPubKey", {})
        decoded_outputs.append((_satoshis(row.get("value")), script_pubkey.get("hex", "")))
    local_outputs = [(row["amount_sat"], row["script_hex"]) for row in parsed["outputs"]]
    if sorted(decoded_outputs) != sorted(local_outputs):
        raise ContractError("CORE_PSBT_OUTPUT_MISMATCH", "Core decoded output scripts or amounts differ from local PSBT parse")
    if decoded.get("fee") is not None and _satoshis(decoded["fee"]) != intent["fee_sat"]:
        raise ContractError("CORE_PSBT_FEE_MISMATCH", "Core decoded fee differs from authorization")


def verify_signed_raw(raw: bytes, intent: Mapping[str, Any]) -> dict[str, Any]:
    # A signed SegWit transaction retains the same non-witness txid; output and
    # input fields must remain byte-identical to the approved unsigned tx.
    if txid_from_raw(raw) != intent["unsigned_txid"]:
        raise ContractError("SIGNED_TXID_MISMATCH", "finalized transaction txid differs from approved txid")
    return {"txid": txid_from_raw(raw), "raw_tx_sha256": hashlib.sha256(raw).hexdigest(), "raw_tx_hex": raw.hex()}


def btc_decimal(sats: int) -> str:
    return format(Decimal(sats) / Decimal(100_000_000), "f")
