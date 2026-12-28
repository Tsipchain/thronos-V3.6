"""Reproducible source-only packages from pinned repository runtime files."""
import argparse
import gzip
import hashlib
import io
import json
from pathlib import Path
import tarfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools/pair_a_ops1b"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def source(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("unsafe source")
    return path.read_bytes().replace(b"\r\n", b"\n")


def contents(platform):
    pins = json.loads(source(TOOLS / "runtime-pins.json"))
    files = {}
    for name, expected in pins.items():
        data = source(ROOT / name)
        if sha(data) != expected:
            raise ValueError("runtime pin mismatch: " + name)
        files[name] = data
    # Make the packaged services namespace authoritative over site-packages.
    files["services/__init__.py"] = b"# Offline package namespace.\n"
    for p in (ROOT / "pair_a_ops").glob("*.py"):
        files[p.relative_to(ROOT).as_posix()] = source(p)
    for p in (TOOLS / "harness").glob("*.py"):
        files[p.name] = source(p)
    files["run_ops1b.py"] = source(TOOLS / "run_ops1b.py")
    files["tests/test_pair_a_ops1b_r4.py"] = source(ROOT / "tests/test_pair_a_ops1b_r4.py")
    for p in (ROOT / "installers/pair-a" / platform).iterdir():
        if p.is_file():
            files[p.relative_to(ROOT).as_posix()] = source(p)
    files["RUNBOOK.md"] = source(ROOT / "docs/PAIR_A_OPS1B_RUNBOOK.md")
    files["scenarios.json"] = source(TOOLS / "scenarios.json")
    return files


def build(out):
    out.mkdir(parents=True, exist_ok=True)
    for platform, ext in (("windows", "zip"), ("debian", "tar.gz")):
        files = contents(platform)
        manifest = {"profile": "thronos-pair-a-ops1b-v1", "platform": platform,
                    "files": {k: sha(v) for k, v in sorted(files.items())}}
        files["manifest.json"] = (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode()
        archive = out / ("thronos-pair-a-ops1b-r4-v0560-" + platform + "." + ext)
        if platform == "windows":
            with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED) as z:
                for name, data in sorted(files.items()):
                    entry = zipfile.ZipInfo(name, (2020, 1, 1, 0, 0, 0))
                    entry.create_system = 3
                    entry.external_attr = 0o100644 << 16
                    z.writestr(entry, data)
        else:
            with archive.open("wb") as stream, gzip.GzipFile(filename="", mode="wb", fileobj=stream, mtime=0, compresslevel=0) as gz:
                with tarfile.open(fileobj=gz, mode="w", format=tarfile.USTAR_FORMAT) as tar:
                    for name, data in sorted(files.items()):
                        entry = tarfile.TarInfo(name)
                        entry.size, entry.mode, entry.mtime = len(data), 0o644, 0
                        tar.addfile(entry, io.BytesIO(data))
        archive.with_name(archive.name + ".sha256").write_bytes((sha(archive.read_bytes()) + "  " + archive.name + "\n").encode("ascii"))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    build(p.parse_args().out)
