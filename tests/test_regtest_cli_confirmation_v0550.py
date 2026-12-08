from __future__ import annotations

import copy
import getpass
import hashlib
import io
import warnings
from datetime import timedelta
from types import SimpleNamespace

import pytest

from thronos_regtest_settlement import cli
from thronos_regtest_settlement.security import ContractError, canonical_json, utc_now
from test_regtest_settlement_v0548 import make_bundle


class _Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_public_confirmation_is_visible_and_requires_a_terminal(monkeypatch):
    terminal_in = _Terminal("SIGN 0123456789ABCDEF\n")
    terminal_out = _Terminal()
    monkeypatch.setattr(cli.sys, "stdin", terminal_in)
    monkeypatch.setattr(cli.sys, "stdout", terminal_out)

    assert cli._type_confirmation("Confirm transaction: ") == "SIGN 0123456789ABCDEF"
    assert "Confirm transaction:" in terminal_out.getvalue()

    monkeypatch.setattr(cli.sys, "stdin", io.StringIO("this must not be consumed\n"))
    monkeypatch.setattr(cli.sys, "stdout", io.StringIO())
    with pytest.raises(ContractError) as exc:
        cli._type_confirmation("Confirm transaction: ")
    assert exc.value.code == "INTERACTIVE_TTY_REQUIRED"


def test_private_key_passphrases_still_use_hidden_getpass_and_reject_echo_fallback(monkeypatch):
    calls = []
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: calls.append(prompt) or "test-only-passphrase")
    assert cli._read_hidden_passphrase("receipt") == b"test-only-passphrase"
    assert calls and "not echoed" in calls[0]

    def echoed_fallback(prompt):
        warnings.warn("echo fallback", getpass.GetPassWarning)
        return "must-not-be-used"

    monkeypatch.setattr(cli.getpass, "getpass", echoed_fallback)
    with pytest.raises(ContractError) as exc:
        cli._read_hidden_passphrase("receipt")
    assert exc.value.code == "PRIVATE_KEY_PASSPHRASE_NOT_HIDDEN"


def test_manual_code_is_short_operation_specific_and_binds_the_full_intent_and_grant():
    registry, keys, bundle, psbt, unsigned = make_bundle()
    intent, grant = bundle["intent"], bundle["grant"]
    code = cli.transaction_confirmation_code("sign", intent, grant)
    assert len(code) == 16
    assert code == code.upper() and all(char in "0123456789ABCDEF" for char in code)

    expected_binding = {
        "action": "sign",
        "intent_hash": cli.intent_hash(intent),
        "grant_hash": grant["grant_hash"],
        "unsigned_txid": intent["unsigned_txid"],
    }
    expected = hashlib.sha256(b"THRONOS_REGTEST_MANUAL_CONFIRM_V1\x00" + canonical_json(expected_binding)).hexdigest()[:16].upper()
    assert code == expected

    assert cli.transaction_confirmation_code("recover-signing", intent, grant) != code
    changed_intent = copy.deepcopy(intent)
    changed_intent["fee_sat"] -= 1
    changed_intent["change_amount_sat"] += 1
    assert cli.transaction_confirmation_code("sign", changed_intent, grant) != code
    changed_grant = {**grant, "grant_hash": "sha256:" + "0" * 64}
    assert cli.transaction_confirmation_code("sign", intent, changed_grant) != code
    with pytest.raises(ContractError) as exc:
        cli.transaction_confirmation_code("broadcast", intent, grant)
    assert exc.value.code == "CONFIRMATION_ACTION_INVALID"


