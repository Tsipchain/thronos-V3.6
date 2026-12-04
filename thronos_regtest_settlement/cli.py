"""Short, local operator CLI. Never run from a backend service."""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import sys
from pathlib import Path

from .journal import DurableJournal
from .registry import ROLE_IDENTITIES, assert_private_matches, import_public_registry_zip, key_for_role, load_pinned_registry
from .security import ContractError, canonical_json, strict_json
from .workflow import (broadcast_transaction, create_operator_approval, import_events, issue_authority_bundle,
                       load_json, make_journal, make_registry, make_witness, private_key_for_role,
                       reconcile_transaction, recover_signing, sign_psbt, write_json_atomic)
from .witness import SQLiteWitness, build_genesis, serve_witness


def _check_flags() -> None:
    for name in ("EARN_BTC_EXTERNAL_CASHOUT_ENABLED", "EARN_BTC_AUTOMATIC_PAYOUT_ENABLED", "BTC_DEPOSIT_DELIVERY_ENABLED", "CREDIT_ENABLED"):
        value = os.environ.get(name, "0").strip().lower()
        if value not in {"0", "false", "no", ""}:
            raise ContractError("PRODUCTION_FLAGS_MUST_BE_DISABLED", f"{name} must remain disabled")


def _type_confirmation(prompt: str) -> str:
    return getpass.getpass(prompt)


def _role_key(config, registry, role, path_key):
    path = config.get(path_key)
    if not path:
        raise ContractError("LOCAL_KEY_PATH_MISSING", f"config must name {path_key}; private key file stays local")
    passphrase = getpass.getpass(f"Passphrase for local encrypted {role} key (not echoed): ").encode("utf-8")
    try:
        return private_key_for_role(path, registry, role, passphrase)
    finally:
        passphrase = b"\x00" * len(passphrase)


def command_registry_import(args) -> None:
    registry = import_public_registry_zip(args.zip)
    destination = Path(args.out_dir); destination.mkdir(parents=True, exist_ok=True)
    registry_path = destination / "trusted-regtest-registry.json"
    pin_path = destination / "trusted-regtest-registry.pin.json"
    registry_hash = "sha256:" + hashlib.sha256(canonical_json(registry)).hexdigest()
    write_json_atomic(registry_path, registry)
    write_json_atomic(pin_path, {"profile": "thronos-regtest-registry-pin-v0.5.4.8", "registry_sha256": registry_hash,
        "source_manifest_sha256": registry["source_manifest_sha256"], "source_archive_sha256": registry["source_archive_sha256"],
        "pinned_at": "2026-12-04T00:00:00Z"})
    # Verify the just-written pair before reporting it.
    load_pinned_registry(registry_path, pin_path)
    print(json.dumps({"status": "verified", "registry": str(registry_path), "pin": str(pin_path),
        "registry_sha256": registry_hash, "source_manifest_sha256": registry["source_manifest_sha256"],
        "source_archive_sha256": registry["source_archive_sha256"],
        "keys": [{"role": row["role"], "key_id": row["key_id"], "identity": row["identity"], "fingerprint": row["fingerprint"]} for row in registry["keys"]]}, indent=2))


def command_registry_list(args) -> None:
    registry = load_pinned_registry(args.registry, args.pin)
    print(json.dumps({"verified": True, "network": registry["network"], "keys": [
        {"role": row["role"], "key_id": row["key_id"], "identity": row["identity"], "fingerprint": row["fingerprint"], "not_after": row["not_after"]}
        for row in registry["keys"]]}, indent=2))


def command_check_keys(args) -> None:
    config = load_json(args.config); registry = make_registry(config)
    paths = {"authority": "authority_private_key_file", "operator": "operator_private_key_file", "receipt": "receipt_private_key_file"}
    roles = [args.role] if args.role else [role for role, field in paths.items() if config.get(field)]
    if not roles: raise ContractError("LOCAL_KEY_PATH_MISSING", "provide --role and its local encrypted key path in config")
    for role in roles:
        field = paths[role]
        _role_key(config, registry, role, field)
        print(f"verified local {role} private/public correspondence: {key_for_role(registry, role)['fingerprint']}")
    print("No key material was written or emitted.")


