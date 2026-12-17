"""Short, local operator CLI. Never run from a backend service."""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import sys
import warnings
from pathlib import Path

from .bitcoin import verify_signed_raw
from .journal import DurableJournal
from .registry import (ROLE_IDENTITIES, assert_private_matches, import_public_registry_zip, key_for_role,
                       load_current_pinned_registry, load_historical_pinned_registry, load_pinned_registry,
                       registry_release)
from .security import ContractError, canonical_json, strict_json, utc_now
from .protocol import intent_hash, verify_bundle, verify_signed_receipt
from .workflow import (broadcast_transaction, create_operator_approval, import_events, issue_authority_bundle,
                       load_json, make_journal, make_registry, make_witness, private_key_for_role,
                       reconcile_transaction, recover_signing, sign_psbt, write_json_atomic)
from .witness import SQLiteWitness, build_genesis, read_checkpoint_readonly, serve_witness
from .bootstrap import (FRESH_AUTHORITY_ID, create_fresh_genesis_authorization,
                        fresh_genesis_checkpoint, verify_fresh_genesis_authorization)


def _check_flags() -> None:
    for name in ("EARN_BTC_EXTERNAL_CASHOUT_ENABLED", "EARN_BTC_AUTOMATIC_PAYOUT_ENABLED", "BTC_DEPOSIT_DELIVERY_ENABLED", "CREDIT_ENABLED"):
        value = os.environ.get(name, "0").strip().lower()
        if value not in {"0", "false", "no", ""}:
            raise ContractError("PRODUCTION_FLAGS_MUST_BE_DISABLED", f"{name} must remain disabled")


def _type_confirmation(prompt: str) -> str:
    """Read a public confirmation visibly from an interactive terminal."""
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ContractError("INTERACTIVE_TTY_REQUIRED", "public transaction confirmation must be typed into a visible terminal")
    try:
        return input(prompt)
    except EOFError as exc:
        raise ContractError("INTERACTIVE_CONFIRMATION_MISSING", "terminal closed before confirmation was entered") from exc


