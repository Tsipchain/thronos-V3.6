#!/usr/bin/env python3
"""Build the deterministic, Regtest-only v0.5.6.0 M1-S1 review package."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
VERSION = "0.5.6.0-m1-s1"
FILES = (
    "delphi_admin.py", "governance/__init__.py", "governance/d3lfoi_credentials.py",
    "pythia_node_manager.py", "quorum_agent.py", "quorum_consensus_bls.py", "quorum_crypto.py",
    "requirements.txt", "requirements-regtest-runtime.txt",
    "schemas/m1-evidence-key-registry.schema.json", "schemas/settlement-evidence-m1.schema.json",
    "schemas/settlement-intent-proposal-m1.schema.json", "schemas/settlement-policy-m1.schema.json",
    "server.py", "services/btc_observer.py", "services/d3lfoi_security.py",
    "services/m1_s1_evidence.py", "services/m1_s1_witness.py", "services/settlement_intent_m1.py",
    "templates/d3lfoi_admin.html", "thronos_regtest_settlement/journal.py",
    "thronos_regtest_settlement/witness.py",
    "tests/test_d3lfoi_security_s1.py", "tests/test_m1_s1_evidence_publisher.py",
    "tests/test_m1_s1_witness.py", "tests/test_quorum_security_s1.py",
    "tests/test_regtest_settlement_v0548.py", "tests/test_settlement_intent_m1.py",
    "tests/test_btc_observer.py", "tests/test_regtest_fresh_genesis_v0550.py",
    "tests/test_regtest_signed_lifecycle_v0550.py", "tests/test_regtest_cli_confirmation_v0550.py",
    "tests/test_regtest_authority_rotation_v0549.py", "tests/test_regtest_authority_recovery_v0550.py",
    "tests/test_btc_actual_clock_authorization_v1.py", "tests/test_btc_execution_authorization_v0545.py",
    "tests/test_pythia_btc_reserve.py", "tests/test_pythia_wallet_settlement_quote.py",
    "tests/test_earn_thr_linked_wallet_preflight.py", "tests/test_earn_account.py",
    "tests/test_m1_s1_package.py",
    "docs/THRONOS_M1_S1_SECURITY_HARDENING_V0_5_6_0.md",
)
PROFILE = {
    "schema": "thronos/regtest-security-package/v1",
    "version": VERSION,
    "network": "regtest",
    "production_financial_flags": {
        "BTC_PLEDGE_ENABLED": 0,
        "BRIDGE_DEPOSIT_ENABLED": 0,
        "BRIDGE_WITHDRAW_ENABLED": 0,
        "BTC_DEPOSIT_DELIVERY_ENABLED": 0,
        "EARN_BTC_EXTERNAL_CASHOUT_ENABLED": 0,
        "EARN_BTC_AUTOMATIC_PAYOUT_ENABLED": 0,
        "CREDIT_ENABLED": 0,
        "SYSTEM_WALLET_SETTLEMENT_ENABLED": 0,
    },
    "signing_enabled": False,
    "broadcast_enabled": False,
    "genesis_initialization_enabled": False,
    "contains_private_keys": False,
    "base_commit": "b71f03e3d31f0cc7999f86eaef24a5df12ba31f6",
}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def normalize_text_bytes(data: bytes) -> bytes:
    """Normalize checked-out text files so Windows and Linux package the same bytes."""
    return data.replace(b"\r\n", b"\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts" / "thronos-regtest-m1-s1-security-v0.5.6.0.zip")
    args = parser.parse_args()
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    entries: list[tuple[str, bytes]] = []
    for relative in FILES:
        source = ROOT / relative
        if not source.is_file():
            raise SystemExit(f"required package file missing: {relative}")
        entries.append((relative, normalize_text_bytes(source.read_bytes())))
    package_manifest = {
        **PROFILE,
        "files": [{"path": name, "sha256": sha256(data)} for name, data in entries],
    }
    entries.append(("PACKAGE_MANIFEST.json", (json.dumps(package_manifest, sort_keys=True, indent=2) + "\n").encode("utf-8")))
    # ZIP_STORED keeps the release artifact byte-identical across runners and zlib builds.
    with ZipFile(output, "w", compression=ZIP_STORED) as archive:
        for name, data in sorted(entries):
            info = ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
            info.compress_type = ZIP_STORED
            info.create_system = 0
            info.external_attr = 0
            info.flag_bits = 0
            archive.writestr(info, data, compress_type=ZIP_STORED)
    digest = sha256(output.read_bytes())
    sidecar = output.with_suffix(output.suffix + ".sha256")
    sidecar.write_text(f"{digest}  {output.name}\n", encoding="ascii")
    print(f"package={output}")
    print(f"bytes={output.stat().st_size}")
    print(f"sha256={digest}")
    print(f"sidecar={sidecar}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