def test_sign_cli_translates_short_prompt_to_the_existing_full_txid_check(monkeypatch, tmp_path, capsys):
    registry, keys, bundle, psbt, unsigned = make_bundle()
    config = {
        "authority_id": "thronos-earn-regtest-v0548",
        "single_executor_id": bundle["intent"]["single_executor_id"],
        "fence_token": bundle["intent"]["fence_token"],
    }
    reads = {"config.json": config, "bundle.json": bundle}
    monkeypatch.setattr(cli, "_check_flags", lambda: None)
    monkeypatch.setattr(cli, "load_json", lambda path: reads[str(path)])
    monkeypatch.setattr(cli, "make_registry", lambda _config: registry)
    monkeypatch.setattr(cli, "make_witness", lambda _config: object())
    order = []

    def type_phrase(prompt):
        order.append("confirmation")
        code = cli.transaction_confirmation_code("sign", bundle["intent"], bundle["grant"])
        assert prompt == f"Type exactly 'SIGN {code}' to continue: "
        return f"SIGN {code}"

    monkeypatch.setattr(cli, "_type_confirmation", type_phrase)

    def role_key(_config, _registry, role, _path):
        order.append("hidden_key_passphrase")
        assert role == "receipt"
        return keys["receipt"]

    monkeypatch.setattr(cli, "_role_key", role_key)
    seen = {}

    def fake_sign(_config, received_bundle, _psbt, _key, _registry, *, explicit_confirmation, witness):
        seen["confirmation"] = explicit_confirmation
        seen["bundle"] = received_bundle
        return {"status": "signed", "receipt": {"synthetic": True}, "txid": bundle["intent"]["unsigned_txid"]}

    monkeypatch.setattr(cli, "sign_psbt", fake_sign)
    monkeypatch.setattr(cli, "write_json_atomic", lambda *_args: None)
    args = SimpleNamespace(enable_regtest=True, config="config.json", bundle="bundle.json",
                           psbt=str(tmp_path / "prepared.psbt"), receipt_out=str(tmp_path / "receipt.json"))

    cli.command_sign(args)

    assert order == ["confirmation", "hidden_key_passphrase"]
    assert seen["confirmation"] == f"SIGN REGTEST {bundle['intent']['unsigned_txid']}"
    output = capsys.readouterr().out
    assert f"unsigned txid: {bundle['intent']['unsigned_txid']}" in output
    assert bundle["intent"]["prepared_psbt_sha256"] in output
    assert bundle["intent"]["destination_address"] in output


def test_recovery_prompt_accepts_short_code_but_preserves_full_recovery_binding(monkeypatch, tmp_path, capsys):
    old_now = utc_now() - timedelta(minutes=10)
    registry, keys, bundle, psbt, unsigned = make_bundle(now=old_now, approval_seconds=3600, grant_seconds=120)
    config = {
        "authority_id": "thronos-earn-regtest-v0548",
        "single_executor_id": bundle["intent"]["single_executor_id"],
        "fence_token": bundle["intent"]["fence_token"],
    }
    reads = {"config.json": config, "bundle.json": bundle}
    monkeypatch.setattr(cli, "_check_flags", lambda: None)
    monkeypatch.setattr(cli, "load_json", lambda path: reads[str(path)])
    monkeypatch.setattr(cli, "make_registry", lambda _config: registry)
    monkeypatch.setattr(cli, "make_witness", lambda _config: object())
    prompts = []
    def type_phrase(prompt):
        prompts.append(prompt)
        code = cli.transaction_confirmation_code("recover-signing", bundle["intent"], bundle["grant"])
        assert prompt == f"Type exactly 'RECOVER SIGN {code}' to continue: "
        return f"RECOVER SIGN {code}"
    monkeypatch.setattr(cli, "_type_confirmation", type_phrase)
    monkeypatch.setattr(cli, "_role_key", lambda *_args: keys["receipt"])
    seen = {}

    def fake_recover(_config, received_bundle, _key, _registry, *, explicit_confirmation, witness):
        seen["confirmation"] = explicit_confirmation
        return {"status": "recovered_without_resigning", "receipt": {"synthetic": True}}

    monkeypatch.setattr(cli, "recover_signing", fake_recover)
    monkeypatch.setattr(cli, "write_json_atomic", lambda *_args: None)
    args = SimpleNamespace(enable_regtest=True, config="config.json", bundle="bundle.json",
                           receipt_out=str(tmp_path / "receipt.json"))

    cli.command_recover_signing(args)

    assert prompts and "RECOVER SIGN " in prompts[0]
    assert seen["confirmation"] == f"RECOVER SIGN REGTEST {bundle['intent']['unsigned_txid']}"
    assert f"unsigned txid: {bundle['intent']['unsigned_txid']}" in capsys.readouterr().out


def test_authority_grant_lifetime_default_remains_120_seconds():
    args = cli.parser().parse_args([
        "authority-issue", "--config", "config.json", "--intent", "intent.json",
        "--approval", "approval.json", "--output", "bundle.json",
    ])
    assert args.grant_seconds == 120


def test_signing_still_requires_the_explicit_regtest_gate():
    with pytest.raises(SystemExit):
        cli.parser().parse_args([
            "sign", "--config", "config.json", "--bundle", "bundle.json",
            "--psbt", "prepared.psbt", "--receipt-out", "receipt.json",
        ])
