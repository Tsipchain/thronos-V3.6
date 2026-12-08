#!/usr/bin/env python3
"""Build a reproducible offline Debian Pair A wallet-identity update."""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

REPO = Path(__file__).resolve().parents[1]
PACKAGE = "thronos-regtest-wallet-identity-update-v0.5.5.0-p1-r1-debian"
FILES = {
    "README.md": REPO / "docs/THRONOS_REGTEST_WALLET_IDENTITY_UPDATE_V0_5_5_0.md",
    "apply-wallet-identity-v0550.sh": REPO / "installers/debian/apply-wallet-identity-v0550.sh",
    "rollback-wallet-identity-v0550.sh": REPO / "installers/debian/rollback-wallet-identity-v0550.sh",
    "apply-wallet-identity-root-v0550.sh": REPO / "installers/debian/apply-wallet-identity-root-v0550.sh",
    "rollback-wallet-identity-root-v0550.sh": REPO / "installers/debian/rollback-wallet-identity-root-v0550.sh",
    "validate-wallet-identity-python-v0550.sh": REPO / "installers/debian/validate-wallet-identity-python-v0550.sh",
    "thronos_regtest_settlement/workflow.py": REPO / "thronos_regtest_settlement/workflow.py",
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _tar_info(name: str, *, mode: int, size: int = 0, directory: bool = False) -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.uid = 0
    info.gid = 0
    info.uname = ""
    info.gname = ""
    info.mtime = 0
    info.mode = mode
    info.size = size
    info.type = tarfile.DIRTYPE if directory else tarfile.REGTYPE
    info.pax_headers = {}
    return info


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
            target.write_bytes(source.read_bytes())
            target.chmod(0o755 if relative.endswith(".sh") else 0o644)

        rows = [f"{sha256(root / relative)}  {relative}" for relative in sorted(FILES)]
        sums_path = root / "SHA256SUMS"
        sums_path.write_text("\n".join(rows) + "\n", encoding="ascii", newline="\n")
        sums_path.chmod(0o644)

        package_path = output_dir / f"{PACKAGE}.tar.gz"
        directories = set()
        for relative in [*FILES, "SHA256SUMS"]:
            parent = PurePosixPath(relative).parent
            while parent != PurePosixPath("."):
                directories.add(parent)
                parent = parent.parent

        with package_path.open("wb") as raw:
            with gzip.GzipFile(filename="", mode="wb", fileobj=raw, compresslevel=9, mtime=0) as compressed:
                with tarfile.open(fileobj=compressed, mode="w", format=tarfile.USTAR_FORMAT) as archive:
                    archive.addfile(_tar_info(PACKAGE, mode=0o755, directory=True))
                    for directory in sorted(directories, key=lambda value: value.as_posix()):
                        name = f"{PACKAGE}/{directory.as_posix()}"
                        archive.addfile(_tar_info(name, mode=0o755, directory=True))
                    for relative in sorted([*FILES, "SHA256SUMS"]):
                        path = root / relative
                        name = f"{PACKAGE}/{relative}"
                        mode = 0o755 if relative.endswith(".sh") else 0o644
                        payload = path.read_bytes()
                        archive.addfile(_tar_info(name, mode=mode, size=len(payload)), io.BytesIO(payload))

    sidecar = output_dir / f"{package_path.name}.sha256"
    sidecar.write_text(f"{sha256(package_path)}  {package_path.name}\n", encoding="ascii", newline="\n")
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
