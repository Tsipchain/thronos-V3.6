"""Verify R4 manifests and run strict mTLS against each extracted offline harness."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tarfile
import tempfile
import zipfile


def verify(archive):
    sidecar = archive.with_name(archive.name + ".sha256").read_text(encoding="ascii").strip()
    if sidecar != hashlib.sha256(archive.read_bytes()).hexdigest() + "  " + archive.name:
        raise ValueError("archive checksum mismatch")
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as z:
            names = z.namelist()
            if len(names) != len(set(names)):
                raise ValueError("duplicate archive member")
            files = {name: z.read(name) for name in names}
    else:
        with tarfile.open(archive, "r:gz") as tar:
            members = tar.getmembers()
            if any(not m.isfile() for m in members) or len({m.name for m in members}) != len(members):
                raise ValueError("unsafe archive member")
            files = {m.name: tar.extractfile(m).read() for m in members}
    for name in files:
        path = PurePosixPath(name)
        if path.is_absolute() or ".." in path.parts or "\\" in name or ":" in name:
            raise ValueError("unsafe archive path")
    manifest = json.loads(files.pop("manifest.json"))
    if set(files) != set(manifest["files"]):
        raise ValueError("manifest inventory mismatch")
    for name, data in files.items():
        if hashlib.sha256(data).hexdigest() != manifest["files"][name]:
            raise ValueError("manifest checksum mismatch: " + name)
    return files


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--packages", required=True, type=Path)
    args = parser.parse_args()
    for suffix in ("windows.zip", "debian.tar.gz"):
        archive = args.packages / ("thronos-pair-a-ops1b-r4-v0560-" + suffix)
        files = verify(archive)
        with tempfile.TemporaryDirectory(prefix="pair-a-r4-package-") as tmp:
            root = Path(tmp)
            for name, data in files.items():
                target = root.joinpath(*PurePosixPath(name).parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            env = dict(os.environ, PYTHONPATH=str(root), PYTHONDONTWRITEBYTECODE="1")
            subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests",
                            "-p", "test_pair_a_ops1b_r4.py"], cwd=root, env=env, check=True)
        print(archive.name, "manifest and strict mTLS PASS")


if __name__ == "__main__":
    main()
