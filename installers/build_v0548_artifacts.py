#!/usr/bin/env python3
"""Build reproducible platform bundles; this does not build/sign/broadcast a tx."""
from __future__ import annotations

import argparse
import hashlib
import shutil
import tarfile
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INCLUDE = [
    Path("thronos_regtest_settlement"),
    Path("requirements-regtest-runtime.txt"),
    Path("installers/windows/Upgrade-ThronosRegtest-v0549.ps1"),
    Path("installers/windows/Activate-ThronosRegtest-v0549.ps1"),
    Path("installers/debian/upgrade-in-place-v0549.sh"),
    Path("installers/debian/activate-v0549.sh"),
    Path("docs/THRONOS_REGTEST_SETTLEMENT_SIGNER_V0_5_4_8.md"),
    Path("docs/THRONOS_REGTEST_AUTHORITY_ROTATION_V0_5_4_9.md"),
    Path("docs/schemas/thronos-regtest-public-key-registry-v0.5.4.8.json"),
    Path("docs/schemas/thronos-regtest-public-key-registry-v0.5.4.9.json"),
    Path("docs/schemas/thronos-regtest-settlement-intent-v0.5.4.8.json"),
    Path("docs/schemas/thronos-regtest-settlement-bundle-v0.5.4.8.json"),
    Path("docs/schemas/thronos-regtest-signed-execution-receipt-v0.5.4.8.json"),
    Path("docs/schemas/thronos-regtest-settlement-event-v0.5.4.8.json"),
    Path("docs/schemas/thronos-regtest-checkpoint-v0.5.4.8.json"),
    Path("docs/schemas/thronos-regtest-local-config-v0.5.4.8.json"),
    Path("docs/schemas/thronos-regtest-authority-rotation-quiescence-v0.5.4.9.json"),
    Path("docs/schemas/thronos-regtest-authority-rotation-certificate-v0.5.4.9.json"),
    Path("docs/schemas/thronos-regtest-authority-rotation-migration-attestation-v0.5.4.9.json"),
    Path("docs/examples/thronos-regtest-v0548-verification-vectors.json"),
    Path("config/regtest-v0547/trusted-regtest-registry.json"),
    Path("config/regtest-v0547/trusted-regtest-registry.pin.json"),
    Path("config/regtest-v0549/trusted-regtest-registry.json"),
    Path("config/regtest-v0549/trusted-regtest-registry.pin.json"),
    Path("config/regtest-v0549/registry-v0549.zip"),
    Path("config/regtest-v0548-intent.example.json"),
    Path("config/regtest-v0549-intent.example.json"),
    Path("config/debian-signer-v0548.example.json"),
    Path("config/debian-signer-v0549.example.json"),
    Path("config/windows-operator-authority-v0548.example.json"),
    Path("config/windows-operator-authority-v0549.example.json"),
]
INCLUDE_V0550 = [
    Path("installers/windows/Upgrade-ThronosRegtest-v0550.ps1"),
    Path("installers/debian/upgrade-in-place-v0550.sh"),
    Path("installers/windows/Initialize-ThronosRegtestFreshGenesis-v0550.ps1"),
    Path("installers/debian/preflight-fresh-genesis-v0550.sh"),
    Path("installers/debian/initialize-fresh-genesis-v0550.sh"),
    Path("docs/THRONOS_REGTEST_AUTHORITY_OPERATOR_RECOVERY_V0_5_5_0.md"),
    Path("docs/THRONOS_REGTEST_FRESH_GENESIS_V0_5_5_0.md"),
    Path("docs/THRONOS_HEADLESS_SETTLEMENT_SIGNER_MILESTONE_V0_5_6_0.md"),
    Path("docs/schemas/thronos-regtest-public-key-registry-v0.5.5.0.json"),
    Path("docs/schemas/thronos-regtest-authority-operator-recovery-v0.5.5.0.json"),
    Path("docs/schemas/thronos-regtest-recovery-state-inspection-v0.5.5.0.json"),
    Path("docs/schemas/thronos-regtest-fresh-genesis-authorization-v0.5.5.0.json"),
    Path("docs/schemas/thronos-regtest-fresh-settlement-bundle-v0.5.5.0.json"),
    Path("config/regtest-v0550/trusted-regtest-registry.json"),
    Path("config/regtest-v0550/trusted-regtest-registry.pin.json"),
    Path("config/regtest-v0550/registry-v0550.zip"),
    Path("config/debian-signer-v0550.example.json"),
    Path("config/windows-operator-authority-v0550.example.json"),
    Path("config/debian-signer-v0550-fresh.example.json"),
    Path("config/windows-operator-authority-v0550-fresh.example.json"),
]


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("platform", choices=("windows", "debian"))
    parser.add_argument("--wheelhouse", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--version", default="0.5.4.9")
    args = parser.parse_args()
    if not args.wheelhouse.is_dir():
        raise SystemExit("wheelhouse directory is required")
    include = list(INCLUDE)
    if args.version == "0.5.5.0":
        # Keep v0549 public registry/history for audit, but do not ship its old activation path.
        include = [path for path in include if "v0549.ps1" not in path.name and "v0549.sh" not in path.name]
        include.extend(INCLUDE_V0550)
    if args.version not in {"0.5.4.9", "0.5.5.0"}:
        include.extend((Path("installers/windows/Install-ThronosRegtest.ps1"),
                        Path("installers/debian/install-offline.sh"),
                        Path("installers/debian/build-offline-iso.sh")))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="thronos-v0550-" if args.version == "0.5.5.0" else "thronos-v0549-") as temp:
        stage = Path(temp) / f"thronos-regtest-settlement-v{args.version}"
        stage.mkdir()
        for relative in include:
            source = ROOT / relative
            if not source.exists():
                raise SystemExit(f"missing bundle input: {relative}")
            target = stage / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            if source.is_dir():
                # Local compileall runs should never leak interpreter-specific
                # cache files into a signed/pinned offline installer bundle.
                shutil.copytree(source, target, dirs_exist_ok=True,
                                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))
            else: shutil.copy2(source, target)
        if args.version not in {"0.5.4.9", "0.5.5.0"}:
            shutil.copy2(ROOT / "installers/windows/Install-ThronosRegtest.ps1", stage / "Install-ThronosRegtest.ps1")
        shutil.copytree(args.wheelhouse, stage / "wheelhouse", dirs_exist_ok=True)
        readme = stage / "INSTALL.txt"
        readme.write_text(
            f"THRONOS Regtest settlement signer v{args.version}\n"
            "This offline package is Regtest-only. It contains public verification keys only.\n"
            "No private key, passphrase, PSBT, signed transaction, Bitcoin Core cookie, or witness TLS key is included.\n"
            "For v0.5.5.0, stage side-by-side. Use the included never-initialized dual-signed fresh-genesis procedure only for the separate v0550 fresh domain; initialized recovery still requires a separately pinned independent recovery authorization.\n"
            "See the included versioned recovery instructions and Regtest settlement signer runbook.\n", encoding="utf-8")
        manifest_lines = []
        for file in sorted(p for p in stage.rglob("*") if p.is_file() and p.name != "bundle-manifest.sha256"):
            manifest_lines.append(f"{sha(file)}  {file.relative_to(stage).as_posix()}")
        (stage / "bundle-manifest.sha256").write_text("\n".join(manifest_lines) + "\n", encoding="ascii")
        name = f"thronos-regtest-settlement-v{args.version}-{args.platform}"
        if args.platform == "windows":
            output = args.output_dir / (name + ".zip")
            with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
                for file in sorted(stage.rglob("*")):
                    if file.is_file(): archive.write(file, (Path(name) / file.relative_to(stage)).as_posix())
        else:
            output = args.output_dir / (name + ".tar.gz")
            with tarfile.open(output, "w:gz", compresslevel=9) as archive:
                archive.add(stage, arcname=name, recursive=True)
        (args.output_dir / (output.name + ".sha256")).write_text(f"{sha(output)}  {output.name}\n", encoding="ascii")
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
