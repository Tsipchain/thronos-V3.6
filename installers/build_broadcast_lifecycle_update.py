#!/usr/bin/env python3
"""Build the reproducible offline Windows P1-R3 module update ZIP."""
from __future__ import annotations

import argparse
import hashlib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "thronos-regtest-broadcast-lifecycle-update-v0.5.5.0-p1-r3-windows"
FILES = {
    "README.md": ROOT / "docs/THRONOS_REGTEST_DELAYED_BROADCAST_P1_R3.md",
    "Apply-ThronosRegtest-BroadcastLifecycle-P1R3.ps1": ROOT / "installers/windows/Apply-ThronosRegtest-BroadcastLifecycle-P1R3.ps1",
    "Rollback-ThronosRegtest-BroadcastLifecycle-P1R3.ps1": ROOT / "installers/windows/Rollback-ThronosRegtest-BroadcastLifecycle-P1R3.ps1",
    "thronos_regtest_settlement/cli.py": ROOT / "thronos_regtest_settlement/cli.py",
    "thronos_regtest_settlement/witness.py": ROOT / "thronos_regtest_settlement/witness.py",
    "thronos_regtest_settlement/workflow.py": ROOT / "thronos_regtest_settlement/workflow.py",
}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build(output_dir: Path) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    payloads: dict[str, bytes] = {}
    for relative, source in FILES.items():
        if not source.is_file():
            raise SystemExit(f"required package input is missing: {source.relative_to(ROOT)}")
        # Git can check these text files out with CRLF on Windows. Normalize
        # before hashing and zipping so the direct offline package is identical
        # on Windows and Linux builders.
        payloads[relative] = source.read_bytes().replace(b"\r\n", b"\n")
    sums = "".join(f"{sha256(payloads[name])}  {name}\n" for name in sorted(payloads)).encode("ascii")
    payloads["SHA256SUMS"] = sums

    package = output_dir / f"{PACKAGE}.zip"
    with zipfile.ZipFile(package, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in sorted(payloads):
            info = zipfile.ZipInfo(f"{PACKAGE}/{name}", date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = (0o100644 & 0xFFFF) << 16
            info.flag_bits |= 0x800
            archive.writestr(info, payloads[name], compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    sidecar = output_dir / f"{package.name}.sha256"
    sidecar.write_text(f"{sha256(package.read_bytes())}  {package.name}\n", encoding="ascii", newline="\n")
    return package, sidecar


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "artifacts")
    args = parser.parse_args()
    package, sidecar = build(args.output_dir)
    print(f"package={package}")
    print(f"package_bytes={package.stat().st_size}")
    print(f"package_sha256={sha256(package.read_bytes())}")
    print(f"sidecar={sidecar}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
