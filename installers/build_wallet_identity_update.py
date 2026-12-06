#!/usr/bin/env python3
"""Build the minimal offline Debian Pair A wallet-identity update."""
from __future__ import annotations

import argparse
import hashlib
import shutil
import tarfile
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PACKAGE = "thronos-regtest-wallet-identity-update-v0.5.5.0-p0-debian"
FILES = {
    "README.md": REPO / "docs/THRONOS_REGTEST_WALLET_IDENTITY_UPDATE_V0_5_5_0.md",
    "apply-wallet-identity-v0550.sh": REPO / "installers/debian/apply-wallet-identity-v0550.sh",
    "rollback-wallet-identity-v0550.sh": REPO / "installers/debian/rollback-wallet-identity-v0550.sh",
    "thronos_regtest_settlement/workflow.py": REPO / "thronos_regtest_settlement/workflow.py",
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build(output_dir: Path) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    missing = [str(path.relative_to(REPO)) for path in FILES.values() if not path.is_file()]
    if missing:
        raise SystemExit("required package source is missing: " + ", ".join(missing))
    with tempfile.TemporaryDirectory(prefix="thronos-wallet-identity-") as temp_name:
        root = Path(temp_name) / PACKAGE
        for relative, source in FILES.items():
            target = root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            if relative.endswith(".sh"):
                target.chmod(0o755)
        manifest_rows = [f"{sha256(root / relative)}  {relative}" for relative in sorted(FILES)]
        (root / "SHA256SUMS").write_text("\n".join(manifest_rows) + "\n", encoding="ascii")
        package_path = output_dir / f"{PACKAGE}.tar.gz"
        with tarfile.open(package_path, "w:gz", format=tarfile.PAX_FORMAT) as archive:
            archive.add(root, arcname=PACKAGE, recursive=True)
    sidecar = output_dir / f"{package_path.name}.sha256"
    sidecar.write_text(f"{sha256(package_path)}  {package_path.name}\n", encoding="ascii")
    return package_path, sidecar


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=REPO / "artifacts")
    args = parser.parse_args()
    package, sidecar = build(args.output_dir)
    print(f"package={package}")
    print(f"package_sha256={sha256(package)}")
    print(f"package_bytes={package.stat().st_size}")
    print(f"sidecar={sidecar}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