def command_operator_approve(args) -> None:
    config = load_json(args.config); registry = make_registry(config); intent = load_json(args.intent)
    if intent.get("operator_key_id") != key_for_role(registry, "operator")["key_id"]:
        raise ContractError("OPERATOR_IDENTITY_MISMATCH", "intent operator key ID is not the pinned operator role")
    phrase = f"APPROVE REGTEST {intent['unsigned_txid']} {intent['payout_sat']} {intent['input_outpoint']['txid']}:{intent['input_outpoint']['vout']}"
    supplied = _type_confirmation(f"Review destination {intent['destination_address']} / change {intent['change_address']} / fee {intent['fee_sat']} sat. Type exactly '{phrase}': ")
    if supplied != phrase: raise ContractError("OPERATOR_CONFIRMATION_MISMATCH", "explicit operator approval did not match exact transaction summary")
    key = _role_key(config, registry, "operator", "operator_private_key_file")
    approval = create_operator_approval(intent, key, key_for_role(registry, "operator"), expires_seconds=args.expires_seconds)
    write_json_atomic(args.output, approval)
    print(json.dumps({"status": "approved", "approval_id": approval["approval_id"], "approval_hash": approval["approval_hash"], "expires_at": approval["expires_at"], "output": args.output}, indent=2))


def command_authority_issue(args) -> None:
    _check_flags()
    config = load_json(args.config); registry = make_registry(config); intent = load_json(args.intent); approval = load_json(args.approval)
    phrase = f"ISSUE REGTEST {intent['unsigned_txid']}"
    if _type_confirmation(f"Authority grant is bound to the exact approved PSBT/transaction. Type '{phrase}': ") != phrase:
        raise ContractError("AUTHORITY_CONFIRMATION_MISMATCH", "grant issuance confirmation did not match")
    key = _role_key(config, registry, "authority", "authority_private_key_file")
    bundle = issue_authority_bundle(intent, approval, key, key_for_role(registry, "authority"), registry, grant_seconds=args.grant_seconds)
    write_json_atomic(args.output, bundle)
    print(json.dumps({"status": "issued", "grant_id": bundle["grant"]["grant_id"], "grant_hash": bundle["grant"]["grant_hash"], "expires_at": bundle["grant"]["expires_at"], "output": args.output}, indent=2))


def command_witness_init(args) -> None:
    genesis = build_genesis(args.authority_id, args.epoch)
    witness = SQLiteWitness(args.database, genesis=genesis, initialize=True)
    print(json.dumps({"status": "initialized", "checkpoint": witness.read()}, indent=2))


def command_witness_serve(args) -> None:
    serve_witness(args.database, args.host, args.port, args.cert, args.key, args.client_ca, args.expected_client_cn)


def command_journal_init(args) -> None:
    config = load_json(args.config); witness = make_witness(config)
    journal = make_journal(config, witness, bootstrap=True)
    try: print(json.dumps({"status": "initialized", "checkpoint": journal.assert_synchronized()}, indent=2))
    finally: journal.close()


def command_recover_anchor(args) -> None:
    config = load_json(args.config); witness = make_witness(config); journal = make_journal(config, witness, recovery_only=True)
    try: print(json.dumps({"status": "recovered_after_external_match", "checkpoint": journal.recover_local_anchor()}, indent=2))
    finally: journal.close()


def command_sign(args) -> None:
    _check_flags()
    if not args.enable_regtest: raise ContractError("REGTEST_GATE_REQUIRED", "real signer operation requires --enable-regtest")
    config = load_json(args.config); registry = make_registry(config); bundle = load_json(args.bundle); witness = make_witness(config)
    key = _role_key(config, registry, "receipt", "receipt_private_key_file")
    typed = _type_confirmation(f"Type exactly 'SIGN REGTEST {bundle['intent']['unsigned_txid']}': ")
    result = sign_psbt(config, bundle, args.psbt, key, registry, explicit_confirmation=typed, witness=witness)
    write_json_atomic(args.receipt_out, result["receipt"])
    print(json.dumps({k: v for k, v in result.items() if k != "receipt"} | {"receipt_file": args.receipt_out}, indent=2))