def _read_hidden_passphrase(role: str) -> bytes:
    """Read an encrypted-key passphrase without permitting getpass echo fallback."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            return getpass.getpass(f"Passphrase for local encrypted {role} key (not echoed): ").encode("utf-8")
    except getpass.GetPassWarning as exc:
        raise ContractError("PRIVATE_KEY_PASSPHRASE_NOT_HIDDEN", "terminal cannot hide the private-key passphrase; no key was loaded") from exc
    except EOFError as exc:
        raise ContractError("PRIVATE_KEY_PASSPHRASE_MISSING", "terminal closed before the private-key passphrase was entered") from exc


def transaction_confirmation_code(action: str, intent, grant) -> str:
    """Make a short, action-specific code over the full signed intent and grant."""
    if action not in {"sign", "recover-signing"}:
        raise ContractError("CONFIRMATION_ACTION_INVALID", "short transaction confirmation is limited to signing and signing recovery")
    binding = {
        "action": action,
        "intent_hash": intent_hash(intent),
        "grant_hash": grant.get("grant_hash"),
        "unsigned_txid": intent["unsigned_txid"],
    }
    encoded = canonical_json(binding)
    digest = hashlib.sha256(b"THRONOS_REGTEST_MANUAL_CONFIRM_V1\x00" + encoded).hexdigest()
    return digest[:16].upper()


def _verified_cli_intent(config, registry, bundle, *, allow_expired: bool = False):
    fresh_domain = config.get("authority_id") == FRESH_AUTHORITY_ID
    return verify_bundle(
        bundle,
        registry,
        now=utc_now(),
        expected_executor_id=config["single_executor_id"],
        expected_fence=int(config["fence_token"]),
        allow_expired=allow_expired,
        expected_authority_domain_id=FRESH_AUTHORITY_ID if fresh_domain else None,
    )


def _confirm_transaction_manually(config, registry, bundle, *, action: str, allow_expired: bool = False):
    intent = _verified_cli_intent(config, registry, bundle, allow_expired=allow_expired)
    grant = bundle["grant"]
    code = transaction_confirmation_code(action, intent, grant)
    print("\nReview the verified Regtest transaction before continuing:")
    print(f"  authority domain: {config.get('authority_id', 'unspecified legacy domain')}")
    print(f"  input: {intent['input_outpoint']['txid']}:{intent['input_outpoint']['vout']} ({intent['input_amount_sat']} sats; {intent['input_confirmations']} confirmations)")
    print(f"  destination: {intent['destination_address']} — {intent['payout_sat']} sats")
    print(f"  change: {intent['change_address']} — {intent['change_amount_sat']} sats")
    print(f"  fee: {intent['fee_sat']} sats (maximum {intent['max_fee_sat']} sats)")
    print(f"  unsigned txid: {intent['unsigned_txid']}")
    print(f"  PSBT digest: {intent['prepared_psbt_sha256']}")
    print(f"  reserve: {intent['reserve_sat']} sats in {intent['reserve_domain']}; fence {intent['fence_token']}")
    print(f"  grant: {grant['grant_id']} expires {grant['expires_at']}")
    label = "SIGN" if action == "sign" else "RECOVER SIGN"
    phrase = f"{label} {code}"
    supplied = _type_confirmation(f"Type exactly '{phrase}' to continue: ")
    if supplied != phrase:
        raise ContractError("TRANSACTION_CONFIRMATION_MISMATCH", "manual confirmation code did not match the verified transaction and grant")
    return intent


def _role_key(config, registry, role, path_key):
    path = config.get(path_key)
    if not path:
        raise ContractError("LOCAL_KEY_PATH_MISSING", f"config must name {path_key}; private key file stays local")
    passphrase = _read_hidden_passphrase(role)
    try:
        return private_key_for_role(path, registry, role, passphrase)
    finally:
        passphrase = b"\x00" * len(passphrase)


def command_registry_import(args) -> None:
    release = args.release
    registry = import_public_registry_zip(args.zip, release=release)
    destination = Path(args.out_dir); destination.mkdir(parents=True, exist_ok=True)
    registry_path = destination / "trusted-regtest-registry.json"
    pin_path = destination / "trusted-regtest-registry.pin.json"
    registry_hash = "sha256:" + hashlib.sha256(canonical_json(registry)).hexdigest()
    write_json_atomic(registry_path, registry)
    profile_version = {"v0547": "0.5.4.8", "v0549": "0.5.4.9", "v0550": "0.5.5.0"}[release]
    write_json_atomic(pin_path, {"profile": f"thronos-regtest-registry-pin-v{profile_version}", "registry_sha256": registry_hash,
        "source_manifest_sha256": registry["source_manifest_sha256"], "source_archive_sha256": registry["source_archive_sha256"],
        "pinned_at": utc_now().isoformat().replace("+00:00", "Z")})
    # Verify the just-written pair before reporting it.
    load_pinned_registry(registry_path, pin_path)
    print(json.dumps({"status": "verified", "registry": str(registry_path), "pin": str(pin_path),
        "registry_sha256": registry_hash, "source_manifest_sha256": registry["source_manifest_sha256"],
        "source_archive_sha256": registry["source_archive_sha256"],
        "keys": [{"role": row["role"], "key_id": row["key_id"], "identity": row["identity"], "fingerprint": row["fingerprint"]} for row in registry["keys"]]}, indent=2))


def command_registry_list(args) -> None:
    registry = load_pinned_registry(args.registry, args.pin)
    release = registry_release(registry)
    print(json.dumps({"verified": True, "release": release,
        "purpose": "active_authorization" if release == "v0550" else "historical_signature_audit_only",
        "network": registry["network"], "keys": [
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
    fresh_domain = config.get("authority_id") == FRESH_AUTHORITY_ID
    registry_hash = "sha256:" + hashlib.sha256(canonical_json(registry)).hexdigest() if fresh_domain else None
    approval = create_operator_approval(intent, key, key_for_role(registry, "operator"), expires_seconds=args.expires_seconds,
        authority_domain_id=FRESH_AUTHORITY_ID if fresh_domain else None, registry_sha256=registry_hash)
    write_json_atomic(args.output, approval)
    print(json.dumps({"status": "approved", "approval_id": approval["approval_id"], "approval_hash": approval["approval_hash"], "expires_at": approval["expires_at"], "output": args.output}, indent=2))


def command_authority_issue(args) -> None:
    _check_flags()
    config = load_json(args.config); registry = make_registry(config); intent = load_json(args.intent); approval = load_json(args.approval)
    phrase = f"ISSUE REGTEST {intent['unsigned_txid']}"
    if _type_confirmation(f"Authority grant is bound to the exact approved PSBT/transaction. Type '{phrase}': ") != phrase:
        raise ContractError("AUTHORITY_CONFIRMATION_MISMATCH", "grant issuance confirmation did not match")
    key = _role_key(config, registry, "authority", "authority_private_key_file")
    bundle = issue_authority_bundle(intent, approval, key, key_for_role(registry, "authority"), registry,
        grant_seconds=args.grant_seconds, authority_domain_id=FRESH_AUTHORITY_ID if config.get("authority_id") == FRESH_AUTHORITY_ID else None)
    write_json_atomic(args.output, bundle)
    print(json.dumps({"status": "issued", "grant_id": bundle["grant"]["grant_id"], "grant_hash": bundle["grant"]["grant_hash"], "expires_at": bundle["grant"]["expires_at"], "output": args.output}, indent=2))


def command_witness_init(args) -> None:
    if args.epoch != 1:
        raise ContractError("WITNESS_BOOTSTRAP_EPOCH_FORBIDDEN", "only epoch 1 may be initialized; epoch advances require a signed one-time rotation certificate")
    genesis = build_genesis(args.authority_id, args.epoch)
    witness = SQLiteWitness(args.database, genesis=genesis, initialize=True)
    print(json.dumps({"status": "initialized", "checkpoint": witness.read()}, indent=2))


def _fresh_config(config, *, local_witness=False):
    if config.get("authority_id") != FRESH_AUTHORITY_ID or int(config.get("epoch", 1)) != 1:
        raise ContractError("FRESH_GENESIS_CONFIG_INVALID", "bootstrap config must name the v0550 fresh authority ID at epoch 1")
    if local_witness and not config.get("witness_database"):
        raise ContractError("WITNESS_DATABASE_PATH_MISSING", "bootstrap config must pin the local Windows witness database path")


def _assert_witness_never_initialized(witness):
    try:
        witness.read()
    except ContractError as exc:
        if exc.code != "WITNESS_NOT_INITIALIZED":
            raise
    else:
        raise ContractError("FRESH_GENESIS_STATE_NOT_EMPTY", "independent witness already has a checkpoint")
    if witness.db.execute("SELECT 1 FROM authority_rotations LIMIT 1").fetchone():
        raise ContractError("FRESH_GENESIS_STATE_NOT_EMPTY", "witness contains authority rotation history")
    if witness.db.execute("SELECT 1 FROM genesis_authorizations LIMIT 1").fetchone():
        raise ContractError("FRESH_GENESIS_AUTHORIZATION_REPLAYED", "witness has already consumed a fresh bootstrap approval")
    tables = {row[0] for row in witness.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if tables - {"witness_state", "authority_rotations", "genesis_authorizations", "sqlite_sequence"}:
        raise ContractError("FRESH_GENESIS_STATE_NOT_EMPTY", "witness contains unrecognized durable tables")


def command_fresh_bootstrap_approve(args) -> None:
    _check_flags()
    config = load_json(args.config); _fresh_config(config, local_witness=True); registry = make_registry(config)
    preflight = load_json(args.debian_preflight)
    selected = {key: preflight.get(key) for key in ("state", "candidate_for_fresh_genesis", "open_reservations", "witness_state")}
    if (selected["state"] != "verified_never_initialized" or selected["candidate_for_fresh_genesis"] is not True
            or selected["open_reservations"] != 0 or selected["witness_state"] != "uninitialized"):
        raise ContractError("FRESH_GENESIS_DEBIAN_PREFLIGHT_INVALID", "Debian host is not verified never-initialized; stop without key prompts")
    witness = SQLiteWitness(config["witness_database"])
    try:
        _assert_witness_never_initialized(witness)
        digest = "sha256:" + hashlib.sha256(canonical_json(registry)).hexdigest()
        phrase = f"APPROVE FRESH REGTEST {digest}"
        print("Debian preflight evidence reviewed for this approval:")
        print(json.dumps(selected, sort_keys=True, indent=2))
        if _type_confirmation(f"Review Debian never-initialized preflight and empty Windows witness. Type exactly '{phrase}': ") != phrase:
            raise ContractError("FRESH_GENESIS_APPROVAL_MISMATCH", "fresh genesis approval confirmation did not match")
        operator_key = _role_key(config, registry, "operator", "operator_private_key_file")
        authority_key = _role_key(config, registry, "authority", "authority_private_key_file")
        from datetime import timedelta
        now = utc_now()
        authorization = create_fresh_genesis_authorization(registry, operator_key, authority_key, now=now,
            expires_at=now + timedelta(hours=1), debian_preflight=selected)
        write_json_atomic(args.output, authorization)
        print(json.dumps({"status": "approved_not_initialized", "authority_id": FRESH_AUTHORITY_ID,
            "bootstrap_id": authorization["bootstrap_id"], "registry_sha256": digest,
            "authorization_hash": authorization["authorization_hash"], "expires_at": authorization["expires_at"],
            "output": args.output, "signing_or_broadcast": False}, indent=2))
    finally:
        witness.db.close()


def command_fresh_bootstrap_witness(args) -> None:
    _check_flags()
    config = load_json(args.config); _fresh_config(config, local_witness=True); registry = make_registry(config)
    authorization = load_json(args.authorization)
    verify_fresh_genesis_authorization(authorization, registry, now=utc_now())
    witness = SQLiteWitness(config["witness_database"])
    try:
        _assert_witness_never_initialized(witness)
        checkpoint = witness.initialize_fresh_genesis(authorization, registry, now=utc_now())
        print(json.dumps({"status": "witness_initialized_no_execution", "checkpoint": checkpoint,
                          "signing_or_broadcast": False}, indent=2))
    finally:
        witness.db.close()


def command_fresh_bootstrap_journal(args) -> None:
    _check_flags()
    config = load_json(args.config); _fresh_config(config); registry = make_registry(config)
    authorization = load_json(args.authorization)
    checkpoint = fresh_genesis_checkpoint(authorization, registry, allow_expired=True)
    for path in (Path(config["journal_file"]), Path(str(config["journal_file"]) + "-wal"),
                 Path(str(config["journal_file"]) + "-shm"), Path(str(config["journal_file"]) + ".anchor.json"),
                 Path(config["signed_transaction_dir"])):
        if path.exists():
            raise ContractError("FRESH_GENESIS_STATE_NOT_EMPTY", f"Debian bootstrap refuses existing settlement state path: {path.name}")
    witness = make_witness(config)
    if witness.read() != checkpoint:
        raise ContractError("FRESH_GENESIS_WITNESS_MISMATCH", "witness is not at the exact dual-signed bootstrap checkpoint")
    journal = DurableJournal(config["journal_file"], config["signed_transaction_dir"], witness,
        authority_id=FRESH_AUTHORITY_ID, epoch=1, bootstrap=True, registry=registry,
        bootstrap_authorization=authorization)
    try:
        print(json.dumps({"status": "fresh_genesis_initialized_no_execution",
                          "checkpoint": journal.assert_synchronized(), "signing_or_broadcast": False}, indent=2))
    finally:
        journal.close()


def command_witness_serve(args) -> None:
    serve_witness(
        args.database, args.host, args.port,
        args.cert, args.key, args.client_ca,
        args.expected_client_cn,
        expected_m1_client_cn=args.m1_client_cn,
        expected_m1_client_sha256=args.m1_client_sha256,
        m1_root_public_key_b64=args.m1_root_public_key_b64,
        m1_root_fingerprint=args.m1_root_fingerprint,
        m1_policy_path=getattr(args, 'm1_policy_path', None),
        m1_policy_fingerprint=getattr(args, 'm1_policy_fingerprint', None),
        expected_m2_client_cn=getattr(args, "m2_client_cn", "thronos-m2-admission-reader"),
        expected_m2_client_sha256=getattr(args, "m2_client_sha256", None),
    )


def command_m2_verify_authorization(args) -> None:
    _check_flags()
    from services.m2_independent_signer_gate import verify_from_local_config, MAX_BODY
    from services.settlement_intent_m1 import M1Error

    def bounded(path, limit):
        with Path(path).open("rb") as stream:
            raw = stream.read(limit + 1)
        if not 1 <= len(raw) <= limit:
            raise ContractError("M2_INPUT_SIZE_INVALID", "invalid local input size")
        return raw

    try:
        result = verify_from_local_config(
            config=strict_json(bounded(args.config, MAX_BODY)),
            handoff=strict_json(bounded(args.handoff, MAX_BODY)),
            bundle=strict_json(bounded(args.bundle, MAX_BODY)),
            psbt_bytes=bounded(args.psbt, 1048576),
        )
    except ContractError:
        raise
    except M1Error as exc:
        raise ContractError("M2_INDEPENDENT_VERIFICATION_REJECTED", exc.code) from exc
    except (ValueError, KeyError, TypeError, OSError) as exc:
        raise ContractError("M2_INDEPENDENT_VERIFICATION_REJECTED", "invalid independent verification input") from exc
    print(json.dumps(result, indent=2, sort_keys=True))


def _m2_execution_inputs(args, operation):
    _check_flags()
    if not args.enable_regtest:
        raise ContractError("REGTEST_GATE_REQUIRED", "explicit local Regtest gate required")
    from .workflow import _check_m2_regtest_mode, _verify_m2_current, _bounded_m2_psbt
    from services.m2_independent_signer_gate import MAX_BODY
    def bounded_json(path):
        with Path(path).open("rb") as stream:
            raw = stream.read(MAX_BODY + 1)
        if not 1 <= len(raw) <= MAX_BODY:
            raise ContractError("M2_INPUT_SIZE_INVALID", "invalid bounded input")
        return strict_json(raw)
    config, handoff, bundle = (bounded_json(args.config), bounded_json(args.handoff), bounded_json(args.bundle))
    _check_m2_regtest_mode(config, operation)
    registry = make_registry(config)
    return config, handoff, bundle, registry, _bounded_m2_psbt(args.psbt)


def command_m2_sign(args):
    from .workflow import sign_m2_psbt, _verify_m2_current
    config, handoff, bundle, registry, psbt = _m2_execution_inputs(args, "signing")
    _verify_m2_current(config, bundle, registry, handoff, psbt, operation="signing")
    intent = _confirm_transaction_manually(config, registry, bundle, action="sign")
    key = _role_key(config, registry, "receipt", "receipt_private_key_file")
    result = sign_m2_psbt(config, handoff, bundle, args.psbt, key,
                          explicit_confirmation=f"SIGN REGTEST {intent['unsigned_txid']}")
    write_json_atomic(args.receipt_out, result["receipt"])
    print(json.dumps({k:v for k,v in result.items() if k != "receipt"} | {"receipt_file":args.receipt_out}, indent=2))


def command_m2_recover_signing(args):
    from .workflow import recover_m2_signing, _verify_m2_current
    config, handoff, bundle, registry, psbt = _m2_execution_inputs(args, "signing")
    _verify_m2_current(config, bundle, registry, handoff, psbt, operation="signing")
    intent = _confirm_transaction_manually(config, registry, bundle, action="recover-signing")
    key = _role_key(config, registry, "receipt", "receipt_private_key_file")
    result = recover_m2_signing(config, handoff, bundle, args.psbt, key,
                               explicit_confirmation=f"RECOVER SIGN REGTEST {intent['unsigned_txid']}")
    write_json_atomic(args.receipt_out, result["receipt"])
    print(json.dumps({k:v for k,v in result.items() if k != "receipt"} | {"receipt_file":args.receipt_out}, indent=2))


def command_m2_broadcast(args):
    from .workflow import broadcast_m2_transaction, _verify_m2_current
    config, handoff, bundle, registry, psbt = _m2_execution_inputs(args, "broadcast")
    _verify_m2_current(config, bundle, registry, handoff, psbt, operation="broadcast")
    intent = _verified_cli_intent(config, registry, bundle)
    receipt = load_json(args.receipt)
    verify_signed_receipt(receipt, registry, bundle)
    raw_tx = Path(args.signed_tx).read_bytes()
    meta = verify_signed_raw(raw_tx, intent)
    if receipt["raw_tx_sha256"] != meta["raw_tx_sha256"]:
        raise ContractError("RECEIPT_RAW_TX_MISMATCH", "signed raw digest mismatch")
    print(f"M2 Regtest payout {intent['payout_sat']} sats to {intent['destination_address']}; "
          f"change {intent['change_amount_sat']} sats; fee {intent['fee_sat']} sats")
    phrase = f"BROADCAST REGTEST {intent['unsigned_txid']}"
    if _type_confirmation(f"Type exactly '{phrase}': ") != phrase:
        raise ContractError("OPERATOR_CONFIRMATION_MISMATCH", "broadcast confirmation differs")
    key = _role_key(config, registry, "authority", "authority_private_key_file")
    result = broadcast_m2_transaction(config, handoff, bundle, args.psbt, receipt, raw_tx, key,
                                      explicit_confirmation=phrase, outbox_path=args.outbox)
    print(json.dumps(result, indent=2))


def command_m2_export_signed(args):
    """Export a completed receipt + raw tx to a *new* handoff directory."""
    from .workflow import export_m2_signed
    from services.m2_independent_signer_gate import MAX_BODY
    _check_flags()
    if not args.enable_regtest:
        raise ContractError("REGTEST_GATE_REQUIRED", "explicit local Regtest gate required")
    def bounded_json(path):
        with Path(path).open("rb") as stream:
            raw = stream.read(MAX_BODY + 1)
        if not 1 <= len(raw) <= MAX_BODY:
            raise ContractError("M2_INPUT_SIZE_INVALID", "invalid bounded input")
        return strict_json(raw)
    config, bundle = bounded_json(args.config), bounded_json(args.bundle)
    result = export_m2_signed(config, bundle)
    # Never overwrite previously exported artifacts. The manifest is written
    # last: a directory missing it is an incomplete handoff, not usable.
    target = Path(args.out_dir)
    try:
        target.mkdir(mode=0o700, exist_ok=False)
    except FileExistsError as exc:
        raise ContractError("M2_EXPORT_DESTINATION_EXISTS", "use a new export directory; existing artifacts are preserved") from exc
    receipt_bytes = canonical_json(result["receipt"])
    inputs = {"bundle.json":canonical_json(bundle), "receipt.json":receipt_bytes,
              "signed.tx":result["raw_tx"]}
    for name, raw in inputs.items():
        DurableJournal._atomic_private_write(target / name, raw)
    manifest = {"schema":"thronos/m2/signed-artifact-export/v1", "network":"regtest",
                "status":result["status"], "txid":result["txid"],
                "reservation_state":result["reservation_state"],
                "checkpoint":result["checkpoint"],
                "broadcast_authorized":False,
                "sha256":{name:hashlib.sha256(raw).hexdigest() for name,raw in inputs.items()}}
    write_json_atomic(target / "export-manifest.json", manifest)
    print(json.dumps(manifest, indent=2, sort_keys=True))
    print("M2 EXPORT ONLY; NO NEW SIGNATURE OR BROADCAST")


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
    intent = _confirm_transaction_manually(config, registry, bundle, action="sign")
    key = _role_key(config, registry, "receipt", "receipt_private_key_file")
    # Keep the workflow's full txid check unchanged. The short terminal code
    # above is only a human-presence prompt, derived from the verified full intent.
    result = sign_psbt(config, bundle, args.psbt, key, registry,
                       explicit_confirmation=f"SIGN REGTEST {intent['unsigned_txid']}", witness=witness)
    write_json_atomic(args.receipt_out, result["receipt"])
    print(json.dumps({k: v for k, v in result.items() if k != "receipt"} | {"receipt_file": args.receipt_out}, indent=2))


def command_recover_signing(args) -> None:
    _check_flags()
    if not args.enable_regtest: raise ContractError("REGTEST_GATE_REQUIRED", "real signer recovery requires --enable-regtest")
    config = load_json(args.config); registry = make_registry(config); bundle = load_json(args.bundle); witness = make_witness(config)
    intent = _confirm_transaction_manually(config, registry, bundle, action="recover-signing", allow_expired=True)
    key = _role_key(config, registry, "receipt", "receipt_private_key_file")
    result = recover_signing(config, bundle, key, registry,
                             explicit_confirmation=f"RECOVER SIGN REGTEST {intent['unsigned_txid']}", witness=witness)
    write_json_atomic(args.receipt_out, result["receipt"])
    print(json.dumps({k: v for k, v in result.items() if k != "receipt"} | {"receipt_file": args.receipt_out}, indent=2))


def command_broadcast(args) -> None:
    _check_flags()
    if not args.enable_regtest: raise ContractError("REGTEST_GATE_REQUIRED", "real broadcast operation requires --enable-regtest")
    config = load_json(args.config); registry = make_registry(config); bundle = load_json(args.bundle); receipt = load_json(args.receipt)
    witness_database = config.get("witness_database")
    if not witness_database: raise ContractError("WITNESS_DATABASE_PATH_MISSING", "Windows broadcaster must pin its existing independent witness database")
    witness_checkpoint = read_checkpoint_readonly(witness_database)
    intent = _verified_cli_intent(config, registry, bundle, allow_expired=True)
    verify_signed_receipt(receipt, registry, bundle)
    raw_tx = Path(args.signed_tx).read_bytes()
    raw_meta = verify_signed_raw(raw_tx, intent)
    if receipt.get("raw_tx_sha256") != raw_meta["raw_tx_sha256"]:
        raise ContractError("RECEIPT_RAW_TX_MISMATCH", "receipt does not bind supplied signed transaction")
    print("\nReview the verified signed Regtest transaction before continuing:")
    print(f"  authority domain: {config.get('authority_id', 'unspecified legacy domain')}")
    print(f"  input: {intent['input_outpoint']['txid']}:{intent['input_outpoint']['vout']} ({intent['input_amount_sat']} sats)")
    print(f"  destination: {intent['destination_address']} — {intent['payout_sat']} sats")
    print(f"  change: {intent['change_address']} — {intent['change_amount_sat']} sats")
    print(f"  fee: {intent['fee_sat']} sats (maximum {intent['max_fee_sat']} sats)")
    print(f"  unsigned txid: {intent['unsigned_txid']}")
    print(f"  raw transaction SHA256: {raw_meta['raw_tx_sha256']}")
    print(f"  reserve: {intent['reserve_sat']} sats in {intent['reserve_domain']}; fence {intent['fence_token']}")
    print(f"  witness: epoch {witness_checkpoint.get('epoch')} / sequence {witness_checkpoint.get('sequence')} / {witness_checkpoint.get('status')}")
    typed = _type_confirmation(
        f"Review the signed transaction. Core will run testmempoolaccept before any send. "
        f"Type exactly 'BROADCAST REGTEST {intent['unsigned_txid']}': "
    )
    key = _role_key(config, registry, "authority", "authority_private_key_file")
    result = broadcast_transaction(config, bundle, receipt, raw_tx, key, registry, explicit_confirmation=typed,
                                   witness_checkpoint=witness_checkpoint, outbox_path=args.outbox)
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
    registry = load_current_pinned_registry(args.registry, args.pin); bundle = load_json(args.bundle)
    intent = verify_bundle(bundle, registry, now=utc_now(), expected_executor_id=args.executor_id, expected_fence=args.fence)
    print(json.dumps({"verified": True, "network": "regtest", "authorization_ref": intent["authorization_ref"], "txid": intent["unsigned_txid"], "grant_hash": bundle["grant"]["grant_hash"]}, indent=2))


def command_revoke_authorization(args) -> None:
    _check_flags()
    config = load_json(args.config); witness = make_witness(config); journal = make_journal(config, witness)
    phrase = f"REVOKE REGTEST {args.authorization_ref}"
    try:
        if _type_confirmation(f"This permanently revokes an unclaimed grant. Type exactly '{phrase}': ") != phrase:
            raise ContractError("REVOCATION_CONFIRMATION_MISMATCH", "explicit revocation confirmation did not match")
        result = journal.revoke(args.authorization_ref, reason=args.reason, request_id=args.request_id)
        print(json.dumps(result, indent=2))
    finally:
        journal.close()


def command_rotation_quiescence(args) -> None:
    _check_flags()
    from .rotation import create_quiescence_attestation
    old_registry = load_historical_pinned_registry(args.registry, args.pin)
    config = load_json(args.config); witness = make_witness(config); journal = make_journal(config, witness, recovery_only=True)
    try:
        receipt_key = _role_key(config, old_registry, "receipt", "receipt_private_key_file")
        attestation = create_quiescence_attestation(journal, old_registry, receipt_key,
                                                    rotation_id=args.rotation_id, now=utc_now())
        write_json_atomic(args.output, attestation)
        print(json.dumps({"status": "quiescent", "rotation_id": args.rotation_id,
                          "checkpoint_hash": attestation["checkpoint_hash"], "pending_count": 0,
                          "output": args.output}, indent=2))
    finally:
        journal.close()


def command_rotation_certify(args) -> None:
    _check_flags()
    from .rotation import create_rotation_certificate, verify_rotation_certificate
    config = load_json(args.config)
    new_registry = load_current_pinned_registry(config["registry_file"], config["registry_pin_file"])
    old_registry = load_historical_pinned_registry(args.old_registry, args.old_pin)
    witness = SQLiteWitness(args.witness_database)
    checkpoint = witness.read()
    quiescence = load_json(args.quiescence)
    new_authority = key_for_role(new_registry, "authority", utc_now())
    phrase = f"ROTATE REGTEST AUTHORITY {new_authority['fingerprint']} EPOCH 2 {args.rotation_id}"
    if _type_confirmation(f"This creates a forward-only authority rotation. Type exactly '{phrase}': ") != phrase:
        raise ContractError("ROTATION_CONFIRMATION_MISMATCH", "typed rotation confirmation did not match pinned Authority fingerprint and epoch")
    operator_key = _role_key(config, new_registry, "operator", "operator_private_key_file")
    authority_key = _role_key(config, new_registry, "authority", "authority_private_key_file")
    certificate = create_rotation_certificate(old_registry, new_registry, checkpoint, quiescence,
                                              operator_key, authority_key, rotation_id=args.rotation_id,
                                              now=utc_now())
    verify_rotation_certificate(certificate, old_registry, new_registry)
    write_json_atomic(args.output, certificate)
    print(json.dumps({"status": "certified", "rotation_id": args.rotation_id,
                      "certificate_hash": certificate["certificate_hash"], "from_epoch": 1,
                      "to_epoch": 2, "authority_key_id": certificate["new_authority_key_id"],
                      "authority_fingerprint": certificate["new_authority_fingerprint"],
                      "output": args.output}, indent=2))


def command_rotation_witness(args) -> None:
    _check_flags()
    from .rotation import verify_rotation_certificate
    certificate = load_json(args.certificate)
    old_registry = load_historical_pinned_registry(args.old_registry, args.old_pin)
    new_registry = load_current_pinned_registry(args.new_registry, args.new_pin)
    verify_rotation_certificate(certificate, old_registry, new_registry)
    witness = SQLiteWitness(args.database)
    checkpoint = witness.rotate_epoch(certificate, old_registry, new_registry)
    print(json.dumps({"status": "witness_rotated", "rotation_id": certificate["rotation_id"],
                      "checkpoint": checkpoint}, indent=2))


def command_rotation_journal(args) -> None:
    _check_flags()
    from .rotation import create_migration_attestation, verify_rotation_certificate
    config = load_json(args.config); certificate = load_json(args.certificate)
    old_registry = load_historical_pinned_registry(args.old_registry, args.old_pin)
    new_registry = load_current_pinned_registry(config["registry_file"], config["registry_pin_file"])
    verify_rotation_certificate(certificate, old_registry, new_registry)
    receipt_key = _role_key(config, new_registry, "receipt", "receipt_private_key_file")
    witness = make_witness(config)
    journal = make_journal(config, witness, recovery_only=True)
    try:
        result = journal.apply_authority_rotation(certificate, old_registry, new_registry)
    finally:
        journal.close()
    active = make_journal(config, witness)
    try:
        checkpoint = active.assert_synchronized()
    finally:
        active.close()
    attestation = create_migration_attestation(certificate, old_registry, new_registry, checkpoint, receipt_key, now=utc_now())
    write_json_atomic(args.proof_out, attestation)
    print(json.dumps({**result, "synchronized_checkpoint": checkpoint,
                      "migration_attestation_hash": attestation["attestation_hash"],
                      "proof_file": args.proof_out}, indent=2))


def command_verify_rotation_migration(args) -> None:
    from .rotation import verify_migration_attestation
    old_registry = load_historical_pinned_registry(args.old_registry, args.old_pin)
    new_registry = load_current_pinned_registry(args.new_registry, args.new_pin)
    certificate = load_json(args.certificate)
    attestation = load_json(args.attestation)
    target = verify_migration_attestation(attestation, certificate, old_registry, new_registry)
    if args.witness_database:
        witness = SQLiteWitness(args.witness_database)
    else:
        config = load_json(args.config)
        witness = make_witness(config)
    observed = witness.read()
    if observed != target:
        raise ContractError("ROTATION_WITNESS_MIGRATION_MISMATCH", "independent witness is not at the attested epoch-2 checkpoint")
    print(json.dumps({"verified": True, "executable": False, "epoch": target["epoch"],
                      "rotation_id": certificate["rotation_id"], "checkpoint_hash": target["checkpoint_hash"],
                      "attestation_hash": attestation["attestation_hash"]}, indent=2))


def command_verify_retired(args) -> None:
    from .rotation import verify_retired_evidence_for_audit
    old_registry = load_historical_pinned_registry(args.registry, args.pin)
    bundle, receipt = load_json(args.bundle), load_json(args.receipt)
    events = load_json(args.events) if args.events else []
    if not isinstance(events, list):
        raise ContractError("HISTORICAL_EVENTS_INVALID", "historical events input must be a JSON array")
    result = verify_retired_evidence_for_audit(bundle, receipt, events, old_registry)
    print(json.dumps(result, indent=2))



def command_recovery_inspect(args) -> None:
    from .recovery import inspect_recovery_state
    config = load_json(args.config); witness = make_witness(config)
    result = inspect_recovery_state(config["journal_file"], config["signed_transaction_dir"], witness)
    print(json.dumps(result, indent=2))
    if result["state"] == "unsafe_or_unknown":
        raise ContractError("RECOVERY_STATE_UNSAFE", result.get("reason", "state is ambiguous"))


def command_recovery_verify(args) -> None:
    from .recovery import verify_recovery_authorization
    source = load_historical_pinned_registry(args.source_registry, args.source_pin)
    target = load_current_pinned_registry(args.target_registry, args.target_pin)
    authorization = load_json(args.authorization)
    source_checkpoint = load_json(args.source_checkpoint)
    anchor = load_json(args.recovery_anchor)
    result = verify_recovery_authorization(authorization, source, target, source_checkpoint, anchor,
                                           args.recovery_anchor_fingerprint, now=utc_now())
    print(json.dumps(result, indent=2))

def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="thronos-regtest", description="Bound local Regtest settlement integration; no backend RPC or production execution")
    sub = p.add_subparsers(dest="command", required=True)
    q = sub.add_parser("registry-import", help="verify public-only registry archive and release pins")
    q.add_argument("--zip", required=True); q.add_argument("--out-dir", required=True); q.add_argument("--release", choices=("v0547", "v0549", "v0550"), default="v0550"); q.set_defaults(func=command_registry_import)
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
    q = sub.add_parser("fresh-bootstrap-approve", help="dual-sign a fresh v0550 genesis only after Debian preflight review")
    q.add_argument("--config", required=True); q.add_argument("--debian-preflight", required=True); q.add_argument("--output", required=True); q.set_defaults(func=command_fresh_bootstrap_approve)
    q = sub.add_parser("fresh-bootstrap-witness", help="consume the one-time approval on the empty Windows witness")
    q.add_argument("--config", required=True); q.add_argument("--authorization", required=True); q.set_defaults(func=command_fresh_bootstrap_witness)
    q = sub.add_parser("fresh-bootstrap-journal", help="initialize the absent Debian journal against the exact approved witness genesis")
    q.add_argument("--config", required=True); q.add_argument("--authorization", required=True); q.set_defaults(func=command_fresh_bootstrap_journal)
    q = sub.add_parser("witness-serve", help="run independent HTTPS mTLS checkpoint service")
    q.add_argument("--database", required=True); q.add_argument("--host", default="0.0.0.0"); q.add_argument("--port", type=int, default=9443); q.add_argument("--cert", required=True); q.add_argument("--key", required=True); q.add_argument("--client-ca", required=True); q.add_argument("--expected-client-cn", default="thronos-regtest-signer")
    q.add_argument("--m1-client-cn", default="thronos-m1-evidence-monitor")
    q.add_argument("--m1-client-sha256", default=None)
    q.add_argument("--m1-root-public-key-b64", default=None)
    q.add_argument("--m1-root-fingerprint", default=None)
    q.add_argument("--m1-policy-path", default=None)
    q.add_argument("--m1-policy-fingerprint", default=None)
    q.add_argument("--m2-client-cn", default="thronos-m2-admission-reader")
    q.add_argument("--m2-client-sha256", default=None)
    q.set_defaults(func=command_witness_serve)
    q = sub.add_parser("journal-init", help="initialize signer journal only against initialized Windows witness")
    q.add_argument("--config", required=True); q.set_defaults(func=command_journal_init)
    q = sub.add_parser("recover-anchor", help="reconcile local crash anchor only after exact witness match")
    q.add_argument("--config", required=True); q.set_defaults(func=command_recover_anchor)
    q = sub.add_parser("m2-verify-authorization", help="read-only independent M2 signed authorization verification")
    for option in ("config", "handoff", "bundle", "psbt"):
        q.add_argument("--" + option, required=True)
    q.set_defaults(func=command_m2_verify_authorization)
    for command, handler, extra in (
        ("m2-sign", command_m2_sign, ("receipt-out",)),
        ("m2-recover-signing", command_m2_recover_signing, ("receipt-out",)),
        ("m2-broadcast", command_m2_broadcast, ("receipt", "signed-tx", "outbox")),
    ):
        q = sub.add_parser(command, help="explicit local M2 Regtest operation with current independent admission")
        q.add_argument("--enable-regtest", action="store_true", required=True)
        for option in ("config", "handoff", "bundle", "psbt", *extra):
            q.add_argument("--" + option, required=True)
        q.set_defaults(func=handler)
    q = sub.add_parser("m2-export-signed", help="export exact already-committed Regtest receipt and raw transaction without resigning")
    q.add_argument("--enable-regtest", action="store_true", required=True)
    for option in ("config", "bundle", "out-dir"):
        q.add_argument("--" + option, required=True)
    q.set_defaults(func=command_m2_export_signed)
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
    q = sub.add_parser("revoke-authorization", help="explicitly revoke an unclaimed v0548 grant before rotation")
    q.add_argument("--config", required=True); q.add_argument("--authorization-ref", required=True); q.add_argument("--reason", required=True); q.add_argument("--request-id", required=True); q.set_defaults(func=command_revoke_authorization)
    q = sub.add_parser("rotation-quiescence", help="receipt-sign a synchronized zero-open-reservation checkpoint")
    q.add_argument("--config", required=True); q.add_argument("--registry", required=True); q.add_argument("--pin", required=True); q.add_argument("--rotation-id", required=True); q.add_argument("--output", required=True); q.set_defaults(func=command_rotation_quiescence)
    q = sub.add_parser("rotation-certify", help="operator and new Authority certify the epoch-2 transition on Windows")
    q.add_argument("--config", required=True); q.add_argument("--witness-database", required=True); q.add_argument("--old-registry", required=True); q.add_argument("--old-pin", required=True); q.add_argument("--quiescence", required=True); q.add_argument("--rotation-id", required=True); q.add_argument("--output", required=True); q.set_defaults(func=command_rotation_certify)
    q = sub.add_parser("rotation-witness", help="apply a verified, one-time rotation to the independent SQLite witness")
    q.add_argument("--database", required=True); q.add_argument("--old-registry", required=True); q.add_argument("--old-pin", required=True); q.add_argument("--new-registry", required=True); q.add_argument("--new-pin", required=True); q.add_argument("--certificate", required=True); q.set_defaults(func=command_rotation_witness)
    q = sub.add_parser("rotation-journal", help="recoverably migrate the existing Debian journal after witness commit")
    q.add_argument("--config", required=True); q.add_argument("--old-registry", required=True); q.add_argument("--old-pin", required=True); q.add_argument("--certificate", required=True); q.add_argument("--proof-out", required=True); q.set_defaults(func=command_rotation_journal)
    q = sub.add_parser("verify-rotation-migration", help="independently verify the signed epoch-2 receipt and witness checkpoint")
    q.add_argument("--old-registry", required=True); q.add_argument("--old-pin", required=True); q.add_argument("--new-registry", required=True); q.add_argument("--new-pin", required=True); q.add_argument("--certificate", required=True); q.add_argument("--attestation", required=True)
    witness_group = q.add_mutually_exclusive_group(required=True); witness_group.add_argument("--witness-database"); witness_group.add_argument("--config")
    q.set_defaults(func=command_verify_rotation_migration)
    q = sub.add_parser("recovery-inspect", help="read-only classification of journal, artifacts, anchor and independent witness")
    q.add_argument("--config", required=True); q.set_defaults(func=command_recovery_inspect)
    q = sub.add_parser("recovery-verify", help="read-only verification of separately anchored v0550 recovery evidence")
    q.add_argument("--source-registry", required=True); q.add_argument("--source-pin", required=True)
    q.add_argument("--target-registry", required=True); q.add_argument("--target-pin", required=True)
    q.add_argument("--authorization", required=True); q.add_argument("--source-checkpoint", required=True)
    q.add_argument("--recovery-anchor", required=True); q.add_argument("--recovery-anchor-fingerprint", required=True)
    q.set_defaults(func=command_recovery_verify)
    q = sub.add_parser("verify-retired-evidence", help="verify old grants, receipts and events for audit only")
    q.add_argument("--registry", required=True); q.add_argument("--pin", required=True); q.add_argument("--bundle", required=True); q.add_argument("--receipt", required=True); q.add_argument("--events"); q.set_defaults(func=command_verify_retired)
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