def command_recover_signing(args) -> None:
    _check_flags()
    if not args.enable_regtest: raise ContractError("REGTEST_GATE_REQUIRED", "real signer recovery requires --enable-regtest")
    config = load_json(args.config); registry = make_registry(config); bundle = load_json(args.bundle); witness = make_witness(config)
    key = _role_key(config, registry, "receipt", "receipt_private_key_file")
    typed = _type_confirmation(f"This only finalizes a previously durable signed PSBT; it will not sign again. Type 'RECOVER SIGN REGTEST {bundle['intent']['unsigned_txid']}': ")
    result = recover_signing(config, bundle, key, registry, explicit_confirmation=typed, witness=witness)
    write_json_atomic(args.receipt_out, result["receipt"])
    print(json.dumps({k: v for k, v in result.items() if k != "receipt"} | {"receipt_file": args.receipt_out}, indent=2))


def command_broadcast(args) -> None:
    _check_flags()
    if not args.enable_regtest: raise ContractError("REGTEST_GATE_REQUIRED", "real broadcast operation requires --enable-regtest")
    config = load_json(args.config); registry = make_registry(config); bundle = load_json(args.bundle); receipt = load_json(args.receipt)
    key = _role_key(config, registry, "authority", "authority_private_key_file")
    typed = _type_confirmation(f"Windows Core testmempoolaccept runs first. Type exactly 'BROADCAST REGTEST {bundle['intent']['unsigned_txid']}': ")
    raw_tx = Path(args.signed_tx).read_bytes()
    result = broadcast_transaction(config, bundle, receipt, raw_tx, key, registry, explicit_confirmation=typed, outbox_path=args.outbox)
    print(json.dumps(result, indent=2))


def command_reconcile(args) -> None:
    _check_flags()
    if not args.enable_regtest: raise ContractError("REGTEST_GATE_REQUIRED", "real Regtest reconciliation requires --enable-regtest")
    config = load_json(args.config); registry = make_registry(config); bundle = load_json(args.bundle); receipt = load_json(args.receipt)
    key = _role_key(config, registry, "authority", "authority_private_key_file")
    result = reconcile_transaction(config, bundle, receipt, Path(args.signed_tx).read_bytes(), key, registry, outbox_path=args.outbox)
    print(json.dumps(result, indent=2))


def command_import_events(args) -> None:
    config = load_json(args.config); registry = make_registry(config); witness = make_witness(config)
    print(json.dumps(import_events(config, args.outbox, registry, witness), indent=2))


def command_verify_bundle(args) -> None:
    from .protocol import verify_bundle
    from .security import utc_now
    registry = load_pinned_registry(args.registry, args.pin); bundle = load_json(args.bundle)
    intent = verify_bundle(bundle, registry, now=utc_now(), expected_executor_id=args.executor_id, expected_fence=args.fence)
    print(json.dumps({"verified": True, "network": "regtest", "authorization_ref": intent["authorization_ref"], "txid": intent["unsigned_txid"], "grant_hash": bundle["grant"]["grant_hash"]}, indent=2))


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="thronos-regtest", description="Bound local Regtest settlement integration; no backend RPC or production execution")
    sub = p.add_subparsers(dest="command", required=True)
    q = sub.add_parser("registry-import", help="verify public-only v0547 ZIP manifest and pin fingerprints")
    q.add_argument("--zip", required=True); q.add_argument("--out-dir", required=True); q.set_defaults(func=command_registry_import)
    q = sub.add_parser("registry-verify", help="verify installed public key pins")
    q.add_argument("--registry", required=True); q.add_argument("--pin", required=True); q.set_defaults(func=command_registry_list)
    q = sub.add_parser("check-keys", help="verify encrypted local Ed25519 key correspondence")
    q.add_argument("--config", required=True); q.add_argument("--role", choices=("authority", "operator", "receipt")); q.set_defaults(func=command_check_keys)
    q = sub.add_parser("operator-approve", help="review and sign exact Regtest transaction intent")
    q.add_argument("--config", required=True); q.add_argument("--intent", required=True); q.add_argument("--output", required=True); q.add_argument("--expires-seconds", type=int, default=180); q.set_defaults(func=command_operator_approve)
    q = sub.add_parser("authority-issue", help="issue grant after independent operator approval")
    q.add_argument("--config", required=True); q.add_argument("--intent", required=True); q.add_argument("--approval", required=True); q.add_argument("--output", required=True); q.add_argument("--grant-seconds", type=int, default=120); q.set_defaults(func=command_authority_issue)
    q = sub.add_parser("witness-init", help="explicit one-time independent witness genesis initialization")
    q.add_argument("--database", required=True); q.add_argument("--authority-id", required=True); q.add_argument("--epoch", type=int, default=1); q.set_defaults(func=command_witness_init)
    q = sub.add_parser("witness-serve", help="run independent HTTPS mTLS checkpoint service")
    q.add_argument("--database", required=True); q.add_argument("--host", default="0.0.0.0"); q.add_argument("--port", type=int, default=9443); q.add_argument("--cert", required=True); q.add_argument("--key", required=True); q.add_argument("--client-ca", required=True); q.add_argument("--expected-client-cn", default="thronos-regtest-signer"); q.set_defaults(func=command_witness_serve)
    q = sub.add_parser("journal-init", help="initialize signer journal only against initialized Windows witness")
    q.add_argument("--config", required=True); q.set_defaults(func=command_journal_init)
    q = sub.add_parser("recover-anchor", help="reconcile local crash anchor only after exact witness match")
    q.add_argument("--config", required=True); q.set_defaults(func=command_recover_anchor)
    q = sub.add_parser("sign", help="separately gated local Debian Regtest PSBT signing")
    q.add_argument("--enable-regtest", action="store_true", required=True); q.add_argument("--config", required=True); q.add_argument("--bundle", required=True); q.add_argument("--psbt", required=True); q.add_argument("--receipt-out", required=True); q.set_defaults(func=command_sign)
    q = sub.add_parser("recover-signing", help="finalize durable signed PSBT stage without a second signing attempt")
    q.add_argument("--enable-regtest", action="store_true", required=True); q.add_argument("--config", required=True); q.add_argument("--bundle", required=True); q.add_argument("--receipt-out", required=True); q.set_defaults(func=command_recover_signing)
    q = sub.add_parser("broadcast", help="separately gated Windows watch-only Regtest broadcast")
    q.add_argument("--enable-regtest", action="store_true", required=True); q.add_argument("--config", required=True); q.add_argument("--bundle", required=True); q.add_argument("--receipt", required=True); q.add_argument("--signed-tx", required=True); q.add_argument("--outbox", required=True); q.set_defaults(func=command_broadcast)
    q = sub.add_parser("reconcile", help="Regtest mempool and six-confirmation reconciliation")
    q.add_argument("--enable-regtest", action="store_true", required=True); q.add_argument("--config", required=True); q.add_argument("--bundle", required=True); q.add_argument("--receipt", required=True); q.add_argument("--signed-tx", required=True); q.add_argument("--outbox", required=True); q.set_defaults(func=command_reconcile)
    q = sub.add_parser("import-events", help="apply Windows signed event outbox into signer journal and witness")
    q.add_argument("--config", required=True); q.add_argument("--outbox", required=True); q.set_defaults(func=command_import_events)
    q = sub.add_parser("verify-bundle", help="verify pinned signatures and transaction binding")
    q.add_argument("--registry", required=True); q.add_argument("--pin", required=True); q.add_argument("--bundle", required=True); q.add_argument("--executor-id"); q.add_argument("--fence", type=int); q.set_defaults(func=command_verify_bundle)
    return p


def main(argv: list[str] | None = None) -> int:
    try:
        args = parser().parse_args(argv)
        args.func(args)
        return 0
    except ContractError as exc:
        print(f"error[{exc.code}]: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("interrupted; any committed signing claim remains consumed", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
